"""Resident Granite client shared by file transcription and live captions."""
import wave

from whisper_local.recognition.granite.granite_model import ensure_granite
from whisper_local.recognition.recognizer_process import TorchRecognizer


class GraniteRecognizer(TorchRecognizer):
    label = 'Granite'
    backend_name = 'granite-speech-5.0-turboctc'
    worker_module = 'whisper_local.recognition.granite.granite_worker'
    log_prefix = 'granite'
    exit_message = 'Granite認識が終了しました。'
    fallback_message = 'GraniteでGPUを利用できないため、CPUで準備します…'

    def load_model(self, models):
        return ensure_granite(models, self.status, self.stopped)

    def loading_message(self, backend):
        return f'Graniteモデルを読み込み中… {backend.upper()}'


def transcribe_file(wav,language,prompt,job,models,compute,progress):
    from whisper_local.recognition.granite.granite_decode import segment_words
    recognizer = GraniteRecognizer("granite-turboctc",language,prompt,compute,job,progress,models=models)
    words, fallback_segments = [], []
    try:
        with wave.open(str(wav),"rb") as source:
            if (source.getframerate(),source.getnchannels(),source.getsampwidth()) != (16000,1,2):
                raise ValueError("Graniteには16kHz・モノラル音声が必要です。")
            total = source.getnframes();core_size = 24*16000;context = 2*16000
            for core in range(0,total,core_size):
                end = min(total,core+core_size);a = max(0,core-context);b = min(total,end+context)
                source.setpos(a);pcm = source.readframes(b-a)
                progress(f"Graniteで文字起こし中… {recognizer.device} / {core*100//max(1,total)}%")
                result = recognizer.transcribe(pcm)
                for row in result["segments"]:
                    if row.get("words"):
                        for word in row["words"]:
                            start,stop = word["start"]+a/16000,word["end"]+a/16000
                            if core/16000 <= (start+stop)/2 < end/16000:
                                words.append({"word":word["word"],"start":round(start,3),"end":round(stop,3)})
                    else:
                        start,stop = row["start"]+a/16000,row["end"]+a/16000
                        if core/16000 <= (start+stop)/2 < end/16000:
                            fallback_segments.append({**row,"start":max(core/16000,start),"end":min(end/16000,stop)})
        segments = sorted(segment_words(words)+fallback_segments,key=lambda row:row["start"])
        return {"segments":segments,"language":"auto","device":recognizer.device,"backend":recognizer.backend,
                "fallbacks":recognizer.failures,"timestamp_method":"ctc-emissions"}
    finally:recognizer.close()
