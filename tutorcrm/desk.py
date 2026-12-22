"""Local operations used by the desktop application. No HTTP or event loop."""

from datetime import date, datetime, timedelta
from pathlib import Path

from . import storage


def number(value, label, low=1, high=1_000_000):
    text = str(value).strip()
    if not text.isdecimal() or len(text) > 10 or not low <= int(text) <= high:
        raise ValueError(f"{label} — укажите целое число от {low} до {high}.")
    return int(text)


def parse_day(text):
    try:
        day = datetime.strptime(text.strip(), "%d.%m.%Y").date()
    except ValueError:
        raise ValueError("Введите дату в формате ДД.ММ.ГГГГ.") from None
    if not 2000 <= day.year <= 2100:
        raise ValueError("Год должен быть от 2000 до 2100.")
    return day


def minutes(text):
    try:
        clock = datetime.strptime(text.strip(), "%H:%M")
    except ValueError:
        raise ValueError("Введите время от 00:00 до 23:59.") from None
    return clock.hour * 60 + clock.minute


class Desk:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.preference = self.folder / "mode.txt"
        mode = self.preference.read_text().strip() if self.preference.exists() else "demo"
        self.activate(mode != "work", remember=False)

    def activate(self, demo, *, remember=True):
        path = self.folder / ("demo.sqlite3" if demo else "tutor.sqlite3")
        storage.initialize(path)
        if demo:
            storage.seed(path)
        if remember:
            self.preference.write_text("demo" if demo else "work")
        self.demo = demo
        self.path = path

    def read(self):
        with storage.connection(self.path) as db:
            return storage.snapshot(db)

    def student(self, name, subject, fee):
        name, subject = " ".join(name.split()), subject.strip()
        if not (1 <= len(name) <= 60 and 1 <= len(subject) <= 60):
            raise ValueError("Имя и предмет должны содержать от 1 до 60 символов.")
        with storage.connection(self.path, write=True) as db:
            return storage.add_student(db, name, subject, number(fee, "Стоимость"))

    def lesson(self, student_id, day, start, duration, fee, weeks=1):
        first = parse_day(day)
        count = number(weeks, "Количество недель", 1, 52)
        if (first + timedelta(weeks=count - 1)).year > 2100:
            raise ValueError("Последняя дата выходит за пределы 2100 года.")
        start = minutes(start)
        duration = number(duration, "Длительность", 15, 240)
        fee = number(fee, "Стоимость")
        with storage.connection(self.path, write=True) as db:
            for index in range(count):
                target = first + timedelta(weeks=index)
                try:
                    storage.schedule(db, student_id, target.isoformat(), start, duration, fee)
                except storage.Conflict as exc:
                    raise storage.Conflict(
                        f"{target:%d.%m.%Y} · {exc}. Занятия не добавлены."
                    ) from exc
        return first

    def finish(self, lesson_id, status):
        if status not in ("done", "cancelled"):
            raise ValueError("Выберите итог занятия.")
        with storage.connection(self.path, write=True) as db:
            storage.finish(db, lesson_id, status)

    def pay(self, lesson_id, amount, paid_on=None):
        day = parse_day(paid_on) if paid_on is not None else date.today()
        if day > date.today():
            raise ValueError("Дата поступления не может быть в будущем.")
        with storage.connection(self.path, write=True) as db:
            key = storage.pay(db, lesson_id, number(amount, "Сумма"))
            db.execute(
                "INSERT INTO payment_dates(payment_id,paid_on) VALUES(?,?)", (key, day.isoformat())
            )

    def move(self, lesson, day):
        """Move a planned lesson and recheck availability under the same write lock."""
        target = parse_day(day).isoformat()
        with storage.connection(self.path, write=True) as db:
            row = db.execute("SELECT * FROM lessons WHERE id=?", (lesson["id"],)).fetchone()
            if not row or row["status"] != "planned" or row["day"] != lesson["day"]:
                raise storage.Conflict("Урок изменился. Обновите расписание.")
            other = db.execute(
                """SELECT 1 FROM lessons WHERE id!=? AND status!='cancelled' AND day=?
                   AND start < ? AND start + duration > ? LIMIT 1""",
                (row["id"], target, row["start"] + row["duration"], row["start"]),
            ).fetchone()
            if other:
                raise storage.Conflict("Время занято. Выберите другой день.")
            db.execute("UPDATE lessons SET day=? WHERE id=?", (target, row["id"]))

    def backup(self, target):
        """Copy a consistent snapshot into a new file without replacing other databases."""
        import sqlite3
        from contextlib import closing

        target = Path(target)
        if not self.path.is_file():
            raise FileNotFoundError("Активная база не найдена.")
        with target.open("xb"):
            pass
        try:
            with closing(
                sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True)
            ) as source:
                with closing(sqlite3.connect(target)) as destination:
                    source.backup(destination)
                    if destination.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                        raise sqlite3.DatabaseError("Проверка резервной копии не пройдена.")
        except Exception:
            target.unlink(missing_ok=True)
            raise
