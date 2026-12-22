"""Uploads survive a restart: the copy in the database puts the file back."""

import tempfile
import unittest
from pathlib import Path

from app.store import open_db
from app.uploads import UploadError, UploadStore


class UploadStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db = open_db(str(self.root / "t.db"), "", "")
        self.store = UploadStore(self.db, max_bytes=1000, keep=3)
        self.file = self.root / "attachments" / "note.csv"
        self.file.parent.mkdir(parents=True)
        self.file.write_text("a,b\n1,2\n", encoding="utf-8")

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def test_a_deleted_file_comes_back(self):
        self.assertTrue(self.store.save(self.file, "note.csv", "text/csv")["stored"])
        self.file.unlink()
        self.assertFalse(self.file.exists())
        self.assertTrue(self.store.restore(self.file))
        self.assertEqual(self.file.read_text(encoding="utf-8"), "a,b\n1,2\n")

    def test_restoring_a_file_that_is_still_there_does_nothing(self):
        self.store.save(self.file)
        self.assertFalse(self.store.restore(self.file))

    def test_an_unknown_file_is_not_invented(self):
        self.assertFalse(self.store.restore(self.root / "nope.csv"))

    def test_a_too_big_file_is_refused_with_its_size(self):
        big = self.root / "big.bin"
        big.write_bytes(b"x" * 2000)
        result = self.store.save(big)
        self.assertFalse(result["stored"])
        self.assertIn("2000", result["reason"])

    def test_only_the_last_few_are_kept(self):
        for index in range(5):
            path = self.root / "attachments" / f"f{index}.csv"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"v\n{index}\n", encoding="utf-8")
            self.store.save(path)
        kept = self.store.kept()
        self.assertEqual(len(kept), 3)
        self.assertEqual(kept[0]["name"], "f4.csv", "newest first")

    def test_a_missing_file_cannot_be_saved(self):
        with self.assertRaises(UploadError):
            self.store.save(self.root / "ghost.csv")


if __name__ == "__main__":
    unittest.main()
