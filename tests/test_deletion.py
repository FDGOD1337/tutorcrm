from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from tutorcrm import storage
from tutorcrm.desk import Desk
from tutorcrm.periods import report


class DeletionTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.d = Desk(self.root)
        self.d.activate(False)
        self.first = self.d.student("Анна", "Химия", 1500, hourly=True)
        self.d.lesson(self.first, "01.01.2026", "10:00", 90, weeks=3)
        self.spare = self.d.student("Яна", "Алгебра", 850, hue=88)

    def test_remove_one_cancelled_entry_and_restore_its_rate(self):
        self.d.finish(2, "cancelled")
        old = self.d.read()
        self.d.delete("lesson", old["lessons"][1])
        self.assertEqual([x["id"] for x in Desk(self.root).read()["lessons"]], [1, 3])
        self.d.undo_delete()
        self.assertEqual(old, self.d.read())
        with self.assertRaises(storage.Conflict):
            self.d.undo_delete()

    def test_block_paid_lesson_and_adjust_receipts(self):
        self.d.finish(1, "done")
        self.d.pay(1, 300, "02.01.2026")
        before = self.d.read()
        with self.assertRaises(storage.Conflict):
            self.d.delete("lesson", before["lessons"][0])
        receipt = self.d.payments(1)[0]
        self.d.remove_payment(receipt)
        self.assertEqual(self.d.read()["lessons"][0]["due"], 2250)
        self.d.undo_delete()
        self.assertEqual(self.d.payments(1)[0], receipt)
        self.d.remove_payment(receipt)
        self.d.delete("lesson", self.d.read()["lessons"][0])
        totals = report(self.d.path, date(2026, 1, 1), "month").totals
        self.assertEqual((totals.done, totals.earned, totals.due, totals.received), (0, 0, 0, 0))

    def test_undo_cannot_overpay_or_credit_someone_else(self):
        self.d.finish(1, "done")
        self.d.pay(1, 500)
        self.d.remove_payment(self.d.payments(1)[0])
        item = self.d.read()["lessons"][0]
        self.d.edit_lesson(item, self.spare, "01.01.2026", "10:00", 90, 1000)
        with self.assertRaises(storage.Conflict):
            self.d.undo_delete()
        self.assertEqual(self.d.payments(1), [])

    def test_occupied_slot_and_reuse(self):
        last = self.d.read()["lessons"][-1]
        self.d.delete("lesson", last)
        self.d.lesson(self.spare, "15.01.2026", "10:00", 45)
        with self.assertRaises(storage.Conflict):
            self.d.undo_delete()
        new = self.d.read()["lessons"][-1]
        self.d.move(new, "16.01.2026")
        restored = self.d.undo_delete()
        self.assertNotEqual(restored, new["id"])
        self.assertEqual(len(self.d.read()["lessons"]), 4)

    def test_student_history_archiving_and_empty_removal(self):
        student, spare = self.d.read()["students"]
        with self.assertRaises(storage.Conflict):
            self.d.delete("student", student)
        self.d.delete("student", spare)
        self.assertEqual(len(self.d.read()["students"]), 1)
        self.d.undo_delete()
        self.assertEqual(self.d.read()["students"][1], spare)
        self.d.set_archived(student, True)
        self.assertTrue(Desk(self.root).read()["students"][0]["archived"])
        self.assertEqual(len(self.d.read()["lessons"]), 3)
        with self.assertRaises(storage.Conflict):
            self.d.lesson(self.first, "03.02.2026", "12:00", 60)
        self.d.set_archived(student, False)
        self.d.lesson(self.first, "03.02.2026", "12:00", 60)

    def test_legacy_archive_and_restore_clear_undo(self):
        copy = self.root / "2.4.0.sqlite3"
        self.d.backup(copy)
        with storage.connection(copy, write=True) as db:
            db.execute("DROP TABLE payment_requests")
            db.execute("DROP TABLE archived_students")
        stale = Desk(self.root)
        self.d.delete("lesson", self.d.read()["lessons"][2])
        with self.assertRaises(storage.Conflict):
            stale.finish(3, "done")
        self.d.restore(copy)
        self.assertIsNone(self.d.last_deleted)
        self.assertEqual(len(self.d.read()["lessons"]), 3)
        self.d.delete("lesson", self.d.read()["lessons"][2])
        self.d.activate(True)
        self.assertIsNone(self.d.last_deleted)

    def test_old_view_cannot_change_reassigned_or_renamed_lesson(self):
        other = Desk(self.root)
        item = self.d.read()["lessons"][0]
        other.edit_lesson(item, self.spare, "01.01.2026", "12:00", 60, 850)
        with self.assertRaises(storage.Conflict):
            self.d.finish(1, "done", original=item)
        other.finish(1, "done")
        item = self.d.read()["lessons"][0]
        other.student("Елена", "Алгебра", 850, other.read()["students"][1])
        with self.assertRaises(storage.Conflict):
            self.d.delete("lesson", item)
        with self.assertRaises(storage.Conflict):
            self.d.pay(1, 850, original=item)
        self.assertEqual(other.read()["lessons"][0]["due"], 850)

    def test_stale_deletion_cannot_remove_changed_lesson(self):
        item = self.d.read()["lessons"][0]
        self.d.move(item, "06.01.2026")
        with self.assertRaises(storage.Conflict):
            self.d.delete("lesson", item)
        self.assertEqual(len(self.d.read()["lessons"]), 3)
