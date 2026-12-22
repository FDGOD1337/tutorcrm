"""Windowed launcher for a single-user TutorCRM installation."""
import json
import os
import socket
import sys
import tempfile
import threading
import time
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import messagebox, ttk
from urllib.request import ProxyHandler, build_opener

import uvicorn

from tutorcrm.api import create_app


class LocalServer:
    def __init__(self, folder, demo):
        self.demo = demo
        self.database = folder / ("demo.sqlite3" if demo else "tutor.sqlite3")
        app = create_app(self.database, demo=demo)
        config = uvicorn.Config(
            app, host="127.0.0.1", log_config=None, access_log=False,
            proxy_headers=False, loop="asyncio", http="h11", ws="none",
        )
        self.server = uvicorn.Server(config)
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{self.sock.getsockname()[1]}"
        self.thread = threading.Thread(
            target=self.server.run, kwargs={"sockets": [self.sock]}, daemon=True
        )
        self.thread.start()
        for _ in range(200):
            if self.server.started:
                return
            if not self.thread.is_alive():
                break
            time.sleep(0.05)
        self.stop()
        raise RuntimeError("Не удалось запустить локальный сервер.")

    def stop(self):
        self.server.should_exit = True
        self.thread.join(timeout=8)
        if self.thread.is_alive():
            raise RuntimeError("Сервер ещё занят. Завершите запрос и повторите попытку.")
        self.sock.close()


class Launcher:
    def __init__(self, root, folder, test=False):
        self.root, self.folder, self.test = root, folder, test
        self.current = None
        self.preference = folder / "mode.txt"
        if os.name == "nt":
            root.iconbitmap(default=str(Path(__file__).resolve().parent / "assets" / "app.ico"))
        root.title("TutorCRM")
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self.close)
        box = ttk.Frame(root, padding=22)
        box.pack(fill="both")
        ttk.Label(box, text="TutorCRM", font=("Segoe UI", 19, "bold")).pack(anchor="w")
        self.status = ttk.Label(box, font=("Segoe UI", 11, "bold"))
        self.status.pack(anchor="w", pady=(12, 6))
        self.address = tk.StringVar()
        ttk.Entry(box, textvariable=self.address, width=48, state="readonly").pack(fill="x")
        ttk.Label(box, text="Оставьте это окно открытым, пока работаете в браузере.").pack(
            anchor="w", pady=10
        )
        ttk.Button(box, text="Открыть в браузере", command=self.open).pack(fill="x")
        self.change = ttk.Button(box, command=self.switch)
        self.change.pack(fill="x", pady=6)
        ttk.Button(box, text="Папка с базами", command=lambda: os.startfile(folder)).pack(fill="x")
        ttk.Button(box, text="Завершить работу", command=self.close).pack(fill="x", pady=(12, 0))
        demo = not self.preference.exists() or self.preference.read_text().strip() != "work"
        self.start(demo)

    def start(self, demo):
        self.current = LocalServer(self.folder, demo)
        self.address.set(self.current.url)
        self.status.config(text="Деморежим · вымышленные данные" if demo else "Рабочая база")
        self.change.config(text="Перейти в рабочую базу" if demo else "Открыть деморежим")
        if not self.test:
            self.root.after(150, self.open)

    def open(self):
        if self.current and not webbrowser.open(self.current.url):
            messagebox.showinfo("TutorCRM", "Скопируйте адрес из окна в браузер.")

    def switch(self):
        demo = not self.current.demo
        self.current.stop()
        self.current = None
        try:
            self.start(demo)
            self.preference.write_text("demo" if demo else "work")
        except Exception as exc:
            self.close()
            raise RuntimeError("Не удалось переключить режим") from exc

    def close(self):
        if self.current:
            self.current.stop()
            self.current = None
        self.root.destroy()


def self_test(root):
    root.withdraw()
    client = build_opener(ProxyHandler({}))
    with tempfile.TemporaryDirectory() as tmp:
        ui = Launcher(root, Path(tmp), test=True)
        try:
            root.update()
            for demo in (True, False):
                if not demo:
                    ui.switch()
                url = ui.current.url
                with client.open(url + "/api/state", timeout=5) as res:
                    state = json.load(res)
                    assert state["demo"] == demo
                    assert len(state["students"]) == (4 if demo else 0)
                for suffix in ("/", "/static/style.css", "/static/app.js"):
                    with client.open(url + suffix, timeout=5) as res:
                        assert res.status == 200 and res.read()
        finally:
            ui.close()


def checked_test(check):
    """Avoid an unhandled GUI error dialog on a headless CI worker."""
    try:
        check()
    except Exception:
        import traceback
        Path("self-test-error.txt").write_text(traceback.format_exc(), encoding="utf-8")
        raise SystemExit(1)


if __name__ == "__main__":
    root = tk.Tk()
    testing = "--self-test" in sys.argv
    if testing:
        checked_test(lambda: self_test(root))
    else:
        root.withdraw()
        root.report_callback_exception = lambda cls, err, tb: messagebox.showerror(
            "TutorCRM", str(err)
        )
        try:
            directory = Path(os.getenv("LOCALAPPDATA", Path.home())) / "TutorCRM"
            directory.mkdir(exist_ok=True, parents=True)
            Launcher(root, directory)
            root.deiconify()
            root.mainloop()
        except Exception as exc:
            messagebox.showerror("TutorCRM", str(exc))
            raise SystemExit(1)
