"""Create a Finder alias to the existing microphone app, never a second app."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from whisper_local.paths import ROOT
from whisper_local.setup.mac_launcher import NAME, register_shortcut


def _write_alias(bundle, destination):
    from Foundation import NSURL, NSURLBookmarkCreationSuitableForBookmarkFile

    target = NSURL.fileURLWithPath_isDirectory_(str(bundle), True)
    data, error = target.bookmarkDataWithOptions_includingResourceValuesForKeys_relativeToURL_error_(
        NSURLBookmarkCreationSuitableForBookmarkFile, None, None, None)
    if data is None:
        raise OSError(str(error))
    url = NSURL.fileURLWithPath_isDirectory_(str(destination), False)
    written, error = NSURL.writeBookmarkData_toURL_options_error_(data, url, 0, None)
    if not written:
        raise OSError(str(error))


def _existing_item(desktop):
    for name in (NAME, NAME + '.app', NAME + '.alias'):
        path = desktop / name
        if os.path.lexists(path):
            return path
    return None


def points_to_launcher(bundle, desktop):
    """Check an existing Finder alias without opening it or mounting a volume."""
    from Foundation import NSURL, NSURLBookmarkResolutionWithoutMounting, NSURLBookmarkResolutionWithoutUI

    item = _existing_item(desktop)
    if item is None:
        return False
    url = NSURL.fileURLWithPath_(str(item))
    target, _ = NSURL.URLByResolvingAliasFileAtURL_options_error_(
        url, NSURLBookmarkResolutionWithoutUI | NSURLBookmarkResolutionWithoutMounting, None)
    try:
        return bool(target and target.isFileURL() and Path(target.path()).samefile(bundle))
    except OSError:
        return False


def create_alias(bundle, desktop):
    """Keep existing aliases, similarly named files and even broken links intact."""
    if _existing_item(desktop) is not None:
        return False
    from Foundation import NSFileManager

    # The bookmark writer can replace files. Stage privately on the same volume,
    # then use a move that fails if another file appeared in the meantime.
    with tempfile.TemporaryDirectory(dir=desktop, prefix='.whisper-alias-') as temp:
        staged = Path(temp) / NAME
        _write_alias(bundle, staged)
        moved, error = NSFileManager.defaultManager().moveItemAtPath_toPath_error_(
            str(staged), str(desktop / NAME), None)
        if not moved:
            raise OSError(str(error))
    return True


def _install(bundle):
    # setup.command runs in Homebrew Python. Cocoa is installed in the app's
    # own environment. Only start the helper when a registration is due.
    python = bundle.parent / '.venv-macos/bin/python'
    subprocess.run([str(python), '-X', 'utf8', '-m', 'whisper_local.setup.mac_desktop'],
                   cwd=bundle.parent, check=True, timeout=90)


def ensure_desktop(root, *, force=False):
    try:
        return register_shortcut(root, 'desktop', _install, force=force)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f'デスクトップにショートカットを作成できませんでした。アプリの起動は続けられます。\n{exc}',
              file=sys.stderr)
        return False


def desktop_directory():
    from Foundation import NSDesktopDirectory, NSFileManager, NSUserDomainMask

    locations = NSFileManager.defaultManager().URLsForDirectory_inDomains_(
        NSDesktopDirectory, NSUserDomainMask)
    if not locations:
        raise OSError('デスクトップが見つかりません。')
    return Path(locations[0].path())


if __name__ == '__main__':
    try:
        create_alias(ROOT / (NAME + '.app'), desktop_directory())
    except OSError as exc:
        raise SystemExit(str(exc))
