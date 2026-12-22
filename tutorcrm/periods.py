"""Reports count work by lesson date and receipts by payment date."""

from collections import defaultdict
from dataclasses import dataclass, fields
from datetime import date, timedelta

from . import storage


def bounds(anchor, period):
    if period == "week":
        first = anchor - timedelta(days=anchor.weekday())
        return first, first + timedelta(days=6)
    if period == "month":
        first = anchor.replace(day=1)
        return first, (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    if period == "year":
        return anchor.replace(month=1, day=1), anchor.replace(month=12, day=31)
    raise ValueError("Выберите неделю, месяц или год.")


@dataclass
class Totals:
    done: int = 0
    minutes: int = 0
    earned: int = 0
    received: int = 0
    due: int = 0
    planned: int = 0
    upcoming_minutes: int = 0
    expected: int = 0
    cancelled: int = 0
    pending: int = 0

    @property
    def forecast(self):
        return self.earned + self.expected

    def add(self, l):
        if l["status"] == "done":
            self.done += 1
            self.minutes += l["duration"]
            self.earned += l["fee"]
            self.due += l["due"]
        elif l["status"] == "cancelled":
            self.cancelled += 1
        elif l["pending"]:
            self.pending += 1
        else:
            self.planned += 1
            self.upcoming_minutes += l["duration"]
            self.expected += l["fee"]


@dataclass
class Report:
    first: date
    last: date
    today: date
    people: list
    lessons: list
    payments: list
    totals: Totals


def report(path, anchor, period, student_id=None, *, today=None):
    today = today or date.today()
    first, last = bounds(anchor, period)
    lo, hi = first.isoformat(), last.isoformat()
    with storage.connection(path) as db:
        data = storage.snapshot(db)
        # Legacy payments only have SQLite's UTC creation timestamp.
        rows = db.execute(
            """
          SELECT p.id,p.lesson_id,p.amount,p.created_at,l.student_id,s.name,l.day,l.start,
            COALESCE(d.paid_on,date(p.created_at,'localtime')) AS received
          FROM payments p
          JOIN lessons l ON l.id=p.lesson_id JOIN students s ON s.id=l.student_id
          LEFT JOIN payment_dates d ON d.payment_id=p.id
          WHERE COALESCE(d.paid_on,date(p.created_at,'localtime')) BETWEEN ? AND ?
          AND (? IS NULL OR l.student_id=?)
          ORDER BY received,p.id""",
            (lo, hi, student_id, student_id),
        )
        payments = [dict(r) for r in rows]
    by_student = defaultdict(Totals)
    lessons = []
    for item in data["lessons"]:
        key = item["student_id"]
        if not lo <= item["day"] <= hi or (student_id is not None and key != student_id):
            continue
        item["pending"] = item["status"] == "planned" and item["day"] < today.isoformat()
        lessons.append(item)
        by_student[key].add(item)
    for entry in payments:
        by_student[entry["student_id"]].received += entry["amount"]
    people = [(s, by_student[s["id"]]) for s in data["students"] if s["id"] in by_student]
    totals = Totals(
        **{f.name: sum(getattr(t, f.name) for t in by_student.values()) for f in fields(Totals)}
    )
    return Report(first, last, today, people, lessons, payments, totals)


def status(item):
    if item["pending"]:
        return "Уточнить"
    return {"done": "Проведено", "cancelled": "Отменено", "planned": "В планах"}[item["status"]]
