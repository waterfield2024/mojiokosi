"""Main window job lifecycle and routing of messages from background workers."""
import json
import os
from pathlib import Path
import queue
import subprocess
import threading
import time
from tkinter import messagebox
import uuid

from whisper_local.recognition.asr import COMPUTE_OPTIONS
from whisper_local.core.engine import NO_WINDOW, ROOT
from whisper_local.system.platform_support import python_executable


EDITOR_LOCKING_JOBS = {'video', 'diarize', 'context', 'realtime', 'compare', 'overlap'}
ERROR_TITLES = {'context': '文脈校正エラー', 'video': '動画出力エラー'}


def should_review(operation, data):
    context = data.get('context_last_run')
    return bool(context and (operation == 'context' or
                (operation in {'transcribe', 'realtime'} and context['changed_rows'] > 0)))


def completion_status(operation, data):
    """Preserve error precedence when more than one post-processing step failed."""
    if data.get('speaker_error'):
        return '文字起こしは保存しました。話者判別は未完了です。「話者を再判別」で再実行できます。'
    if data.get('context_error'):
        return '文字起こしは保存しました。文脈AI校正は未完了です。「文脈AI校正」から再実行できます。'

    rows = data['segments']
    if operation == 'realtime':
        if data.get('live_error'):
            return '音声の取り込みを中断しました。途中までの結果と録音は保存されています。'
        recording = data.get('screen_recording', {})
        if recording.get('complete'):
            return f'録画MP4と文字起こしを保存しました — {len(rows)}行。「字幕付きMP4を保存」で字幕を付けられます。'
        if recording.get('error'):
            return '録画は未完了です。録音と文字起こしは保存しました。'

    details = [f'{len(rows)}行']
    speakers = {row['speaker'] for row in rows if row.get('speaker') not in (None, '', 'unknown')}
    if speakers:
        details.append(f'話者{len(speakers)}人')
    if data.get('remembered_speakers'):
        details.append(f"登録名{len(data['remembered_speakers'])}人")
    device = data.get('device')
    if device:
        fallback = device == 'CPU' and data.get('backend_fallbacks')
        details.append(device + ('（GPU利用不可のため切替）' if fallback else ''))
    if data.get('correction_count'):
        details.append(f"辞書で{data['correction_count']}か所修正")
    if data.get('manual_memory_count'):
        details.append(f"手動の記憶で{data['manual_memory_count']}か所修正")
    if data.get('context_last_run'):
        details.append(f"AI修正{data['context_last_run']['changed_rows']}行")
    summary = ' / '.join(details)
    if operation == 'realtime':
        return f'リアルタイム録音を保存しました — {summary}'
    return f'完了 — {summary}。「文脈AI校正」で修正前後を確認できます。'


class JobControls:
    def init_jobs(self):
        self.proc = None
        self.operation = None
        self.render_partial = None
        self.events = queue.Queue()
        self.termination_done = threading.Event()
        self.termination_done.set()
        self.job = None
        self.failed = False
        self.completed = False
        self.cancelled = False
        self.stage = "YouTubeのURLを貼り付けるか、音声・動画ファイルを選んでください。"
        self.started = 0
        self.context_checkpoint = None
        self.pending_context_review = False

    def _start_process(self, operation, request_path):
        if operation == 'realtime':
            return self.ensure_live_preloader().run(request_path)
        if self.live_preloader:
            if operation == 'compare':
                # Time two fresh recognizers without competing with resident models.
                self.live_preloader.close()
                self.live_preloader = None
                self.live_preload_key = None
                self.live_preload_phase = 'idle'
                if self.live_preload_timer:
                    self.root.after_cancel(self.live_preload_timer)
                    self.live_preload_timer = None
            else:
                try:
                    self.live_preloader.release_context()
                except (OSError, RuntimeError):
                    pass
        return subprocess.Popen(
            [str(python_executable()), '-u', '-m', 'whisper_local.core.engine', str(request_path)], cwd=ROOT,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8',
            errors='replace', creationflags=NO_WINDOW, env={**os.environ, 'PYTHONUTF8': '1'})

    def _set_job_controls(self, running):
        state = 'disabled' if running else 'normal'
        for button in (self.start_button, self.open_button, self.research_button):
            button.configure(state=state)
        self.cancel_button.configure(state='normal' if running else 'disabled')
        self.update_video_controls()

    def launch_worker(self, request):
        if self.comparison_window:
            self.comparison_window.stop_comparison_audio()
        if self.history_window:
            self.history_window.stop_audio()
        request = dict(request)
        request.setdefault("compute", COMPUTE_OPTIONS[self.compute.get()])
        request.setdefault("speaker_memory_file", str(self.speaker_memory.path))
        self.job = ROOT / ".cache" / "jobs" / uuid.uuid4().hex
        self.job.mkdir(parents=True)
        request_path = self.job / "request.json"
        request_path.write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")
        operation = request.get('operation', 'transcribe')
        self.proc = self._start_process(operation, request_path)
        self.operation = operation
        self.context_checkpoint = None
        self.pending_context_review = False
        self.render_partial = None
        if operation == 'video':
            from whisper_local.video.video import partial_output
            self.render_partial = partial_output(request['output'], self.job)
        if operation in EDITOR_LOCKING_JOBS:
            self.editor.configure(state='disabled')
        self.started = time.monotonic()
        self.failed = self.completed = self.cancelled = False
        self.stage = '準備中…'
        self._set_job_controls(True)
        self.progress.configure(mode='indeterminate')
        self.progress.start(12)
        threading.Thread(target=self.read_worker, args=(self.proc, self.job), daemon=True).start()

    def read_worker(self, proc, job):
        try:
            with (job / "worker.log").open("w", encoding="utf-8") as log:
                for line in proc.stdout:
                    try:
                        event = json.loads(line)
                        if isinstance(event, dict) and "kind" in event:
                            self.events.put(event)
                            if event["kind"] == "live_open_tab":
                                continue  # The short-lived tab session key never belongs in logs.
                    except (ValueError, TypeError):
                        pass
                    log.write(line)
                    log.flush()
        finally:
            proc.stdout.close()
            code = proc.wait()
            # taskkill can report the parent exit before its child releases file handles.
            self.termination_done.wait(15)
            self.events.put({"kind": "exit", "code": code})

    def poll(self):
        while True:
            try:
                event = self.events.get_nowait()
            except queue.Empty:
                break
            self.handle_worker_event(event)
        if self.live_shortcut:
            self.live_shortcut.pump()
        self.pump_history()
        if self.proc and not self.completed:
            elapsed = int(time.monotonic() - self.started)
            self.status.set(f"{self.stage}   経過 {elapsed // 60:02}:{elapsed % 60:02}")
        else:
            self.status.set(self.stage)
        self.root.after(30 if self.live_recording else 120, self.poll)

    def handle_worker_event(self, event):
        kind = event['kind']
        if kind == 'voice_correction_sample':
            self.complete_voice_correction(event['key'], event['token'], event.get('sample'),
                                           event.get('error'), event.get('waiting_seconds'), event.get('prepared'))
        elif kind == 'speaker_memory_sample':
            self.complete_memory_profile(event['key'], event['token'], event.get('sample'), event.get('error'))
        elif self.handle_live_event(event) or self.handle_comparison_event(event):
            return
        elif kind == 'status':
            self.stage = event['text']
        elif kind == 'checkpoint':
            self.context_checkpoint = Path(event['result_path'])
        elif kind == 'complete':
            self._show_completed_result(event['result_path'])
        elif kind == 'video_complete':
            self.video_path = Path(event['output_path'])
            self.play_button.configure(text='出力したMP4を再生')
            self.completed = True
            self.stage = 'MP4を保存しました: ' + str(self.video_path)
            self.update_video_controls()
        elif kind == 'warning':
            messagebox.showwarning(event.get('title', '話者判別について'), event['message'])
        elif kind == 'error':
            self.failed = True
            self.stage = '処理できませんでした。入力を確認して再実行できます。'
            messagebox.showerror(ERROR_TITLES.get(self.operation, '文字起こしエラー'), event['message'])
        elif kind == 'exit':
            self._finish_job(event)

    def _show_completed_result(self, path):
        try:
            self.display_result(path)
            self.completed = True
            self.pending_context_review = should_review(self.operation, self.result_data)
            self.stage = completion_status(self.operation, self.result_data)
        except Exception as exc:
            self.failed = True
            messagebox.showerror('結果を開けません', str(exc))

    def _recover_incomplete_result(self):
        live = self.operation == 'realtime'
        if self.context_checkpoint and not self.completed and (self.cancelled or live):
            try:
                self.display_result(self.context_checkpoint)
                if not self.cancelled:
                    self.stage = '処理を中断しました。途中の結果と録音は保存されています。'
                elif live:
                    self.stage = '途中までの文字起こしと録音を保存しました。'
                else:
                    self.stage = '処理を停止しました。完了した文字起こし結果は保存されています。'
            except Exception as exc:
                if self.cancelled:
                    self.stage = f'停止しました。保存した結果: {self.context_checkpoint}'
                    messagebox.showerror('保存結果を開けません', str(exc))
                else:
                    self.stage = f'途中の結果: {self.context_checkpoint}'
        elif self.cancelled:
            self.stage = '停止しました。停止前の結果は保持されています。'
        elif not self.failed and not self.completed:
            self.stage = '処理が終了しました。詳細は .cache/jobs 内の worker.log にあります。'
            messagebox.showerror('処理が終了しました', self.stage)

    def _finish_job(self, event):
        self.progress.stop()
        self.progress.configure(mode='determinate', value=0)
        self.proc = None
        if self.operation == 'realtime':
            self.finish_live_ui()
        if self.render_partial and not self.completed:
            try:
                self.render_partial.unlink(missing_ok=True)
            except OSError:
                pass
        self.render_partial = None
        if self.selected is not None:
            self.editor.configure(state='normal')
        self._set_job_controls(False)
        self._recover_incomplete_result()
        if self.operation == 'compare':
            self.finish_comparison(event)
        self.status.set(self.stage)
        if self.pending_context_review and not self.cancelled and self.root.state() != 'iconic':
            self.pending_context_review = False
            self.open_context_review()

    def cancel(self):
        if not self.proc or self.proc.poll() is not None:
            return
        if self.stop_live():
            return
        self.cancelled = True
        self.stage = "停止しています…"
        self.cancel_button.configure(state="disabled")
        proc = self.proc
        if self.operation == "realtime":
            proc.cancelled = True
        self.termination_done.clear()
        def terminate():
            try:
                if os.name == "nt" and proc.poll() is None:
                    subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
                elif proc.poll() is None:
                    proc.terminate()
            finally:
                self.termination_done.set()
            if self.operation == "context" or self.context_checkpoint:
                from whisper_local.corrections.context_ai import release_model
                release_model()
        threading.Thread(target=terminate, daemon=True).start()
