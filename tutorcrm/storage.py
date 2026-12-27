"""SQLite unit of work and domain rules for a single tutor."""
import sqlite3
from contextlib import contextmanager
from datetime import date, timedelta

SCHEMA = """
CREATE TABLE IF NOT EXISTS students (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    name_key TEXT UNIQUE NOT NULL,
    subject TEXT NOT NULL,
    fee INTEGER NOT NULL CHECK(fee > 0)
);
CREATE TABLE IF NOT EXISTS lessons (
    id INTEGER PRIMARY KEY,
    student_id INTEGER NOT NULL REFERENCES students(id),
    day TEXT NOT NULL,
    start INTEGER NOT NULL CHECK(start BETWEEN 0 AND 1439),
    duration INTEGER NOT NULL CHECK(duration BETWEEN 15 AND 240),
    fee INTEGER NOT NULL CHECK(fee > 0),
    status TEXT NOT NULL DEFAULT 'planned' CHECK(status IN ('planned','done','cancelled')),
    CHECK(start + duration <= 1440)
);
CREATE INDEX IF NOT EXISTS by_time ON lessons(day, start);
CREATE TABLE IF NOT EXISTS payments (
    id INTEGER PRIMARY KEY,
    lesson_id INTEGER NOT NULL REFERENCES lessons(id),
    amount INTEGER NOT NULL CHECK(amount > 0),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS by_lesson ON payments(lesson_id);
CREATE TABLE IF NOT EXISTS payment_dates (
    payment_id INTEGER PRIMARY KEY REFERENCES payments(id) ON DELETE CASCADE,
    paid_on TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS student_options (
    student_id INTEGER PRIMARY KEY REFERENCES students(id) ON DELETE CASCADE,
    hourly INTEGER NOT NULL CHECK(hourly IN (0,1)),
    hue INTEGER NOT NULL CHECK(hue BETWEEN 0 AND 359)
);
CREATE TABLE IF NOT EXISTS archived_students (
    student_id INTEGER PRIMARY KEY REFERENCES students(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS lesson_rates (
    lesson_id INTEGER PRIMARY KEY REFERENCES lessons(id) ON DELETE CASCADE,
    hourly_rate INTEGER NOT NULL CHECK(hourly_rate BETWEEN 1 AND 1000000)
);
CREATE TABLE IF NOT EXISTS payment_requests (
    request_key TEXT PRIMARY KEY NOT NULL CHECK(length(request_key) BETWEEN 1 AND 128),
    payment_id INTEGER UNIQUE REFERENCES payments(id) ON DELETE SET NULL
);
"""


class Conflict(ValueError):
    pass


class Missing(LookupError):
    pass


@contextmanager
def connection(path, *, write=False):
    db = sqlite3.connect(path, timeout=5)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys = ON")
        # Serialize the read-check-write sequence, even with two browser tabs.
        with db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
    finally:
        db.close()


def initialize(path):
    with connection(path) as db:
        db.executescript(SCHEMA)


def add_student(db, name, subject, fee):
    name = " ".join(name.split())
    try:
        return db.execute(
            "INSERT INTO students(name,name_key,subject,fee) VALUES(?,?,?,?)",
            (name, name.casefold(), subject, fee),
        ).lastrowid
    except sqlite3.IntegrityError as exc:
        raise Conflict("Имя уже есть в списке. Добавьте инициал фамилии.") from exc


def schedule(db, student_id, day, start, duration, fee=None):
    student = db.execute("SELECT fee FROM students WHERE id=?", (student_id,)).fetchone()
    if not student:
        raise Missing("Ученик не найден")
    if db.execute("SELECT 1 FROM archived_students WHERE student_id=?", (student_id,)).fetchone():
        raise Conflict("Сначала верните ученика из архива.")
    if start + duration > 1440:
        raise Conflict("Урок должен закончиться до конца дня")
    busy = db.execute(
        """SELECT 1 FROM lessons WHERE day=? AND status!='cancelled'
           AND start < ? AND start + duration > ? LIMIT 1""",
        (day, start + duration, start),
    ).fetchone()
    if busy:
        raise Conflict("Время занято. Проверьте соседние занятия.")
    return db.execute(
        "INSERT INTO lessons(student_id,day,start,duration,fee) VALUES(?,?,?,?,?)",
        (student_id, day, start, duration, student["fee"] if fee is None else fee),
    ).lastrowid


def finish(db, lesson_id, status):
    row = db.execute("SELECT status FROM lessons WHERE id=?", (lesson_id,)).fetchone()
    if not row:
        raise Missing("Занятие не найдено")
    if row["status"] != "planned":
        raise Conflict("Статус занятия уже изменён")
    db.execute("UPDATE lessons SET status=? WHERE id=?", (status, lesson_id))


def pay(db, lesson_id, amount):
    lesson = db.execute("SELECT fee,status FROM lessons WHERE id=?", (lesson_id,)).fetchone()
    if not lesson:
        raise Missing("Занятие не найдено")
    if lesson["status"] != "done":
        raise Conflict("Сначала отметьте, что урок проведён")
    paid = db.execute(
        "SELECT COALESCE(SUM(amount),0) FROM payments WHERE lesson_id=?", (lesson_id,)
    ).fetchone()[0]
    if amount > lesson["fee"] - paid:
        raise Conflict("Платёж больше остатка по занятию")
    return db.execute(
        "INSERT INTO payments(lesson_id,amount) VALUES(?,?)", (lesson_id, amount)
    ).lastrowid


def record_payment(db, lesson_id, amount, request_key=None):
    """Return (payment id, created). The caller holds a BEGIN IMMEDIATE transaction."""
    if request_key is None:
        return pay(db, lesson_id, amount), True

    # Look up the receipt before checking the debt. A successful first attempt
    # may already have paid the lesson in full.
    prior = db.execute(
        """SELECT r.payment_id, p.lesson_id, p.amount
           FROM payment_requests r LEFT JOIN payments p ON p.id=r.payment_id
           WHERE r.request_key=?""", (request_key,)
    ).fetchone()
    if prior:
        # A deleted payment's rowid can be reused. Keep its key retired.
        if prior["payment_id"] is None:
            raise Conflict("Платёж исправлен или удалён. Проверьте историю оплат.")
        if (prior["lesson_id"], prior["amount"]) != (lesson_id, amount):
            raise Conflict("С этим ключом уже зарегистрирован другой платёж.")
        return prior["payment_id"], False

    payment_id = pay(db, lesson_id, amount)
    db.execute("INSERT INTO payment_requests(request_key,payment_id) VALUES(?,?)",
               (request_key, payment_id))
    return payment_id, True


def check_lesson(db, original):
    """Compare the displayed lesson and pupil inside the write transaction."""
    row = db.execute(
        """SELECT l.*, s.name, s.subject, r.hourly_rate,
           COALESCE((SELECT SUM(amount) FROM payments WHERE lesson_id=l.id),0) AS paid
           FROM lessons l JOIN students s ON s.id=l.student_id
           LEFT JOIN lesson_rates r ON r.lesson_id=l.id WHERE l.id=?""", (original["id"],)
    ).fetchone()
    if not row or any(row[k] != original[k] for k in row.keys()):
        raise Conflict("Занятие или ученик изменились. Обновите расписание.")
    return row


def snapshot(db):
    students = [dict(row) for row in db.execute(
        """SELECT s.id,s.name,s.subject,s.fee,COALESCE(o.hourly,0) AS hourly,
           EXISTS(SELECT 1 FROM archived_students a WHERE a.student_id=s.id) AS archived,
           COALESCE(o.hue,(s.id*137+77)%360) AS hue FROM students s
           LEFT JOIN student_options o ON o.student_id=s.id ORDER BY s.name_key"""
    )]
    lessons = [dict(row) for row in db.execute(
        """SELECT l.*,s.name,s.subject,r.hourly_rate,COALESCE(p.total,0) AS paid
           FROM lessons l JOIN students s ON s.id=l.student_id
           LEFT JOIN lesson_rates r ON r.lesson_id=l.id
           LEFT JOIN (SELECT lesson_id, SUM(amount) total FROM payments GROUP BY lesson_id) p
           ON l.id=p.lesson_id ORDER BY l.day,l.start,l.id"""
    )]
    for lesson in lessons:
        lesson["due"] = lesson["fee"] - lesson["paid"] if lesson["status"] == "done" else 0
    return {"students": students, "lessons": lessons}


def seed(path):
    with connection(path, write=True) as db:
        if db.execute("SELECT 1 FROM students LIMIT 1").fetchone():
            return
        ids = [add_student(db, *row) for row in [
            ("Арина В.", "Алгебра", 1200), ("Лев А.", "Информатика", 1500),
            ("Маша К.", "Геометрия", 1000), ("Саша Н.", "Математика", 1300),
        ]]
        today = date.today()
        for offset, hour, index, minutes, payment in [
            (-1, 17, 3, 60, 1300), (0, 10, 0, 60, 1200), (0, 12, 1, 90, 500),
            (0, 16, 2, 60, None), (0, 18, 3, 60, None), (1, 15, 0, 60, None),
            (2, 14, 1, 90, None), (3, 17, 2, 60, None),
        ]:
            key = schedule(db, ids[index], (today + timedelta(days=offset)).isoformat(),
                           hour * 60, minutes)
            if payment is not None:
                finish(db, key, "done")
                pay(db, key, payment)
