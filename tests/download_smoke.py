"""Exercise the real modal, child worker and FFmpeg without external network access."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import subprocess
import threading
import time
from unittest.mock import patch

from whisper_local.system.platform_support import tool_path
from whisper_local.video.media_download import inspect_streams


def check_download(app, folder, errors):
    folder.mkdir()
    folder = folder.resolve()
    source = folder / "original.mp4"
    ffmpeg = [str(tool_path("ffmpeg")), "-nostdin", "-hide_banner"]
    subprocess.run([*ffmpeg, "-loglevel", "error", "-f", "lavfi", "-i", "color=c=blue:s=540x960:r=25:d=1",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-c:v", "libx264", "-c:a", "aac",
                    str(source)], check=True)
    original = source.read_bytes()
    receiving, release = threading.Event(), threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Length", str(len(original)))
            self.end_headers()
            if self.path == "/slow":
                receiving.set()
                release.wait(20)
            else:
                self.wfile.write(original)

    def wait(predicate):
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            app.root.update()
            assert not errors, errors
            if predicate():
                return
            time.sleep(.02)
        raise AssertionError("Download timed out")

    def start(fmt):
        app.download_button.invoke()
        app.root.update()
        dialog = app.download_dialog
        assert dialog.start_button.instate(["disabled"]) and dialog.url.get() == app.source.get()
        dialog.check.invoke()
        dialog.url.set(base + ("slow" if fmt == "cancel" else "original.mp4"))
        assert not dialog.authorized.get() and dialog.start_button.instate(["disabled"])
        with patch("tkinter.filedialog.askdirectory", return_value=str(folder)):
            dialog.folder_button.invoke()
        if fmt == "mp3":
            dialog.radios[1].invoke()
            assert dialog.quality.get() == "192 kbps"
        else:
            dialog.quality.set("360p")
        dialog.check.invoke()
        dialog.start_button.invoke()
        assert dialog.job and dialog.start_button.instate(["disabled"]), errors
        return dialog

    saved = app.mode.get(), app.source.get()
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server, \
            patch("tkinter.messagebox.showerror", side_effect=lambda *a, **kw: errors.append(a)):
        base = f"http://127.0.0.1:{server.server_port}/"
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            app.mode.set("youtube")
            app.source.set(base + "clip.mp4")
            video = start("mp4")
            wait(lambda: not video.job)
            assert video.output == folder / "original (1).mp4" and source.read_bytes() == original
            v, a, _ = inspect_streams([*ffmpeg, "-i", str(video.output)])
            assert "360x640" in v and "aac" in a
            video.cut_button.invoke()
            preview = app.video_preview
            assert preview, errors
            wait(lambda: preview.panel == "clip" or preview.media_failed)
            assert not preview.media_failed and preview.source == video.output, preview.status.get()
            assert preview.cutter.save_button.instate(["!disabled"])
            preview.destroy()
            app.mode.set("youtube")
            app.change_mode()
            app.source.set(base + "clip.mp4")
            audio = start("mp3")
            wait(lambda: not audio.job)
            assert audio.output == folder / "original.mp3"
            v, a, _ = inspect_streams([*ffmpeg, "-i", str(audio.output)])
            assert not v and "192 kb/s" in a
            with patch.object(app, "launch_worker") as launch:
                audio.use(app.start)
                request = launch.call_args.args[0]
                assert request["source"] == str(audio.output) and request["mode"] == "file"
            app.mode.set("youtube")
            app.source.set(base + "clip.mp4")
            slow = start("cancel")
            wait(receiving.is_set)
            slow.cancel_button.invoke()
            wait(lambda: not slow.job)
            assert not slow.output and slow.status.get() == "停止しました。"
            slow.close()
            assert not app.data_transfer_active and len(list(folder.iterdir())) == 3
        finally:
            release.set()
            server.shutdown()
            app.mode.set(saved[0])
            app.change_mode()
            app.source.set(saved[1])
    print("Download dialog, portrait MP4, MP3, handoff to transcription and cancellation OK")
