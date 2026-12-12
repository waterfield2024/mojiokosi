"""Test the real preview, edit persistence and burned frames with generated media."""
import json
import math
import subprocess
import time
from unittest.mock import patch

from whisper_local.core.engine import save_result, subtitle_text
from whisper_local.system.platform_support import tool_path
from whisper_local.video.video import run_render_job


def check_timeline(app, folder, errors):
    root = app.root
    folder.mkdir()
    source = folder / 'clip.mp4'
    output = folder / 'edited.mp4'
    ffmpeg = [str(tool_path('ffmpeg')), '-nostdin', '-hide_banner', '-loglevel', 'error']
    subprocess.run([*ffmpeg, '-f', 'lavfi', '-i', 'color=c=black:s=640x360:r=25:d=6',
                    '-f', 'lavfi', '-i', 'sine=frequency=400:duration=6',
                    '-c:v', 'libx264', '-c:a', 'aac', str(source)], check=True)
    save_result(dict(title='タイムライン', source=str(source), segments=[
        dict(start=.4, end=2.6, text='字幕の時刻を確認します。', speaker='a'),
        dict(start=3.2, end=5.9, text='次の字幕です。', speaker='b')], speakers={'a': '田中', 'b': '佐藤'}), folder)
    app.display_result(folder / 'result.json')

    def ready():
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            root.update()
            assert not errors and not dialog.media_failed, (errors, dialog.status.get())
            if dialog.frame and not dialog.busy and not dialog.seek_id and line.data:
                return
            time.sleep(.02)
        raise AssertionError((dialog.status.get(), line.note.get()))

    def gesture(start, end, mode, *, cancel=False):
        x, y = round(line.x_at(start)), 10 if mode == 'seek' else line.RULER + line.LANE // 2
        dest = round(line.x_at(end))
        line.canvas.event_generate('<ButtonPress-1>', x=x, y=y)
        root.update()
        assert line.drag and line.drag['mode'] == mode, (line.drag, x, y, line.bars)
        for point in ((x + dest)//2, dest):
            line.canvas.event_generate('<Motion>', state=0x100, x=point, y=y)  # Button1Mask
            root.update()
        if mode == 'seek':
            line.set_playhead(.5)  # A playback event must not take over while scrubbing.
            assert abs(line.playhead - end) < .02
        else:
            assert line.drag['moved'] and line.drag['preview'] != line.drag['clip']
        if cancel:
            line.cancel_drag()
        else:
            line.canvas.event_generate('<ButtonRelease-1>', x=dest, y=y)
        assert line.drag is None and root.grab_current() == dialog
        ready()

    with patch('tkinter.messagebox.showerror', side_effect=lambda *a, **kw: errors.append(a)), \
            patch.object(app, 'launch_worker') as launch:
        app.video_button.invoke()
        dialog = app.video_preview
        assert dialog, errors
        line = dialog.timeline
        ready()
        assert line.canvas.find_withtag('wave') and line.canvas.find_withtag('clip')
        gesture(.42, 1.02, 'start')
        gesture(2.58, 2.18, 'end')
        first = dialog.result['segments'][0]['caption_timing']
        assert abs(first['start'] - 1.) < .02 and abs(first['end'] - 2.2) < .02, first
        gesture(1.6, 1.95, 'move')
        assert len(dialog.timing.history) == 3
        moved = dialog.result['segments'][0]['caption_timing']
        assert abs(moved['start'] - 1.35) < .03 and abs(moved['end'] - 2.55) < .03
        gesture(1.7, 2.2, 'move', cancel=True)
        assert dialog.result['segments'][0]['caption_timing'] == moved and len(dialog.timing.history) == 3
        line.undo_button.invoke()
        ready()
        assert dialog.result['segments'][0]['caption_timing'] == first
        gesture(1.8, 2.8, 'seek')
        assert abs(dialog.shown_time - 2.8) < .02 and dialog.layout.index_at(dialog.shown_time) is None
        full_span = line.view[1] - line.view[0]
        assert abs(full_span - 6.) <= 1 / 25, line.view
        line.zoom(.5)
        root.update()
        # View endpoints are rounded to microseconds; e.g. 4.297927 - 1.297927
        # is 2.9999999999999996 on a narrow window.
        left, right = line.view
        assert math.isclose(right - left, full_span / 2, abs_tol=1e-6), (line.view, full_span)
        assert math.isclose((left + right) / 2, dialog.shown_time, abs_tol=1e-6), (line.view, dialog.shown_time)
        assert line.scrollbar.winfo_ismapped(), line.scrollbar.winfo_geometry()
        first_fraction, last_fraction = line.scrollbar.get()
        assert math.isclose(last_fraction - first_fraction, .5, abs_tol=1e-6), line.scrollbar.get()
        print('Timeline zoom:', line.view, 'scrollbar:', line.scrollbar.get(), flush=True)
        dialog.edits_button.invoke()
        launch.assert_not_called()
        assert app.video_preview is None and not errors, errors
        saved = json.loads((folder / 'edited.json').read_text('utf8'))
        assert saved['segments'][0]['start'] == .4 and saved['segments'][0]['caption_timing'] == first
        assert '00:00:00,400' not in subtitle_text(saved['segments'])
        app.display_result(folder / 'edited.json')
        app.video_button.invoke()
        dialog = app.video_preview
        line = dialog.timeline
        ready()
        assert line.track.clips[0].start == round(first['start'] * 100)
        dialog.edit_button.invoke()
        dialog.timing.start.set('0.29')
        dialog.timing.end.set('2.01')
        assert dialog.timing.apply_pending()
        assert dialog.layout.index_at(.289) is None and dialog.layout.index_at(.29) == 0
        assert dialog.layout.index_at(2.009) == 0 and dialog.layout.index_at(2.01) is None
        dialog.timing.start.set('0.55')
        line.undo_button.invoke()
        assert dialog.timing.start.get() == '0.29' and len(dialog.timing.history) == 1
        line.undo_button.invoke()
        ready()
        assert dialog.result['segments'][0]['caption_timing'] == first
        dialog.timing.start.set('1.20')
        assert dialog.timing.apply_pending() and line.track.clips[0].start == 120
        with patch('tkinter.filedialog.asksaveasfilename', return_value=str(output)):
            dialog.save_button.invoke()
        assert not errors, errors
        launch.assert_called_once()
        job = folder / 'render'
        job.mkdir()
        run_render_job(launch.call_args.args[0], job)

    # On black video, white glyphs must only appear inside the new interval.
    raw = subprocess.check_output([*ffmpeg, '-i', str(output), '-an', '-vf', 'scale=160:90,format=gray',
                                   '-f', 'rawvideo', 'pipe:1'])
    size = 160 * 90
    def visible(seconds):
        offset = round(seconds * 25) * size
        return max(raw[offset:offset+size]) > 90
    assert not visible(.8) and not visible(1.12) and visible(1.28) and visible(2.12)
    assert not visible(2.32) and visible(3.4)
    print('Caption timeline: handles, move, undo, seek, waveform, save and rendered frames OK')
