"""Model transport tests that need neither CUDA nor a model download."""
import base64
from contextlib import ExitStack
import io
import json
from pathlib import Path
import queue
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from whisper_local.recognition.granite.granite_asr import GraniteRecognizer
from whisper_local.recognition.haas.haas_asr import HaasRecognizer
from whisper_local.live.realtime_asr import LiveStopped
from whisper_local.recognition.recognizer_process import _read_replies
from whisper_local.recognition.whisper.whisper_hf_asr import WhisperHFRecognizer


class InputLog(io.StringIO):
    def close(self):
        self.requests = [json.loads(line) for line in self.getvalue().splitlines()]
        super().close()


def process(*responses):
    output = ''.join(json.dumps(row) + '\n' for row in responses)
    proc = Mock(stdin=InputLog(), stdout=io.StringIO(output))
    proc.poll.return_value = None
    return proc


class RecognitionProcessTests(unittest.TestCase):
    def setUp(self):
        resources = ExitStack()
        self.addCleanup(resources.close)
        self.job = Path(resources.enter_context(tempfile.TemporaryDirectory()))
        self.spawn = resources.enter_context(patch('whisper_local.recognition.recognizer_process.subprocess.Popen'))
        self.owner = resources.enter_context(patch('whisper_local.live.live_process.ProcessJob'))
        self.backends = resources.enter_context(patch('whisper_local.recognition.recognizer_process.torch_backends'))
        for target in ('whisper_local.recognition.granite.granite_asr.ensure_granite', 'whisper_local.recognition.haas.haas_asr.ensure_haas', 'whisper_local.recognition.whisper.whisper_hf_asr.ensure_whisper_hf'):
            resources.enter_context(patch(target, return_value=self.job / 'model'))

    def load(self, cls):
        client = cls('base', 'en', 'テスト', 'auto', self.job, lambda text: None)
        self.addCleanup(client.close)
        return client

    def test_whisper_retries_the_same_request_on_cpu_using_a_new_queue(self):
        gpu = process(dict(kind='ready', device='CUDA'), dict(kind='error', message='busy'),
                      dict(kind='result', result={'text': 'stale'}))
        cpu = process(dict(kind='ready', device='CPU'), dict(kind='result', result={'text': 'ok'}))
        self.backends.return_value = ['cuda', 'cpu']
        self.spawn.side_effect = [gpu, cpu]
        rec = self.load(WhisperHFRecognizer)
        pcm = b'\x01\x02' * 100
        self.assertEqual(rec.transcribe(pcm), {'text': 'ok'})
        self.assertEqual(rec.backend, 'whisper/transformers/cpu')
        self.assertEqual(rec.failures, [{'backend': 'whisper/transformers/cuda', 'reason': 'busy'}])
        rec.close()
        self.assertEqual(gpu.stdin.requests, cpu.stdin.requests)
        request, = cpu.stdin.requests
        self.assertEqual(base64.b64decode(request['pcm']), pcm)
        self.assertEqual((request['language'], request['prompt']), ('en', 'テスト'))
        self.assertEqual(self.owner.return_value.close.call_count, 2)

    def test_granite_startup_failure_then_cpu_does_not_send_whisper_hints(self):
        failed = process(dict(kind='error', message='unavailable'))
        cpu = process(dict(kind='ready', device='CPU'), dict(kind='result', result={'segments': []}))
        self.backends.return_value = ['mps', 'cpu']
        self.spawn.side_effect = [failed, cpu]
        rec = self.load(GraniteRecognizer)
        self.assertEqual(rec.transcribe(b'\0\0'), {'segments': []})
        self.assertEqual(rec.failures[0]['backend'], 'mps')
        self.assertTrue(failed.stdin.closed)
        rec.close()
        self.assertEqual(set(cpu.stdin.requests[0]), {'command', 'pcm'})

    def test_stop_drains_whisper_but_cancels_a_granite_read(self):
        for cls in (WhisperHFRecognizer, GraniteRecognizer):
            with self.subTest(model=cls):
                self.backends.return_value = ['cpu']
                self.spawn.return_value = process(dict(kind='ready', device='CPU'),
                                                  dict(kind='result', result={'text': 'tail'}))
                rec = self.load(cls)
                rec.stopped = lambda: True
                if cls is WhisperHFRecognizer:
                    self.assertEqual(rec.transcribe(b'\0\0')['text'], 'tail')
                else:
                    with self.assertRaises(LiveStopped):
                        rec.receive()
                rec.close()

    def test_haas_is_cpu_only_and_shutdown_is_idempotent(self):
        proc = process(dict(kind='ready', device='CPU'))
        proc.wait.side_effect = [subprocess.TimeoutExpired('fixture', 3), 0]
        self.spawn.return_value = proc
        rec = self.load(HaasRecognizer)
        self.backends.assert_not_called()
        self.assertEqual(rec.language, 'ja')
        self.assertEqual(self.spawn.call_args.args[0][-1], str(self.job / 'model'))
        rec.close()
        rec.close()
        proc.kill.assert_called_once()
        self.owner.return_value.close.assert_called_once()
        self.assertFalse(rec.healthy())

    def test_worker_log_lines_do_not_mask_the_final_exit_error(self):
        responses = queue.Queue()
        _read_replies(io.StringIO('loading\n[]\nnull\n{"kind":"ready"}\n'), responses, 'stopped')
        self.assertEqual(responses.get_nowait(), {'kind': 'ready'})
        self.assertEqual(responses.get_nowait(), dict(kind='error', message='stopped'))
        self.assertTrue(responses.empty())
