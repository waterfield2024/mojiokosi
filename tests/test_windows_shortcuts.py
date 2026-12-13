"""Use a private desktop and real Windows shell links, never the tester's desktop."""
from contextlib import nullcontext
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from whisper_local.paths import ROOT
from whisper_local.setup import setup_local, windows_shortcuts as shortcuts


@unittest.skipUnless(os.name == 'nt', 'Windows shortcuts')
class WindowsShortcuts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.root = base / '新版 & test (1)'
        self.desktop = base / "OneDrive - user's desktop"
        self.desktop.mkdir()
        (self.root / 'resources').mkdir(parents=True)
        for name in ('start.cmd', 'resources/whisper.ico'):
            shutil.copyfile(ROOT / name, self.root / name)
        self.folder_link = self.root / shortcuts.FOLDER_LINK
        self.desktop_link = self.desktop / shortcuts.DESKTOP_LINK
        self.find_desktop = self.enterContext(patch.object(shortcuts, 'desktop_folder', return_value=self.desktop))
        self.enterContext(patch.object(setup_local, 'ROOT', self.root))
        self.enterContext(patch.object(setup_local, 'setup_lock', return_value=nullcontext()))
        self.install = self.enterContext(patch.object(setup_local, 'install'))

    @staticmethod
    def read_link(path, prepare=''):
        script = """
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$ErrorActionPreference = 'Stop'
$shell = New-Object -ComObject WScript.Shell
$link = $shell.CreateShortcut($env:TEST_LINK)
""" + prepare + """
$link | Select-Object TargetPath, Arguments, IconLocation, WorkingDirectory | ConvertTo-Json -Compress
"""
        return json.loads(subprocess.check_output([
            'powershell.exe', '-NoProfile', '-NonInteractive', '-Command', script],
            env=dict(os.environ, TEST_LINK=str(path)), timeout=15, creationflags=subprocess.CREATE_NO_WINDOW))

    def check_link(self, path, root):
        self.assertTrue(path.is_file())
        link = self.read_link(path)
        self.assertEqual(Path(link['TargetPath']), root / 'start.cmd')
        self.assertFalse(link['Arguments'])
        self.assertEqual(Path(link['WorkingDirectory']), root)
        self.assertEqual(Path(link['IconLocation']), root / 'resources/whisper.ico,0')

    def test_auto_setup_writes_both_before_launch_and_respects_deletion(self):
        def launch(*args, **kwargs):
            self.check_link(self.folder_link, self.root)
            self.check_link(self.desktop_link, self.root)
            return 0

        with patch.object(setup_local.subprocess, 'call', side_effect=launch) as start:
            self.assertEqual(setup_local.main(['--ensure', '--launch']), 0)
            start.assert_called_once()
        self.desktop_link.unlink()
        with patch.object(shortcuts, '_write_links') as write:
            setup_local.main(['--ensure'])
            write.assert_not_called()
        self.assertFalse(self.desktop_link.exists())
        setup_local.main([])
        self.check_link(self.desktop_link, self.root)

    def test_copy_rebases_the_folder_link_and_uses_new_desktop(self):
        shortcuts.ensure_shortcuts(self.root)
        other = self.root.parent / '別のコピー'
        other_desktop = self.root.parent / '新しいデスクトップ'
        other_desktop.mkdir()
        shutil.copytree(self.root, other)
        self.find_desktop.return_value = other_desktop
        shortcuts.ensure_shortcuts(other)
        self.check_link(other / shortcuts.FOLDER_LINK, other)
        self.check_link(other_desktop / shortcuts.DESKTOP_LINK, other)
        self.check_link(self.desktop_link, self.root)

    def test_unrelated_links_are_preserved(self):
        self.read_link(self.desktop_link, """
$link.TargetPath = Join-Path $env:SystemRoot 'System32\\notepad.exe'
$link.Description = 'Other program'
$link.Save()
""")
        self.folder_link.write_bytes(b'not a shell link')
        before = [p.read_bytes() for p in (self.folder_link, self.desktop_link)]
        with patch('builtins.print') as notice:
            shortcuts.ensure_shortcuts(self.root, force=True)
        self.assertEqual(before, [p.read_bytes() for p in (self.folder_link, self.desktop_link)])
        self.assertEqual(notice.call_count, 2)

    def test_legacy_pythonw_link_keeps_launch_arguments_and_gets_new_icon(self):
        with patch.dict(os.environ, TEST_ROOT=str(self.root)):
            original = self.read_link(self.desktop_link, r"""
$link.TargetPath = Join-Path $env:TEST_ROOT '.venv\Scripts\pythonw.exe'
$link.Arguments = '-X utf8 "' + (Join-Path $env:TEST_ROOT 'app.py') + '"'
$link.WorkingDirectory = $env:TEST_ROOT
$link.IconLocation = (Join-Path $env:TEST_ROOT 'whisper.ico') + ',0'
$link.Save()
""")
        shortcuts.ensure_shortcuts(self.root)
        current = self.read_link(self.desktop_link)
        self.assertEqual(current['TargetPath'], original['TargetPath'])
        self.assertEqual(current['Arguments'], original['Arguments'])
        self.assertEqual(Path(current['IconLocation']), self.root / 'resources/whisper.ico,0')

    def test_unavailable_desktop_does_not_block_folder_link_or_setup(self):
        self.find_desktop.side_effect = OSError('desktop unavailable')
        with patch('builtins.print'):
            self.assertEqual(setup_local.main([]), 0)
        self.check_link(self.folder_link, self.root)
        with patch.object(shortcuts, '_write_links', side_effect=OSError('blocked')), patch('builtins.print'):
            self.assertEqual(setup_local.main([]), 0)

    def test_no_links_on_failed_setup_or_internal_checks(self):
        self.install.side_effect = RuntimeError('setup failed')
        with self.assertRaisesRegex(RuntimeError, 'setup failed'):
            setup_local.main([])
        with patch.object(setup_local, 'setup_ready', return_value=True):
            self.assertEqual(setup_local.main(['--check-ready']), 0)
        with patch.object(setup_local, 'prepare_assets'):
            self.assertEqual(setup_local.main(['--assets-only']), 0)
        self.find_desktop.assert_not_called()
        self.assertFalse(self.folder_link.exists() or self.desktop_link.exists())
