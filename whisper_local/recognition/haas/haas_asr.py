"""Resident Haas client, shared by file and chunked live recognition."""
import wave

from whisper_local.recognition.asr import ROOT
from whisper_local.recognition.haas.haas_model import ensure_haas
from whisper_local.live.realtime_asr import LiveStopped
from whisper_local.recognition.recognizer_process import RecognizerProcess


class HaasRecognizer(RecognizerProcess):
    label = 'Haas'
    backend = 'haas-ja-v1.0/sherpa-onnx-quantized/cpu'

    def __init__(self, model, language, prompt, compute, job, status, stopped=lambda: False, models=None):
        super().__init__(model, 'ja', prompt, compute, job, status, stopped)
        self.device = 'CPU'
        try:
            self.model = ensure_haas(models or ROOT / 'models', status, stopped)
            if stopped():
                raise LiveStopped()
            status('Haas-ja-v1.0を読み込み中… CPU（Windows用ONNX変換版）')
            log_name = 'haas-cpu.log'
            self.open_worker('whisper_local.recognition.haas.haas_worker', [self.model], log_name,
                             'Haas認識が終了しました。ログ: ' + str(self.job / log_name))
            if self.receive(180).get('kind') != 'ready':
                raise RuntimeError('Haasの準備応答が正しくありません。')
        except InterruptedError:
            self.close()
            raise LiveStopped() from None
        except BaseException:
            self.close()
            raise

    def transcribe(self, pcm):
        if len(pcm) % 2 or len(pcm) > 30 * 32000:
            raise ValueError('Haasの音声区間は16kHz・モノラル・30秒以内にしてください。')
        with self.lock:
            try:
                if self.stopped():
                    raise LiveStopped()
                if not self.healthy():
                    raise RuntimeError('Haasモデルを読み込み直してください。')
                return self.request(pcm)
            except BaseException:
                # A cancelled request cannot leave a stale reply for the next session.
                self.close()
                raise


def transcribe_file(wav, language, prompt, job, models, compute, progress):
    from whisper_local.recognition.recognition_models import HAAS_MODEL
    from whisper_local.recognition.whisper.whisper_hf_file import audio_chunks, RATE
    with wave.open(str(wav), 'rb') as source:
        if (source.getframerate(), source.getnchannels(), source.getsampwidth(), source.getcomptype()) != (RATE, 1, 2, 'NONE'):
            raise ValueError('Haasには16kHz・モノラルのPCM音声が必要です。')
        recognizer = HaasRecognizer(HAAS_MODEL, language, prompt, compute, job, progress, models=models)
        rows = []
        duration = source.getnframes() / RATE
        try:
            # 20-second chunks with quiet boundaries, below the model's 30-second limit.
            for offset, pcm in audio_chunks(source):
                progress(f'Haasで文字起こし中… CPU / {int(100 * offset / max(duration, .01))}%')
                result = recognizer.transcribe(pcm)
                for row in result['segments']:
                    rows.append({**row, 'start': round(offset + row['start'], 3), 'end': round(offset + row['end'], 3),
                        'words': [{**word, 'start': round(offset + word['start'], 3), 'end': round(offset + word['end'], 3)}
                                  for word in row.get('words', [])]})
            return {'segments': rows, 'language': 'ja', 'device': 'CPU', 'backend': recognizer.backend,
                    'fallbacks': [], 'timestamp_method': 'tdt-tokens-or-chunk'}
        finally:
            recognizer.close()
