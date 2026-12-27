"""Local operations used by the desktop application. No HTTP or event loop."""

from contextlib import contextmanager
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


def price(rate, duration):
    """Integer roubles. Round half up once per lesson, never below one rouble."""
    return max(1, (number(rate, "Ставка") * number(duration, "Длительность", 15, 240) + 30) // 60)


class Desk:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.preference = self.folder / "mode.txt"
        mode = self.preference.read_text().strip() if self.preference.exists() else "demo"
        self.activate(mode != "work", remember=False)

    def activate(self, demo, *, remember=True):
        path = self.folder / ("demo.sqlite3" if demo else "tutor.sqlite3")
        first_open = not path.exists()
        storage.initialize(path)
        if demo and first_open:
            storage.seed(path)
        if remember:
            self.preference.write_text("demo" if demo else "work")
        self.demo = demo
        self.path = path
        self.last_deleted = None
        with storage.connection(path) as db:
            self.generation = db.execute("PRAGMA user_version").fetchone()[0]

    @contextmanager
    def session(self, *, write=False):
        # A restore can reuse every id. Check the generation after acquiring the lock.
        with storage.connection(self.path, write=write) as db:
            if db.execute("PRAGMA user_version").fetchone()[0] != self.generation:
                raise storage.Conflict("База изменилась в другом окне. Закройте это окно и откройте программу заново.")
            yield db

    def read(self):
        with self.session() as db:
            return storage.snapshot(db)

    def student(self, name, subject, fee, original=None, *, hourly=None, hue=None):
        name, subject = " ".join(name.split()), subject.strip()
        if not (1 <= len(name) <= 60 and 1 <= len(subject) <= 60):
            raise ValueError("Имя и предмет должны содержать от 1 до 60 символов.")
        with self.session(write=True) as db:
            fee = number(fee, "Стоимость")
            def options(key):
                mode = original["hourly"] if original and hourly is None else bool(hourly)
                color = original["hue"] if original and hue is None else hue
                if color is None:
                    color = (key * 137 + 77) % 360
                db.execute("INSERT OR REPLACE INTO student_options VALUES(?,?,?)",
                           (key, int(mode), number(color, "Цвет", 0, 359)))
                return key

            if original is None:
                return options(storage.add_student(db, name, subject, fee))
            import sqlite3
            prior = db.execute("SELECT hourly,hue FROM student_options WHERE student_id=?",
                               (original["id"],)).fetchone()
            if prior and tuple(prior) != (original["hourly"], original["hue"]):
                raise storage.Conflict("Настройки ученика изменились. Обновите список.")
            try:
                result = db.execute(
                    """UPDATE students SET name=?, name_key=?, subject=?, fee=?
                       WHERE id=? AND name=? AND subject=? AND fee=?""",
                    (name, name.casefold(), subject, fee, original["id"],
                     original["name"], original["subject"], original["fee"]),
                )
            except sqlite3.IntegrityError as exc:
                raise storage.Conflict("Такое имя уже есть. Добавьте инициал фамилии.") from exc
            if not result.rowcount:
                raise storage.Conflict("Карточка изменилась. Обновите список.")
            return options(original["id"])

    def lesson(self, student_id, day, start, duration, fee=None, weeks=1, *, hourly_rate=None):
        first = parse_day(day)
        count = number(weeks, "Количество недель", 1, 52)
        if (first + timedelta(weeks=count - 1)).year > 2100:
            raise ValueError("Последняя дата выходит за пределы 2100 года.")
        start = minutes(start)
        duration = number(duration, "Длительность", 15, 240)
        with self.session(write=True) as db:
            if fee is None:
                student = db.execute(
                    """SELECT s.fee, o.hourly FROM students s LEFT JOIN student_options o
                       ON o.student_id=s.id WHERE s.id=?""", (student_id,)
                ).fetchone()
                if not student:
                    raise storage.Missing("Ученик не найден.")
                fee = student["fee"]
                hourly_rate = fee if student["hourly"] else None
            fee = price(hourly_rate, duration) if hourly_rate else number(fee, "Стоимость", 1, 4_000_000)
            for index in range(count):
                target = first + timedelta(weeks=index)
                try:
                    key = storage.schedule(db, student_id, target.isoformat(), start, duration, fee)
                    if hourly_rate:
                        db.execute("INSERT INTO lesson_rates VALUES(?,?)", (key, hourly_rate))
                except storage.Conflict as exc:
                    raise storage.Conflict(
                        f"{target:%d.%m.%Y} · {exc}. Занятия не добавлены."
                    ) from exc
        return first

    def edit_lesson(self, original, student_id, day, start, duration, fee, hourly_rate=None):
        target = parse_day(day)
        start = minutes(start)
        duration = number(duration, "Длительность", 15, 240)
        fee = price(hourly_rate, duration) if hourly_rate else number(fee, "Стоимость", 1, 4_000_000)
        if start + duration > 1440:
            raise storage.Conflict("Занятие выходит за пределы дня.")
        with self.session(write=True) as db:
            key = original["id"]
            row = storage.check_lesson(db, original)
            if row["status"] == "cancelled":
                raise storage.Conflict("Сначала верните урок в план.")
            paid = row["paid"]
            if student_id != row["student_id"] and db.execute(
                "SELECT 1 FROM archived_students WHERE student_id=?", (student_id,)
            ).fetchone():
                raise storage.Conflict("Сначала верните ученика из архива.")
            if paid and student_id != row["student_id"]:
                raise storage.Conflict("Нельзя передать оплаченный урок другому ученику.")
            if paid > fee:
                raise storage.Conflict("Цена ниже внесённых платежей. Сначала проверьте оплаты.")
            if db.execute("""SELECT 1 FROM lessons WHERE id!=? AND status!='cancelled'
                             AND day=? AND start < ? AND start+duration > ? LIMIT 1""",
                          (key, target.isoformat(), start + duration, start)).fetchone():
                raise storage.Conflict("Время занято. Выберите другой интервал.")
            db.execute("""UPDATE lessons SET student_id=?,day=?,start=?,duration=?,fee=?
                          WHERE id=?""", (student_id, target.isoformat(), start, duration, fee, key))
            db.execute("DELETE FROM lesson_rates WHERE lesson_id=?", (key,))
            if hourly_rate:
                db.execute("INSERT INTO lesson_rates VALUES(?,?)", (key, hourly_rate))
        return target

    def finish(self, lesson_id, status, *, original=None):
        if status not in ("done", "cancelled"):
            raise ValueError("Выберите итог занятия.")
        with self.session(write=True) as db:
            if original is not None:
                if original["id"] != lesson_id:
                    raise storage.Conflict("Проверьте выбранное занятие.")
                storage.check_lesson(db, original)
            storage.finish(db, lesson_id, status)

    def pay(self, lesson_id, amount, paid_on=None, *, original=None):
        day = parse_day(paid_on) if paid_on is not None else date.today()
        if day > date.today():
            raise ValueError("Дата поступления не может быть в будущем.")
        with self.session(write=True) as db:
            if original is not None:
                if original["id"] != lesson_id:
                    raise storage.Conflict("Проверьте выбранное занятие.")
                storage.check_lesson(db, original)
            key = storage.pay(db, lesson_id, number(amount, "Сумма", 1, 4_000_000))
            db.execute(
                "INSERT INTO payment_dates(payment_id,paid_on) VALUES(?,?)", (key, day.isoformat())
            )

    def payments(self, lesson_id):
        with self.session() as db:
            return [dict(row) for row in db.execute(
                """SELECT p.*, COALESCE(d.paid_on,date(p.created_at,'localtime')) AS paid_on
                   FROM payments p LEFT JOIN payment_dates d ON d.payment_id=p.id
                   WHERE p.lesson_id=? ORDER BY paid_on DESC, p.id DESC""", (lesson_id,)
            )]

    def correct_payment(self, original, amount, paid_on):
        amount = number(amount, "Сумма", 1, 4_000_000)
        day = parse_day(paid_on)
        if day > date.today():
            raise ValueError("Дата поступления не может быть в будущем.")
        self._change_payment(original, amount, day.isoformat())

    def remove_payment(self, original):
        self.delete("payment", original)

    def _change_payment(self, original, amount, day):
        with self.session(write=True) as db:
            key = original["id"]
            row = db.execute(
                """SELECT p.*, COALESCE(d.paid_on,date(p.created_at,'localtime')) AS paid_on
                   FROM payments p LEFT JOIN payment_dates d ON d.payment_id=p.id WHERE p.id=?""",
                (key,),
            ).fetchone()
            if not row or dict(row) != original:
                raise storage.Conflict("Платёж изменился. Откройте список заново.")
            limit = db.execute(
                """SELECT l.fee - COALESCE(SUM(p.amount),0) FROM lessons l
                   LEFT JOIN payments p ON p.lesson_id=l.id AND p.id!=?
                   WHERE l.id=? AND l.status='done' GROUP BY l.id""",
                (key, row["lesson_id"]),
            ).fetchone()
            if not limit or amount > limit[0]:
                raise storage.Conflict("С учётом других платежей сумма превышает стоимость урока.")
            if amount != row["amount"]:
                # A corrected amount must not become a successful replay of another request.
                db.execute("UPDATE payment_requests SET payment_id=NULL WHERE payment_id=?", (key,))
            db.execute("UPDATE payments SET amount=? WHERE id=?", (amount, key))
            db.execute("""INSERT INTO payment_dates VALUES(?,?)
                          ON CONFLICT(payment_id) DO UPDATE SET paid_on=excluded.paid_on""",
                       (key, day))

    def reopen(self, lesson):
        if lesson["status"] not in ("done", "cancelled"):
            raise ValueError("Урок уже в планах.")
        self._place(lesson, lesson["day"], lesson["start"])

    def move(self, lesson, day, start=None):
        """Move a planned lesson and recheck availability under the same write lock."""
        if lesson["status"] != "planned":
            raise storage.Conflict("Переносить можно только запланированные занятия.")
        self._place(lesson, parse_day(day).isoformat(),
                    lesson["start"] if start is None else minutes(start))

    def _place(self, lesson, target, start):
        with self.session(write=True) as db:
            row = storage.check_lesson(db, lesson)
            if db.execute("SELECT 1 FROM payments WHERE lesson_id=?", (row["id"],)).fetchone():
                raise storage.Conflict("Сначала проверьте платежи. Оплаченный урок нельзя вернуть в план.")
            if start + row["duration"] > 1440:
                raise storage.Conflict("Занятие выходит за пределы дня.")
            other = db.execute(
                """SELECT 1 FROM lessons WHERE id!=? AND status!='cancelled' AND day=?
                   AND start < ? AND start + duration > ? LIMIT 1""",
                (row["id"], target, start + row["duration"], start),
            ).fetchone()
            if other:
                raise storage.Conflict("Время занято. Выберите другой день.")
            db.execute("UPDATE lessons SET day=?,start=?,status='planned' WHERE id=?",
                       (target, start, row["id"]))

    def set_archived(self, student, archived):
        with self.session(write=True) as db:
            key = student["id"]
            current = db.execute("SELECT name,subject FROM students WHERE id=?", (key,)).fetchone()
            if not current or tuple(current) != (student["name"], student["subject"]):
                raise storage.Conflict("Ученик изменился. Обновите список.")
            if archived:
                db.execute("INSERT OR IGNORE INTO archived_students VALUES(?)", (key,))
            else:
                db.execute("DELETE FROM archived_students WHERE student_id=?", (key,))

    def delete(self, kind, original):
        from .deletion import delete
        delete(self, kind, original)

    def undo_delete(self):
        from .deletion import undo
        return undo(self)

    def restore(self, source):
        from .recovery import restore
        return restore(self, Path(source))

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
