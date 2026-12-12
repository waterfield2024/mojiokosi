"""Keep the packaged desktop app usable after a clone or an in-app update."""
import ast
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import app_update
from whisper_local.paths import ROOT
from whisper_local.setup import setup_local, setup_mac


class PackageLayout(unittest.TestCase):
    def test_bootstrap_and_update_assets_are_present(self):
        self.assertEqual(ROOT, Path(__file__).resolve().parents[1])
        self.assertEqual(app_update.BRANCH, 'stable')
        for name in app_update.REQUIRED.union(setup_local.SETUP_INPUTS, setup_mac.INPUTS):
            self.assertTrue((ROOT / name).is_file(), name)
            self.assertEqual(app_update.source_path(name), name)
        for script in ('bootstrap.cmd', 'setup.command'):
            text = (ROOT / script).read_text('utf-8')
            self.assertLess(text.index('app_update.py --recover'), text.index('-m whisper_local.setup.'))

    def test_package_paths_and_imports_do_not_depend_on_old_root_modules(self):
        files = list((ROOT / 'whisper_local').rglob('*.py'))
        modules = {p.stem for p in files if p.stem != '__init__'}
        for path in files + [ROOT / 'app.py', ROOT / 'run.py']:
            name = path.relative_to(ROOT).as_posix()
            self.assertEqual(app_update.source_path(name), name)
            for node in ast.walk(ast.parse(path.read_text('utf-8'), name)):
                if isinstance(node, ast.Import):
                    imports = [part.name for part in node.names]
                elif isinstance(node, ast.ImportFrom) and not node.level:
                    imports = [node.module]
                else:
                    continue
                for module in imports:
                    self.assertNotIn(module, modules, f'{name} line {node.lineno}')
                    if module.startswith('whisper_local.'):
                        target = ROOT.joinpath(*module.split('.'))
                        self.assertTrue(target.with_suffix('.py').is_file()
                                        or (target / '__init__.py').is_file(), module)

    def test_update_verifies_the_packaged_installer_from_the_installation_root(self):
        with tempfile.TemporaryDirectory() as temp, patch('app_update.subprocess.run') as run:
            run.return_value.returncode = 0
            app_update.verify_installation(ROOT, Path(temp), lambda text: None)
            first, second = run.call_args_list
            self.assertEqual(first.args[0][-3:], ['-m', 'whisper_local.setup.setup_local', '--ensure'])
            self.assertIn('from app import App', second.args[0])
            self.assertEqual(first.kwargs['cwd'], ROOT)
            self.assertEqual(second.kwargs['cwd'], ROOT)

    def test_ready_to_run_from_outside_the_installation(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run([sys.executable, '-B', str(ROOT / 'run.py'), '--help'],
                                    cwd=tmp, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b'--check', result.stdout)
