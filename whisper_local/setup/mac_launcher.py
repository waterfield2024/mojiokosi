"""Build a local, movable macOS application beside the installed Whisper sources."""
from hashlib import sha256
import json
import os
from pathlib import Path
import plistlib
import struct
import subprocess
import sys
import tempfile
from xml.parsers.expat import ExpatError

from whisper_local.paths import ROOT

NAME = 'Whisper文字起こし'
BUNDLE_ID = 'io.github.waterfield2024.mojiokosi'
EXECUTABLE = 'Contents/MacOS/Whisper'
ICON = 'Contents/Resources/Whisper.icns'
INFO = 'Contents/Info.plist'

# Keep the process launched by Finder alive as the actual Tk application. A shell
# which spawns python would instead give the running window Python.app's Dock tile.
# argv[0] points to the venv so sys.executable and all child workers use its Python.
HOST = r'''
#import <Cocoa/Cocoa.h>
#include <dlfcn.h>
#include <unistd.h>
#include <stdlib.h>
#include <string.h>

static int report(NSString *message) {
    NSAlert *alert = [NSAlert new];
    alert.messageText = @"Whisperを起動できません";
    alert.informativeText = message;
    [alert runModal];
    return 1;
}

int main(int argc, char *argv[]) {
    @autoreleasepool {
        NSBundle *bundle = NSBundle.mainBundle;
        NSString *root = bundle.bundlePath.stringByDeletingLastPathComponent;
        NSString *python = [root stringByAppendingPathComponent:@".venv-macos/bin/python"];
        if (chdir(root.fileSystemRepresentation) || access("app.py", R_OK) ||
            access(python.fileSystemRepresentation, X_OK))
            return report(@"Whisper文字起こし.app は元のフォルダに置いてください。\n"
                          @"フォルダ内の start.command から再度セットアップできます。");

        NSString *lib = bundle.infoDictionary[@"WhisperPythonLibrary"];
        void *handle = dlopen(lib.fileSystemRepresentation, RTLD_NOW | RTLD_GLOBAL);
        int (*pythonMain)(int, char **) = handle ? dlsym(handle, "Py_BytesMain") : NULL;
        if (!pythonMain)
            return report(@"Mac用のPythonを読み込めません。start.command から再度セットアップしてください。");

        unsetenv("PYTHONHOME");
        unsetenv("PYTHONPATH");
        unsetenv("PYTHONEXECUTABLE");
        unsetenv("__PYVENV_LAUNCHER__");
        setenv("PYTHONUTF8", "1", 1);
        setenv("PYTHONIOENCODING", "utf-8", 1);
        setenv("PATH", "/opt/homebrew/bin:/opt/homebrew/sbin:/usr/bin:/bin:/usr/sbin:/sbin", 1);
        char *args[] = {(char *)python.fileSystemRepresentation, "-X", "utf8",
                        "app.py", "--mac-app", NULL, NULL};
        if (argc == 2 && (!strcmp(argv[1], "--prepared") || !strcmp(argv[1], "--smoke-test")))
            args[5] = argv[1];
        int status = pythonMain(args[5] ? 6 : 5, args);
        if (status && !args[5])
            return report(@"起動中にエラーが発生しました。start.command から起動して詳細をご確認ください。");
        return status;
    }
}
'''


def microphone_icns(ico):
    """Reuse the PNG images already in the multi-resolution microphone icon."""
    formats = {16: (b'icp4',), 32: (b'icp5', b'ic11'), 64: (b'icp6', b'ic12'),
               128: (b'ic07',), 256: (b'ic08', b'ic13')}
    frames = {}
    if ico[:4] == b'\0\0\1\0':
        count = int.from_bytes(ico[4:6], 'little')
        for i in range(count):
            offset = 6 + 16 * i
            if offset + 16 > len(ico):
                break
            w, h, size, start = struct.unpack_from('<BB6xII', ico, offset)
            png = ico[start:start + size]
            if w == h and len(png) == size and png.startswith(b'\x89PNG\r\n\x1a\n'):
                frames[w or 256] = png
    if not formats.keys() <= frames.keys():
        raise ValueError('マイクアイコンの画像が不足しています。')
    data = b''.join(struct.pack('>4sI', code, len(frames[size]) + 8) + frames[size]
                    for size, codes in formats.items() for code in codes)
    return struct.pack('>4sI', b'icns', len(data) + 8) + data


def python_library():
    # Prefer the Homebrew opt symlink which survives patch releases.
    prefix = Path('/opt/homebrew/opt/python@3.12/Frameworks/Python.framework/Versions/3.12')
    for path in (prefix / 'Python', Path(sys.base_prefix) / 'Python',
                 Path(sys.base_prefix) / 'lib/libpython3.12.dylib'):
        if path.is_file():
            return path
    raise OSError('Mac用のPython 3.12ライブラリが見つかりません。')


def _metadata(icon, library):
    version = sha256(HOST.encode() + icon).hexdigest()
    return dict(CFBundleName=NAME, CFBundleDisplayName=NAME, CFBundleIdentifier=BUNDLE_ID,
                CFBundleExecutable='Whisper', CFBundleIconFile='Whisper.icns',
                CFBundlePackageType='APPL', CFBundleInfoDictionaryVersion='6.0',
                CFBundleShortVersionString='1.0', CFBundleVersion='1',
                NSHighResolutionCapable=True, LSMinimumSystemVersion='14.0',
                NSDesktopFolderUsageDescription='デスクトップに「Whisper文字起こし」のショートカットを作成します。',
                NSMicrophoneUsageDescription='選択した音声入力をリアルタイム文字起こしに使用します。',
                WhisperLauncherVersion=version, WhisperPythonLibrary=str(library))


def _owned_info(bundle):
    """Do not replace a user's unrelated application or follow its symlinks."""
    for relative in ('.', 'Contents', 'Contents/MacOS', 'Contents/Resources', INFO, ICON, EXECUTABLE):
        if (bundle / relative).is_symlink():
            return None
    try:
        value = plistlib.loads((bundle / INFO).read_bytes())
        if (isinstance(value, dict) and value.get('CFBundleIdentifier') == BUNDLE_ID
                and value.get('WhisperLauncherVersion')):
            return value
    except (OSError, ValueError, plistlib.InvalidFileException, ExpatError):
        pass
    return None


def _current(bundle, metadata, icon):
    try:
        return (_owned_info(bundle) == metadata
                and (bundle / EXECUTABLE).is_file() and os.access(bundle / EXECUTABLE, os.X_OK)
                and (bundle / ICON).read_bytes() == icon
                and subprocess.run(['/usr/bin/codesign', '--verify', '--strict', str(bundle)],
                                   capture_output=True, timeout=15).returncode == 0)
    except (OSError, subprocess.SubprocessError):
        return False


def _build(bundle, metadata, icon, *, arch='arm64'):
    binary = bundle / EXECUTABLE
    binary.parent.mkdir(parents=True)
    (bundle / ICON).parent.mkdir()
    (bundle / ICON).write_bytes(icon)
    (bundle / INFO).write_bytes(plistlib.dumps(metadata))
    subprocess.run(['/usr/bin/clang', '-x', 'objective-c', '-fobjc-arc', '-arch', arch,
                    '-mmacosx-version-min=14.0', '-framework', 'Cocoa', '-o', str(binary), '-'],
                   input=HOST.encode(), check=True, timeout=90)
    # The executable is compiled on this Mac, never shipped in the source update.
    subprocess.run(['/usr/bin/codesign', '--force', '--sign', '-', '--timestamp=none', str(bundle)],
                   check=True, timeout=30)
    subprocess.run(['/usr/bin/codesign', '--verify', '--strict', str(bundle)], check=True, timeout=30)


def ensure_launcher(root=ROOT):
    root = Path(root).resolve()
    bundle = root / (NAME + '.app')
    icon = microphone_icns((root / 'resources/whisper.ico').read_bytes())
    metadata = _metadata(icon, python_library())
    if bundle.exists() or bundle.is_symlink():
        if not _owned_info(bundle):
            raise OSError(f'同名の別のアプリがあるため変更しませんでした。\n{bundle}')
        if _current(bundle, metadata, icon):
            return bundle

    # Build and verify completely before replacing a launcher pinned in the Dock.
    with tempfile.TemporaryDirectory(prefix='.whisper-build-', dir=root) as temp:
        stage = Path(temp) / bundle.name
        _build(stage, metadata, icon)
        previous = Path(temp) / 'previous.app'
        if bundle.exists() or bundle.is_symlink():
            if not _owned_info(bundle):
                raise OSError('同名の別のアプリがあるため変更しませんでした。')
            bundle.rename(previous)
        try:
            stage.rename(bundle)
        except OSError:
            if previous.exists():
                previous.rename(bundle)
            raise
    return bundle


def install_if_possible(root=ROOT):
    """A compiler or filesystem problem must leave the terminal route usable."""
    try:
        return ensure_launcher(root)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f'Dock用アプリを準備できませんでした。start.command で起動できます。\n{exc}', file=sys.stderr)
        return None


def register_shortcut(root, kind, install, *, force=False):
    """Track Dock and Desktop separately, including upgrades from Dock-only builds."""
    from app_update import atomic_json, inside, installed_sha, updates_dir
    if (sys.platform != 'darwin' or '--smoke-test' in sys.argv
            or os.environ.get('WHISPER_SKIP_' + kind.upper()) == '1' or os.getuid() == 0):
        return False
    root = Path(root).resolve()
    if (updates_dir(root) / 'pending.json').exists():
        return False
    marker = inside(root, f'.cache/mac-{kind}-{os.getuid()}.json')
    bundle = root / (NAME + '.app')
    key = {'bundle': str(bundle), 'revision': installed_sha(root)}
    if not force and marker.is_file():
        try:
            if json.loads(marker.read_text('utf-8')) == key:
                return True
        except ValueError:
            pass
    if not _owned_info(bundle):
        return False
    install(bundle)
    atomic_json(marker, key)
    return True


def ensure_shortcuts(root, *, force=False):
    from whisper_local.setup.mac_dock import ensure_dock
    from whisper_local.setup.mac_desktop import ensure_desktop
    ensure_dock(root, force=force)
    ensure_desktop(root, force=force)


def enter_bundle(root=ROOT):
    """Older updaters and restore helpers restart app.py directly."""
    bundle = Path(root) / (NAME + '.app')
    try:
        icon = microphone_icns((Path(root) / 'resources/whisper.ico').read_bytes())
        if _current(bundle, _metadata(icon, python_library()), icon):
            binary = str(bundle / EXECUTABLE)
            os.execv(binary, [binary, '--prepared'])
    except (OSError, ValueError) as exc:
        print(f'Dock用アプリを起動できません。通常の起動を続けます。\n{exc}', file=sys.stderr)
