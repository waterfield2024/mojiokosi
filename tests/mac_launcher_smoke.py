"""Exercise Launch Services, plus the full app on an Apple Silicon runner."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from whisper_local.setup.mac_desktop import create_alias, desktop_directory
from whisper_local.setup.mac_dock import DEFAULTS, _append_if_missing, _read_dock
from whisper_local.setup.mac_launcher import (NAME, BUNDLE_ID, EXECUTABLE, ensure_launcher,
                                              _build, _metadata, microphone_icns, python_library)


def check_dock_preferences(bundle):
    # Use the OS parser and preference store, without changing the actual Dock.
    domain = BUNDLE_ID + '.test-' + uuid.uuid4().hex
    try:
        spacer = '<dict><key>tile-type</key><string>spacer-tile</string></dict>'
        subprocess.run([DEFAULTS, 'write', domain, 'persistent-apps', '-array', spacer], check=True)
        assert _append_if_missing(bundle, domain)
        assert not _append_if_missing(bundle, domain)
        tiles = _read_dock(domain)['persistent-apps']
        assert len(tiles) == 2 and tiles[0] == {'tile-type': 'spacer-tile'}, tiles
        data = tiles[1]['tile-data']
        assert data['bundle-identifier'] == BUNDLE_ID and data['file-label'] == NAME, data
        assert Path(data['file-data']['_CFURLString']).samefile(bundle), data
        print('Verified the Dock entry and repeat registration in isolated macOS preferences.')
    finally:
        subprocess.run([DEFAULTS, 'delete', domain], check=False)


def check_desktop_alias(bundle, desktop):
    from Foundation import NSURL, NSURLBookmarkResolutionWithoutMounting, NSURLBookmarkResolutionWithoutUI
    from whisper_local.ui import mac_dock

    assert desktop_directory().is_absolute()  # Only query the location. Write to the test folder.
    desktop.mkdir()
    assert create_alias(bundle, desktop), 'No desktop alias created'
    alias = desktop / NAME
    before = alias.stat()
    assert not create_alias(bundle, desktop)
    assert alias.stat().st_ino == before.st_ino and list(desktop.iterdir()) == [alias]
    # Restore the deleted alias via the same command used by the main window.
    # Launch Services will open the recreated file below, including on Intel.
    alias.unlink()
    with patch.object(mac_dock, 'ensure_launcher', return_value=bundle), \
            patch.object(mac_dock.mac_desktop, 'desktop_directory', return_value=desktop), \
            patch.object(mac_dock, 'messagebox') as dialog, patch.object(mac_dock, 'ensure_dock') as pin:
        mac_dock.recreate_desktop_shortcut(SimpleNamespace(root=None))
        dialog.showinfo.assert_called_once()
        pin.assert_not_called()
    url = NSURL.fileURLWithPath_isDirectory_(str(alias), False)
    target, error = NSURL.URLByResolvingAliasFileAtURL_options_error_(
        url, NSURLBookmarkResolutionWithoutUI | NSURLBookmarkResolutionWithoutMounting, None)
    assert target and Path(target.path()).samefile(bundle), error
    print('Verified a single Finder alias pointing to the microphone app.')
    return alias


def check():
    host_only = '--host-only' in sys.argv
    bundle = ROOT / (NAME + '.app')
    if host_only:
        # Even when no Apple Silicon runner is available, compile and verify
        # the shipping arm64 image using the macOS SDK on an Intel build host.
        ensure_launcher(ROOT)
    assert bundle.is_dir(), 'Mac setup did not create the app'
    subprocess.run(['/usr/bin/codesign', '--verify', '--strict', str(bundle)], check=True)
    subprocess.run(['/usr/bin/lipo', str(bundle / EXECUTABLE), '-verify_arch', 'arm64'], check=True)
    with tempfile.TemporaryDirectory(prefix='whisper-dock-') as temp:
        folder = Path(temp).resolve() / '日本語と 空白'
        (folder / 'resources').mkdir(parents=True)
        shutil.copyfile(ROOT / 'resources/whisper.ico', folder / 'resources/whisper.ico')
        (folder / '.venv-macos').symlink_to(ROOT / '.venv-macos', target_is_directory=True)
        (folder / 'app.py').write_text('''
from pathlib import Path
import sys, traceback
try:
    from Foundation import NSBundle
    from AppKit import NSImage, NSRunningApplication
    import tkinter as tk
    root = tk.Tk()
    root.update()
    app = NSBundle.mainBundle()
    assert Path(sys.executable).samefile('.venv-macos/bin/python'), sys.executable
    assert Path(sys.prefix).samefile('.venv-macos'), sys.prefix
    assert '--mac-app' in sys.argv, sys.argv
    image = NSImage.alloc().initWithContentsOfFile_(app.pathForResource_ofType_('Whisper', 'icns'))
    assert image and image.isValid()
    assert app.bundleIdentifier() == NSRunningApplication.currentApplication().bundleIdentifier()
    Path('result.txt').write_text(str(app.bundleIdentifier()), 'utf-8')
    root.destroy()
except BaseException:
    Path('result.txt').write_text(traceback.format_exc(), 'utf-8')
    raise
''', 'utf-8')
        if host_only:
            icon = microphone_icns((folder / 'resources/whisper.ico').read_bytes())
            sample = folder / bundle.name
            _build(sample, _metadata(icon, python_library()), icon, arch='x86_64')
        else:
            sample = ensure_launcher(folder)
        moved = folder.with_name('移動先 & Whisper #1')
        folder.rename(moved)
        sample = moved / sample.name
        check_dock_preferences(sample)
        alias = check_desktop_alias(sample, moved.parent / 'Desktop')
        for entry in (sample, alias):
            result_path = moved / 'result.txt'
            result_path.unlink(missing_ok=True)
            subprocess.run(['/usr/bin/open', '-n', '-W', str(entry), '--args', '--smoke-test'],
                           check=True, timeout=60)
            result = result_path.read_text('utf-8')
            assert result == BUNDLE_ID, result
        print('Launch Services opened the app and desktop alias with the same environment and microphone icon.')
        if host_only:
            return
        env = dict(os.environ, WHISPER_USER_DATA_DIR=str(moved / 'UserData'),
                   WHISPER_LEGACY_DATA_DIR=str(moved / 'legacy'))
        subprocess.run([str(bundle / EXECUTABLE), '--smoke-test'], cwd=moved, env=env, check=True, timeout=90)
        print('The native application opened and closed the actual Whisper window.')


if __name__ == '__main__':
    try:
        check()
    except Exception as exc:
        print('::error file=tests/mac_launcher_smoke.py::' + str(exc).replace('\n', ' ')[:900])
        raise
