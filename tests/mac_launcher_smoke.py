"""Exercise Finder's Launch Services and the real app on an Apple Silicon runner."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from whisper_local.setup.mac_launcher import NAME, BUNDLE_ID, EXECUTABLE, ensure_launcher


def check():
    bundle = ROOT / (NAME + '.app')
    assert bundle.is_dir(), 'Mac setup did not create the app'
    subprocess.run(['/usr/bin/codesign', '--verify', '--strict', str(bundle)], check=True)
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
        sample = ensure_launcher(folder)
        moved = folder.with_name('移動先 Whisper')
        folder.rename(moved)
        sample = moved / sample.name
        subprocess.run(['/usr/bin/open', '-n', '-W', str(sample), '--args', '--smoke-test'],
                       check=True, timeout=60)
        result = (moved / 'result.txt').read_text('utf-8')
        assert result == BUNDLE_ID, result
        print('Launch Services opened the relocated application, virtual environment and microphone icon.')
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
