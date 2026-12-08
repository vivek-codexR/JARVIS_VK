import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta

# Make the repository root importable when tests are run with unittest discover.
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from jarvis_core import JarvisCore


class JarvisCoreBaselineTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.data_file = os.path.join(self.temp_dir.name, "vyra_test_data.json")
        self.core = JarvisCore(self.data_file)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_normalize_command_removes_wake_word_and_filler(self):
        self.assertEqual(
            JarvisCore.normalize_command("Hey VYRa, show my tasks please"),
            "show my tasks",
        )

    def test_add_task_persists_across_reload(self):
        response = self.core.add_task("Finish Python project")
        self.assertIn("Task added", response)

        reloaded = JarvisCore(self.data_file)
        self.assertEqual(reloaded.data["tasks"][0]["task"], "Finish Python project")
        self.assertFalse(reloaded.data["tasks"][0]["completed"])

    def test_complete_and_delete_task(self):
        self.core.add_task("Revise software engineering")
        complete_response = self.core.complete_task(1)
        self.assertIn("Task completed", complete_response)
        self.assertTrue(self.core.data["tasks"][0]["completed"])

        delete_response = self.core.delete_task(1)
        self.assertIn("Task deleted", delete_response)
        self.assertEqual(self.core.data["tasks"], [])

    def test_reminder_is_saved_and_listed(self):
        due_at = datetime(2026, 12, 9, 14, 0, 0)
        response = self.core.add_reminder("Go for a ride", due_at)

        self.assertIn("Reminder set", response)
        self.assertIn("Go for a ride", self.core.show_reminders())
        self.assertEqual(len(JarvisCore(self.data_file).data["reminders"]), 1)

    def test_only_due_reminders_are_returned_once(self):
        now = datetime(2026, 12, 9, 12, 0, 0)
        self.core.add_reminder("Past reminder", now - timedelta(minutes=1))
        self.core.add_reminder("Future reminder", now + timedelta(hours=1))

        due = self.core.get_due_reminders(now=now)
        self.assertEqual(due, ["Past reminder"])

        # A delivered reminder must not be returned again.
        self.assertEqual(self.core.get_due_reminders(now=now), [])
        pending = self.core.show_reminders()
        self.assertIn("Future reminder", pending)
        self.assertNotIn("Past reminder", pending)


if __name__ == "__main__":
    unittest.main(verbosity=2)
