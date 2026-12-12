"""Record PC playback, publish live captions, and save an editable result."""
from __future__ import annotations
from datetime import datetime
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import queue
import sys
import time
import uuid
from whisper_local.live.realtime_audio import LoopbackCapture, RATE
from whisper_local.live.realtime_asr import LiveStopped
from whisper_local.speakers.live_speakers import LiveSpeakerProcess, apply_live_edits, speaker_ranges
from whisper_local.recognition.recognition_models import ALLOWED_MODELS, GRANITE_MODEL, HAAS_MODEL, recognition_language, live_recognizer_type
from whisper_local.storage.user_data import data_path
from whisper_local.recognition.speech_gate import SpeechGate, overlaps_speech, keep_spoken_rows
from whisper_local.recognition.speech_preferences import profile as speech_profile, read_control as speech_control
from whisper_local.live.live_prompt import WHISPER_MODELS, make_prompt, reliable, transcribe_with_prompt
from whisper_local.live.utterance_audio import AudioChunk, mode as segmentation_mode, pause_duration, read_pause_control
from whisper_local.live.utterance_audio import utterance_limit, read_limit_control, MAX_SECONDS

def next_live_chunk(chunks, pending, max_samples):
    """Catch up by joining queued audio, never dropping unrecognized speech."""
    chunk = pending.popleft() if pending else chunks.get(timeout=.1)
    if chunk is None:
        return None
    if isinstance(chunk, AudioChunk):
        # A newer snapshot (including its final result) supersedes the draft of
        # the SAME utterance. Never merge or discard distinct final utterances.
        while not chunk.final:
            try:
                following = chunks.get_nowait()
            except queue.Empty:
                break
            if not isinstance(following, AudioChunk) or following.utterance != chunk.utterance:
                pending.append(following)
                break
            chunk = following
        return chunk
    a, b, core = chunk
    while True:
        try:
            following = chunks.get_nowait()
        except queue.Empty:
            break
        if following is None or isinstance(following, AudioChunk) or following[1] - a > max_samples:
            pending.append(following)
            break
        b = following[1]
    return a, b, core

def recognize_parts(recognizer, pcm, a, b, core, previous, ranges, prefetched=None, speech=None, sensitivity='balanced', context_prompt=None):
    """Reuse concurrent recognition for one voice; retain exact cuts for turn changes."""
    result = prefetched.result() if prefetched is not None else None
    rows = []
    for part in ranges:
        pa, pb = max(a, round(part["start"] * RATE)), min(b, round(part["end"] * RATE))
        if pb <= core:
            continue
        if speech is not None and not overlaps_speech(speech, max(core, pa), pb, sensitivity):
            continue
        if result is None or pa != a or pb != b:
            hint = context_prompt(max(core, pa), pb, previous + rows) if context_prompt else None
            current_result = transcribe_with_prompt(recognizer, pcm[(pa - a) * 2:(pb - a) * 2], hint)
        else:
            current_result = result
        current = live_rows(current_result, pa, pb, max(core, pa), previous + rows, speaker=part['speaker'])
        if speech is not None:
            current = keep_spoken_rows(current, speech, sensitivity)
        for row in current:
            row.update(speaker=part["speaker"], speaker_review=part.get("speaker_review", False))
        rows.extend(current)
        yield current, part

def live_rows(result, start, end, core, previous, speaker=None):
    """Convert relative word times and remove only the already consumed overlap."""
    rows = []
    duration = (end - start) / RATE
    for raw in result.get("segments", []):
        if float(raw.get("no_speech_prob", 0)) > .8 and float(raw.get("avg_logprob", 0)) < -1:
            continue
        text = str(raw.get("text", "")).strip()
        if not text:
            continue
        original_text = text
        a = max(0, min(duration, float(raw.get("start", 0))))
        b = max(a, min(duration, float(raw.get("end", duration))))
        offset = start / RATE
        words = []
        original_words = raw.get("words", [])
        valid_times = bool(original_words) and all(
            0 <= float(w.get("start", -1)) <= float(w.get("end", -1)) <= duration + .15
            for w in original_words)
        # Short windows can yield collapsed word timing from Whisper. Preserve text
        # using segment timing instead of pretending these are precise word boundaries.
        if original_words and sum(float(w.get("end", 0)) - float(w.get("start", 0)) < .005 for w in original_words) > max(2, len(original_words) // 3):
            valid_times = False
        if valid_times and "".join(w.get("word", "") for w in original_words).strip() == text:
            for w in original_words:
                wa = offset + max(0, min(duration, float(w.get("start", a))))
                wb = offset + max(0, min(duration, float(w.get("end", b))))
                if (wa + wb) / 2 < core / RATE:
                    continue
                words.append({"word": w["word"], "start": max(core / RATE, wa), "end": max(core / RATE, wa, wb)})
            if not words:
                continue
            text = "".join(w["word"] for w in words).strip()
            a, b = words[0]["start"], words[-1]["end"]
        else:
            a, b = a + offset, b + offset
            if b <= core / RATE:
                continue
            a = max(a, core / RATE)
        # Short-window word timing can drift across the overlap boundary even when
        # structurally valid. Remove an exact repeated prefix only at that boundary.
        if (start < core and previous and a <= core / RATE + .35
                and (speaker is None or previous[-1].get('speaker', '') == speaker)):
            old = previous[-1].get("live_asr_text", previous[-1]["text"]).rstrip("。、.!?！？ \t\n")
            original_overlap = text
            for n in range(min(len(old), len(text), 80), 1, -1):
                if old.endswith(text[:n]):
                    text = text[n:].lstrip()
                    words = []  # A removed prefix may cut through a tokenizer word.
                    break
            if text == original_overlap:
                from whisper_local.corrections.live_organization import overlap_prefix
                text = overlap_prefix(old, text)
                if text != original_overlap:
                    words = []
        if not text or b < a:
            continue
        row = {"id": uuid.uuid4().hex, "start": round(a, 3), "end": round(max(a, b), 3),
               "text": text, "words": words, "speaker": "", "speaker_review": True}
        row['live_original_text'] = original_text
        row['live_prompt_eligible'] = reliable(raw)
        row["segment_id"] = row["id"]
        rows.append(row)
    return rows


def _prepare_recording(request, job):
    """Validate the choices and checkpoint the empty transcript before starting any capture."""
    from whisper_local.core.engine import RESULTS, emit
    from whisper_local.corrections.context_ai import write_json
    from whisper_local.corrections.corrections import normalize_rules
    model = request.get("model", "base")
    if model not in ALLOWED_MODELS or request.get("language", "ja") not in {"ja", "en", "auto"}:
        raise ValueError("認識設定が正しくありません。")
    segmentation = segmentation_mode(request.get('segmentation', 'utterance'))
    pause_seconds = pause_duration(request.get('pause_seconds', .7))
    max_utterance_seconds = utterance_limit(request.get('max_utterance_seconds', MAX_SECONDS))
    use_previous = request.get('live_previous_text', True)
    if type(use_previous) is not bool:
        raise ValueError('前の文章を参考に認識する設定はオンかオフを選んでください。')
    use_previous = use_previous and model in WHISPER_MODELS
    organize = request.get('live_organize', False)
    if type(organize) is not bool:
        raise ValueError('文章整理はオンかオフを選んでください。')
    prompt = str(request.get("prompt", ""))[:1000]
    rules = normalize_rules(request.get("correction_rules", []))
    if rules:
        prompt = (prompt + " " + "、".join(r["after"] for r in rules))[:1400]
    recording_mode = request.get("recording_mode", "audio")
    if recording_mode not in {"audio", "screen", "tab"}:
        raise ValueError("録音・録画の選択が正しくありません。")
    title = datetime.now().strftime("リアルタイム_%Y%m%d_%H%M%S")
    folder = RESULTS / (title + "_" + job.name[:6])
    folder.mkdir(parents=True, exist_ok=True)
    audio_dir = folder / ".audio"
    audio_dir.mkdir(exist_ok=True)
    wav = audio_dir / "recording.wav"
    data = {"title": title, "mode": "realtime", "source": str(wav), "audio_file": str(wav),
            "model": model, "language": recognition_language(model, request.get("language", "ja")), "prompt": prompt,
            "segments": [], "speakers": {}, "live_incomplete": True, "recording_complete": False,
            "recording_mode": recording_mode,
            "recording_device": "Chromeタブの音声" if recording_mode == "tab" else request["device"]["name"]}
    data['live_previous_text'] = use_previous
    data['live_organize'] = organize
    data['live_diarize'] = request.get('live_diarize', True)
    data['segmentation'] = segmentation
    data['pause_seconds'] = pause_seconds
    data['max_utterance_seconds'] = max_utterance_seconds
    # A cancelled picker should leave the previous transcript open.
    if recording_mode == "tab":
        data["screen_recording"] = {"complete": False, "kind": "tab"}
    else:
        write_json(folder / "result.json", data)
        emit("checkpoint", result_path=str(folder / "result.json"))
    if recording_mode == "screen":
        data["screen_recording"] = {"complete": False, "monitor": request.get("screen_monitor", {})}
    use_overlap = request.get('live_overlap', True)
    if type(use_overlap) is not bool:
        raise ValueError('音声分離はオンかオフを選んでください。')
    data['live_overlap'] = use_overlap and data['live_diarize']
    return folder, wav, data, rules


class _LiveSession:
    """Per-recording state. The optional model pool outlives this session."""

    def __init__(self, request, job, models):
        from whisper_local.core.engine import ROOT, emit
        from whisper_local.corrections.live_context import LiveCaptionReview
        from whisper_local.noise.live_noise import LiveNoiseReducer
        from whisper_local.overlap.overlap_service import LiveOverlap
        from whisper_local.noise.reuse_assets import REPO, REVISION

        self.request = request
        self.job = job
        self.models = models
        self.emit = emit
        self.stop_path = job / 'stop-live'
        self.seconds = max(2, min(10, int(request.get('chunk_seconds', 2))))
        self.sensitivity = speech_profile(request.get('speech_sensitivity', 'balanced')).key
        self.folder, self.wav, self.data, self.rules = _prepare_recording(request, job)
        self.chunks = queue.Queue()
        self.capture = self.recorder = self.recognizer = self.diarizer = self.inference = None
        self.turns = []
        self.error = None
        self.memory_warning = self.correction_warning = self.speech_warning = ''
        self.speech_applied = self.noise_state = None
        self.noise = models.noise if models else LiveNoiseReducer(job, self.stopped)
        self.speech_gate = models.speech if models else SpeechGate(ROOT / 'models')
        self.data['speech_filter'] = {'engine': 'silero-v5/cpu', 'skipped_chunks': 0}
        self.data['noise_reduction'] = {'model': REPO, 'revision': REVISION, 'recording_audio': 'original',
                                        'applied_chunks': 0, 'bypassed_chunks': 0}
        self.overlap = LiveOverlap(self.data, self.folder, job, self.wav, emit)
        self.review = LiveCaptionReview(self.data, self.folder, emit, correct=request.get('live_correct', False))

    def stopped(self):
        return self.stop_path.exists() or bool(self.models and self.models.closing())

    def status(self, text):
        self.emit('status', text=text)

    def checkpoint(self):
        from whisper_local.corrections.context_ai import write_json
        write_json(self.folder / 'result.json', self.data)

    def _read_boundaries(self):
        self.data['pause_seconds'] = read_pause_control(self.job / 'pause-control.json', self.data['pause_seconds'])
        self.data['max_utterance_seconds'] = read_limit_control(
            self.job / 'utterance-control.json', self.data['max_utterance_seconds'])

    def _service_speech(self):
        self._read_boundaries()
        self.sensitivity = speech_control(self.job / 'speech-control.json', self.sensitivity)
        if self.sensitivity == self.speech_applied:
            return
        self.speech_gate.configure(self.sensitivity)
        # Normal Stop still drains recorded chunks. Only initial preparation or
        # application exit should cancel a detector change mid-session.
        cancelled = self.stopped if self.capture is None else (self.models.closing if self.models else lambda: False)
        self.speech_gate.prepare(self.status, cancelled)
        if self.capture:
            self.capture.set_sensitivity(self.sensitivity)
        self.data['speech_filter']['sensitivity'] = self.sensitivity
        self.speech_applied = self.sensitivity
        self.emit('live_speech_status', sensitivity=self.sensitivity)

    def _service_noise(self):
        from whisper_local.noise.live_noise import update_control
        update_control(self.noise, self.job)
        self.noise.pump()
        state = self.noise.snapshot()
        self.data['noise_reduction'].update(requested=state['enabled'], state=state['state'], message=state['text'])
        if state != self.noise_state:
            self.emit('live_noise_status', **state)
            self.noise_state = state

    def start(self):
        data = self.data
        compute = self.request.get('compute', 'auto')
        if self.models:
            self.recognizer = self.models.recognizer_for(
                self.request, data['language'], data['prompt'], self.status, self.stopped)
        else:
            recognizer_type = live_recognizer_type(data['model'])
            self.recognizer = recognizer_type(
                data['model'], data['language'], data['prompt'], compute, self.job, self.status, self.stopped)
        self.noise.prepare(self.request.get('live_noise', False), compute, self.status, self.stopped)
        self._service_speech()
        self._service_noise()
        if data['live_diarize']:
            self._start_diarizer()
        self.review.start(self.request, self.job, self.models)
        self._start_capture()

    def _start_diarizer(self):
        from whisper_local.core.engine import ROOT
        self.status('リアルタイム話者判別を準備中…')
        try:
            if self.models:
                self.diarizer = self.models.speakers_for(self.request, self.status, self.stopped, reset=True)
            else:
                memory = self.request.get('speaker_memory_file') or data_path('speaker_memory.json', 'WHISPER_SPEAKER_MEMORY')
                self.diarizer = LiveSpeakerProcess(ROOT / 'models' / 'speakers',
                    self.request.get('num_speakers', 0), self.job, self.stopped, memory)
        except LiveStopped:
            raise
        except Exception as exc:
            self.data['speaker_error'] = str(exc)
            self.emit('warning', title='リアルタイム話者判別',
                      message='話者判別を開始できません。話者不明として録音・文字起こしを続けます。\n' + str(exc))

    def _start_capture(self):
        data = self.data
        tab = data['recording_mode'] == 'tab'
        if data['recording_mode'] == 'screen':
            from whisper_local.capture.screen_capture import ScreenRecorder, validate_target
            selected = validate_target(self.request.get('screen_monitor') or {})
            data['screen_recording'].update(target=selected, kind=selected.get('kind', 'screen'))
            self.emit('live_recording_status', text='選んだ対象の録画を準備しています…')
            self.recorder = ScreenRecorder(selected, self.folder, self.stopped,
                                           lambda text: self.emit('live_recording_status', text=text))
        def meter(**values):
            self.emit('live_meter', **values)

        if tab:
            from whisper_local.capture.chrome_tab import ChromeTabCapture
            self.status('Chromeでタブを選び、「タブの音声も共有」をオンにしてください。')
            self.capture = ChromeTabCapture(None, self.wav, self.chunks, self.stopped, self.seconds, meter,
                folder=self.folder, launch=lambda port, token: self.emit('live_open_tab', port=port, token=token))
        else:
            self.capture = LoopbackCapture(self.request['device'], self.wav, self.chunks, self.stopped, self.seconds, meter)
        self.capture.set_sensitivity(self.sensitivity, self.job / 'speech-control.json')
        self.capture.set_segmentation(data['segmentation'], pause_seconds=data['pause_seconds'],
            control_path=self.job / 'pause-control.json', max_utterance_seconds=data['max_utterance_seconds'],
            max_control_path=self.job / 'utterance-control.json')
        self.capture.start()
        self.inference = ThreadPoolExecutor(max_workers=1, thread_name_prefix='live-asr')
        deadline = time.monotonic() + 15
        while not self.capture.ready.wait(.1):
            if self.stopped():
                raise LiveStopped()
            if self.capture.done.is_set():
                if tab and not self.capture.error:
                    raise LiveStopped()
                raise RuntimeError(self.capture.error or '音声を取り込めませんでした。')
            if not tab and time.monotonic() > deadline:
                raise LiveStopped()
        data['device'] = self.recognizer.device
        if tab:
            data['screen_recording'].update(self.capture.details)
            self.emit('live_recording_status', text='共有したChromeタブの映像と音声だけを録画中です。')
        elif self.recorder:
            self.recorder.start(self.capture)
            data['screen_recording'].update({k: self.recorder.details[k] for k in ('width', 'height', 'fps')})
            self.emit('live_recording_status', text=f"録画中：{selected['label'][:65]}。停止後に字幕を付けてMP4保存できます。")
        self.checkpoint()
        if tab:
            self.emit('checkpoint', result_path=str(self.folder / 'result.json'))
        self.emit('live_ready', result_path=str(self.folder / 'result.json'), device=self.recognizer.device,
                  device_name=data['recording_device'], recording_mode=data['recording_mode'],
                  model_processes=self.models.info() if self.models else {})

    def transcribe(self):
        pending = deque()
        start_time = time.monotonic()
        limit = float(self.request.get('max_seconds', 0))
        while True:
            self._service_noise()
            self._service_speech()
            self.overlap.poll()
            self.review.service(self.capture, self.stopped)
            if limit and time.monotonic() - start_time >= limit:
                self.capture.stop()
            try:
                chunk = next_live_chunk(self.chunks, pending, max(8, self.seconds) * RATE)
            except queue.Empty:
                continue
            if chunk is None:
                if self.capture.error:
                    self.error = self.capture.error
                return
            self._transcribe_chunk(chunk)

    def _read_audio(self, a, b):
        with self.wav.open('rb') as file:
            file.seek(44 + a * 2)
            pcm = file.read((b - a) * 2)
        # Only the in-memory ASR copy is enhanced. Playback, speaker learning
        # and video export keep using the original recording.
        pcm, enhanced = self.noise.process(pcm)
        self.data['noise_reduction']['applied_chunks' if enhanced else 'bypassed_chunks'] += 1
        self._service_noise()
        apply_live_edits(self.data, self.folder)
        speech = [(a + x, a + y) for x, y in self.speech_gate.intervals(pcm)]
        if self.speech_gate.warning != self.speech_warning:
            self.speech_warning = self.speech_gate.warning
            self.data['speech_filter']['warning'] = self.speech_warning
            if self.speech_warning:
                self.emit('warning', title='発話判定', message=self.speech_warning)
        return pcm, enhanced, speech

    def _speaker_ranges(self, a, b, provisional):
        from whisper_local.corrections.context_ai import write_json
        from whisper_local.speakers.speakers import default_name
        data = self.data
        turns = []
        speaker_data = ({'speakers': dict(data['speakers']),
                         'remembered_speakers': dict(data.get('remembered_speakers', {})),
                         'speaker_name_edits': data.get('speaker_name_edits', {})} if provisional else data)
        if self.diarizer:
            self.emit("status", text="再生中の声を判別しています…")
            # Reuse a bounded recent window; never reprocess the whole recording.
            context_start = max(0, min(a, b - 8 * RATE))
            try:
                turns = self.diarizer.process(self.wav, context_start, b, speaker_data['speakers'], preview=provisional)
                from whisper_local.speakers.speaker_memory import PROFILE_FILE
                if not provisional:
                    write_json(self.folder / PROFILE_FILE, {"version": 1, "profiles": self.diarizer.profiles})
                manual_names = speaker_data.get("speaker_name_edits", {})
                for speaker in speaker_data.get("remembered_speakers", {}):
                    if speaker not in manual_names:
                        speaker_data['speakers'][speaker] = default_name(speaker)
                speaker_data['remembered_speakers'] = self.diarizer.remembered
                for speaker, remembered in self.diarizer.remembered.items():
                    if speaker not in manual_names:
                        speaker_data['speakers'][speaker] = remembered['name']
                if self.diarizer.memory_error and self.diarizer.memory_error != self.memory_warning:
                    self.memory_warning = self.diarizer.memory_error
                    self.emit("warning", title="覚えた話者", message=self.memory_warning + "\n通常の話者判別で続けます。")
            except Exception as exc:
                data["speaker_error"] = str(exc)
                self.diarizer.close()
                self.diarizer = None
                self.emit("warning", title="リアルタイム話者判別", message="話者解析を継続できないため、話者不明で録音を続けます。\n" + str(exc))
        ranges = (speaker_ranges(turns, a / RATE, b / RATE) if data['live_diarize'] else
                  [{"start": a / RATE, "end": b / RATE, "speaker": "", "speaker_review": False}])
        return ranges, speaker_data['speakers']

    def _commit_rows(self, rows, part, core):
        from whisper_local.speakers.speakers import normalize_names
        data = self.data
        if data['live_diarize']:
            self.turns.append({**part, 'start': max(core / RATE, part['start'])})
            data['diarization'] = {'engine': 'sherpa-onnx/streaming', 'turns': self.turns}
        data['segments'].extend(rows)
        data['speakers'] = normalize_names(data['segments'], data['speakers'])
        apply_live_edits(data, self.folder)
        try:
            from whisper_local.corrections.manual_corrections import apply_to_result
            learned = apply_to_result(data, rows, live=True)
        except (OSError, ValueError) as exc:
            learned = []
            if str(exc) != self.correction_warning:
                self.correction_warning = str(exc)
                self.emit('live_context_status', text='手動修正の記憶を読み込めないため、通常の字幕を続けます。')
        data['device'] = self.recognizer.device
        data['backend'] = getattr(self.recognizer, 'backend', 'whisper.cpp/server/' + self.recognizer.device.lower())
        if data['model'] == GRANITE_MODEL:
            data['timestamp_method'] = 'ctc-emissions'
        elif data['model'] == HAAS_MODEL:
            data['timestamp_method'] = 'tdt-tokens-or-chunk'
        data['backend_fallbacks'] = self.recognizer.failures
        data['duration'] = self.capture.total / RATE
        self.checkpoint()
        return learned

    def _publish(self, rows, learned, end, started, lag, **extra):
        self.emit('live_segments', segments=rows, speakers=self.data['speakers'],
                  remembered_speakers=self.data.get('remembered_speakers', {}), learned_records=learned,
                  device=self.recognizer.device, lag=round(lag, 1),
                  timing={'audio_end': end / RATE, 'processing_seconds': round(time.monotonic() - started, 3)},
                  **extra)

    def _transcribe_chunk(self, chunk):
        from whisper_local.speakers.speakers import normalize_names
        a, b, core = chunk
        utterance = chunk.utterance if isinstance(chunk, AudioChunk) else None
        provisional = isinstance(chunk, AudioChunk) and not chunk.final
        started = time.monotonic()
        pcm, enhanced, speech = self._read_audio(a, b)
        if not overlaps_speech(speech, max(a, core), b, self.sensitivity):
            self.data['speech_filter']['skipped_chunks'] += 1
            self.data['duration'] = self.capture.total / RATE
            self.checkpoint()
            self.status('発話待ち…（無音・雑音の区間は字幕にしません）')
            if utterance is not None:
                self.emit('live_preview', utterance=utterance, segments=[], speakers={})
            return

        def context_prompt(start, end, history):
            # Use audio time so that an inference delay cannot break the context.
            voice_start = min((max(start, x) for x, y in speech if y > start and x < end), default=start)
            return make_prompt(self.data['prompt'], history, voice_start / RATE)

        prompt_for = context_prompt if self.data['live_previous_text'] else None
        previous = list(self.data['segments'])
        prefetched = None
        if self.diarizer:
            # Run ASR and CPU speaker detection concurrently.
            hint = prompt_for(max(a, core), b, previous) if prompt_for else None
            prefetched = self.inference.submit(transcribe_with_prompt, self.recognizer, pcm, hint)
        ranges, names = self._speaker_ranges(a, b, provisional)
        lag = max(0, self.capture.total / RATE - b / RATE)
        completed_rows, completed_records = [], []
        for rows, part in recognize_parts(self.recognizer, pcm, a, b, core, previous, ranges, prefetched,
                                          speech, self.sensitivity, prompt_for):
            for row in rows:
                row['noise_reduced'] = enhanced
                if self.diarizer and any(r['end'] > row['start'] and r['start'] < row['end']
                                         for r in self.diarizer.overlaps):
                    row['overlap_detected'] = True
            completed_rows.extend(rows)
            if provisional:
                continue
            learned = self._commit_rows(rows, part, core)
            lag = max(0, self.capture.total / RATE - b / RATE)
            completed_records.extend(learned)
            if utterance is None:
                self._publish(rows, learned, b, started, lag)
            self.status(f'PCの音声を文字起こし中 / {self.recognizer.device} / 認識待ち {lag:.1f}秒')
        if provisional:
            self.emit('live_preview', utterance=utterance, segments=completed_rows,
                      speakers=normalize_names(completed_rows, names))
            return
        if utterance is not None:
            self._publish(completed_rows, completed_records, b, started, lag, utterance=utterance)
        self.overlap.submit(self.diarizer, core / RATE, b / RATE, self.sensitivity)
        self.review.after_subtitles(lag)

    def _finish_screen_recording(self):
        screen = self.data['screen_recording']
        tab = self.data['recording_mode'] == 'tab'
        try:
            if (tab or self.recorder.monitor) and self.capture and self.capture.done.is_set() and self.capture.total:
                duration = self.capture.total / RATE
                if tab:
                    self.status('タブの録画を停止しました。MP4を保存しています…')
                    self.emit('live_recording_status', text='Chromeタブの映像と音声をMP4に保存しています…')
                    video = self.capture.finish_video()
                    details = self.capture.details
                else:
                    video = self.recorder.finish(self.wav, duration)
                    details = self.recorder.details
                screen.update(complete=True, file=video.relative_to(self.folder).as_posix(),
                              frames=details.get('frames'), duration=duration,
                              stop_reason=details.get('stop_reason', 'user_stop'))
                self.data.update(video_source=str(video), video_export_mode='recorded_screen')
            else:
                screen['error'] = '画面録画は完了していません。'
        except Exception as exc:
            screen['error'] = str(exc)
            self.emit('live_recording_status', text='録画を完了できませんでした。録音と文字起こしは保存します。')
        finally:
            if self.recorder:
                self.recorder.close()

    def tab_not_started(self):
        return self.data['recording_mode'] == 'tab' and not (self.capture and self.capture.ready.is_set())

    def close(self):
        from whisper_local.core.engine import save_result
        if self.capture:
            self.capture.stop()
            self.capture.thread.join(timeout=8)
            if not self.capture.done.is_set():
                self.error = self.error or '録音の終了を確認できませんでした。'
            self.data['duration'] = self.capture.total / RATE
        if self.data['recording_mode'] == 'tab' and self.capture and self.capture.ready.is_set():
            self.emit('live_stopped')
            self._finish_screen_recording()
        elif self.recorder:
            self._finish_screen_recording()
        if self.inference:
            self.inference.shutdown(wait=True, cancel_futures=True)
        self.overlap.finish(self.models)
        if not self.models:
            self.noise.close()
            self.speech_gate.close()
        self.review.finish(self.models, release=self.request.get('context_correct', False))
        if self.models:
            self.models.park()
        else:
            if self.recognizer:
                self.recognizer.close()
            if self.diarizer:
                self.diarizer.close()
        if self.tab_not_started():
            # Only remove empty directories created for this session.
            if not self.wav.exists():
                try:
                    self.wav.parent.rmdir()
                    self.folder.rmdir()
                except OSError:
                    pass
            return
        self._read_boundaries()
        capture = self.capture
        self.data['recording_complete'] = bool(capture and capture.done.is_set() and not capture.error and self.wav.is_file())
        if capture:
            self.data['duration'] = capture.total / RATE
        self.data['live_incomplete'] = bool(self.error)
        if self.error:
            self.data['live_error'] = self.error
        apply_live_edits(self.data, self.folder)
        save_result(self.data, self.folder)


def _finish_transcript(session):
    from whisper_local.core.engine import ROOT, emit, save_result, cache_audio
    from whisper_local.corrections.context_ai import write_json, correct_result
    from whisper_local.speakers.speakers import diarize, assign_speakers, normalize_names
    from whisper_local.corrections.corrections import replace_segments
    data, folder, wav, capture = session.data, session.folder, session.wav, session.capture
    request, rules, error = session.request, session.rules, session.error
    if data['recording_mode'] != 'tab':
        emit("live_stopped")
    if wav.is_file() and capture and capture.total:
        try:
            data["audio_file"] = cache_audio(wav, folder)
            # Keep the recoverable WAV as well. It is the explicit input for re-transcription.
        except Exception as exc:
            data["audio_warning"] = str(exc)
        save_result(data, folder)
    if not error and data["segments"] and request.get("diarize", True) and not data['live_diarize']:
        try:
            emit("status", text="録音は停止しました。話者を判別しています…")
            turns = diarize(wav, ROOT / "models" / "speakers", request.get("num_speakers", 0),
                            lambda text: emit("status", text="録音停止済み / " + text))
            data["segments"] = assign_speakers(data["segments"], turns)
            data["speakers"] = normalize_names(data["segments"])
            data["diarization"] = {"engine": "sherpa-onnx", "turns": turns}
        except Exception as exc:
            data["speaker_error"] = str(exc)
        save_result(data, folder)
    if not error and data["segments"] and request.get("context_correct", False):
        try:
            emit("status", text="録音停止済み / 文脈AI校正を実行しています…")
            corrected = correct_result(data, rules, lambda text: emit("status", text="録音停止済み / " + text))
            if corrected["context_last_run"]["changed_rows"]:
                write_json(folder / "before_context.json", data)
            data = corrected
        except Exception as exc:
            data["context_error"] = str(exc)
        save_result(data, folder)
    elif rules and data["segments"] and not error:
        corrected, count, rows = replace_segments(data["segments"], rules)
        if rows:
            write_json(folder / "before_corrections.json", data)
        data["segments"], data["correction_count"] = corrected, count
        save_result(data, folder)
    apply_live_edits(data, folder)
    save_result(data, folder)
    emit("complete", result_path=str(folder / "result.json"))
    if data.get("screen_recording", {}).get("error"):
        emit("warning", title="画面録画", message=data["screen_recording"]["error"] + "\n\n録音と文字起こしは保存しました。音声と字幕のMP4として保存できます。")
    if error:
        emit("warning", title="リアルタイム文字起こし", message=error + "\n\n途中までの結果と録音を保存しました。")


def run_live(request, job, models=None):
    session = _LiveSession(request, Path(job), models)
    try:
        session.start()
        session.transcribe()
    except LiveStopped:
        pass
    except Exception as exc:
        session.error = str(exc)
    finally:
        session.close()
    if session.tab_not_started():
        session.emit('live_tab_cancelled', message=session.error or '')
        return
    _finish_transcript(session)


if __name__ == "__main__":
    if "--list-devices" in sys.argv:
        try:
            from whisper_local.live.realtime_audio import devices
            print(json.dumps({"devices": devices()}, ensure_ascii=False))
        except Exception as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
            raise SystemExit(1)
