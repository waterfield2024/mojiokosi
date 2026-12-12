"""Transport for resident recognition workers. The GUI never imports torch or ONNX here."""
import base64
import json
from pathlib import Path
import queue
import subprocess
import threading
import time

from whisper_local.paths import ROOT
from whisper_local.recognition.asr import NO_WINDOW, nvidia_available
from whisper_local.system.platform_support import python_executable, torch_backends
from whisper_local.live.realtime_asr import LiveStopped


def _read_replies(stream, responses, exit_message):
    # Bind each reader to its own queue. A process exiting after a GPU fallback
    # must never deliver its final message to the replacement CPU process.
    try:
        for line in stream:
            try:
                reply = json.loads(line)
            except ValueError:
                continue
            if isinstance(reply, dict):
                responses.put(reply)
    finally:
        responses.put({'kind': 'error', 'message': exit_message})


class RecognizerProcess:
    """One process, one log and one request at a time for each loaded model."""

    def __init__(self, model, language, prompt, compute, job, status, stopped):
        if compute not in {'auto', 'gpu', 'cpu'}:
            raise ValueError('処理方式が正しくありません。')
        self.model_name, self.language, self.prompt = model, language, prompt
        self.job, self.status, self.stopped = Path(job), status, stopped
        self.job.mkdir(parents=True, exist_ok=True)
        self.device = ''
        self.failures = []
        self.lock = threading.Lock()
        self.proc = self.log = self.owner = None

    def open_worker(self, module, args, log_name, exit_message):
        from whisper_local.live.live_process import ProcessJob
        self.responses = queue.Queue()
        self.log = (self.job / log_name).open('ab')
        self.proc = subprocess.Popen(
            [str(python_executable()), '-X', 'utf8', '-u', '-m', module, *map(str, args)], cwd=ROOT,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.log,
            text=True, encoding='utf-8', errors='replace', creationflags=NO_WINDOW)
        self.owner = ProcessJob(self.proc)
        threading.Thread(target=_read_replies, args=(self.proc.stdout, self.responses, exit_message),
                         daemon=True).start()

    def receive(self, seconds=120, interruptible=True):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if interruptible and self.stopped():
                raise LiveStopped()
            try:
                reply = self.responses.get(timeout=.1)
            except queue.Empty:
                continue
            if reply.get('kind') == 'error':
                raise RuntimeError(reply.get('message', f'{self.label}認識に失敗しました。'))
            return reply
        raise RuntimeError(f'{self.label}の応答が時間内に届きませんでした。')

    def request(self, pcm, *, interruptible=True, **options):
        payload = {'command': 'transcribe', 'pcm': base64.b64encode(pcm).decode('ascii'), **options}
        self.proc.stdin.write(json.dumps(payload, ensure_ascii=False) + '\n')
        self.proc.stdin.flush()
        reply = self.receive(interruptible=interruptible)
        if reply.get('kind') != 'result' or 'result' not in reply:
            raise RuntimeError(f'{self.label}の結果が正しくありません。')
        return reply['result']

    def healthy(self):
        return self.proc is not None and self.proc.poll() is None

    def close_process(self):
        if self.proc:
            if self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    self.proc.wait(timeout=3)
            if self.owner:
                self.owner.close()
                self.owner = None
            for stream in (self.proc.stdin, self.proc.stdout):
                if stream:
                    stream.close()
            self.proc = None
        if self.log:
            self.log.close()
            self.log = None

    def close(self):
        self.close_process()


class TorchRecognizer(RecognizerProcess):
    """Try CUDA or Metal where available and retry the same audio on CPU."""

    ready_timeout = 180
    drain_on_stop = False

    def __init__(self, model, language, prompt, compute, job, status, stopped=lambda: False, models=None):
        super().__init__(model, language, prompt, compute, job, status, stopped)
        self.backends = torch_backends(compute, nvidia_available)
        try:
            self.model = self.load_model(models or ROOT / 'models')
            self.start()
        except InterruptedError:
            self.close()
            raise LiveStopped() from None
        except BaseException:
            self.close()
            raise

    @property
    def backend(self):
        return f'{self.backend_name}/{self.device.lower()}'

    def start(self):
        while self.backends:
            if self.stopped():
                raise LiveStopped()
            backend = self.backends.pop(0)
            self.status(self.loading_message(backend))
            try:
                self.open_worker(self.worker_module, [self.model, backend], f'{self.log_prefix}-{backend}.log',
                                 self.exit_message)
                reply = self.receive(self.ready_timeout)
                if reply.get('kind') != 'ready' or not reply.get('device'):
                    raise RuntimeError(f'{self.label}を準備できませんでした。')
                self.device = reply['device']
                return
            except LiveStopped:
                self.close_process()
                raise
            except (OSError, RuntimeError) as exc:
                self.failures.append({'backend': self.failure_backend(backend), 'reason': str(exc)})
                self.close_process()
                if self.backends:
                    self.status(self.fallback_message)
        raise RuntimeError(f'{self.label}を起動できませんでした。 ' + self.failures[-1]['reason'])

    def failure_backend(self, device):
        return device

    def request_options(self):
        return {}

    def transcribe(self, pcm):
        with self.lock:
            while True:
                if not self.drain_on_stop and self.stopped():
                    raise LiveStopped()
                try:
                    return self.request(pcm, interruptible=not self.drain_on_stop, **self.request_options())
                except LiveStopped:
                    # A cancelled read must not leave a response for the next session.
                    self.close_process()
                    raise
                except (OSError, RuntimeError) as exc:
                    self.failures.append({'backend': self.failure_backend(self.device), 'reason': str(exc)})
                    self.close_process()
                    if not self.backends:
                        raise RuntimeError(f'{self.label}認識に失敗しました。 {exc}') from exc
                    self.status(f'{self.label}のGPU認識に失敗したため、同じ音声をCPUで再試行します…')
                    self.start()
