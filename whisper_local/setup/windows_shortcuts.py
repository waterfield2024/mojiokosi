"""Create local Windows launchers after setup. Never ship machine-specific .lnk files."""
from __future__ import annotations

import ctypes
import hashlib
import os
from pathlib import Path
import subprocess

FOLDER_LINK = 'start（Whisper）.lnk'
DESKTOP_LINK = 'Whisper文字起こし.lnk'


def desktop_folder():
    # CSIDL_DESKTOPDIRECTORY follows the current user's redirected desktop (e.g. OneDrive).
    folder = ctypes.create_unicode_buffer(260)
    if ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, folder) or not folder.value:
        raise OSError('デスクトップの保存先を確認できません。')
    return Path(folder.value)


# Use Windows' own shortcut writer, without installing anything in the base Python.
# Pass paths as data, never as PowerShell code or command-line fragments.
_WRITE_LINKS = r"""
$ErrorActionPreference = 'Stop'
$root = $env:WHISPER_LINK_ROOT
$target = Join-Path $root 'start.cmd'
$icon = (Join-Path $root 'resources\whisper.ico') + ',0'
$description = 'Whisper文字起こしを起動'
$shell = New-Object -ComObject WScript.Shell

function Set-WhisperLauncher([string] $path, [bool] $inFolder) {
    $legacy = $false
    $exists = Test-Path -LiteralPath $path
    if ($exists) {
        $item = Get-Item -LiteralPath $path -Force
        if ($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            return 'occupied'
        }
    }
    $link = $shell.CreateShortcut($path)
    if ($exists) {
        $same = $link.TargetPath -eq $target -and !$link.Arguments
        $legacy = $link.TargetPath -eq (Join-Path $root '.venv\Scripts\pythonw.exe') -and
                  $link.Arguments -eq ('-X utf8 "' + (Join-Path $root 'app.py') + '"')
        # Only relocate a copied launcher carrying our description and original layout.
        $managed = $link.Description -eq $description -and !$link.Arguments -and
                   $link.WorkingDirectory -and
                   $link.TargetPath -eq ($link.WorkingDirectory.TrimEnd('\') + '\start.cmd')
        if (!$same -and !$legacy -and !($managed -and ($inFolder -or !(Test-Path -LiteralPath $link.TargetPath)))) {
            return 'occupied'
        }
        if (($same -or $legacy) -and $link.IconLocation -eq $icon -and $link.WorkingDirectory -eq $root) {
            return 'ok'
        }
    }
    if (!$legacy) {
        $link.TargetPath = $target
        $link.Arguments = ''
        $link.Description = $description
    }
    $link.WorkingDirectory = $root
    $link.IconLocation = $icon
    $link.Save()
    return 'ok'
}

foreach ($name in 'WHISPER_FOLDER_LINK', 'WHISPER_DESKTOP_LINK') {
    $path = [Environment]::GetEnvironmentVariable($name)
    if (!$path) { 'missing'; continue }
    try { Set-WhisperLauncher $path ($name -eq 'WHISPER_FOLDER_LINK') }
    catch { 'failed' }
}
"""


def _write_links(root, folder_link, desktop_link):
    powershell = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    env = dict(os.environ, WHISPER_LINK_ROOT=str(root), WHISPER_FOLDER_LINK=str(folder_link),
               WHISPER_DESKTOP_LINK=str(desktop_link) if desktop_link else '')
    result = subprocess.run([str(powershell), '-NoProfile', '-NonInteractive', '-Command', _WRITE_LINKS],
                            env=env, cwd=root, capture_output=True, timeout=15, check=True,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    return result.stdout.decode('ascii', 'replace').splitlines()


def ensure_shortcuts(root, *, force=False):
    """Only provision once per PC, user and location. Explicit setup can restore deleted links."""
    if os.name != 'nt':
        return
    root = Path(root).resolve()
    try:
        try:
            desktop = desktop_folder()
        except OSError:
            desktop = None
        marker = root / '.cache/windows-shortcuts'
        location = (os.environ.get('COMPUTERNAME'), str(root), str(desktop))
        key = hashlib.sha256(repr(location).encode('utf-8')).digest()
        if not force and marker.is_file() and marker.stat().st_size == len(key) and marker.read_bytes() == key:
            return
        if not (root / 'start.cmd').is_file() or not (root / 'resources/whisper.ico').is_file():
            raise OSError('起動ファイルまたはアイコンがありません。')
        folder_link = root / FOLDER_LINK
        desktop_link = desktop / DESKTOP_LINK if desktop else None
        results = _write_links(root, folder_link, desktop_link)
        if len(results) != 2:
            raise OSError('ショートカットの作成結果を確認できません。')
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
    except (OSError, KeyError, subprocess.SubprocessError):
        print('ショートカットを作成できませんでした。start.cmd で起動できます。', flush=True)
