"""Create local Windows launchers after setup. Never ship machine-specific .lnk files."""
from __future__ import annotations

import ctypes
import hashlib
import os
from pathlib import Path

from whisper_local.setup.windows_shell_link import shell_link
from whisper_local.system.windows_shell import APP_ID, APP_NAME, ICON_PATH

FOLDER_LINK = 'start（Whisper）.lnk'
DESKTOP_LINK = APP_NAME + '.lnk'
DESCRIPTION = 'Whisper文字起こしを起動'


def desktop_folder():
    # CSIDL_DESKTOPDIRECTORY follows the current user's redirected desktop (e.g. OneDrive).
    folder = ctypes.create_unicode_buffer(260)
    if ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, folder) or not folder.value:
        raise OSError('デスクトップの保存先を確認できません。')
    return Path(folder.value)


def _write_link(root, path, *, in_folder):
    if path is None:
        return 'failed'
    target, icon = root / 'start.cmd', root / ICON_PATH
    try:
        if path.is_symlink() or path.is_junction():
            return 'occupied'
        with shell_link() as link:
            legacy = False
            if path.exists():
                if not path.is_file():
                    return 'occupied'
                try:
                    link.load(path, writable=True)
                except OSError:
                    return 'occupied'
                old_target = Path(link.target)
                old_dir = Path(link.directory)
                app_script = root / 'app.py'
                same = old_target == target and not link.arguments
                legacy = (old_target == root / '.venv/Scripts/pythonw.exe'
                          and link.arguments.casefold() == f'-X utf8 "{app_script}"'.casefold())
                if not same and not legacy:
                    # Retarget our own copied launcher. A second working installation
                    # keeps its desktop entry, as does any unrelated shortcut.
                    managed = (link.description == DESCRIPTION and not link.arguments
                               and old_dir.is_absolute() and old_target == old_dir / 'start.cmd')
                    if not managed or (not in_folder and old_target.exists()):
                        return 'occupied'
                icon_path, index = link.icon
                if ((same or legacy) and old_dir == root and Path(icon_path) == icon
                        and index == 0 and link.app_id == APP_ID):
                    return 'ok'
            if not legacy:
                link.set_target(target, DESCRIPTION)
            link.set_location(root, icon)
            link.app_id = APP_ID
            link.save(path)
        return 'ok'
    except (OSError, ValueError):
        return 'failed'


def ensure_shortcuts(root, *, force=False, updated_only=False):
    """Provision once per installation and successful update, or on explicit setup."""
    if os.name != 'nt':
        return
    from app_update import inside, installed_sha, updates_dir
    try:
        root = Path(root).resolve()
        # Old helpers also run setup --ensure before validation has finished.
        # A failed update must not change shortcuts or consume the previous marker.
        if (updates_dir(root) / 'pending.json').exists():
            return
        revision = installed_sha(root)
        if updated_only and not revision:
            return
        try:
            desktop = desktop_folder()
        except OSError:
            desktop = None
        marker = inside(root, '.cache/windows-shortcuts')
        location = (os.environ.get('COMPUTERNAME'), str(root), str(desktop))
        # Keep existing setup markers valid until an update actually succeeds.
        if revision:
            location += (revision,)
        key = hashlib.sha256(repr(location).encode('utf-8')).digest()
        if not force and marker.is_file() and marker.stat().st_size == len(key) and marker.read_bytes() == key:
            return
        if not (root / 'start.cmd').is_file() or not (root / ICON_PATH).is_file():
            raise OSError('起動ファイルまたはアイコンがありません。')
        folder_link = root / FOLDER_LINK
        desktop_link = desktop / DESKTOP_LINK if desktop else None
        results = [_write_link(root, folder_link, in_folder=True),
                   _write_link(root, desktop_link, in_folder=False)]
        for name, status in zip((FOLDER_LINK, DESKTOP_LINK), results):
            if status == 'occupied':
                print(f'{name} と同名の別のファイルがあるため、上書きしませんでした。', flush=True)
            elif status != 'ok':
                print(f'{name} を作成できませんでした。start.cmd で起動できます。', flush=True)
        if all(status in ('ok', 'occupied') for status in results):
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_bytes(key)
        if results == ['ok', 'ok']:
            print('マイクのアイコンから起動できます。デスクトップの「Whisper文字起こし」またはフォルダー内の「start（Whisper）」を使ってください。', flush=True)
    except (OSError, ValueError):
        print('ショートカットを作成できませんでした。start.cmd で起動できます。', flush=True)
