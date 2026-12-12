"""Portable file-transcription boundaries; never discard or overlap PCM samples."""
import audioop
import json

from whisper_local.recognition.speech_preferences import profile
from whisper_local.live.utterance_audio import RATE, PAUSE_CHOICES, MAX_CHOICES, pause_duration, utterance_limit

MODES = {'話の切れ目で区切る': 'utterance', '秒数で区切る': 'timed'}
INTERVALS = (2, 3, 5, 8, 12, 20, 30)


def settings_path():
    from whisper_local.storage.user_data import data_path
    return data_path('file_transcription_settings.json')


def preferences(data=None):
    if data is None:
        data = {}
    if not isinstance(data, dict) or type(data.get('version', 1)) is not int or data.get('version', 1) != 1:
        raise ValueError('動画の会話区切り設定の形式が正しくありません。')
    mode = data.get('mode', 'utterance')
    interval = data.get('interval_seconds', 5)
    if not isinstance(mode, str) or mode not in MODES.values():
        raise ValueError('会話の区切り方を一覧から選んでください。')
    if type(interval) is not int or interval not in INTERVALS:
        raise ValueError('音声を区切る間隔は2・3・5・8・12・20・30秒から選んでください。')
    return {'version': 1, 'mode': mode, 'interval_seconds': interval,
            'pause_seconds': pause_duration(data.get('pause_seconds', .7)),
            'max_utterance_seconds': utterance_limit(data.get('max_utterance_seconds', 20))}


def load_settings():
    try:
        data = json.loads(settings_path().read_text('utf-8-sig'))
    except FileNotFoundError:
        return preferences()
    if not isinstance(data, dict):
        raise ValueError('動画の会話区切り設定を読み込めません。')
    return preferences(data)


def save_settings(data):
    from whisper_local.corrections.context_ai import write_json
    write_json(settings_path(), preferences(data))


def description(data):
    value = preferences(data)
    if value['mode'] == 'timed':
        return f"{value['interval_seconds']}秒ごと"
    return f"無音{value['pause_seconds']:g}秒／上限{value['max_utterance_seconds']}秒"


def audio_chunks(source, settings, *, activity=None):
    """Yield absolute seconds + PCM; bounded reads preserve short replies/tails.

    VAD can identify a pause under background noise. Energy is the fallback,
    matching live capture. Unlike live previews, file chunks do not overlap:
    each sample is recognized once, including audio below the voice threshold.
    """
    choice = preferences(settings)
    if (source.getframerate(), source.getnchannels(), source.getsampwidth(), source.getcomptype()) != (RATE, 1, 2, 'NONE'):
        raise ValueError('会話の区切りには16kHz・モノラルのPCM音声が必要です。')
    timed = choice['mode'] == 'timed'
    limit = (choice['interval_seconds'] if timed else choice['max_utterance_seconds']) * RATE
    pause = round(choice['pause_seconds'] * RATE)
    threshold = profile().capture_rms
    while source.tell() < source.getnframes():
        start = source.tell()
        pcm = source.readframes(limit)
        frames = len(pcm) // 2
        if not frames:
            raise ValueError('音声ファイルの末尾が不足しています。')
        cut = frames
        if not timed:
            last_voice = 0
            heard_speech = False
            for offset in range(0, frames, RATE // 50):
                end = min(frames, offset + RATE // 50)
                block = pcm[offset * 2:end * 2]
                voice = audioop.rms(block, 2) >= threshold
                detected = activity.feed(block) if activity is not None else None
                if detected:
                    heard_speech = True
                if detected or (voice and (detected is None or not heard_speech)):
                    last_voice = end
                if last_voice and end - last_voice >= pause:
                    cut = end
                    break
        source.setpos(start + cut)
        yield start / RATE, pcm[:cut * 2]
