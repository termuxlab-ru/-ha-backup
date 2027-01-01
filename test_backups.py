import hashlib
import tempfile
import unittest
from pathlib import Path
from check_backups import inventory

class InventoryTests(unittest.TestCase):
    def test_inventory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "backup.tar").write_bytes(b"sample")
            (root / "ignored.txt").write_text("ignored")
            (root / "link.tar").symlink_to(root / "backup.tar")
            result = inventory(root)
            self.assertEqual(result["files"], [{"name": "backup.tar", "size": 6, "sha256": hashlib.sha256(b"sample").hexdigest()}])
            self.assertGreater(result["free_bytes"], 0)

if __name__ == "__main__":
    unittest.main()
