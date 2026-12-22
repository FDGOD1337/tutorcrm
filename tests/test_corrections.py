from datetime import date, timedelta
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase

from tutorcrm.desk import Desk
from tutorcrm.periods import report
from tutorcrm.storage import Conflict, connection


class Corrections(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.d = Desk(self.folder)
        self.d.activate(False)
        self.key = self.d.student("Яна", "Физика", 1500)
        self.d.lesson(self.key, "31.12.2024", "10:00", 45, 1500, 2)
        self.d.finish(1, "done")
        self.d.pay(1, 600, "31.12.2024")
        self.copy = self.folder / "копия.sqlite3"

    def test_receipt_correction_and_historical_rate(self):
        original = self.d.read()["students"][0]
        self.d.student("Яна К.", "Физика", 1800, original)
        with self.assertRaises(Conflict):
            self.d.student("Яна К.", "Химия", 800, original)
        self.assertEqual(self.d.read()["lessons"][0]["due"], 900)
        row = self.d.payments(1)[0]
        self.d.correct_payment(row, 700, "01.01.2025")
        with self.assertRaises(Conflict):
            self.d.remove_payment(row)
        dec = report(self.d.path, date(2024, 12, 1), "month")
        jan = report(self.d.path, date(2025, 1, 1), "month")
        self.assertEqual((dec.totals.received, dec.totals.earned, dec.totals.due), (0, 1500, 800))
        self.assertEqual(jan.totals.received, 700)
        saved = Desk(self.folder).read()
        self.assertEqual(saved["students"][0]["fee"], 1800)
        self.assertEqual(saved["lessons"][1]["fee"], 1500)

    def test_amount_limit_and_reopen(self):
        self.d.pay(1, 900, "31.12.2024")
        payment = self.d.payments(1)[0]
        for amount in (0, 901):
            with self.assertRaises(ValueError):
                self.d.correct_payment(payment, amount, "31.12.2024")
        future = (date.today() + timedelta(days=1)).strftime("%d.%m.%Y")
        with self.assertRaises(ValueError):
            self.d.correct_payment(payment, 800, future)
        with self.assertRaises(Conflict):
            self.d.reopen(self.d.read()["lessons"][0])
        for row in self.d.payments(1):
            self.d.remove_payment(row)
        self.d.reopen(self.d.read()["lessons"][0])
        with connection(self.d.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM payment_dates").fetchone()[0], 0)
        self.assertEqual(self.d.read()["lessons"][0]["status"], "planned")

    def test_reschedule_and_reopen_conflicts(self):
        lesson = self.d.read()["lessons"][1]
        with self.assertRaises(Conflict):
            self.d.move(lesson, "31.12.2024", "10:44")
        with self.assertRaises(Conflict):
            self.d.move(lesson, "31.12.2024", "23:59")
        self.d.move(lesson, "31.12.2024", "10:45")
        with self.assertRaises(Conflict):
            self.d.move(lesson, "01.01.2025")
        self.d.finish(2, "cancelled")
        cancelled = self.d.read()["lessons"][1]
        self.d.lesson(self.key, "31.12.2024", "10:45", 45, 1500)
        with self.assertRaises(Conflict):
            self.d.reopen(cancelled)

    def test_restore_to_new_computer_and_undo(self):
        self.d.backup(self.copy)
        other = Desk(self.folder / "ПК 2")
        with self.assertRaises(ValueError):
            other.restore(self.copy)
        other.activate(False)
        other.student("Лев", "Биология", 1200)
        old = other.read()
        previous = other.restore(self.copy)
        self.assertEqual(Desk(other.folder).read(), self.d.read())
        self.assertEqual(other.payments(1), self.d.payments(1))
        other.restore(previous)
        self.assertEqual(other.read(), old)

    def test_other_window_cannot_pay_after_ids_reused(self):
        stale = Desk(self.folder)
        other = Desk(self.folder / "other")
        other.activate(False)
        key = other.student("Саша", "Алгебра", 1500)
        other.lesson(key, "31.12.2024", "10:00", 45, 1500)
        other.finish(1, "done")
        other.pay(1, 600)
        other.backup(self.copy)
        self.d.restore(self.copy)
        with self.assertRaises(Conflict):
            stale.pay(1, 100)
        with self.assertRaises(Conflict):
            stale.restore(self.copy)
        self.assertEqual(self.d.read()["lessons"][0]["paid"], 600)
        self.d.pay(1, 100)
        self.assertEqual(Desk(self.folder).read()["lessons"][0]["paid"], 700)

    def test_future_payment_rejected_during_restore(self):
        self.d.backup(self.copy)
        with connection(self.copy, write=True) as db:
            db.execute("UPDATE payment_dates SET paid_on='2099-01-01'")
        with self.assertRaisesRegex(ValueError, "будущей"):
            self.d.restore(self.copy)
        self.assertEqual(self.d.payments(1)[0]["paid_on"], "2024-12-31")

    def test_invalid_files_leave_original_untouched(self):
        old = self.d.read()
        wrong = self.folder / "wrong.sqlite3"
        wrong.write_bytes(b"broken")
        for path in (wrong, self.d.path, self.folder / "demo.sqlite3"):
            with self.assertRaises((ValueError, sqlite3.Error)):
                self.d.restore(path)
        self.d.backup(self.copy)
        with connection(self.copy, write=True) as db:
            db.execute("UPDATE payments SET amount=3000")
        with self.assertRaises(ValueError):
            self.d.restore(self.copy)
        self.assertEqual(Desk(self.folder).read(), old)
        self.assertEqual(self.d.payments(1)[0]["amount"], 600)
