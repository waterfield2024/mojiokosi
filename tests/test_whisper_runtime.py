"""Whisper must work even when optional audio/tokenizer DLLs cannot be imported."""
import importlib.util
from pathlib import Path
import subprocess
import sys
import textwrap
import unittest


ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(importlib.util.find_spec('torch') and importlib.util.find_spec('transformers'),
                     'Requires the installed recognition runtime')
class WhisperRuntime(unittest.TestCase):
    def test_native_optional_libraries_are_not_loaded(self):
        # A fresh process matches real inference and prevents module caches in
        # the test runner from hiding an unwanted import. No downloads needed.
        code = textwrap.dedent('''
            import importlib.abc
            import sys
            class BlockedLibraries(importlib.abc.MetaPathFinder):
                def find_spec(self, fullname, path=None, target=None):
                    if fullname.split('.')[0] in ('torchaudio', 'sentencepiece'):
                        raise AssertionError('Unnecessary native library requested: ' + fullname)
            sys.meta_path.insert(0, BlockedLibraries())
            from whisper_local.recognition.whisper.whisper_hf_worker import whisper_classes
            model, processor = whisper_classes()
            from transformers import WhisperFeatureExtractor
            import numpy as np
            features = WhisperFeatureExtractor()(
                np.zeros(16000, dtype=np.float32), sampling_rate=16000, return_tensors='pt')
            assert tuple(features.input_features.shape) == (1, 80, 3000)
            assert callable(model.from_pretrained) and callable(processor.from_pretrained)
            assert 'torchaudio._extension' not in sys.modules
            assert 'sentencepiece._sentencepiece' not in sys.modules
        ''')
        result = subprocess.run([sys.executable, '-X', 'utf8', '-c', code], cwd=ROOT,
                                capture_output=True, text=True, encoding='utf-8', timeout=90)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()
