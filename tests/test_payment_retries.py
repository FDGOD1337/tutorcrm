"""Payment retries through independent HTTP clients against a real SQLite file."""
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest import TestCase

from fastapi.testclient import TestClient

from tutorcrm import storage
from tutorcrm.api import create_app
from tutorcrm.desk import Desk

BASE = "http://127.0.0.1"
KEY = "receipt-047"
URL = "/api/lessons/{lesson_id}/payments"


class PaymentRetryTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.desk = Desk(self.root)
        self.desk.activate(False)
        student = self.desk.student("Лена", "Алгебра", 1200)
        self.desk.lesson(student, "05.01.2026", "10:00", 60, weeks=2)
        self.desk.finish(1, "done")
        self.http = self.enterContext(TestClient(create_app(self.desk.path), base_url=BASE))

    def post(self, key=KEY, amount=200, lesson=1, client=None):
        headers = {"Idempotency-Key": key} if key is not None else {}
        return (client or self.http).post(
            URL.format(lesson_id=lesson), headers=headers, json={"amount": amount}
        )

    def test_concurrent_requests_share_one_receipt(self):
        # Both amounts fit in the debt, so the overpayment check alone cannot help.
        ready = Barrier(2, timeout=10)
        other = self.enterContext(TestClient(create_app(self.desk.path), base_url=BASE))

        def send(client):
            ready.wait()
            return self.post(client=client)

        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = pool.map(send, [self.http, other])
        self.assertEqual(sorted([first.status_code, second.status_code]), [200, 201])
        self.assertEqual(first.json(), second.json())
        self.assertEqual(len(self.desk.payments(1)), 1)
        self.assertEqual(self.desk.read()["lessons"][0]["due"], 1000)

    def test_full_payment_survives_a_restart(self):
        original = self.post(amount=1200)
        self.assertEqual(original.status_code, 201)
        with TestClient(create_app(self.desk.path), base_url=BASE) as fresh:
            retry = self.post(amount=1200, client=fresh)
            self.assertEqual(retry.status_code, 200)
            self.assertEqual(retry.json(), original.json())
        self.assertEqual(len(self.desk.payments(1)), 1)

    def test_key_cannot_change_lesson_or_amount(self):
        self.desk.finish(2, "done")
        self.assertEqual(self.post().status_code, 201)
        self.assertEqual(self.post(lesson=2).status_code, 409)
        self.assertEqual(self.post(amount=201).status_code, 409)
        self.assertEqual(self.post().status_code, 200)
        self.assertEqual(self.desk.payments(2), [])

    def test_different_or_missing_keys_are_independent(self):
        results = [self.post(key) for key in (KEY, "receipt-048", None, None)]
        self.assertTrue(all(result.status_code == 201 for result in results))
        self.assertEqual(len({r.json()["id"] for r in results}), 4)
        self.assertEqual(self.desk.read()["lessons"][0]["paid"], 800)

    def test_bad_or_duplicate_header_cannot_record_a_payment(self):
        for key in ("", "with space", "a,b", "-wrong", "x" * 129):
            with self.subTest(key=key):
                self.assertEqual(self.post(key).status_code, 422)
        response = self.http.post(
            URL.format(lesson_id=1), json={"amount": 100},
            headers=[("Idempotency-Key", "x"), ("idempotency-key", "y")],
        )
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.desk.payments(1), [])
        self.assertEqual(self.post("x" * 128).status_code, 201)

    def test_rejected_attempt_does_not_consume_key(self):
        self.assertEqual(self.post(lesson=2).status_code, 409)
        self.assertEqual(self.post(amount=1300).status_code, 409)
        self.assertEqual(self.post().status_code, 201)
        self.assertEqual(self.post().status_code, 200)

    def test_storage_failure_rolls_back_the_payment(self):
        with self.desk.session(write=True) as db:
            db.execute("""CREATE TRIGGER simulate_failure BEFORE INSERT ON payment_requests
                          BEGIN SELECT RAISE(ABORT,'receipt unavailable'); END""")
        with self.assertRaises(sqlite3.IntegrityError), self.desk.session(write=True) as db:
            storage.record_payment(db, 1, 200, KEY)
        self.assertEqual(self.desk.payments(1), [])
        with self.desk.session(write=True) as db:
            db.execute("DROP TRIGGER simulate_failure")
        self.assertEqual(self.post().status_code, 201)

    def test_edited_amount_retires_key(self):
        self.assertEqual(self.post().status_code, 201)
        self.desk.correct_payment(self.desk.payments(1)[0], 300, date.today().strftime("%d.%m.%Y"))
        self.assertEqual(self.post().status_code, 409)
        self.assertEqual(self.post(amount=300).status_code, 409)
        self.assertEqual(self.desk.read()["lessons"][0]["paid"], 300)

    def test_delete_id_reuse_and_undo_never_revive_old_key(self):
        first = self.post()
        self.desk.remove_payment(self.desk.payments(1)[0])
        self.assertEqual(self.post().status_code, 409)
        new = self.post("new-intent")
        self.assertEqual(new.status_code, 201)
        self.assertEqual(first.json(), new.json())  # SQLite reused the deleted rowid.
        self.assertEqual(self.post().status_code, 409)
        self.desk.undo_delete()
        self.assertEqual(self.post().status_code, 409)
        self.assertEqual(self.post("new-intent").status_code, 200)
        self.assertEqual(self.desk.read()["lessons"][0]["paid"], 400)

    def test_migrate_old_database_and_restore_both_formats(self):
        self.desk.pay(1, 100)
        with self.desk.session(write=True) as db:
            db.execute("DROP TABLE payment_requests")  # 2.4.1 format
        legacy = self.root / "legacy.sqlite3"
        self.desk.backup(legacy)
        with TestClient(create_app(self.desk.path), base_url=BASE) as migrated:
            result = self.post(client=migrated)
            self.assertEqual(result.status_code, 201)
        current = self.root / "current.sqlite3"
        self.desk.backup(current)
        self.desk.restore(legacy)
        self.assertEqual(self.desk.read()["lessons"][0]["paid"], 100)
        with self.desk.session() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM payment_requests").fetchone()[0], 0)
        self.desk.restore(current)
        replay = self.post()
        self.assertEqual(replay.status_code, 200)
        self.assertEqual(replay.json(), result.json())
        self.assertEqual(self.desk.read()["lessons"][0]["paid"], 300)
