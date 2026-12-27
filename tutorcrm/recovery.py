"""Restore only known TutorCRM data into the existing schema in a single transaction."""
import sqlite3
from contextlib import closing
from datetime import date, datetime

from . import storage

LEGACY = ("students", "lessons", "payments", "payment_dates")
V240 = LEGACY + ("student_options", "lesson_rates")
V241 = V240 + ("archived_students",)
TABLES = V241 + ("payment_requests",)


def validate(db):
    if db.execute("PRAGMA quick_check").fetchone()[0] != "ok" or db.execute(
        "PRAGMA foreign_key_check"
    ).fetchone():
        raise ValueError("Нарушена целостность копии.")
    for row in db.execute("SELECT name, name_key, subject, fee FROM students"):
        name, key, subject, fee = row
        if not (isinstance(name, str) and 0 < len(name.strip()) <= 60 and
                key == name.casefold() and isinstance(subject, str) and
                0 < len(subject.strip()) <= 60 and type(fee) is int and 0 < fee <= 1_000_000):
            raise ValueError("Повреждена запись ученика.")
    for (day,) in db.execute("""SELECT day FROM lessons UNION SELECT paid_on FROM payment_dates
                                UNION SELECT date(created_at,'localtime') FROM payments"""):
        try:
            parsed = date.fromisoformat(day)
            if parsed.isoformat() != day or not 2000 <= parsed.year <= 2100:
                raise ValueError
        except (TypeError, ValueError):
            raise ValueError("Некорректная дата в копии.") from None
    if db.execute("SELECT 1 FROM payment_dates WHERE paid_on>? LIMIT 1",
                  (date.today().isoformat(),)).fetchone():
        raise ValueError("В копии есть платёж будущей датой. Проверьте дату компьютера и копию.")
    if db.execute("""
        SELECT 1 FROM lessons WHERE typeof(start)!='integer' OR typeof(duration)!='integer'
            OR typeof(fee)!='integer' OR fee>4000000
        UNION ALL SELECT 1 FROM student_options WHERE typeof(hue)!='integer'
        UNION ALL SELECT 1 FROM lesson_rates r JOIN lessons l ON l.id=r.lesson_id
            WHERE typeof(hourly_rate)!='integer' OR l.fee!=max(1,(hourly_rate*l.duration+30)/60)
        UNION ALL SELECT 1 FROM payments WHERE typeof(amount)!='integer'
        UNION ALL SELECT 1 FROM payments p JOIN lessons l ON p.lesson_id=l.id
            GROUP BY l.id HAVING l.status!='done' OR SUM(p.amount)>l.fee
        UNION ALL SELECT 1 FROM (
            SELECT start, lag(start+duration) OVER (PARTITION BY day ORDER BY start) AS prior_end
            FROM lessons WHERE status!='cancelled'
        ) WHERE start < prior_end LIMIT 1
    """).fetchone():
        raise ValueError("Проверьте расписание и суммы платежей в копии.")


def restore(desk, source):
    if desk.demo:
        raise ValueError("Перейдите в рабочую базу для восстановления.")
    demo = desk.folder / "demo.sqlite3"
    if not source.is_file() or source.samefile(desk.path) or (demo.exists() and source.samefile(demo)):
        raise ValueError("Выберите отдельный файл резервной копии.")
    backup = desk.folder / f"before-restore-{datetime.now():%Y%m%d-%H%M%S-%f}.sqlite3"
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as src:
        src.execute("PRAGMA trusted_schema=OFF")
        src.execute("BEGIN")
        tables = {name for (name,) in src.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )}
        source_tables = next(
            (schema for schema in (LEGACY, V240, V241, TABLES) if tables == set(schema)), None
        )
        if not source_tables or src.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError("Нужна целая резервная копия TutorCRM с поддерживаемой структурой.")
        with desk.session(write=True) as db:
            for table in source_tables:
                sql = "SELECT sql FROM sqlite_master WHERE type='table' AND name=?"
                if src.execute(sql, (table,)).fetchone()[0] != db.execute(sql, (table,)).fetchone()[0]:
                    raise ValueError("Структура копии несовместима с рабочей базой.")
            # A second reader sees the original state while the write lock excludes other writers.
            desk.backup(backup)
            for table in reversed(TABLES):
                db.execute(f"DELETE FROM {table}")
            for table in source_tables:
                rows = src.execute(f"SELECT * FROM {table}")
                placeholders = ",".join("?" for _ in rows.description)
                db.executemany(f"INSERT INTO {table} VALUES ({placeholders})", rows)
            validate(db)
            generation = (desk.generation + 1) % 2**31
            db.execute(f"PRAGMA user_version={generation}")
    desk.generation = generation
    desk.last_deleted = None
    return backup
