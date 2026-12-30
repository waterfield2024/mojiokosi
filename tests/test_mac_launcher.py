"""Mac launcher's portable file format, setup and UI integration."""
from contextlib import redirect_stderr
from io import StringIO
import os
from pathlib import Path
import plistlib
import shutil
import struct
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import unicodedata

from app_update import atomic_json, updates_dir
from whisper_local.paths import ROOT
from whisper_local.setup import mac_desktop as desktop
from whisper_local.setup import mac_dock as dock
from whisper_local.setup import mac_launcher as launcher
from whisper_local.setup import setup_local, setup_mac
from whisper_local.ui import mac_dock


class MacLauncherTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "文字 起こし 'A'"
        (self.root / 'resources').mkdir(parents=True)
        self.ico = self.root / 'resources/whisper.ico'
        shutil.copyfile(ROOT / 'resources/whisper.ico', self.ico)
        self.bundle = self.root / (launcher.NAME + '.app')
        library = patch.object(launcher, 'python_library', return_value=Path('/opt/homebrew/Python'))
        library.start()
        self.addCleanup(library.stop)

    @staticmethod
    def compile_host(args, **kwargs):
        if args[0] == '/usr/bin/clang':
            exe = Path(args[args.index('-o') + 1])
            exe.write_bytes(b'test executable')
            exe.chmod(0o755)
        return subprocess.CompletedProcess(args, 0)

    def test_icon_embeds_original_microphone_at_standard_and_retina_sizes(self):
        original = self.ico.read_bytes()
        data = launcher.microphone_icns(original)
        self.assertEqual(struct.unpack_from('>4sI', data), (b'icns', len(data)))
        entries, cursor = {}, 8
        while cursor < len(data):
            key, size = struct.unpack_from('>4sI', data, cursor)
            self.assertGreater(size, 24)
            png = data[cursor + 8:cursor + size]
            self.assertIn(png, original)
            self.assertEqual(png[:8], b'\x89PNG\r\n\x1a\n')
            width, height = struct.unpack_from('>II', png, 16)
            self.assertEqual(width, height)
            entries[key] = width
            cursor += size
        self.assertEqual(cursor, len(data))
        self.assertEqual(entries, {b'icp4': 16, b'icp5': 32, b'icp6': 64, b'ic07': 128,
                                   b'ic08': 256, b'ic11': 32, b'ic12': 64, b'ic13': 256})
        with self.assertRaises(ValueError):
            launcher.microphone_icns(original[:24])

    def test_install_reuse_move_repair_and_handoff(self):
        with patch.object(launcher.subprocess, 'run', side_effect=self.compile_host) as run:
            bundle = launcher.ensure_launcher(self.root)
            self.assertEqual(self.bundle, bundle)
            info = plistlib.loads((bundle / launcher.INFO).read_bytes())
            self.assertEqual(info['CFBundleIdentifier'], launcher.BUNDLE_ID)
            self.assertEqual(info['CFBundlePackageType'], 'APPL')
            self.assertEqual(info['CFBundleExecutable'], 'Whisper')
            self.assertEqual(info['CFBundleIconFile'], 'Whisper.icns')
            self.assertNotIn(str(self.root), str(info))
            self.assertEqual(run.call_count, 3)
            self.assertIn('--verify', run.call_args.args[0])
            moved = self.root.with_name('新しい場所')
            self.root.rename(moved)
            bundle = launcher.ensure_launcher(moved)
            self.assertEqual(bundle.parent, moved)
            self.assertEqual(run.call_count, 4)
            self.assertIn('--verify', run.call_args.args[0])
            (bundle / launcher.ICON).unlink()
            launcher.ensure_launcher(moved)
            self.assertEqual(run.call_count, 7)
            with patch.object(os, 'execv') as execute:
                launcher.enter_bundle(moved)
                host = str(bundle / launcher.EXECUTABLE)
                execute.assert_called_once_with(host, [host, '--prepared'])
            with patch.object(os, 'execv') as execute:
                run.side_effect = None
                run.return_value = Mock(returncode=1)
                launcher.enter_bundle(moved)
                execute.assert_not_called()

    def test_foreign_app_never_overwritten_or_executed(self):
        info = self.bundle / launcher.INFO
        info.parent.mkdir(parents=True)
        info.write_bytes(plistlib.dumps(dict(CFBundleIdentifier='com.example.other')))
        original = info.read_bytes()
        with patch.object(os, 'execv') as execute, patch.object(launcher, '_build') as build:
            with self.assertRaisesRegex(OSError, '同名'):
                launcher.ensure_launcher(self.root)
            launcher.enter_bundle(self.root)
            execute.assert_not_called()
            build.assert_not_called()
        self.assertEqual(info.read_bytes(), original)

    def test_failed_rebuild_preserves_previous_launcher(self):
        with patch.object(launcher.subprocess, 'run', side_effect=self.compile_host):
            launcher.ensure_launcher(self.root)
        previous = (self.bundle / launcher.EXECUTABLE).read_bytes()
        with patch.object(launcher, 'HOST', 'updated'), \
                patch.object(launcher.subprocess, 'run', side_effect=subprocess.CalledProcessError(1, 'clang')), \
                redirect_stderr(StringIO()):
            self.assertIsNone(launcher.install_if_possible(self.root))
        self.assertEqual((self.bundle / launcher.EXECUTABLE).read_bytes(), previous)
        self.assertFalse(list(self.root.glob('.whisper-build-*')))

    def test_setup_creates_launcher_even_when_already_ready(self):
        python = self.root / '.venv-macos/bin/python'
        python.parent.mkdir(parents=True)
        python.touch()
        system = SimpleNamespace(platform='darwin', version_info=(3, 12), prefix=python.parent.parent)
        shortcut = self.enterContext(patch.object(desktop, 'ensure_desktop'))
        with patch.object(setup_mac, 'sys', system), \
                patch.object(setup_mac.platform, 'machine', return_value='arm64'), \
                patch.object(setup_mac.platform, 'mac_ver', return_value=('14.0',)), \
                patch.object(setup_mac, 'ROOT', self.root), \
                patch.object(setup_mac, 'STATE', self.root / '.setup-macos.json'), \
                patch.object(setup_mac, 'fingerprint', return_value='test'), \
                patch.object(setup_local, 'run'), patch.object(setup_local, 'required_assets', return_value=[]), \
                patch.object(setup_mac, 'environment_python', return_value=python), \
                patch.object(setup_mac, 'ensure_media_tools'), \
                patch.object(setup_mac.subprocess, 'run', return_value=Mock(returncode=0)), \
                patch.object(launcher, 'install_if_possible') as install, patch.object(dock, 'ensure_dock') as pin:
            self.assertEqual(setup_mac.main(['--ensure']), 0)
            install.assert_called_once_with(self.root)
            pin.assert_called_once_with(self.root, force=False)
            shortcut.assert_called_once_with(self.root, force=False)
            self.assertEqual(setup_mac.main(['--without-context-ai', '--model', 'none']), 0)
            pin.assert_called_with(self.root, force=True)
            shortcut.assert_called_with(self.root, force=True)
            pin.reset_mock()
            shortcut.reset_mock()
            install.return_value = None
            self.assertEqual(setup_mac.main(['--ensure']), 0)
            pin.assert_not_called()
            shortcut.assert_not_called()

    def test_dock_button_retries_before_offering_finder(self):
        app = SimpleNamespace(root=Mock())
        with patch.object(mac_dock, 'ensure_launcher', return_value=self.bundle), \
                patch.object(mac_dock, 'ensure_dock', side_effect=[True, False]) as pin, \
                patch.object(mac_dock.messagebox, 'showinfo') as hint, \
                patch.object(mac_dock.subprocess, 'run') as command:
            mac_dock.show_launcher(app)
            pin.assert_called_once_with(ROOT, force=True)
            command.assert_not_called()
            hint.assert_called_once()
            mac_dock.show_launcher(app)
            command.assert_called_once_with(['/usr/bin/open', '-R', str(self.bundle)], check=True, timeout=15)

    def test_desktop_button_reports_created_present_and_conflict_without_touching_dock(self):
        app = SimpleNamespace(root=Mock())
        folder = self.root / 'Desktop'
        with patch.object(mac_dock, 'ensure_launcher', return_value=self.bundle), \
                patch.object(desktop, 'desktop_directory', return_value=folder), \
                patch.object(desktop, 'create_alias', side_effect=[True, False, False]) as create, \
                patch.object(desktop, 'points_to_launcher', side_effect=[True, False]) as check, \
                patch.object(mac_dock, 'ensure_dock') as pin, patch.object(mac_dock, 'messagebox') as dialog:
            mac_dock.recreate_desktop_shortcut(app)
            create.assert_called_once_with(self.bundle, folder)
            check.assert_not_called()
            self.assertIn('作成しました', dialog.showinfo.call_args.args[1])
            mac_dock.recreate_desktop_shortcut(app)
            check.assert_called_once_with(self.bundle, folder)
            self.assertIn('すでにあります', dialog.showinfo.call_args.args[1])
            mac_dock.recreate_desktop_shortcut(app)
            self.assertIn('上書きしませんでした', dialog.showwarning.call_args.args[1])
            self.assertEqual(dialog.showinfo.call_count, 2)
            dialog.showerror.assert_not_called()
            pin.assert_not_called()

    def test_desktop_button_explains_unavailable_launcher_and_write_failure(self):
        app = SimpleNamespace(root=Mock())
        with patch.object(mac_dock, 'ensure_launcher', side_effect=[OSError('unavailable'), self.bundle]), \
                patch.object(desktop, 'desktop_directory', return_value=self.root / 'Desktop'), \
                patch.object(desktop, 'create_alias', side_effect=PermissionError) as create, \
                patch.object(mac_dock, 'messagebox') as dialog:
            mac_dock.recreate_desktop_shortcut(app)
            create.assert_not_called()
            self.assertIn('start.command', dialog.showerror.call_args.args[1])
            mac_dock.recreate_desktop_shortcut(app)
            self.assertIn('アクセスを許可', dialog.showerror.call_args.args[1])
            dialog.showinfo.assert_not_called()


class MacShortcutTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "動画 & テスト #1"
        self.bundle = self.root / (launcher.NAME + '.app')
        info = self.bundle / launcher.INFO
        info.parent.mkdir(parents=True)
        info.write_bytes(plistlib.dumps(dict(CFBundleIdentifier=launcher.BUNDLE_ID, WhisperLauncherVersion='1')))
        self.system = SimpleNamespace(platform='darwin', argv=['app.py'], stderr=StringIO())
        self.enterContext(patch.object(dock, 'sys', self.system))
        self.enterContext(patch.object(launcher, 'sys', self.system))
        self.enterContext(patch.object(desktop, 'sys', self.system))
        self.enterContext(patch.dict(os.environ, WHISPER_SKIP_DOCK='0', WHISPER_SKIP_DESKTOP='0'))
        self.enterContext(patch.object(os, 'getuid', return_value=501, create=True))
        self.command = self.enterContext(patch.object(dock.subprocess, 'run'))
        self.refresh = self.enterContext(patch.object(dock, '_refresh_dock'))

    def test_desktop_is_independent_of_dock_and_runs_once_per_successful_update(self):
        folder = updates_dir(self.root)
        with patch.object(dock, '_append_if_missing', return_value=False) as pin, \
                patch.object(desktop, '_install') as create:
            # A previous release already pinned the Dock, but has no Desktop receipt.
            self.assertTrue(dock.ensure_dock(self.root))
            create.assert_not_called()
            launcher.ensure_shortcuts(self.root)
            launcher.ensure_shortcuts(self.root)
            pin.assert_called_once_with(self.bundle)
            create.assert_called_once_with(self.bundle)
            atomic_json(folder / 'pending.json', {'id': 'test'})
            launcher.ensure_shortcuts(self.root, force=True)
            create.assert_called_once()
            (folder / 'pending.json').unlink()
            launcher.ensure_shortcuts(self.root)
            create.assert_called_once()
            atomic_json(folder / 'installed.json', {'sha': 'a' * 40, 'files': {}})
            launcher.ensure_shortcuts(self.root)
            launcher.ensure_shortcuts(self.root)
            self.assertEqual(create.call_count, 2)
            self.assertEqual(pin.call_count, 2)
            self.assertTrue(desktop.ensure_desktop(self.root, force=True))
            self.assertEqual(create.call_count, 3)
            self.assertEqual(pin.call_count, 2)

    def test_desktop_failure_does_not_block_startup_or_consume_receipt(self):
        self.command.side_effect = subprocess.CalledProcessError(1, 'python')
        self.assertFalse(desktop.ensure_desktop(self.root))
        self.command.side_effect = None
        self.assertTrue(desktop.ensure_desktop(self.root))
        self.assertEqual(self.command.call_count, 2)
        self.assertEqual(self.command.call_args.args[0],
                         [str(self.root / '.venv-macos/bin/python'), '-X', 'utf8', '-m',
                          'whisper_local.setup.mac_desktop'])
        self.assertEqual(self.command.call_args.kwargs['cwd'], self.root)

    def test_desktop_retains_existing_files_and_apps(self):
        for suffix in ('', '.app', '.alias'):
            folder = self.root / ('Desktop' + suffix)
            folder.mkdir()
            existing = folder / (launcher.NAME + suffix)
            existing.write_bytes(b'keep me')
            self.assertFalse(desktop.create_alias(self.bundle, folder))
            self.assertEqual(existing.read_bytes(), b'keep me')
            self.assertEqual(list(folder.iterdir()), [existing])

    def test_desktop_access_is_skipped_during_testing_and_for_non_mac_or_root(self):
        with patch.dict(os.environ, WHISPER_SKIP_DESKTOP='1'):
            self.assertFalse(desktop.ensure_desktop(self.root, force=True))
        self.system.platform = 'win32'
        self.assertFalse(desktop.ensure_desktop(self.root))
        self.system.platform = 'darwin'
        with patch.object(os, 'getuid', return_value=0):
            self.assertFalse(desktop.ensure_desktop(self.root))
        self.command.assert_not_called()

    def test_append_one_tile_then_verify_and_refresh_only_once(self):
        tiles = [{'tile-type': 'spacer-tile'}]

        def defaults(args, **kwargs):
            if args[1] == 'write':
                self.assertEqual(args[:5], ['/usr/bin/defaults', 'write', 'com.apple.dock',
                                           'persistent-apps', '-array-add'])
                tiles.append(plistlib.loads(f'<plist version="1.0">{args[5]}</plist>'.encode('utf-8')))
            else:
                self.assertEqual(args, ['/usr/bin/defaults', 'export', 'com.apple.dock', '-'])
                return Mock(stdout=plistlib.dumps({'persistent-apps': tiles}))

        self.command.side_effect = defaults
        self.assertTrue(dock.ensure_dock(self.root))
        self.assertTrue(dock.ensure_dock(self.root, force=True))
        self.assertEqual(len(tiles), 2)
        self.assertEqual(tiles[0], {'tile-type': 'spacer-tile'})
        data = tiles[1]['tile-data']
        self.assertEqual(data['file-data']['_CFURLString'], str(self.bundle))
        self.assertEqual(data['bundle-identifier'], launcher.BUNDLE_ID)
        self.refresh.assert_called_once()

    def test_manual_pin_recognized_by_file_url_path_or_identifier(self):
        from pathlib import PurePosixPath
        target = PurePosixPath('/Users/テスト/動画 & #1') / self.bundle.name
        url = PurePosixPath(unicodedata.normalize('NFD', str(target))).as_uri() + '/'
        for data in ({'file-data': {'_CFURLString': url}},
                     {'file-data': {'_CFURLString': str(target)}},
                     {'bundle-identifier': launcher.BUNDLE_ID}):
            self.assertTrue(dock._has_launcher([{'tile-data': data}], target))
        self.assertFalse(dock._has_launcher([{'tile-data': {'file-label': launcher.NAME}}], target))

    def test_update_is_deferred_until_commit_then_respects_manual_removal(self):
        folder = updates_dir(self.root)
        with patch.object(dock, '_append_if_missing', return_value=False) as append:
            self.assertTrue(dock.ensure_dock(self.root))
            self.assertTrue(dock.ensure_dock(self.root))
            append.assert_called_once_with(self.bundle)
            atomic_json(folder / 'pending.json', {'id': 'test'})
            self.assertFalse(dock.ensure_dock(self.root, force=True))
            atomic_json(folder / 'installed.json', {'sha': 'a' * 40, 'files': {}})
            self.assertFalse(dock.ensure_dock(self.root))
            append.assert_called_once()
            (folder / 'pending.json').unlink()
            self.assertTrue(dock.ensure_dock(self.root))
            self.assertTrue(dock.ensure_dock(self.root))
            self.assertEqual(append.call_count, 2)
            self.refresh.assert_not_called()

    def test_smoke_tests_and_foreign_apps_do_not_access_dock_or_desktop(self):
        self.system.argv.append('--smoke-test')
        self.assertFalse(dock.ensure_dock(self.root))
        self.assertFalse(desktop.ensure_desktop(self.root))
        self.system.argv.pop()
        (self.bundle / launcher.INFO).unlink()
        self.assertFalse(dock.ensure_dock(self.root))
        self.assertFalse(desktop.ensure_desktop(self.root))
        self.command.assert_not_called()

    def test_unreadable_or_managed_dock_is_not_overwritten(self):
        for settings in (b'bad plist', plistlib.dumps({}), plistlib.dumps({'persistent-apps': 'bad'}),
                         plistlib.dumps({'persistent-apps': [], 'contents-immutable': True})):
            self.command.return_value = Mock(stdout=settings)
            self.assertFalse(dock.ensure_dock(self.root))
        self.assertEqual(self.command.call_count, 4)
        self.assertTrue(all(c.args[0][1] == 'export' for c in self.command.call_args_list))
        self.refresh.assert_not_called()
