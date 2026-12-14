"""Exercise native time selection and inspect the actual MP4 frames from FFmpeg."""
import subprocess
import time
from unittest.mock import patch

from whisper_local.core.engine import save_result
from whisper_local.system.platform_support import tool_path
from whisper_local.video.preview_playback import has_audio
from whisper_local.video.video import inspect_video, run_render_job


def check_clip(app, folder, errors):
    root = app.root
    folder = folder.resolve()
    folder.mkdir()
    source = folder / '元の映像.mp4'
    silent = folder / '無音.mp4'
    ffmpeg = [str(tool_path('ffmpeg')), '-nostdin', '-hide_banner', '-loglevel', 'error']
    subprocess.run([*ffmpeg, '-f', 'lavfi', '-i', 'color=c=black:s=640x360:r=25:d=6',
                    '-f', 'lavfi', '-i', 'sine=frequency=400:duration=1.6',
                    '-c:v', 'libx264', '-c:a', 'aac', str(source)], check=True)
    subprocess.run([*ffmpeg, '-i', str(source), '-an', '-c:v', 'copy', str(silent)], check=True)
    save_result(dict(title='切り抜き', mode='file', source=str(source), segments=[
        dict(start=.5, end=2., text='最初の字幕です。', speaker='a'),
        dict(start=3., end=4.5, text='次の字幕です。', speaker='b')], speakers={'a': '田中', 'b': '佐藤'}), folder)
    result = folder / 'result.json'
    original = source.read_bytes(), result.read_bytes()

    def wait(extra=lambda: True):
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            root.update()
            assert not errors and not dialog.media_failed, (errors, dialog.status.get())
            if dialog.frame and not dialog.busy and not dialog.seek_id and extra():
                return
            time.sleep(.02)
        raise AssertionError((dialog.status.get(), dialog.cutter.feedback.get(), dialog.play_state))

    def gesture(start, end, mode):
        wave = dialog.cutter.wave
        x, dest = round(wave.x_at(start)), round(wave.x_at(end))
        wave.canvas.event_generate('<ButtonPress-1>', x=x, y=32)
        root.update()
        assert wave.drag and wave.drag['mode'] == mode, wave.drag
        wave.canvas.event_generate('<Motion>', state=0x100, x=dest, y=32)
        wave.canvas.event_generate('<ButtonRelease-1>', x=dest, y=32)
        assert wave.drag is None and root.grab_current() == dialog
        wait()

    def export(name, duration, audio):
        target = folder / (name + '.mp4')
        launch.reset_mock()
        with patch('tkinter.filedialog.asksaveasfilename', return_value=str(target)):
            dialog.cutter.save_button.invoke()
        assert launch.call_count == 1 and app.video_preview is dialog, errors
        request = launch.call_args.args[0]
        assert request['clip'] == dialog.cutter.current.times()
        job = folder / name
        job.mkdir()
        run_render_job(request, job)
        assert abs(inspect_video(target)[2] - duration) <= .05
        assert has_audio(target) == audio
        assert (source.read_bytes(), result.read_bytes()) == original
        return subprocess.check_output([*ffmpeg, '-i', str(target), '-an', '-vf',
                                        'scale=160:90,format=gray', '-f', 'rawvideo', 'pipe:1'])

    with patch('tkinter.messagebox.showerror', side_effect=lambda *a, **kw: errors.append(a)), \
            patch.object(app, 'launch_worker') as launch:
        app.mode.set('file')
        app.change_mode()
        app.source.set(str(source))
        app.display_result(result)
        app.video_button.invoke()
        dialog = app.video_preview
        assert dialog, errors
        wait()
        dialog.cut_button.invoke()
        panel = dialog.cutter
        wait(lambda: panel.wave.data)
        assert dialog.panel == 'clip' and not dialog.timeline.winfo_ismapped()
        assert panel.with_captions() and panel.save_button.winfo_ismapped()
        gesture(.8, 4.4, 'new')
        gesture(.8, 1.0, 'start')
        gesture(4.4, 4., 'end')
        a, b = panel.span()
        assert abs(a - 1.) < .02 and abs(b - 4.) < .02, (a, b)
        panel.start.set('00:01.00')
        for bad in ('', '0', '1', '6.1'):
            panel.end.set(bad)
            assert panel.save_button.instate(['disabled']) and panel.play_button.instate(['disabled'])
        panel.end.set('4')
        frames = export('字幕あり', 3, True)
        pixels = 160 * 90
        peaks = [max(frames[i * pixels:(i + 1) * pixels]) for i in (5, 36, 66)]
        assert peaks[0] > 85 and peaks[1] < 35 and peaks[2] > 85, peaks
        # A video can outlast the last audio sample. Keep even a completely
        # silent cut that falls in the gap between two subtitle pages.
        panel.set_times(2.2, 2.8)
        assert max(export('無音区間', .6, True)) < 35
        pcm = subprocess.check_output([*ffmpeg, '-i', str(folder / '無音区間.mp4'),
                                       '-vn', '-ac', '1', '-ar', '16000', '-f', 's16le', 'pipe:1'])
        assert len(pcm) >= 16000 and not pcm.strip(b'\0')
        panel.set_times(1., 4.)
        panel.include.invoke()
        assert max(export('字幕なし', 3, True)) < 35
        dialog.cut_button.invoke()
        wait()
        assert dialog.panel == 'edit' and dialog.timeline.winfo_ismapped()
        assert len(app.segments) == 2
        dialog.destroy()

        app.source.set(str(silent))
        app.open_video(cut=True)
        dialog = app.video_preview
        assert dialog, errors
        wait()
        panel = dialog.cutter
        assert dialog.panel == 'clip' and not panel.with_captions() and not dialog.has_audio
        gesture(1., 2., 'new')
        panel.set_times(1.2, 1.8)
        panel.play_button.invoke()
        wait(lambda: dialog.play_state == 'ended')
        assert dialog.shown_time == 1.8 and dialog.play_until is None
        export('音声なし', .6, False)
        assert not dialog.folder.exists()
        dialog.destroy()
        app.source.set('')
    print('Clip preview, drag selection, boundaries, burned subtitles, optional audio and original files OK')
