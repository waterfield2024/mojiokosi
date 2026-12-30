"""Native Apple Silicon checks, run by the macOS CI job (no capture permissions)."""
import os
from pathlib import Path
import sys
import tempfile
import subprocess
import wave
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
data = tempfile.TemporaryDirectory()
os.environ['WHISPER_USER_DATA_DIR'] = str(Path(data.name)/'UserData')
os.environ['WHISPER_LEGACY_DATA_DIR'] = str(Path(data.name)/'legacy')
import tkinter as tk
from app import App
from whisper_local.live.live_shortcut import LiveShortcut
from whisper_local.system.platform_support import IS_MAC, tool_path, torch_backends
from whisper_local.system.mac_native import cocoa_window, monitors, displays
from whisper_local.setup import mac_desktop
from whisper_local.setup.mac_launcher import NAME
from whisper_local.ui import mac_dock
from whisper_local.subtitles.vertical_subtitles import font_at
from whisper_local.video.video import caption_font, make_cues, write_ass

assert IS_MAC
assert torch_backends('auto', lambda: False) == ['mps', 'cpu']
assert '.exe' not in str(tool_path('ffmpeg'))
assert font_at(24).getlength('こんにちは') > 0
assert caption_font(24)[1]
root = tk.Tk()
errors = []
root.report_callback_exception = lambda *args: errors.append(str(args))
with patch.object(App, 'preload_live_models'), patch.object(App, 'schedule_live_preload'), patch.object(App, 'refresh_live_devices'):
    app = App(root)
    app.update_checker.close()
    app.live_shortcut = LiveShortcut(app)
    try:
        assert displays() and monitors()
        root.update()
        assert app.dock_button.winfo_ismapped()
        assert app.desktop_button.winfo_ismapped()
        assert app.desktop_button.winfo_width() >= app.desktop_button.winfo_reqwidth()
        desktop = Path(data.name) / 'Desktop'
        desktop.mkdir()
        alias = desktop / NAME
        bundle = ROOT / (NAME + '.app')
        with patch.object(mac_desktop, 'desktop_directory', return_value=desktop), \
                patch.object(mac_dock, 'messagebox') as dialog, patch.object(mac_dock, 'ensure_dock') as pin:
            assert mac_desktop.create_alias(bundle, desktop)
            alias.unlink()
            app.desktop_button.invoke()
            assert mac_desktop.points_to_launcher(bundle, desktop)
            before = alias.stat()
            app.desktop_button.invoke()
            assert alias.stat().st_ino == before.st_ino and list(desktop.iterdir()) == [alias]
            assert 'すでにあります' in dialog.showinfo.call_args.args[1]
            alias.unlink()
            alias.write_bytes(b'keep me')
            app.desktop_button.invoke()
            assert alias.read_bytes() == b'keep me'
            dialog.showwarning.assert_called_once()
            dialog.showerror.assert_not_called()
            pin.assert_not_called()
        root.iconify()
        root.update()
        root.tk.call('::tk::mac::ReopenApplication')
        root.update()
        assert root.winfo_viewable()
        from download_smoke import check_download
        check_download(app, Path(data.name) / 'download', errors)
        from clip_smoke import check_clip
        check_clip(app, Path(data.name) / 'clip', errors)
        from timeline_smoke import check_timeline
        check_timeline(app, Path(data.name) / 'timeline', errors)
        app.open_history()
        root.update()
        panel = app.history_window
        assert panel.live_button.cget('text') == '開始設定を開く'
        panel.live_button.invoke()
        root.update()
        assert app.live_window.winfo_viewable()
        app.live_record_buttons[-1].invoke()
        root.update()
        assert app.live_capture_mode.get() == 'tab'
        assert not app.live_device_panel.winfo_ismapped()
        assert not app.live_target_panel.winfo_ismapped()
        assert 'Chrome' in app.live_record_status.get()
        app.live_record_buttons[0].invoke()
        root.update()
        assert app.live_device_panel.winfo_ismapped()
        app.window_settings.remember('main', root)
        root.iconify()
        root.update()
        app.open_main_from_history()
        root.update()
        assert root.winfo_viewable() and app.history_window.winfo_viewable()
        overlay = app.ensure_overlay()
        overlay.show(True)
        overlay.set_locked(True)
        root.update()
        assert cocoa_window(overlay.window).ignoresMouseEvents()
        assert not cocoa_window(overlay.control_window).ignoresMouseEvents()
        assert overlay.live_button.winfo_viewable()
        app.window_settings.hide('realtime')
        overlay.live_button.invoke()
        root.update()
        assert app.live_window.winfo_viewable()
        overlay.show(False)
        root.update()
        assert not overlay.control_window.winfo_viewable()
        overlay.show(True)
        overlay.set_locked(False)
        app.theme_controller.set_mode('dark')
        root.update()
        assert not app.live_noise.get()
        assert app.live_noise_check.instate(['disabled'])
        assert not errors, errors
        app.window_settings.flush_all()
    finally:
        app.close()
print('Native Mac GUI, fonts, monitors, overlay, history, settings, shortcut: OK')

# Load and exercise a real model in the same persistent worker used by live mode.
from whisper_local.recognition.whisper.whisper_hf_asr import WhisperHFRecognizer
job = Path(data.name)/'recognition'
job.mkdir()
speech = job/'speech.aiff'
pcm = job/'speech.wav'
subprocess.run(['/usr/bin/say', '-o', str(speech), 'Hello. This is a test of local speech recognition on a Mac.'], check=True)
subprocess.run([str(tool_path('ffmpeg')), '-hide_banner', '-loglevel', 'error', '-i', str(speech),
                '-ar', '16000', '-ac', '1', '-c:a', 'pcm_s16le', str(pcm)], check=True)
import numpy as np
import sherpa_onnx as so
from whisper_local.speakers.speaker_memory import model_signature
embedding = ROOT / 'models/speakers/embedding.onnx'
assert model_signature(embedding) == '1a331345f04805badbb495c775a6ddffcdd1a732567d5ec8b3d5749e3c7a5e4b'
extractor = so.SpeakerEmbeddingExtractor(so.SpeakerEmbeddingExtractorConfig(model=str(embedding)))
stream = extractor.create_stream()
with wave.open(str(pcm)) as source:
    stream.accept_waveform(16000, np.frombuffer(source.readframes(source.getnframes()), dtype='<i2').astype('float32') / 32768)
stream.input_finished()
assert extractor.is_ready(stream)
features = np.asarray(extractor.compute(stream))
assert features.shape == (512,) and np.isfinite(features).all() and np.linalg.norm(features) > 0
print('Mac speaker embedding and compatibility with saved voice profiles: OK')

recognizer = WhisperHFRecognizer('base', 'en', '', 'auto', job, print)
try:
    import torch
    if torch.backends.mps.is_available():
        assert recognizer.device == 'MPS', recognizer.failures
    result = recognizer.transcribe(b'\0' * 32000)
    assert result['segments'] == []
    with wave.open(str(pcm)) as stream:
        result = recognizer.transcribe(stream.readframes(stream.getnframes()))
    assert result['text'].strip(), result
    print('Mac real speech result:', recognizer.device, result['text'])
    assert recognizer.healthy()
finally:
    recognizer.close()
print('Mac Whisper base worker load, Metal inference, silence recognition, close: OK')

# Exercise the file route with the same user-selected boundaries as the main UI.
from whisper_local.recognition.asr import transcribe
for mode in ('timed', 'utterance'):
    file_job = job / ('file-' + mode)
    file_job.mkdir()
    result = transcribe(pcm, 'base', 'en', '', file_job, ROOT / 'models', 'auto', print,
                        file_segmentation={'mode': mode, 'interval_seconds': 3, 'pause_seconds': 1.5})
    assert result['segments'], result
    assert result['file_segmentation']['mode'] == mode
    assert all(row['end'] > row['start'] >= 0 for row in result['segments'])
    if mode == 'timed':
        assert all(row['end'] - row['start'] <= 3.001 for row in result['segments'])
        assert any(row['start'] >= 3 for row in result['segments'])
print('Mac file recognition with selected timed and pause boundaries: OK')

import subprocess
source = job/'sample.mp4'
subtitles = job/'subtitles.ass'
target = job/'captioned.mp4'
subprocess.run([str(tool_path('ffmpeg')), '-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i',
                'color=c=blue:s=640x360:d=1', '-c:v', 'libx264', str(source)], check=True)
write_ass([dict(start=0., end=1., text='Macで日本語の字幕を確認します。')], subtitles, 640, 360, 1.)
subprocess.run([str(tool_path('ffmpeg')), '-hide_banner', '-loglevel', 'error', '-i', str(source),
                '-vf', 'ass=subtitles.ass', '-c:v', 'libx264', str(target)], cwd=job, check=True)
assert target.stat().st_size > 0
print('Mac Japanese ASS subtitles -> MP4: OK')

# The separator uses CPU in its background process, leaving Metal for live ASR.
from whisper_local.overlap.overlap_model import Separator
separator = Separator(ROOT/'models', print)
separated = separator.separate(np.zeros(16000, dtype='float32'))
assert separated.shape == (2, 16000) and np.isfinite(separated).all()
print('Mac RE-SepFormer weights, CPU inference, two aligned streams: OK')
