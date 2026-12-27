from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from tutorcrm import storage
from tutorcrm.desk import Desk, price


class RateTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.d = Desk(self.folder)
        self.d.activate(False)
        self.key = self.d.student("Аня", "Химия", 1500, hourly=True, hue=204)

    def test_per_lesson_rounding_and_fixed_fee(self):
        self.assertEqual([price(1500, n) for n in (15, 45, 60, 90, 120)],
                         [375, 1125, 1500, 2250, 3000])
        self.assertEqual(price(999, 30), 500)
        self.assertEqual(price(1, 15), 1)
        self.d.lesson(self.key, "01.01.2026", "10:00", 90, weeks=2)
        fixed = self.d.student("Вера", "Физика", 1500)
        self.d.lesson(fixed, "01.01.2026", "11:30", 90)
        self.d.lesson(self.key, "02.01.2026", "10:00", 90, 800)
        self.assertEqual([r["fee"] for r in self.d.read()["lessons"]], [2250, 1500, 800, 2250])

    def test_one_edit_preserves_rate_and_series(self):
        self.d.lesson(self.key, "01.01.2026", "10:00", 90, weeks=3)
        snapshot = self.d.read()
        self.d.student("Аня", "Химия", 1800, snapshot["students"][0])
        lesson = snapshot["lessons"][1]
        self.d.edit_lesson(lesson, self.key, "09.01.2026", "11:00", 45, 100, lesson["hourly_rate"])
        saved = self.d.read()["lessons"]
        self.assertEqual(saved[0], snapshot["lessons"][0])
        self.assertEqual(saved[2], snapshot["lessons"][2])
        self.assertEqual((saved[1]["id"], saved[1]["start"], saved[1]["fee"]), (2, 660, 1125))
        with self.assertRaises(storage.Conflict):
            self.d.edit_lesson(lesson, self.key, "09.01.2026", "12:00", 60, 100)
        self.d.lesson(self.key, "19.01.2026", "11:00", 90)
        self.assertEqual(self.d.read()["lessons"][-1]["fee"], 2700)

    def test_stale_editor_cannot_reinstate_hourly_billing(self):
        self.d.lesson(self.key, "01.01.2026", "10:00", 60)
        stale = self.d.read()["lessons"][0]
        other = Desk(self.folder)
        other.edit_lesson(stale, self.key, "01.01.2026", "10:00", 60, 1500)
        with self.assertRaises(storage.Conflict):
            self.d.edit_lesson(stale, self.key, "01.01.2026", "10:00", 90, 2250, 1500)
        current = self.d.read()["lessons"][0]
        self.assertIsNone(current["hourly_rate"])
        self.assertEqual((current["duration"], current["fee"]), (60, 1500))

    def test_edit_preserves_payments_and_conflicts(self):
        self.d.lesson(self.key, "01.01.2026", "10:00", 60)
        self.d.lesson(self.key, "01.01.2026", "11:00", 60)
        self.d.finish(1, "done")
        self.d.pay(1, 1000)
        other = self.d.student("Вера", "Физика", 1500)
        original = self.d.read()["lessons"][0]
        for key, duration, fee in [(other, 60, 1500), (self.key, 61, 1500), (self.key, 60, 900)]:
            with self.assertRaises(storage.Conflict):
                self.d.edit_lesson(original, key, "01.01.2026", "10:00", duration, fee)
        self.assertEqual(self.d.read()["lessons"][0], original)
        self.d.edit_lesson(original, self.key, "01.01.2026", "09:00", 90, 1500, 1500)
        result = self.d.read()["lessons"][0]
        self.assertEqual((result["paid"], result["due"]), (1000, 1250))

    def test_profile_and_rate_backup_legacy_restore(self):
        self.d.lesson(self.key, "01.01.2026", "10:00", 90)
        data = self.d.read()
        backup = self.folder / "current.sqlite3"
        self.d.backup(backup)
        old = self.folder / "old.sqlite3"
        self.d.backup(old)
        with storage.connection(old, write=True) as db:
            db.execute("DROP TABLE payment_requests")
            db.execute("DROP TABLE archived_students")
            db.execute("DROP TABLE lesson_rates")
            db.execute("DROP TABLE student_options")
        self.d.restore(old)
        legacy = self.d.read()
        self.assertEqual(legacy["students"][0]["hourly"], 0)
        self.assertIsNone(legacy["lessons"][0]["hourly_rate"])
        self.assertEqual(legacy["lessons"][0]["fee"], 2250)
        self.d.restore(backup)
        self.assertEqual(Desk(self.folder).read(), data)
