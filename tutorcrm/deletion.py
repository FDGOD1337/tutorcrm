"""Delete one selected record, with one reversible operation per active database."""
import sqlite3

from . import storage

TABLES = {
    "lesson": ("lessons", "lesson_rates", "lesson_id"),
    "student": ("students", "student_options", "student_id"),
    "payment": ("payments", "payment_dates", "payment_id"),
}


def delete(desk, kind, original):
    table, details, fk = TABLES[kind]
    key = original["id"]
    with desk.session(write=True) as db:
        row = db.execute(f"SELECT * FROM {table} WHERE id=?", (key,)).fetchone()
        extra = db.execute(f"SELECT * FROM {details} WHERE {fk}=?", (key,)).fetchone()
        if not row or any(row[k] != original[k] for k in row.keys() if k != "name_key"):
            raise storage.Conflict("Запись изменилась. Обновите список.")
        archived = False
        payer = None
        if kind == "student":
            if db.execute("SELECT 1 FROM lessons WHERE student_id=?", (key,)).fetchone():
                raise storage.Conflict("Есть занятия. Чтобы сохранить историю, выберите «В архив».")
            archived = bool(db.execute("SELECT 1 FROM archived_students WHERE student_id=?", (key,)).fetchone())
            if archived != original["archived"] or (extra and tuple(extra)[1:] != (original["hourly"], original["hue"])):
                raise storage.Conflict("Карточка изменилась. Обновите список.")
        elif kind == "lesson":
            storage.check_lesson(db, original)
            if db.execute("SELECT 1 FROM payments WHERE lesson_id=?", (key,)).fetchone():
                raise storage.Conflict("У занятия есть платежи. Проверьте их перед удалением.")
            if original["paid"] or (extra[1] if extra else None) != original["hourly_rate"]:
                raise storage.Conflict("Ставка или оплата изменилась. Обновите расписание.")
        else:
            payer = db.execute("SELECT student_id FROM lessons WHERE id=?", (row["lesson_id"],)).fetchone()[0]
            received = extra[1] if extra else db.execute(
                "SELECT date(?, 'localtime')", (row["created_at"],)
            ).fetchone()[0]
            if received != original["paid_on"]:
                raise storage.Conflict("Дата платежа изменилась. Обновите список.")
        db.execute(f"DELETE FROM {table} WHERE id=?", (key,))
        # SQLite may reuse the last rowid. A different window must not act on the new record.
        generation = (desk.generation + 1) % 2**31
        db.execute(f"PRAGMA user_version={generation}")
    desk.generation = generation
    desk.last_deleted = (kind, dict(row), tuple(extra) if extra else None, archived, payer)


def undo(desk):
    if not desk.last_deleted:
        raise storage.Conflict("Нет удаления для отмены.")
    kind, row, extra, archived, payer = desk.last_deleted
    table, details, _ = TABLES[kind]
    key = row["id"]
    with desk.session(write=True) as db:
        if kind == "lesson" and row["status"] != "cancelled":
            if db.execute("""SELECT 1 FROM lessons WHERE status!='cancelled' AND day=?
                             AND start<? AND start+duration>?""",
                          (row["day"], row["start"]+row["duration"], row["start"])).fetchone():
                raise storage.Conflict("Время уже занято. Сначала освободите этот интервал.")
        if kind == "payment":
            room = db.execute(
                """SELECT l.fee-COALESCE(SUM(p.amount),0) FROM lessons l
                   LEFT JOIN payments p ON p.lesson_id=l.id WHERE l.id=? AND l.status='done' AND l.student_id=?
                   GROUP BY l.id""", (row["lesson_id"], payer)
            ).fetchone()
            if not room or room[0] < row["amount"]:
                raise storage.Conflict("Статус или остаток по уроку изменился. Проверьте платежи.")
        try:
            # Keep the old ID when available. A new record must never be overwritten.
            if db.execute(f"SELECT 1 FROM {table} WHERE id=?", (key,)).fetchone():
                row = dict(row, id=None)
            placeholders = ",".join("?" for _ in row)
            restored = db.execute(f"INSERT INTO {table} VALUES({placeholders})", tuple(row.values())).lastrowid
            if extra:
                values = ",".join("?" for _ in extra)
                db.execute(f"INSERT INTO {details} VALUES({values})", (restored, *extra[1:]))
            if archived:
                db.execute("INSERT INTO archived_students VALUES(?)", (restored,))
        except sqlite3.IntegrityError as exc:
            raise storage.Conflict("Данные изменились. Запись не восстановлена, проверьте список.") from exc
    desk.last_deleted = None
    return restored
