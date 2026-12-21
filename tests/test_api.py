from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest import TestCase

from fastapi.testclient import TestClient

from tutorcrm.api import create_app

BASE = "http://127.0.0.1"
STUDENT = {"name": "Лена", "subject": "Алгебра", "fee": 1200}
LESSON = {"student_id": 1, "day": "2027-01-15", "start": 600, "duration": 60}


class TutorTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "test.sqlite3"
        self.app = create_app(self.path)
        self.http = TestClient(self.app, base_url=BASE)
        self.addCleanup(self.http.close)
        self.assertEqual(self.http.post("/api/students", json=STUDENT).status_code, 201)

    def schedule(self, **changes):
        return self.http.post("/api/lessons", json={**LESSON, **changes})

    def finish(self, status="done"):
        return self.http.patch("/api/lessons/1", json={"status": status})

    def pay(self, amount):
        return self.http.post("/api/lessons/1/payments", json={"amount": amount})

    def state(self):
        return self.http.get("/api/state").json()

    def test_page_and_assets(self):
        for path in ["/", "/static/app.js", "/static/style.css", "/openapi.json"]:
            self.assertEqual(self.http.get(path).status_code, 200)
        self.assertEqual(self.http.get("/static/test.sqlite3").status_code, 404)

    def test_name_normalization(self):
        duplicate = {**STUDENT, "name": "  лЕНА "}
        self.assertEqual(self.http.post("/api/students", json=duplicate).status_code, 409)
        self.assertEqual(len(self.state()["students"]), 1)

    def test_unknown_student(self):
        self.assertEqual(self.schedule(student_id=77).status_code, 404)

    def test_validation(self):
        for changes in [{"start": -1}, {"duration": 241}, {"fee": 0},
                        {"day": "2027-02-29"}, {"fee": 1.5}, {"unknown": "x"}]:
            with self.subTest(changes=changes):
                self.assertEqual(self.schedule(**changes).status_code, 422)

    def test_midnight(self):
        self.assertEqual(self.schedule(start=1381).status_code, 409)
        self.assertEqual(self.schedule(start=1380).status_code, 201)

    def test_overlaps_and_adjacent_slots(self):
        self.schedule()
        for start, duration in [(600, 60), (575, 30), (650, 15), (540, 180), (610, 20)]:
            self.assertEqual(self.schedule(start=start, duration=duration).status_code, 409)
        self.assertEqual(self.schedule(start=540).status_code, 201)
        self.assertEqual(self.schedule(start=660).status_code, 201)
        self.assertEqual(self.schedule(day="2027-01-16").status_code, 201)

    def test_conflict_across_students(self):
        self.http.post("/api/students", json={**STUDENT, "name": "Ира"})
        self.schedule()
        self.assertEqual(self.schedule(student_id=2).status_code, 409)

    def test_cancellation_frees_slot(self):
        self.schedule()
        self.assertEqual(self.finish("cancelled").status_code, 200)
        self.assertEqual(self.schedule().status_code, 201)
        self.assertEqual(self.pay(100).status_code, 409)
        self.assertEqual(self.state()["lessons"][0]["due"], 0)

    def test_final_status_cannot_change(self):
        self.schedule()
        self.finish()
        self.assertEqual(self.finish("cancelled").status_code, 409)
        self.assertEqual(self.schedule().status_code, 409)

    def test_no_charge_before_lesson_is_marked_done(self):
        self.schedule()
        self.assertEqual(self.pay(100).status_code, 409)
        self.assertEqual(self.state()["lessons"][0]["due"], 0)

    def test_partial_and_full_payment(self):
        self.schedule(fee=1500)
        self.finish()
        self.assertEqual(self.pay(500).status_code, 201)
        self.assertEqual(self.state()["lessons"][0]["due"], 1000)
        self.assertEqual(self.pay(1001).status_code, 409)
        self.assertEqual(self.pay(1000).status_code, 201)
        self.assertEqual(self.pay(1).status_code, 409)
        lesson = self.state()["lessons"][0]
        self.assertEqual((lesson["due"], lesson["paid"]), (0, 1500))

    def test_invalid_payment(self):
        self.schedule()
        self.finish()
        for amount in [0, -100, 0.5, True]:
            self.assertEqual(self.pay(amount).status_code, 422)

    def test_missing_lesson(self):
        self.assertEqual(self.finish().status_code, 404)
        self.assertEqual(self.pay(100).status_code, 404)

    def test_local_requests_only(self):
        response = self.http.post("/api/lessons", json=LESSON, headers={"origin": "https://other.invalid"})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.http.get("/api/state", headers={"host": "example.org"}).status_code, 400)
        self.assertEqual(self.http.post("/api/lessons", content="{}").status_code, 415)

    def test_persistence(self):
        self.schedule()
        with TestClient(create_app(self.path), base_url=BASE) as client:
            self.assertEqual(client.get("/api/state").json(), self.state())

    def test_demo_is_repeatable(self):
        demo = self.path.with_name("demo.sqlite3")
        for _ in range(2):
            with TestClient(create_app(demo, demo=True), base_url=BASE) as client:
                data = client.get("/api/state").json()
                self.assertTrue(data["demo"])
                self.assertEqual(len(data["students"]), 4)
                self.assertEqual(sum(row["due"] for row in data["lessons"]), 1000)
        self.assertEqual(self.state()["lessons"], [])

    def simultaneous(self, path, body):
        ready = Barrier(2, timeout=10)

        def send():
            with TestClient(self.app, base_url=BASE) as client:
                ready.wait()
                return client.post(path, json=body).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(send) for _ in range(2)]
            self.assertEqual(sorted(f.result() for f in futures), [201, 409])

    def test_parallel_booking(self):
        self.simultaneous("/api/lessons", LESSON)
        self.assertEqual(len(self.state()["lessons"]), 1)

    def test_parallel_payment(self):
        self.schedule()
        self.finish()
        self.simultaneous("/api/lessons/1/payments", {"amount": 800})
        self.assertEqual(self.state()["lessons"][0]["due"], 400)
