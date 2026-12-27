"""Run via python -m tests.browser_smoke with Chromium installed in Playwright."""
import socket
import tempfile
import threading
import time
from datetime import date
from pathlib import Path

import uvicorn
from playwright.sync_api import expect, sync_playwright

from tutorcrm.api import create_app


def check(url):
    shots = Path("screenshots")
    shots.mkdir(exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1230, "height": 930}, locale="ru-RU")
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(url)
        page.locator("#today").click()
        expect(page.locator(".item")).to_have_count(4)
        page.screenshot(path=shots / "schedule.png", full_page=True)
        page.set_viewport_size({"width": 375, "height": 812})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.screenshot(path=shots / "phone.png", full_page=True)
        page.locator('[data-tab="due"]').click()
        receipts = []

        def lose_first_response(route):
            # The first payment commits, but the browser never receives its receipt.
            response = route.fetch()
            receipts.append((route.request.headers["idempotency-key"], response.status))
            if len(receipts) == 1:
                route.abort()
            else:
                route.fulfill(response=response)

        page.route("**/api/lessons/*/payments", lose_first_response)
        page.get_by_role("button", name="Внести оплату", exact=True).click()
        page.locator('[name="amount"]').fill("200")
        page.locator("#save").click()
        expect(page.locator("#error")).to_contain_text("Повторите ту же сумму")
        page.locator("#save").click()
        expect(page.locator(".item .amount b")).to_contain_text("800")
        page.get_by_role("button", name="Внести оплату", exact=True).click()
        expect(page.locator('[name="amount"]')).to_have_value("800")
        page.locator("#save").click()
        expect(page.locator(".empty")).to_have_text("Все проведённые уроки оплачены")
        assert [status for _, status in receipts] == [201, 200, 201]
        assert receipts[0][0] == receipts[1][0] != receipts[2][0]
        page.locator("#new-student").click()
        page.locator('[name="name"]').fill("Тест")
        page.locator('[name="subject"]').fill("Алгебра")
        page.locator("#save").click()
        expect(page.locator(".item")).to_have_count(5)
        page.locator(".item").filter(has_text="Тест").get_by_role("button").click()
        page.locator('[name="day"]').fill(date.today().isoformat())
        page.locator('[name="time"]').fill("10:00")
        page.locator("#save").click()
        expect(page.locator("#error")).to_contain_text("Время занято")
        page.locator('[name="time"]').fill("08:00")
        page.locator("#save").click()
        row = page.locator(".item").filter(has_text="Тест")
        row.get_by_text("Проведено", exact=True).click()
        page.locator("#save").click()
        expect(row.locator(".tag")).to_have_text("К оплате")
        page.reload()
        expect(row.locator(".tag")).to_have_text("К оплате")
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temp, socket.socket() as sock:
        app = create_app(Path(temp) / "browser.sqlite3", demo=True)
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.05)
            assert server.started
            check(f"http://127.0.0.1:{sock.getsockname()[1]}/")
        finally:
            server.should_exit = True
            thread.join(timeout=5)
