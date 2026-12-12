"""One recording per loopback listener. No external assets, file paths or CORS."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import queue
import secrets
import threading
import time

from whisper_local.capture.chrome_page import PAGE

MAX_PART = 4 * 1024 * 1024
PICKER_TIMEOUT = 300


def tab_details(raw):
    """Reject the entire stream if Chrome did not return exactly one tab and its audio."""
    data = json.loads(raw)
    if (not isinstance(data, dict) or data.get('surface') != 'browser'
            or any(type(data.get(key)) is not int or data[key] != 1 for key in ('videoTracks', 'audioTracks'))):
        raise ValueError('Chromeタブとタブの音声を共有してください。')
    width, height = data.get('width'), data.get('height')
    if not all(type(n) is int and 1 < n <= 8192 for n in (width, height)):
        raise ValueError('映像のサイズを取得できません。')
    scale = min(1, 1920 / width, 1080 / height)
    return {'width': max(2, int(width * scale) // 2 * 2), 'height': max(2, int(height * scale) // 2 * 2),
            'fps': 30}


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def setup(self):
        self.request.settimeout(5)
        super().setup()

    def reply(self, code, data=b'', nonce=None):
        self.send_response(code)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('X-Content-Type-Options', 'nosniff')
        if nonce:
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Permissions-Policy', 'microphone=(), camera=(), display-capture=(self)')
            self.send_header('Content-Security-Policy', "default-src 'none'; frame-ancestors 'none'; "
                             "base-uri 'none'; form-action 'none'; connect-src 'self'; "
                             f"script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'")
        self.end_headers()
        if data:
            self.wfile.write(data)

    def do_GET(self):
        if self.path != '/' or self.headers.get('Host') != self.server.host:
            return self.reply(404)
        nonce = secrets.token_urlsafe(18)
        self.reply(200, PAGE.replace('__NONCE__', nonce).encode('utf-8'), nonce)

    def do_POST(self):
        bridge = self.server
        token = self.headers.get('X-Whisper-Tab', '')
        if (self.headers.get('Host') != bridge.host or self.headers.get('Origin') != bridge.origin
                or not token.isascii() or not secrets.compare_digest(token, bridge.token)):
            return self.reply(403)
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if self.headers.get('Transfer-Encoding') or not 0 <= size <= (MAX_PART if self.path.startswith('/part/') else 1024):
                return self.reply(413)
            data = self.rfile.read(size)
            if len(data) != size:
                return self.reply(400)
            with bridge.lock:
                response = bridge.receive(self.path, data)
        except (ValueError, RecursionError):
            return self.reply(400)
        except queue.Full:
            return self.reply(503)
        self.reply(200, response)


class TabBridge(ThreadingHTTPServer):
    allow_reuse_address = False

    def __init__(self, stopped):
        super().__init__(('127.0.0.1', 0), _Handler)
        self.host = f'127.0.0.1:{self.server_port}'
        self.origin = 'http://' + self.host
        self.token = secrets.token_urlsafe(32)
        self.stopped = stopped
        self.lock = threading.Lock()
        self.messages = queue.Queue(maxsize=8)
        self.details = None
        self.ended = False
        self.sequence = 0

    def __enter__(self):
        self.thread = threading.Thread(target=self.serve_forever, args=(.1,), daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.shutdown()
        self.server_close()
        self.thread.join()

    def receive(self, path, data):
        # Browsers can send speculative connections or concurrent requests. Only a
        # single ordered sequence is allowed, even if another copy of the page opens.
        stopping = self.stopped()
        if path == '/status':
            return b'stop' if stopping or self.ended else b'ok'
        if self.ended:
            raise ValueError
        if path == '/cancel' and self.details is None:
            self.messages.put_nowait(None)
            self.ended = True
        elif path == '/start' and self.details is None:
            if stopping:
                return b'stop'
            self.details = tab_details(data)
            self.messages.put_nowait(self.details)
        elif self.details is None:
            raise ValueError
        elif path == f'/part/{self.sequence}' and data:
            self.messages.put(data, timeout=2)
            self.sequence += 1
        elif path in (f'/finish/{self.sequence}', '/abort'):
            self.messages.put(None if path != '/abort' else b'', timeout=2)
            self.ended = True
        else:
            raise ValueError
        return b'stop' if stopping else b'ok'

    def events(self):
        """Yield validated settings then media, draining the final blob on app stop."""
        started = False
        last = time.monotonic()
        deadline = None
        while True:
            try:
                message = self.messages.get(timeout=.1)
            except queue.Empty:
                now = time.monotonic()
                if self.stopped():
                    if not started:
                        return
                    if deadline is None:
                        deadline = now + 5
                if not started and now - last > PICKER_TIMEOUT:
                    raise RuntimeError('Chromeでのタブ選択がタイムアウトしました。もう一度開始してください。')
                if started and (now - last > 20 or (deadline and now >= deadline)):
                    raise RuntimeError('Chromeタブの録画データが届かなくなりました。')
                continue
            if message is None:
                return
            if message == b'':
                raise RuntimeError('録画ページが閉じられたか、タブの共有が中断されました。')
            started = True
            last = time.monotonic()
            yield message
