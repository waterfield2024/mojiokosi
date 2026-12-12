"""Whisper-specific model setup and per-utterance options."""
from whisper_local.recognition.recognizer_process import TorchRecognizer
from whisper_local.recognition.whisper.whisper_hf_model import ensure_whisper_hf


class WhisperHFRecognizer(TorchRecognizer):
    label = '互換Whisper'
    backend_name = 'whisper/transformers'
    worker_module = 'whisper_local.recognition.whisper.whisper_hf_worker'
    log_prefix = 'whisper-compatible'
    ready_timeout = 240
    # Stop capture first, then finish transcribing the recorded audio. Reading
    # the last reply keeps the loaded worker reusable when live mode resumes.
    drain_on_stop = True
    exit_message = '互換Whisperの認識処理が終了しました。'
    fallback_message = '互換WhisperのGPU処理を利用できないため、CPUで準備します…'

    def load_model(self, models):
        return ensure_whisper_hf(self.model_name, models, self.status, self.stopped)

    def loading_message(self, backend):
        return f'互換Whisperを先読み中… {self.model_name} / {backend.upper()}'

    def failure_backend(self, device):
        return f'{self.backend_name}/{device.lower()}'

    def request_options(self):
        return {'language': self.language, 'prompt': self.prompt}
