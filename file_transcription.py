"""Use the configured conversation boundaries with any of the resident ASR models."""
import wave

from file_segmentation import RATE, audio_chunks, preferences


def transcribe_file(wav, name, language, prompt, job, models, compute, progress, settings):
    from recognition_models import GRANITE_MODEL, HAAS_MODEL
    choice = preferences(settings)
    if name == GRANITE_MODEL:
        from granite_asr import GraniteRecognizer as Recognizer
    elif name == HAAS_MODEL:
        from haas_asr import HaasRecognizer as Recognizer
    else:
        from whisper_hf_asr import WhisperHFRecognizer as Recognizer
    kwargs = {'models': models} if name in (GRANITE_MODEL, HAAS_MODEL) else {}
    recognizer = None
    activity = None
    try:
        with wave.open(str(wav), 'rb') as source:
            if (source.getframerate(), source.getnchannels(), source.getsampwidth(), source.getcomptype()) != (RATE, 1, 2, 'NONE'):
                raise ValueError('文字起こしには16kHz・モノラルのPCM音声が必要です。')
            if choice['mode'] == 'utterance':
                from speech_gate import SpeechActivity
                activity = SpeechActivity(models)
                warning = activity.prepare(progress)
                if warning:
                    progress(warning)
            recognizer = Recognizer(name, language, prompt, compute, job, progress, **kwargs)
            duration = source.getnframes() / RATE
            rows = []
            detected_language = language
            for offset, pcm in audio_chunks(source, choice, activity=activity):
                progress(f'会話の区切りに合わせて文字起こし中… {name} / {recognizer.device} / {int(offset * 100 / max(duration, .01))}%')
                result = recognizer.transcribe(pcm)
                detected_language = result.get('language', detected_language)
                length = len(pcm) / (2 * RATE)
                for row in result['segments']:
                    start = max(0., min(length, float(row['start'])))
                    end = max(start, min(length, float(row['end'])))
                    if not row['text'].strip() or end <= start:
                        continue
                    words = []
                    for word in row.get('words', []):
                        a = max(start, min(end, float(word['start'])))
                        b = max(a, min(end, float(word['end'])))
                        if b > a:
                            words.append({**word, 'start': round(offset + a, 3), 'end': round(offset + b, 3)})
                    rows.append({**row, 'start': round(offset + start, 3), 'end': round(offset + end, 3), 'words': words})
            return {'segments': rows, 'language': detected_language, 'device': recognizer.device,
                    'backend': recognizer.backend, 'fallbacks': recognizer.failures,
                    'file_segmentation': choice,
                    'timestamp_method': ('ctc-emissions' if name == GRANITE_MODEL else
                                         'tdt-tokens-or-chunk' if name == HAAS_MODEL else 'whisper-timestamps')}
    finally:
        if recognizer is not None:
            recognizer.close()
        if activity is not None:
            activity.close()
