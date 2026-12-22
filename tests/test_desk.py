from datetime import date
from tempfile import TemporaryDirectory
from unittest import TestCase

from tutorcrm import storage
from tutorcrm.desk import Desk, minutes, parse_day


class DesktopTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.desk = Desk(folder.name)

    def test_existing_database_and_mode(self):
        with storage.connection(self.desk.folder / "demo.sqlite3") as db:
            before = storage.snapshot(db)
        self.assertEqual(len(before["students"]), 4)
        self.desk.activate(False)
        self.assertEqual(self.desk.read()["students"], [])
        self.desk.student(" Даша ", "Физика", "1500")
        other = Desk(self.desk.folder)
        self.assertFalse(other.demo)
        self.assertEqual(other.read()["students"][0]["name"], "Даша")
        other.activate(True)
        self.assertEqual(before, other.read())

    def test_payment_and_conflicts(self):
        desk = self.desk
        desk.activate(False)
        key = desk.student("Илья", "Математика", "1200")

        def book(start):
            return desk.lesson(key, "05.01.2027", start, "90", "1500")

        self.assertEqual(book("10:00"), date(2027, 1, 5))
        with self.assertRaises(storage.Conflict):
            book("11:29")
        book("11:30")
        desk.finish(1, "done")
        desk.pay(1, "500")
        with self.assertRaises(storage.Conflict):
            Desk(desk.folder).pay(1, "1001")
        self.assertEqual(desk.read()["lessons"][0]["due"], 1000)
        desk.pay(1, "1000")
        desk.finish(2, "cancelled")
        book("11:30")
        self.assertEqual(sum(x["due"] for x in desk.read()["lessons"]), 0)

    def test_reject_bad_fields(self):
        for arg in ("", "30.02.2027", "01.01.2101"):
            with self.assertRaises(ValueError):
                parse_day(arg)
        for arg in ("24:00", "в полдень", "-1:00", "12:60"):
            with self.assertRaises(ValueError):
                minutes(arg)
        for args in ((" ", "А", 1), ("А", "", 1), ("А", "Б", 0), ("А", "Б", "1.5")):
            with self.assertRaises(ValueError):
                self.desk.student(*args)
        with self.assertRaises(ValueError):
            self.desk.finish(1, "planned")
        with self.assertRaises(ValueError):
            self.desk.pay(1, "-10")

    def test_move_does_not_overwrite(self):
        desk = self.desk
        desk.activate(False)
        key = desk.student("Лев", "Физика", "900")
        desk.lesson(key, "01.02.2027", "10:00", 60, 900)
        desk.lesson(key, "02.02.2027", "10:15", 90, 800)
        original = desk.read()["lessons"][0]
        with self.assertRaises(storage.Conflict):
            desk.move(original, "02.02.2027")
        self.assertEqual(desk.read()["lessons"][0], original)
        desk.move(original, "03.02.2027")
        with self.assertRaises(storage.Conflict):
            desk.move(original, "04.02.2027")
        current = desk.read()["lessons"][-1]
        self.assertEqual(current["day"], "2027-02-03")
        self.assertEqual(current["id"], original["id"])
        desk.finish(current["id"], "done")
        with self.assertRaises(storage.Conflict):
            desk.move(current, "04.02.2027")

    def test_backups_are_isolated_and_never_replace_files(self):
        desk = self.desk
        demo = desk.folder / "demo-copy.sqlite3"
        desk.backup(demo)
        with storage.connection(demo) as db:
            self.assertEqual(storage.snapshot(db), desk.read())
        desk.activate(False)
        desk.student("Ирина", "Алгебра", "900")
        with self.assertRaises(FileExistsError):
            desk.backup(demo)
        with self.assertRaises(FileExistsError):
            desk.backup(desk.path)
        other = desk.folder / "рабочая копия.sqlite3"
        desk.backup(other)
        desk.student("Андрей", "Физика", "1000")
        with storage.connection(other) as db:
            self.assertEqual(len(storage.snapshot(db)["students"]), 1)
        with storage.connection(demo) as db:
            self.assertEqual(len(storage.snapshot(db)["students"]), 4)
