import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import Mock, patch
import wave

from whisper_local.recognition.file_segmentation import RATE, INTERVALS, MAX_CHOICES, audio_chunks, preferences


def voice(seconds, level=1000):
    return int(level).to_bytes(2, 'little', signed=True) * round(seconds * RATE)


def wav_bytes(pcm, rate=RATE):
    stream = io.BytesIO()
    with wave.open(stream, 'wb') as output:
        output.setparams((1, 2, rate, 0, 'NONE', 'not compressed'))
        output.writeframes(pcm)
    return stream.getvalue()


def chunks(pcm, settings, **kwargs):
    with wave.open(io.BytesIO(wav_bytes(pcm)), 'rb') as source:
        result = list(audio_chunks(source, settings, **kwargs))
    assert b''.join(part for _, part in result) == pcm, 'samples dropped or duplicated'
    offset = 0
    for start, part in result:
        assert round(start * RATE) == offset
        offset += len(part) // 2
    return result


class FileBoundaries(unittest.TestCase):
    def test_selected_interval_covers_the_file_exactly_including_partial_tail(self):
        pcm = voice(31.12345)
        for interval in INTERVALS:
            with self.subTest(interval=interval):
                result = chunks(pcm, {'mode': 'timed', 'interval_seconds': interval})
                self.assertTrue(all(len(part) == interval * RATE * 2 for _, part in result[:-1]))
                self.assertLessEqual(len(result[-1][1]), interval * RATE * 2)

    def test_longer_pause_keeps_breath_inside_one_recognition_window(self):
        pcm = voice(2) + bytes(round(.9 * RATE) * 2) + voice(2) + bytes(round(1.5 * RATE) * 2)
        short = chunks(pcm, {'pause_seconds': .7})
        long = chunks(pcm, {'pause_seconds': 1.2})
        self.assertEqual([start for start, _ in short], [0., 2.7, 5.6])
        self.assertEqual([start for start, _ in long], [0., 6.1])

    def test_maximum_bounds_continuous_voice_and_quiet_replies_are_not_discarded(self):
        for limit in MAX_CHOICES:
            result = chunks(voice(61), {'max_utterance_seconds': limit})
            self.assertTrue(all(len(part) <= limit * RATE * 2 for _, part in result))
        pcm = bytes(RATE * 2) + voice(.04, level=10) + b'\x01\x00'
        self.assertEqual(len(chunks(pcm, {})), 1)
        self.assertEqual(chunks(b'', {}), [])

    def test_vad_finds_pause_even_when_background_energy_continues(self):
        activity = Mock()
        count = 0
        def feed(pcm):
            nonlocal count
            count += len(pcm) // 2
            return count <= RATE
        activity.feed.side_effect = feed
        result = chunks(voice(3), {'pause_seconds': .7}, activity=activity)
        self.assertEqual(result[1][0], 1.7)

    def test_invalid_settings_and_audio_are_rejected(self):
        for invalid in ([], False, {'version': True}, {'version': 2}, {'mode': []},
                        {'mode': 'other'}, {'interval_seconds': 0}, {'interval_seconds': True},
                        {'interval_seconds': '5'}, {'pause_seconds': float('nan')},
                        {'max_utterance_seconds': 60}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                preferences(invalid)
        with wave.open(io.BytesIO(wav_bytes(voice(1), rate=8000)), 'rb') as source:
            with self.assertRaisesRegex(ValueError, '16kHz'):
                list(audio_chunks(source, {}))

    def test_settings_are_portable_and_validated_on_backup_restore(self):
        from whisper_local.recognition.file_segmentation import load_settings, save_settings
        from whisper_local.storage.data_backup import _validate
        from whisper_local.storage.user_data import FILES
        self.assertIn('file_transcription_settings.json', FILES)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / 'file_transcription_settings.json'
            with patch('whisper_local.recognition.file_segmentation.settings_path', return_value=path):
                self.assertEqual(load_settings(), preferences())
                value = preferences({'mode': 'timed', 'interval_seconds': 8, 'pause_seconds': 1.5, 'max_utterance_seconds': 30})
                save_settings(value)
                self.assertEqual(load_settings(), value)
                self.assertEqual(_validate(root, root)['settings'], 1)
                path.write_text('{"mode":"timed","interval_seconds":999}', 'utf-8')
                with self.assertRaises(ValueError):
                    _validate(root, root)


class RecognitionBoundaries(unittest.TestCase):
    def test_every_model_receives_selected_windows_and_keeps_absolute_timestamps(self):
        from whisper_local.recognition import asr
        from whisper_local.recognition.recognition_models import GRANITE_MODEL, HAAS_MODEL
        pcm = voice(4.2)
        settings = preferences({'mode': 'timed', 'interval_seconds': 2})
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            wav = root / 'source.wav'
            wav.write_bytes(wav_bytes(pcm))
            for name, target in (('base', 'whisper_local.recognition.whisper.whisper_hf_asr.WhisperHFRecognizer'),
                                 ('small', 'whisper_local.recognition.whisper.whisper_hf_asr.WhisperHFRecognizer'),
                                 ('turbo', 'whisper_local.recognition.whisper.whisper_hf_asr.WhisperHFRecognizer'),
                                 (GRANITE_MODEL, 'whisper_local.recognition.granite.granite_asr.GraniteRecognizer'),
                                 (HAAS_MODEL, 'whisper_local.recognition.haas.haas_asr.HaasRecognizer')):
                fake = Mock(device='CPU', backend='test', failures=[])
                fake.transcribe.side_effect = lambda audio: {'language': 'ja', 'segments': [
                    {'start': -.1, 'end': len(audio) / (RATE * 2) + .1, 'text': 'はい',
                     'words': [{'word': 'はい', 'start': 0, 'end': len(audio) / (RATE * 2)}]}]}
                with self.subTest(model=name), patch(target, return_value=fake), patch.object(asr, 'native_backends') as native:
                    result = asr.transcribe(wav, name, 'ja', '', root, root, file_segmentation=settings)
                    native.assert_not_called()
                    self.assertEqual(b''.join(call.args[0] for call in fake.transcribe.call_args_list), pcm)
                    self.assertEqual([(r['start'], r['end']) for r in result['segments']], [(0., 2.), (2., 4.), (4., 4.2)])
                    for row in result['segments']:
                        self.assertEqual((row['words'][0]['start'], row['words'][0]['end']), (row['start'], row['end']))
                    self.assertEqual(result['file_segmentation'], settings)
                    fake.close.assert_called_once()

    def test_recognition_failure_releases_worker_and_pause_detector(self):
        from whisper_local.recognition import asr
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            wav = root / 'source.wav'
            wav.write_bytes(wav_bytes(voice(2)))
            activity = Mock(prepare=Mock(return_value=''), feed=Mock(return_value=None))
            worker = Mock(device='CPU', transcribe=Mock(side_effect=RuntimeError('failed')))
            with patch('whisper_local.recognition.speech_gate.SpeechActivity', return_value=activity), patch('whisper_local.recognition.whisper.whisper_hf_asr.WhisperHFRecognizer', return_value=worker):
                with self.assertRaisesRegex(RuntimeError, 'failed'):
                    asr.transcribe(wav, 'base', 'ja', '', root, root, file_segmentation={})
            activity.close.assert_called_once()
            worker.close.assert_called_once()

    def test_configured_comparison_prepares_the_worker_model(self):
        from whisper_local.recognition import asr
        with patch.object(asr, 'native_backends', return_value=['cuda']), patch.object(asr, 'ensure_model') as native, \
             patch('whisper_local.recognition.whisper.whisper_hf_model.ensure_whisper_hf', return_value='hf'):
            self.assertEqual(asr.prepare_whisper_model('base', 'models', file_segmentation={}), 'hf')
            native.assert_not_called()

    def test_file_and_youtube_requests_forward_and_save_the_boundary_settings(self):
        from whisper_local.recognition import asr
        from whisper_local.core import engine
        settings = preferences({'pause_seconds': 1.5, 'max_utterance_seconds': 30})
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            original = root / 'whisper_local.video.video.wav'
            original.write_bytes(wav_bytes(voice(1)))
            for mode in ('file', 'youtube'):
                job = root / mode
                job.mkdir()
                request = job / 'request.json'
                request.write_text(json.dumps({'source': str(original) if mode == 'file' else 'https://www.youtube.com/watch?v=abcdefghijk',
                    'mode': mode, 'model': 'base', 'language': 'ja', 'file_segmentation': settings}), 'utf-8')
                result = {'segments': [], 'language': 'ja', 'device': 'CPU', 'backend': 'test'}
                with patch.object(engine, 'RESULTS', job / 'results'), patch.object(engine, 'tool_path', return_value=original), \
                     patch.object(engine, 'convert_audio', side_effect=shutil.copyfile), \
                     patch.object(engine, 'diarize', side_effect=RuntimeError('fixture: no speakers')), \
                     patch.object(engine, 'cache_audio', return_value='fixture.flac'), patch.object(engine, 'emit'), \
                     patch.object(engine, 'get_youtube_audio', return_value=(original, 'fixture')), \
                     patch('whisper_local.corrections.manual_corrections.apply_to_result'), patch.object(asr, 'transcribe', return_value=result) as recognize:
                    engine.run_job(request)
                self.assertEqual(recognize.call_args.kwargs['file_segmentation'], settings)
                saved = next((job / 'results').glob('*/result.json'))
                self.assertEqual(json.loads(saved.read_text('utf-8'))['file_segmentation'], settings)
                self.assertTrue(original.is_file())

    def test_comparison_uses_the_same_settings_for_both_models(self):
        from whisper_local.recognition import asr
        from whisper_local.core import engine
        from whisper_local.comparison.comparison import run_comparison
        settings = preferences({'mode': 'timed', 'interval_seconds': 3})
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            original = root / 'source.wav'
            original.write_bytes(wav_bytes(voice(1)))
            request = {'source': str(original), 'mode': 'file', 'whisper_model': 'base', 'file_segmentation': settings}
            result = {'segments': [], 'language': 'ja', 'device': 'CPU', 'backend': 'test'}
            with patch.object(engine, 'RESULTS', root / 'results'), patch.object(engine, 'convert_audio', side_effect=shutil.copyfile), \
                 patch.object(engine, 'diarize', side_effect=RuntimeError('fixture: no speakers')), patch.object(engine, 'emit'), \
                 patch.object(engine, 'cache_audio', return_value=original), patch('whisper_local.recognition.granite.granite_model.ensure_granite'), \
                 patch.object(asr, 'prepare_whisper_model') as prepare, patch.object(asr, 'transcribe', return_value=result) as recognize:
                run_comparison(request, root / 'job')
            self.assertEqual(prepare.call_args.kwargs['file_segmentation'], settings)
            self.assertEqual(recognize.call_count, 2)
            self.assertTrue(all(call.kwargs['file_segmentation'] == settings for call in recognize.call_args_list))
            saved = next((root / 'results').glob('*/comparison.json'))
            data = json.loads(saved.read_text('utf-8'))
            self.assertEqual(data['state'], 'complete')
            self.assertEqual(data['file_segmentation'], settings)
            for side in ('whisper', 'granite'):
                result = json.loads((saved.parent / side / 'result.json').read_text('utf-8'))
                self.assertEqual(result['file_segmentation'], settings)


if __name__ == '__main__':
    unittest.main()
