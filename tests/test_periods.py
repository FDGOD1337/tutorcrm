from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from openpyxl import load_workbook
from tutorcrm import storage
from tutorcrm.desk import Desk
from tutorcrm.periods import bounds, report, Totals
from tutorcrm.workbook import export


class PeriodTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.desk = Desk(folder.name)
        self.desk.activate(False)
        self.one = self.desk.student("Аня", "Физика", 1500)
        self.two = self.desk.student("Лена", "Алгебра", 1000)

    def month(self, day=date(2024, 1, 15), key=None):
        return report(self.desk.path, day, "month", key, today=date(2024, 1, 15))

    def test_cancelled_lesson_and_late_payment_in_excel(self):
        self.desk.lesson(self.one, "28.12.2023", "15:00", 60, 1500, weeks=3)
        self.desk.finish(1, "done")
        self.desk.pay(1, 500, "28.12.2023")
        self.assertEqual(self.month(date(2023, 12, 28)).totals.due, 1000)

        self.desk.pay(1, 1000, "02.01.2024")
        self.desk.finish(2, "cancelled")
        december = self.month(date(2023, 12, 28))
        self.assertEqual(december.totals, Totals(done=1, minutes=60, earned=1500, received=500))

        day = date(2024, 1, 2)
        january = report(self.desk.path, day, "month", today=day)
        self.assertEqual(
            january.totals,
            Totals(received=1000, planned=1, upcoming_minutes=60, expected=1500, cancelled=1),
        )
        target = self.desk.folder / "january.xlsx"
        export(january, target)
        book = load_workbook(target)
        self.addCleanup(book.close)
        totals = list(book["По ученикам"].values)[-1]
        self.assertEqual(totals[3:6], (0, 1000, 0))
        self.assertEqual(totals[9:11], (1500, 1))
        payment = book["Поступления"][4]
        self.assertEqual(payment[1].value.date(), day)
        self.assertEqual(payment[2].value, 1000)
        self.assertEqual(payment[3].value.date(), date(2023, 12, 28))

    def test_calendar(self):
        self.assertEqual(bounds(date(2025, 1, 1), "week"), (date(2024, 12, 30), date(2025, 1, 5)))
        self.assertEqual(bounds(date(2024, 2, 29), "month"), (date(2024, 2, 1), date(2024, 2, 29)))
        self.assertEqual(bounds(date(2025, 2, 1), "month")[-1], date(2025, 2, 28))
        self.assertEqual(bounds(date(2024, 5, 31), "year"), (date(2024, 1, 1), date(2024, 12, 31)))
        with self.assertRaises(ValueError):
            bounds(date.today(), "bad")

    def test_split_receipts_previous_month_and_filter(self):
        self.desk.lesson(self.one, "31.12.2023", "20:00", 90, 1500)
        self.desk.finish(1, "done")
        self.desk.pay(1, 400, "31.12.2023")
        self.desk.pay(1, 600, "01.01.2024")
        self.desk.pay(1, 100, "31.01.2024")
        self.desk.lesson(self.two, "01.01.2024", "15:00", 60, 1000)
        self.desk.finish(2, "done")
        self.desk.pay(2, 1000, "02.02.2024")
        december = self.month(date(2023, 12, 10))
        self.assertEqual(
            december.totals, Totals(done=1, minutes=90, earned=1500, received=400, due=400)
        )
        self.assertEqual(self.month().totals, Totals(done=1, minutes=60, earned=1000, received=700))
        self.assertEqual(self.month(key=self.one).totals, Totals(received=700))
        self.assertEqual(len(self.month(key=self.one).payments), 2)
        self.assertEqual(self.month(key=self.two).totals.received, 0)
        self.assertEqual(self.month(date(2024, 2, 28)).totals, Totals(received=1000))
        self.assertEqual(report(self.desk.path, date(2024, 1, 3), "week").totals.received, 600)
        self.assertEqual(report(self.desk.path, date(2024, 1, 3), "year").totals.received, 1700)

    def test_legacy_utc_timestamp_and_upgrade(self):
        self.desk.lesson(self.one, "31.12.2023", "15:00", 60, 1500)
        self.desk.finish(1, "done")
        # Use local midnight in any time zone, including UTC and negative offsets.
        utc = datetime(2024, 1, 1, 0, 3).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        with storage.connection(self.desk.path, write=True) as db:
            db.execute("DROP TABLE payment_dates")
            db.execute("INSERT INTO payments(lesson_id,amount,created_at) VALUES(1,500,?)", (utc,))
        before = self.desk.read()
        other = Desk(self.desk.folder)
        self.assertEqual(other.read(), before)
        self.assertEqual(self.month().totals.received, 500)
        self.assertEqual(self.month().payments[0]["received"], "2024-01-01")
        self.assertEqual(self.month(date(2023, 12, 1)).totals.received, 0)

    def test_invalid_payment_is_atomic(self):
        self.desk.lesson(self.one, "15.01.2024", "15:00", 60, 1500)
        self.desk.finish(1, "done")
        future = (date.today() + timedelta(days=1)).strftime("%d.%m.%Y")
        for amount, day in [(400, future), (1600, "15.01.2024"), (500, "30.02.2024")]:
            with self.assertRaises(ValueError):
                self.desk.pay(1, amount, day)
        self.assertEqual(self.month().totals.due, 1500)
        with storage.connection(self.desk.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM payment_dates").fetchone()[0], 0)

    def test_weekly_conflict_rolls_back_and_validates_limits(self):
        self.desk.lesson(self.two, "15.01.2024", "15:59", 60, 1200)
        with self.assertRaisesRegex(storage.Conflict, "15.01.2024"):
            self.desk.lesson(self.one, "01.01.2024", "15:00", 60, 1000, 5)
        self.assertEqual(len(self.desk.read()["lessons"]), 1)
        for count in ["0", "1.5", "53", None]:
            with self.assertRaises(ValueError):
                self.desk.lesson(self.one, "01.01.2024", "09:00", 60, 1000, count)
        with self.assertRaises(ValueError):
            self.desk.lesson(self.one, "31.12.2100", "09:00", 60, 1000, 2)

    def test_forecast_omits_past_unmarked_and_cancellations(self):
        self.desk.lesson(self.one, "01.01.2024", "15:00", 90, 1500, 5)
        self.desk.finish(1, "done")
        self.desk.pay(1, 800, "02.01.2024")
        self.desk.finish(4, "cancelled")
        t = self.month().totals
        self.assertEqual(t, Totals(1, 90, 1500, 800, 700, 2, 180, 3000, 1, 1))
        self.assertEqual(t.forecast, 4500)
        self.desk.move(self.month().lessons[-1], "05.02.2024")
        self.assertEqual(self.month().totals.forecast, 3000)
        self.assertEqual(self.month(date(2024, 2, 1)).totals.forecast, 1500)
        self.assertEqual(len(self.desk.read()["lessons"]), 5)

    def test_xlsx_snapshot_and_untrusted_text(self):
        key = self.desk.student("=2+2", "=1+1", 1700)
        self.desk.lesson(key, "02.01.2024", "14:00", 90, 1700)
        self.desk.lesson(self.two, "03.01.2024", "14:00", 60, 1000)
        self.desk.finish(1, "done")
        self.desk.pay(1, 700, "03.01.2024")
        dest = self.desk.folder / "Отчёт.xlsx"
        data = self.month(key=key)
        export(data, dest)
        before = dest.read_bytes()
        with self.assertRaises(FileExistsError):
            export(self.month(), dest)
        self.assertEqual(dest.read_bytes(), before)
        book = load_workbook(dest)
        self.addCleanup(book.close)
        self.assertEqual(book.sheetnames, ["По ученикам", "Занятия", "Поступления"])
        self.assertEqual(book.worksheets[0]["A4"].value, "=2+2")
        for sheet in book:
            for row in sheet:
                self.assertFalse(any(c.data_type == "f" for c in row))
        self.assertEqual(book.worksheets[0]["C5"].value, timedelta(minutes=90))
        self.assertEqual(book.worksheets[0]["F5"].value, 1000)
        self.assertEqual(book.worksheets[1].max_row, 4)
        self.assertEqual(book.worksheets[2]["C4"].value, 700)

    def test_previous_month_blank_and_bases_isolated(self):
        self.assertEqual(self.month().totals, Totals())
        self.assertEqual(report(self.desk.path, date.today(), "week").people, [])
        self.desk.activate(True)
        self.assertTrue(report(self.desk.path, date.today(), "week").people)
        self.desk.activate(False)
        self.assertFalse(report(self.desk.path, date.today(), "week").people)
