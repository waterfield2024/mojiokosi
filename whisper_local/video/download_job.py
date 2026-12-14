"""Own the download subprocess and publish only a successful, complete file."""
import json
import os
from pathlib import Path, PureWindowsPath
import queue
import re
import signal
import subprocess
import tempfile
import threading

from whisper_local.core.engine import NO_WINDOW, ROOT
from whisper_local.system.platform_support import python_executable
from whisper_local.video.media_download import QUALITIES, download_source


def file_stem(title):
    text = re.sub(r'[\\/:*?"<>|\x00-\x1f\u202a-\u202e\u2066-\u2069]', "_", str(title or ""))
    text = re.sub(r"(?i)\.(mp3|mp4)$", "", text.strip(" ."))
    text = text.encode("utf8", "replace")[:200].decode("utf8", "ignore").strip(" .")
    if not text or PureWindowsPath(text).is_reserved():
        return "ダウンロード"
    return text


def publish(folder, ready, title):
    """Reserve a unique name even if a second download just finished."""
    if ready.is_symlink() or not ready.is_file() or not ready.stat().st_size:
        raise ValueError("保存するファイルがありません。")
    stem = file_stem(title)
    for index in range(10000):
        suffix = f" ({index})" if index else ""
        target = folder / (stem + suffix + ready.suffix)
        try:
            target.touch(exist_ok=False)
        except FileExistsError:
            continue
        try:
            ready.replace(target)
        except OSError:
            target.unlink(missing_ok=True)
            raise
        return target
    raise ValueError("同じ名前のファイルが多すぎます。ファイル名を変更してください。")


class DownloadJob:
    """Keep signed URLs out of command lines, job logs and persistent settings."""
    def __init__(self, url, folder, name, fmt, quality, authorized):
        if not authorized:
            raise ValueError("この方法での保存許可を確認してください。")
        _, url = download_source(url)
        if fmt not in QUALITIES or quality not in QUALITIES[fmt].values():
            raise ValueError("保存形式と品質を選び直してください。")
        self.folder = Path(folder).resolve(strict=True)
        if not self.folder.is_dir():
            raise ValueError("保存先のフォルダーを選んでください。")
        self.name = name.strip()
        self.events = queue.SimpleQueue()
        self.cancelled = False
        self.stopped = threading.Event()
        self.stopped.set()
        self.temp = tempfile.TemporaryDirectory(prefix=".whisper-", dir=self.folder)
        self.ready = Path(self.temp.name) / ("ready." + fmt)
        request = dict(url=url, authorized=True, folder=self.temp.name, format=fmt, quality=quality)
        try:
            self.proc = subprocess.Popen(
                [str(python_executable()), "-u", "-X", "utf8", "-m", "whisper_local.video.media_download"],
                cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                creationflags=NO_WINDOW, start_new_session=os.name != "nt")
        except Exception:
            self.temp.cleanup()
            raise
        threading.Thread(target=self._read, args=(request,), daemon=True).start()

    def _read(self, request):
        finished = {"kind": "error", "text": "ダウンロードが中断されました。もう一度お試しください。"}
        with self.proc.stdout as stream:
            try:
                with self.proc.stdin as pipe:
                    pipe.write(json.dumps(request).encode())
            except OSError:
                pass
            for line in stream:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(event, dict):
                    continue
                if event.get("kind") == "status":
                    self.events.put(event)
                elif event.get("kind") in ("error", "ready"):
                    finished = event
        code = self.proc.wait()
        self.stopped.wait()
        if code and finished["kind"] == "ready":
            finished = {"kind": "error", "text": "ダウンロードが中断されました。"}
        self.events.put(finished)

    def cancel(self):
        if not self.cancelled and self.proc.poll() is None:
            self.stopped.clear()
            threading.Thread(target=self._terminate, daemon=True).start()
        self.cancelled = True

    def _terminate(self):
        try:
            if self.proc.poll() is not None:
                return
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(self.proc.pid), "/T", "/F"], timeout=10,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
            else:
                os.killpg(self.proc.pid, signal.SIGKILL)
        except (OSError, subprocess.TimeoutExpired):
            pass
        finally:
            try:
                if self.proc.poll() is None:
                    self.proc.kill()
            except OSError:
                pass
            self.stopped.set()

    def finish(self, event):
        """Run on the UI thread so a stop before publication always wins."""
        try:
            if self.cancelled:
                return None
            if event["kind"] != "ready":
                raise ValueError(event["text"])
            return publish(self.folder, self.ready, self.name or event.get("title"))
        finally:
            self.temp.cleanup()
