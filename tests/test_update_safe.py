import tempfile
import unittest
import shutil
from pathlib import Path
from unittest.mock import patch

import update_safe
from instance_lock import InstanceLock

SOURCE = Path(__file__).resolve().parents[1]


class SafeUpdateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.source = root / "source"
        self.source.mkdir()
        for rel in update_safe.APP_FILES:
            path = self.source / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(SOURCE / rel, path)
        # Exercise a manifest's dynamic test-file selection, without generating
        # a distribution manifest in the source currently under development.
        (self.source / "tests").mkdir()
        shutil.copyfile(SOURCE / "tests" / "test_update_safe.py", self.source / "tests" / "test_update_safe.py")
        update_safe.generate_manifest(self.source)
        self.target = root / "target"
        self.target.mkdir()
        (self.target / "agent_core.py").write_text("old engine", encoding="utf8")
        (self.target / "config.json").write_text("private", encoding="utf8")
        (self.target / ".venv").mkdir()
        (self.target / "my_project").mkdir()
        (self.target / "my_project" / "app.py").write_text("original", encoding="utf8")
        (self.target / "data").mkdir()
        (self.target / "data" / "db.txt").write_text("data", encoding="utf8")
        self.output = []

    def update(self):
        return update_safe.sync_files(self.source, self.target, stream=self.output.append)

    def test_preserves_user_data_and_second_run(self):
        self.assertEqual(self.update(), 0, self.output)
        self.assertEqual((self.target / "webui" / "index.html").read_bytes(),
                         (self.source / "webui" / "index.html").read_bytes())
        self.assertEqual((self.target / "config.json").read_text(), "private")
        self.assertTrue((self.target / ".venv").is_dir())
        self.assertEqual((self.target / "my_project" / "app.py").read_text(), "original")
        self.assertEqual((self.target / "data" / "db.txt").read_text(), "data")
        self.assertEqual(self.update(), 0, self.output)
        self.assertTrue(any("ALREADY UP TO DATE" in s for s in self.output))

    def test_same_folder_is_allowed(self):
        self.assertEqual(update_safe.sync_files(self.source, self.source, stream=self.output.append), 0)
        self.assertTrue(any("ALREADY IN PLACE" in s for s in self.output))

    def test_copy_error_rolls_back(self):
        real_copy = update_safe._atomic_copy
        destination_count = [0]
        def fail_copy(src, dst, expected):
            if self.target in dst.parents and update_safe.TXN not in dst.parts:
                destination_count[0] += 1
                if destination_count[0] == 2:
                    raise PermissionError("simulated locked file")
            return real_copy(src, dst, expected)
        with patch.object(update_safe, "_atomic_copy", side_effect=fail_copy):
            self.assertEqual(self.update(), 5, self.output)
        self.assertEqual((self.target / "agent_core.py").read_text(), "old engine")
        self.assertFalse((self.target / update_safe.TXN).exists())
        self.assertTrue(any("PermissionError" in s for s in self.output))

    def test_keyboard_interrupt_recovered(self):
        real_copy = update_safe._atomic_copy
        changed = []
        def interrupted(src, dst, expected):
            if self.target in dst.parents and update_safe.TXN not in dst.parts:
                if changed:
                    raise KeyboardInterrupt
                changed.append(dst)
            return real_copy(src, dst, expected)
        with patch.object(update_safe, "_atomic_copy", side_effect=interrupted):
            with self.assertRaises(KeyboardInterrupt):
                self.update()
        self.assertTrue((self.target / update_safe.TXN / "journal.json").is_file())
        self.assertTrue(changed[0].is_file())
        with InstanceLock(self.target / update_safe.LOCK):
            update_safe.recover_transaction(self.target, self.output.append)
        self.assertFalse((self.target / update_safe.TXN).exists())
        self.assertEqual((self.target / "agent_core.py").read_text(), "old engine")
        self.assertFalse(changed[0].exists())
        self.assertEqual(self.update(), 0, self.output)

    def test_linked_parent_refused(self):
        outside = self.target.parent / "outside"
        outside.mkdir()
        file = outside / "index.html"
        file.write_text("untouched", encoding="utf8")
        try:
            (self.target / "webui").symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("symlinks unavailable on this Windows host")
        self.assertNotEqual(self.update(), 0)
        self.assertEqual(file.read_text(), "untouched")

    def test_corrupted_release_refused_before_changes(self):
        (self.source / "agent_core.py").write_text("tampered", encoding="utf8")
        self.assertNotEqual(self.update(), 0)
        self.assertEqual((self.target / "agent_core.py").read_text(), "old engine")
        self.assertFalse((self.target / update_safe.TXN).exists())

    def test_running_app_lock_refused(self):
        with InstanceLock(self.target / update_safe.LOCK):
            self.assertNotEqual(self.update(), 0)
        self.assertEqual((self.target / "agent_core.py").read_text(), "old engine")

    def test_committed_backup_rollback(self):
        self.assertEqual(self.update(), 0, self.output)
        backup = next((self.target / update_safe.BACKUPS).iterdir())
        with InstanceLock(self.target / update_safe.LOCK):
            update_safe.rollback_backup(self.target, backup.name, self.output.append)
        self.assertEqual((self.target / "agent_core.py").read_text(), "old engine")
        self.assertFalse((self.target / update_safe.MANIFEST).exists())
        self.assertEqual((self.target / "config.json").read_text(), "private")
        self.assertFalse((self.target / update_safe.TXN).exists())


if __name__ == "__main__":
    unittest.main()
