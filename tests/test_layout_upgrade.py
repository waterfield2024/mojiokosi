"""Only a user-approved legacy update may continue automatically."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import app_update
from layout_upgrade import take_update_request


class LayoutUpgrade(unittest.TestCase):
    def test_receipt_required_no_pending_and_no_repeat(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertFalse(take_update_request(root))
            files = {}
            for name in ('layout_upgrade.py', 'app_update.py', 'update_ui.py'):
                (root / name).write_bytes(name.encode())
                files[name] = app_update.blob_hash(name.encode())
            folder = app_update.updates_dir(root)
            app_update.atomic_json(folder / 'installed.json', {'sha': 'a' * 40, 'files': files})
            app_update.atomic_json(folder / 'pending.json', {})
            self.assertFalse(take_update_request(root))
            (folder / 'pending.json').unlink()
            (root / 'update_ui.py').write_bytes(b'changed')
            self.assertFalse(take_update_request(root))
            (root / 'update_ui.py').write_bytes(b'update_ui.py')
            self.assertTrue(take_update_request(root))
            self.assertFalse(take_update_request(root))
