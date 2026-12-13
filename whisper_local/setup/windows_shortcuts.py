"""Create local Windows launchers after setup. Never ship machine-specific .lnk files."""
from __future__ import annotations

import ctypes
import hashlib
import os
from pathlib import Path

from whisper_local.setup.windows_shell_link import shell_link
from whisper_local.system.windows_shell import APP_ID, APP_NAME, ICON_PATH, app_launcher

FOLDER_LINK = 'start（Whisper）.lnk'
DESKTOP_LINK = APP_NAME + '.lnk'
DESCRIPTION = 'Whisper文字起こしを起動'


def _user_folder(csidl):
    # Follow redirected folders, including OneDrive. Never use the all-users menu.
    folder = ctypes.create_unicode_buffer(260)
    if ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, folder) or not folder.value:
        raise OSError('ショートカットの保存先を確認できません。')
    return Path(folder.value)


def desktop_folder():
    return _user_folder(0x10)  # CSIDL_DESKTOPDIRECTORY


def programs_folder():
    return _user_folder(0x02)  # CSIDL_PROGRAMS


def _is_launcher(directory, target, arguments):
    # Recognize previous start.cmd shortcuts and both Windows Python launchers.
    if target == directory / 'start.cmd':
        return not arguments
    scripts = directory / '.venv/Scripts'
    return (target in (scripts / 'pythonw.exe', scripts / 'python.exe')
            and arguments.casefold() == f'-X utf8 "{directory / "app.py"}"'.casefold())


def _write_link(root, path, launcher, *, in_folder):
    if path is None:
        return 'failed'
    target, arguments = launcher
    icon = root / ICON_PATH
    try:
        if path.is_symlink() or path.is_junction():
            return 'occupied'
        with shell_link() as link:
            if path.exists():
                if not path.is_file():
                    return 'occupied'
                try:
                    link.load(path, writable=True)
                except OSError:
                    return 'occupied'
                old_target = Path(link.target)
                old_dir = Path(link.directory)
                old_args = link.arguments
                if link.app_id not in (None, '', APP_ID):
                    return 'occupied'
                if not _is_launcher(root, old_target, old_args):
                    # Retarget our own copied launcher. A second working installation
                    # keeps its desktop entry, as does any unrelated shortcut.
                    managed = (link.description == DESCRIPTION and old_dir.is_absolute()
                               and _is_launcher(old_dir, old_target, old_args))
                    if not managed or (not in_folder and old_target.exists()):
                        return 'occupied'
                icon_path, index = link.icon
                if (old_target == target and old_args == arguments and old_dir == root
                        and Path(icon_path) == icon and index == 0 and link.app_id == APP_ID):
                    return 'ok'
            link.set_target(target, DESCRIPTION, arguments)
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
        marker = inside(root, '.cache/windows-shortcuts')
        if updated_only and not revision and not marker.is_file():
            return
        try:
            desktop = desktop_folder()
        except OSError:
            desktop = None
        try:
            programs = programs_folder()
        except OSError:
            programs = None
        launcher = app_launcher(root)
        ready = launcher[0].is_file() and (root / 'app.py').is_file()
        if not ready:
            # Keep a path to setup when the portable Python installation needs repair.
            launcher = (root / 'start.cmd', '')
        # Migrate the old two-shortcut marker once, even after a source-only update.
        location = (os.environ.get('COMPUTERNAME'), str(root), str(desktop),
                    str(programs), str(launcher[0]), revision)
        key = hashlib.sha256(repr(location).encode('utf-8')).digest()
        if not force and marker.is_file() and marker.stat().st_size == len(key) and marker.read_bytes() == key:
            return
        if not (root / 'start.cmd').is_file() or not (root / ICON_PATH).is_file():
            raise OSError('起動ファイルまたはアイコンがありません。')
        links = [(FOLDER_LINK, root / FOLDER_LINK),
                 ('デスクトップの' + DESKTOP_LINK, desktop / DESKTOP_LINK if desktop else None)]
        if ready:
            links.append(('スタートメニューの' + DESKTOP_LINK, programs / DESKTOP_LINK if programs else None))
        results = []
        for name, path in links:
            status = _write_link(root, path, launcher, in_folder=path == root / FOLDER_LINK)
            results.append(status)
            if status == 'occupied':
                print(f'{name} と同名の別のファイルがあるため、上書きしませんでした。', flush=True)
            elif status != 'ok':
                print(f'{name} を作成できませんでした。start.cmd で起動できます。', flush=True)
        if all(status in ('ok', 'occupied') for status in results):
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_bytes(key)
        if ready and all(status == 'ok' for status in results):
            print('スタートメニューで「Whisper文字起こし」を右クリックするとタスクバーにピン留めできます。', flush=True)
    except (OSError, ValueError):
        print('ショートカットを作成できませんでした。start.cmd で起動できます。', flush=True)
