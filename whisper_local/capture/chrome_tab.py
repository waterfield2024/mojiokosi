"""Record one Chrome tab. Both the live PCM and final MP4 come from the same stream."""
from __future__ import annotations

import audioop
from contextlib import suppress
import os
from pathlib import Path
import re
import subprocess
import threading
import time

from whisper_local.capture.chrome_bridge import TabBridge
from whisper_local.live.realtime_audio import AudioCapture, RATE
from whisper_local.system.platform_support import IS_MAC, tool_path

NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def chrome_command():
    if IS_MAC:
        return ['/usr/bin/open', '-b', 'com.google.Chrome']
    for key in ('ProgramFiles', 'ProgramFiles(x86)', 'LOCALAPPDATA'):
        if os.environ.get(key):
            chrome = Path(os.environ[key]) / 'Google/Chrome/Application/chrome.exe'
            if chrome.is_file():
                return [str(chrome)]
    raise RuntimeError('Google Chromeが見つかりません。Google Chromeをインストールしてください。')


def open_chrome(port, token):
    """Launch in the GUI process, outside the resident worker's kill-on-exit job."""
    if (type(port) is not int or not 0 < port < 65536
            or not re.fullmatch(r'[A-Za-z0-9_-]{43}', token)):
        raise ValueError('タブ共有画面のアドレスが正しくありません。')
    url = f'http://127.0.0.1:{port}/#{token}'
    command = [*chrome_command(), url]
    if IS_MAC:
        subprocess.run(command, check=True, timeout=5, capture_output=True)
    else:
        subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class ChromeTabCapture(AudioCapture):
    def __init__(self, *args, folder, launch, **kwargs):
        super().__init__(*args, **kwargs)
        self.folder = Path(folder) / '.recording'
        self.source = self.folder / 'tab.webm'
        self.launch = launch
        self.details = {}

    def capture(self):
        with TabBridge(lambda: self.halt.is_set() or self.stopped()) as bridge:
            self.launch(bridge.server_port, bridge.token)
            events = bridge.events()
            settings = next(events, None)
            if settings is None:
                return
            self.details.update(settings)
            self.folder.mkdir(parents=True, exist_ok=True)
            with self.pcm_stream() as write_pcm, self.source.open('xb') as output:
                self._record(events, output, write_pcm)
            if not self.total:
                raise RuntimeError('タブの音声が届きませんでした。音声共有をオンにしてもう一度開始してください。')

    def _record(self, events, output, write_pcm):
        # Only decode the Opus track for live recognition. Keep the original video
        # and audio until the MP4 is successfully finalized, even on interruption.
        command = [str(tool_path('ffmpeg')), '-nostdin', '-hide_banner', '-loglevel', 'error',
                   '-protocol_whitelist', 'pipe', '-f', 'webm', '-probesize', '2048',
                   '-analyzeduration', '1', '-i', 'pipe:0', '-map', '0:a:0', '-vn',
                   '-af', f'aresample={RATE}:async=1:first_pts=0', '-ac', '1', '-f', 's16le', 'pipe:1']
        with (self.folder / 'recorder.log').open('wb') as log, subprocess.Popen(
                command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log,
                creationflags=NO_WINDOW) as decoder:
            def read_pcm():
                last_meter = 0
                try:
                    while pcm := decoder.stdout.read(RATE // 5):
                        write_pcm(pcm)
                        if not self.ready.is_set():
                            self.ready.set()
                        now = time.monotonic()
                        if now - last_meter >= .4:
                            self.meter(seconds=self.total / RATE, level=min(100, audioop.rms(pcm, 2) / 40))
                            last_meter = now
                except Exception as exc:
                    self.error = str(exc)
                    decoder.kill()

            reader = threading.Thread(target=read_pcm, daemon=True)
            reader.start()
            self.epoch = time.monotonic()
            try:
                for part in events:
                    output.write(part)
                    decoder.stdin.write(part)
                    decoder.stdin.flush()
            except BrokenPipeError as exc:
                raise RuntimeError(self.error or 'タブの音声をデコードできません。') from exc
            finally:
                try:
                    decoder.stdin.close()
                    decoder.wait(timeout=5)
                except (OSError, subprocess.TimeoutExpired):
                    decoder.kill()
                    decoder.wait()
                reader.join()
            if decoder.returncode:
                raise RuntimeError(self.error or 'タブの録画データから音声を取り出せませんでした。')

    def finish_video(self):
        """Preserve tab audio channels. Normalize the canvas even if the tab was resized."""
        target = self.folder / '録画.mp4'
        temporary = self.folder / '録画.partial.mp4'
        width, height = self.details['width'], self.details['height']
        duration = self.total / RATE
        filters = (f'scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,'
                   f'pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p,'
                   f'tpad=stop_mode=clone:stop_duration={duration}')
        command = [str(tool_path('ffmpeg')), '-nostdin', '-hide_banner', '-loglevel', 'error', '-n',
                   '-protocol_whitelist', 'file', '-f', 'webm', '-i', str(self.source),
                   '-map', '0:v:0', '-map', '0:a:0', '-vf', filters, '-r', str(self.details['fps']),
                   '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20',
                   '-c:a', 'aac', '-b:a', '160k', '-af', 'aresample=async=1:first_pts=0',
                   '-t', str(duration), '-map_metadata', '-1', '-movflags', '+faststart', str(temporary)]
        try:
            result = subprocess.run(command, capture_output=True, creationflags=NO_WINDOW)
            if result.returncode:
                raise RuntimeError('タブ録画のMP4変換に失敗しました。元の映像は .recording/tab.webm にあります。\n'
                                   + result.stderr.decode('utf-8', 'replace')[-600:])
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
        # A locked temporary WebM must not hide a successfully saved MP4.
        with suppress(OSError):
            self.source.unlink()
        return target.resolve()
