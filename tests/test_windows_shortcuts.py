"""Use real Windows shell links with a private desktop and Start menu."""
from contextlib import nullcontext
import hashlib
import io
import os
from pathlib import Path
import shutil
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch
import zipfile

import app_update
from whisper_local.paths import ROOT
from whisper_local.setup import setup_local, windows_shortcuts as shortcuts
from whisper_local.setup.windows_shell_link import shell_link
from whisper_local.system.windows_shell import APP_ID
from whisper_local.system import windows_shell
from whisper_local.ui.window_settings import handle


@unittest.skipUnless(os.name == 'nt', 'Windows shortcuts')
class WindowsShortcuts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.root = base / '新版 & test (1) 🎙'
        self.desktop = base / "OneDrive - user's desktop"
        self.desktop.mkdir()
        self.programs = base / 'スタート メニュー' / 'Programs'
        self.programs.mkdir(parents=True)
        (self.root / 'resources').mkdir(parents=True)
        (self.root / '.venv/Scripts').mkdir(parents=True)
        (self.root / '.venv/Scripts/pythonw.exe').touch()
        for name in ('start.cmd', 'app.py', 'resources/whisper.ico'):
            shutil.copyfile(ROOT / name, self.root / name)
        self.folder_link = self.root / shortcuts.FOLDER_LINK
        self.desktop_link = self.desktop / shortcuts.DESKTOP_LINK
        self.menu_link = self.programs / 'Whisper文字起こし.lnk'
        self.find_desktop = self.enterContext(patch.object(shortcuts, 'desktop_folder', return_value=self.desktop))
        self.find_programs = self.enterContext(patch.object(shortcuts, 'programs_folder', return_value=self.programs))
        self.enterContext(patch.object(setup_local, 'ROOT', self.root))
        self.enterContext(patch.object(setup_local, 'setup_lock', return_value=nullcontext()))
        self.install = self.enterContext(patch.object(setup_local, 'install'))

    def check_link(self, path, root):
        self.assertTrue(path.is_file())
        self.assertEqual(path.read_bytes()[:4], b'L\x00\x00\x00')
        with shell_link() as link:
            link.load(path)
            self.assertEqual(Path(link.target), root / '.venv/Scripts/pythonw.exe')
            self.assertEqual(link.arguments, f'-X utf8 "{root / "app.py"}"')
            self.assertEqual(Path(link.directory), root)
            icon, index = link.icon
            self.assertEqual(Path(icon), root / 'resources/whisper.ico')
            self.assertEqual(index, 0)
            self.assertEqual(link.description, shortcuts.DESCRIPTION)
            self.assertEqual(link.app_id, APP_ID)

    def test_auto_setup_registers_start_menu_before_launch_and_respects_deletion(self):
        def launch(*args, **kwargs):
            self.check_link(self.folder_link, self.root)
            self.check_link(self.desktop_link, self.root)
            self.check_link(self.menu_link, self.root)
            return 0

        with patch.object(setup_local.subprocess, 'call', side_effect=launch) as start:
            self.assertEqual(setup_local.main(['--ensure', '--launch']), 0)
            start.assert_called_once()
        self.desktop_link.unlink()
        self.menu_link.unlink()
        with patch.object(shortcuts, '_write_link') as write:
            setup_local.main(['--ensure'])
            write.assert_not_called()
        self.assertFalse(self.desktop_link.exists())
        self.assertFalse(self.menu_link.exists())
        setup_local.main([])
        self.check_link(self.desktop_link, self.root)
        self.check_link(self.menu_link, self.root)

    def test_migrates_old_setup_even_when_upgraded_by_git(self):
        old = (os.environ.get('COMPUTERNAME'), str(self.root), str(self.desktop))
        marker = self.root / '.cache/windows-shortcuts'
        marker.parent.mkdir()
        marker.write_bytes(hashlib.sha256(repr(old).encode('utf-8')).digest())
        with shell_link() as link:
            link.set_target(self.root / 'start.cmd', shortcuts.DESCRIPTION)
            link.set_location(self.root, self.root / 'resources/whisper.ico')
            link.app_id = APP_ID
            link.save(self.folder_link)
        shortcuts.ensure_shortcuts(self.root, updated_only=True)
        self.check_link(self.folder_link, self.root)
        self.check_link(self.menu_link, self.root)
        with patch.object(shortcuts, '_write_link') as write:
            shortcuts.ensure_shortcuts(self.root, updated_only=True)
            write.assert_not_called()

    def test_start_menu_and_running_window_have_identical_pin_information(self):
        shortcuts.ensure_shortcuts(self.root)
        window = tk.Tk()
        window.withdraw()
        self.addCleanup(window.destroy)
        window.update_idletasks()
        hwnd = handle(window)
        windows_shell.set_window_identity(hwnd, self.root)
        self.addCleanup(windows_shell.set_window_identity, hwnd, self.root, clear=True)
        with shell_link() as link, windows_shell.app_properties(hwnd=hwnd) as props:
            link.load(self.menu_link)
            self.assertEqual(props.get(windows_shell.MODEL_ID), link.app_id)
            self.assertEqual(props.get(windows_shell.RELAUNCH_NAME), self.menu_link.stem)
            self.assertEqual(props.get(windows_shell.RELAUNCH_ICON), f'{link.icon[0]},{link.icon[1]}')
            self.assertEqual(props.get(windows_shell.RELAUNCH_COMMAND), f'"{link.target}" {link.arguments}')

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
        self.check_link(self.menu_link, self.root)

    def apply_release(self, revision, *, fail=False):
        # Use the real update journal, receipt and rollback with a local release ZIP.
        archive = io.BytesIO()
        files = {}
        with zipfile.ZipFile(archive, 'w') as bundle:
            for name in app_update.REQUIRED:
                data = (ROOT / name).read_bytes()
                bundle.writestr('release/' + name, data)
                files[name] = app_update.blob_hash(data)
        with patch.object(app_update, 'get_url', return_value=archive.getvalue()):
            job = app_update.prepare_update(self.root, {'sha': revision, 'files': files})

        def validate():
            setup_local.main(['--ensure'])
            if fail:
                raise RuntimeError('validation failed')

        with app_update.installation_lock(self.root):
            app_update.apply_update(self.root, job, validate=validate)

    def test_update_restores_missing_links_once_even_with_a_previous_setup_marker(self):
        setup_local.main(['--ensure'])
        self.desktop_link.unlink()
        self.folder_link.unlink()
        self.menu_link.unlink()
        shortcuts.ensure_shortcuts(self.root, updated_only=True)
        self.assertFalse(self.desktop_link.exists() or self.folder_link.exists())
        self.apply_release('a' * 40)
        self.assertFalse(self.desktop_link.exists() or self.folder_link.exists())
        self.assertFalse(self.menu_link.exists())
        shortcuts.ensure_shortcuts(self.root, updated_only=True)
        self.check_link(self.folder_link, self.root)
        self.check_link(self.desktop_link, self.root)
        self.check_link(self.menu_link, self.root)

        self.desktop_link.unlink()
        with patch.object(shortcuts, '_write_link') as write:
            setup_local.main(['--ensure'])
            shortcuts.ensure_shortcuts(self.root, updated_only=True)
            write.assert_not_called()
        before = self.folder_link.stat().st_mtime_ns
        self.apply_release('a' * 8 + 'b' * 32)
        shortcuts.ensure_shortcuts(self.root, updated_only=True)
        self.check_link(self.desktop_link, self.root)
        self.assertEqual(self.folder_link.stat().st_mtime_ns, before)

    def test_failed_update_does_not_create_links_or_consume_the_next_update(self):
        with self.assertRaisesRegex(OSError, 'validation failed'):
            self.apply_release('b' * 40, fail=True)
        shortcuts.ensure_shortcuts(self.root, updated_only=True)
        self.assertFalse(self.folder_link.exists() or self.desktop_link.exists())
        self.assertFalse(self.menu_link.exists())
        self.assertFalse((self.root / '.cache/windows-shortcuts').exists())
        self.apply_release('b' * 40)
        shortcuts.ensure_shortcuts(self.root, updated_only=True)
        self.check_link(self.folder_link, self.root)
        self.check_link(self.desktop_link, self.root)

    def test_unrelated_links_are_preserved(self):
        with shell_link() as link:
            link.set_target(Path(os.environ['SystemRoot']) / 'System32/notepad.exe', 'Other program')
            link.save(self.desktop_link)
            link.save(self.menu_link)
        self.folder_link.write_bytes(b'not a shell link')
        paths = (self.folder_link, self.desktop_link, self.menu_link)
        before = [p.read_bytes() for p in paths]
        with patch('builtins.print') as notice:
            shortcuts.ensure_shortcuts(self.root, force=True)
        self.assertEqual(before, [p.read_bytes() for p in paths])
        self.assertEqual(notice.call_count, 3)

    def test_start_menu_unavailable_does_not_block_other_shortcuts(self):
        self.find_programs.side_effect = OSError('Start menu unavailable')
        with patch('builtins.print'):
            shortcuts.ensure_shortcuts(self.root)
        self.check_link(self.folder_link, self.root)
        self.check_link(self.desktop_link, self.root)
        self.assertFalse(self.menu_link.exists())
        self.find_programs.side_effect = None
        shortcuts.ensure_shortcuts(self.root)
        self.check_link(self.menu_link, self.root)

    def test_matching_microphone_shortcut_gains_the_running_apps_identity(self):
        with shell_link() as link:
            link.set_target(self.root / 'start.cmd', shortcuts.DESCRIPTION)
            link.set_location(self.root, self.root / 'resources/whisper.ico')
            link.save(self.desktop_link)
        shortcuts.ensure_shortcuts(self.root)
        self.check_link(self.desktop_link, self.root)

    def test_legacy_pythonw_link_keeps_launch_arguments_and_gets_new_icon(self):
        pythonw = self.root / '.venv/Scripts/pythonw.exe'
        args = f'-X utf8 "{self.root / "app.py"}"'
        with shell_link() as link:
            link.set_target(pythonw, 'Whisper Local', args)
            link.set_location(self.root, self.root / 'whisper.ico')
            link.save(self.desktop_link)
        shortcuts.ensure_shortcuts(self.root)
        with shell_link() as link:
            link.load(self.desktop_link)
            self.assertEqual(Path(link.target), pythonw)
            self.assertEqual(link.arguments, args)
            self.assertEqual(Path(link.icon[0]), self.root / 'resources/whisper.ico')
            self.assertEqual(link.app_id, APP_ID)

    def test_unavailable_desktop_does_not_block_folder_link_or_setup(self):
        self.find_desktop.side_effect = OSError('desktop unavailable')
        with patch('builtins.print'):
            self.assertEqual(setup_local.main([]), 0)
        self.check_link(self.folder_link, self.root)
        with patch.object(shortcuts, 'shell_link', side_effect=OSError('blocked')), patch('builtins.print'):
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
        self.find_programs.assert_not_called()
        self.assertFalse(self.folder_link.exists() or self.desktop_link.exists())
