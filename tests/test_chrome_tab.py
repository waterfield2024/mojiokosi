"""Tab capture tests use their own listener, no personal tabs or playback devices."""
import http.client
import json
from pathlib import Path
import queue
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
import wave

import numpy as np

from whisper_local.capture.chrome_bridge import TabBridge, tab_details
from whisper_local.capture.chrome_tab import ChromeTabCapture, open_chrome
from whisper_local.live import recording_settings as settings
from whisper_local.system.platform_support import tool_path

TAB = dict(surface='browser', audioTracks=1, videoTracks=1, width=320, height=180)


def post(port, token, path, body=b'', **headers):
    client = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
    try:
        client.request('POST', path, body, {'Origin': f'http://127.0.0.1:{port}',
                                           'X-Whisper-Tab': token, **headers})
        response = client.getresponse()
        return response.status, response.read()
    finally:
        client.close()


class TabTests(unittest.TestCase):
    def test_choice_is_persistent_but_never_a_tab_address_or_permission(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(settings, 'settings_path',
                                                               return_value=Path(tmp) / 'choices.json'):
            old = {'screen': {'device': 'Monitor 1'}, 'tab': {'url': 'private'}}
            settings.save_settings(settings.settings_for('tab', old, audio_device={'name': 'Speakers'}))
            restored = settings.load_settings()
            self.assertEqual(restored['mode'], 'tab')
            self.assertEqual(restored['targets'], {'screen': old['screen']})
            self.assertEqual(restored['audio_device'], {'name': 'Speakers'})

    def test_only_one_tab_with_its_own_audio_is_accepted(self):
        for change in ({'surface': 'window'}, {'surface': 'monitor'}, {'surface': None},
                       {'videoTracks': 2}, {'audioTracks': 0}, {'audioTracks': 2},
                       {'audioTracks': True}, {'width': 0}, {'height': 2**24}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                tab_details(json.dumps({**TAB, **change}))
        dimensions = tab_details(json.dumps({**TAB, 'width': 3840, 'height': 2160}))
        self.assertEqual((dimensions['width'], dimensions['height']), (1920, 1080))

    def test_launcher_opens_only_local_session(self):
        with patch('whisper_local.capture.chrome_tab.IS_MAC', True), patch('subprocess.run') as run:
            open_chrome(42731, 'x' * 43)
            self.assertEqual(run.call_args.args[0], ['/usr/bin/open', '-b', 'com.google.Chrome',
                                                     'http://127.0.0.1:42731/#' + 'x' * 43])
            with self.assertRaises(ValueError):
                open_chrome(42731, 'not a valid key')
            self.assertEqual(run.call_count, 1)

    def test_private_listener_and_page(self):
        with TabBridge(lambda: False) as bridge:
            port, key = bridge.server_port, bridge.token
            client = http.client.HTTPConnection('127.0.0.1', port, timeout=3)
            try:
                client.request('GET', '/')
                response = client.getresponse()
                page = response.read().decode()
                self.assertNotIn(key, page)
                self.assertIn("frame-ancestors 'none'", response.headers['Content-Security-Policy'])
                self.assertIn('microphone=()', response.headers['Permissions-Policy'])
                self.assertNotIn('getUserMedia(', page)
                self.assertIn("systemAudio:'exclude'", page)
                self.assertIn("surfaceSwitching:'exclude'", page)
            finally:
                client.close()
            self.assertEqual(post(port, 'wrong', '/start')[0], 403)
            self.assertEqual(post(port, key, '/start', Origin='https://other.invalid')[0], 403)
            self.assertEqual(post(port, key, '/start', Host='other.invalid')[0], 403)
            self.assertEqual(post(port, key, '/start', json.dumps({**TAB, 'audioTracks': 0}))[0], 400)
            self.assertEqual(post(port, key, '/part/0', b'premature')[0], 400)
            self.assertTrue(bridge.messages.empty())

    def test_stop_drains_exactly_the_final_chunk_in_sequence(self):
        stop = threading.Event()
        with TabBridge(stop.is_set) as bridge:
            def send(path, body=b''):
                return post(bridge.server_port, bridge.token, path, body)
            self.assertEqual(send('/start', json.dumps(TAB)), (200, b'ok'))
            self.assertEqual(send('/start', json.dumps(TAB))[0], 400)
            self.assertEqual(send('/part/0', b'first'), (200, b'ok'))
            self.assertEqual(send('/part/0', b'duplicate')[0], 400)
            self.assertEqual(send('/part/2', b'gap')[0], 400)
            stop.set()
            self.assertEqual(send('/status'), (200, b'stop'))
            self.assertEqual(send('/part/1', b'tail'), (200, b'stop'))
            self.assertEqual(send('/finish/2')[0], 200)
            self.assertEqual(send('/part/2', b'late')[0], 400)
            self.assertEqual(list(bridge.events())[1:], [b'first', b'tail'])

    def test_cancel_does_not_replace_transcript_or_open_a_device(self):
        from whisper_local.core import engine
        from whisper_local.live import realtime
        events = []

        def emit(kind, **values):
            events.append(kind)
            if kind == 'live_open_tab':
                post(values['port'], values['token'], '/cancel')

        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(engine, 'RESULTS', Path(tmp) / 'results'), \
                patch.object(engine, 'emit', side_effect=emit), \
                patch.object(realtime, 'live_recognizer_type', return_value=Mock()), \
                patch.object(realtime, 'SpeechGate'), \
                patch.object(realtime, 'LoopbackCapture') as loopback, \
                patch('whisper_local.capture.screen_capture.ScreenRecorder') as screen:
            realtime.run_live({'recording_mode': 'tab', 'device': None, 'live_diarize': False}, Path(tmp))
            loopback.assert_not_called()
            screen.assert_not_called()
            self.assertIn('live_tab_cancelled', events)
            self.assertNotIn('checkpoint', events)
            self.assertNotIn('complete', events)
            self.assertFalse(list(Path(tmp).rglob('result.json')))

    @unittest.skipUnless(tool_path('ffmpeg').is_file(), 'Requires the app FFmpeg installation')
    def test_real_mux_keeps_tab_audio_in_wav_and_mp4(self):
        ffmpeg = [str(tool_path('ffmpeg')), '-nostdin', '-hide_banner', '-loglevel', 'error']
        media = subprocess.check_output(ffmpeg + [
            '-f', 'lavfi', '-i', 'color=c=blue:s=320x180:r=20:d=1.2',
            '-f', 'lavfi', '-i', 'sine=frequency=440:duration=1.2',
            '-c:v', 'libvpx', '-c:a', 'libopus', '-f', 'webm', 'pipe:1'])
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            wav = folder / 'recording.wav'
            addr = queue.Queue()
            chunks = queue.Queue()
            capture = ChromeTabCapture(None, wav, chunks, lambda: False, folder=folder,
                                       launch=lambda port, key: addr.put((port, key)))
            capture.set_segmentation('timed')
            capture.start()
            try:
                port, key = addr.get(timeout=5)
                self.assertEqual(post(port, key, '/start', json.dumps(TAB))[0], 200)
                pieces = [media[i:i + 2048] for i in range(0, len(media), 2048)]
                for i, part in enumerate(pieces):
                    self.assertEqual(post(port, key, f'/part/{i}', part)[0], 200)
                self.assertEqual(post(port, key, f'/finish/{len(pieces)}')[0], 200)
                self.assertTrue(capture.done.wait(10))
            finally:
                capture.stop()
                capture.thread.join(timeout=8)
            self.assertIsNone(capture.error)
            self.assertIsNotNone(chunks.get_nowait())
            video = capture.finish_video()
            with wave.open(str(wav)) as audio:
                self.assertEqual(audio.getframerate(), 16000)
                self.assertEqual(audio.getnframes(), capture.total)
                pcm = audio.readframes(-1)
            mp4_pcm = subprocess.check_output(ffmpeg + ['-i', str(video), '-vn', '-ac', '1',
                                                        '-ar', '16000', '-f', 's16le', 'pipe:1'])
            for data in (pcm, mp4_pcm):
                samples = np.frombuffer(data, dtype='<i2')
                self.assertAlmostEqual(len(samples) / 16000, 1.2, delta=.08)
                peak = abs(np.fft.rfft(samples)).argmax() * 16000 / len(samples)
                self.assertAlmostEqual(peak, 440, delta=1)
            self.assertFalse(capture.source.exists())
            self.assertEqual(video.name, '録画.mp4')
