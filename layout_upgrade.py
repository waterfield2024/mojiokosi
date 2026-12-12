"""Continue an explicitly requested legacy update once, after its helper exits.

The original updater validates main with a fixed list of folder names, so it
must finish its own journal before we can install stable with the new updater.
A clone, normal startup check or failed upgrade must not trigger installation.
"""
import json

from app_update import inside, source_matches, updates_dir, valid_sha


def take_update_request(root):
    try:
        folder = updates_dir(root)
        receipt = json.loads(inside(folder, 'installed.json').read_text('utf-8'))
        sha = receipt['sha']
        if not valid_sha(sha) or inside(folder, 'pending.json').exists():
            return False
        for name in ('layout_upgrade.py', 'app_update.py', 'update_ui.py'):
            digest = receipt['files'][name]
            if not valid_sha(digest) or not source_matches(inside(root, name), digest):
                return False
        # Never retry automatically after a network failure or rollback.
        inside(folder, 'continued-' + sha).touch(exist_ok=False)
        return True
    except (KeyError, TypeError, ValueError, OSError):
        return False
