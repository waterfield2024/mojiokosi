"""Pin the verified Mac launcher once per setup or successful in-app update."""
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import unicodedata
from urllib.parse import unquote, urlsplit
from xml.parsers.expat import ExpatError

from app_update import atomic_json, inside, installed_sha, updates_dir
from whisper_local.setup.mac_launcher import BUNDLE_ID, NAME, _owned_info

DOMAIN = 'com.apple.dock'
DEFAULTS = '/usr/bin/defaults'


def _has_launcher(tiles, bundle):
    target = unicodedata.normalize('NFC', str(bundle))
    for tile in tiles:
        data = tile.get('tile-data', {})
        if not isinstance(data, dict):
            continue
        if data.get('bundle-identifier') == BUNDLE_ID:
            return True
        file_data = data.get('file-data')
        if not isinstance(file_data, dict):
            continue
        path = file_data.get('_CFURLString')
        if not isinstance(path, str):
            continue
        if path.startswith('file:'):
            path = unquote(urlsplit(path).path)
        if unicodedata.normalize('NFC', path.rstrip('/')) == target:
            return True
    return False


def _read_dock(domain):
    result = subprocess.run([DEFAULTS, 'export', domain, '-'], capture_output=True,
                            check=True, timeout=5)
    settings = plistlib.loads(result.stdout)
    tiles = settings.get('persistent-apps') if isinstance(settings, dict) else None
    if not isinstance(tiles, list) or not all(isinstance(tile, dict) for tile in tiles):
        raise ValueError('Dockのアプリ一覧を読み取れません。')
    return settings


def _append_if_missing(bundle, domain=DOMAIN):
    settings = _read_dock(domain)
    if _has_launcher(settings['persistent-apps'], bundle):
        return False
    if settings.get('contents-immutable'):
        raise ValueError('Dockの変更が制限されています。')
    tile = {'tile-type': 'file-tile', 'tile-data': {
        'bundle-identifier': BUNDLE_ID, 'file-label': NAME, 'file-type': 41,
        'file-data': {'_CFURLString': str(bundle), '_CFURLStringType': 0},
    }}
    # Append one dictionary. Never overwrite other Dock preferences or replay
    # a stale copy of the user's entire list. plistlib escapes XML in the path.
    xml = plistlib.dumps(tile).decode('utf-8')
    entry = xml[xml.index('<dict>'):xml.rindex('</dict>') + len('</dict>')]
    subprocess.run([DEFAULTS, 'write', domain, 'persistent-apps', '-array-add', entry],
                   capture_output=True, check=True, timeout=5)
    if not _has_launcher(_read_dock(domain)['persistent-apps'], bundle):
        raise OSError('Dockへの追加を確認できませんでした。')
    return True


def _refresh_dock():
    import pwd
    user = pwd.getpwuid(os.getuid()).pw_name
    subprocess.run(['/usr/bin/killall', '-u', user, 'Dock'], capture_output=True,
                   check=True, timeout=5)


def ensure_dock(root, *, force=False):
    """Normal launches respect removal. Older update helpers restart app.py directly."""
    if (sys.platform != 'darwin' or '--smoke-test' in sys.argv
            or os.environ.get('WHISPER_SKIP_DOCK') == '1' or os.getuid() == 0):
        return False
    try:
        root = Path(root).resolve()
        if (updates_dir(root) / 'pending.json').exists():
            return False
        marker = inside(root, f'.cache/mac-dock-{os.getuid()}.json')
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
        added = _append_if_missing(bundle)
        if added:
            try:
                _refresh_dock()
            except (OSError, KeyError, subprocess.SubprocessError):
                print('Dockに追加しました。表示されない場合はMacにログインし直してください。', file=sys.stderr)
        atomic_json(marker, key)
        return True
    except (OSError, ValueError, plistlib.InvalidFileException, ExpatError, subprocess.SubprocessError) as exc:
        print(f'マイクの自動追加ができませんでした。画面下の「Dockに追加…」から再試行できます。\n{exc}',
              file=sys.stderr)
        return False
