"""TutorCRM desktop. The GUI reads and writes SQLite directly."""
import os
import sqlite3
import sys
import tempfile
import tkinter as tk
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from tkinter import messagebox, ttk

from tutorcrm.desk import Desk, parse_day

NAVY, BLUE, INK, SUB, BG = "#132b49", "#245bcb", "#172f4b", "#526680", "#f1f5fa"
DAYS = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")
TABS = ("Расписание", "Ученики", "К оплате")
DATE = "%d.%m.%Y"


def money(amount):
    return f"{amount:,} ₽".replace(",", " ")


def clock(value):
    return f"{value // 60:02}:{value % 60:02}"


def button(parent, text, command, primary=False):
    return tk.Button(
        parent, text=text, command=command, font=("Segoe UI", 10),
        fg="white" if primary else INK, bg=BLUE if primary else "white",
        activebackground="#d6e5fe", activeforeground=INK, relief="flat",
        padx=12, pady=6, bd=0, cursor="hand2", highlightthickness=0,
    )


class Editor:
    def __init__(self, parent, title, fields, save):
        win = self.win = tk.Toplevel(parent, bg=BG)
        win.withdraw()
        win.title(title)
        win.transient(parent)
        win.resizable(False, False)
        self.save = save
        self.values = {}
        self.inputs = {}
        container = tk.Frame(win, bg=BG, padx=22, pady=18)
        container.pack(fill="both")
        tk.Label(container, text=title, bg=BG, fg=INK, font=("Segoe UI", 15, "bold")).pack(anchor="w")
        for key, caption, value in fields:
            tk.Label(container, text=caption, bg=BG, fg=SUB).pack(anchor="w", pady=(9, 3))
            var = self.values[key] = tk.StringVar(win)
            if isinstance(value, list):
                widget = ttk.Combobox(container, state="readonly", values=value, textvariable=var)
                widget.current(0)
            else:
                widget = ttk.Entry(container, textvariable=var, width=38)
                var.set(value)
            widget.pack(fill="x", ipady=3)
            self.inputs[key] = widget
        self.error = tk.Label(container, fg="#ad302a", bg=BG, wraplength=335, justify="left")
        self.error.pack(anchor="w", pady=6)
        button(container, "Сохранить", self.submit, True).pack(side="right")
        button(container, "Назад", win.destroy).pack(side="left")
        win.bind("<Escape>", lambda e: win.destroy())
        win.bind("<Return>", lambda e: self.submit())
        win.update_idletasks()
        x = parent.winfo_rootx() + max(0, (parent.winfo_width() - win.winfo_reqwidth()) // 2)
        y = parent.winfo_rooty() + max(0, (parent.winfo_height() - win.winfo_reqheight()) // 2)
        win.geometry(f"+{max(0, x)}+{max(0, y)}")
        win.deiconify()
        win.grab_set()
        next(iter(self.inputs.values())).focus_set()

    def submit(self):
        try:
            self.save(**{k: v.get().strip() for k, v in self.values.items()})
        except (ValueError, LookupError, sqlite3.Error) as exc:
            self.error.config(text=str(exc))
            return
        self.win.destroy()


class Window:
    def __init__(self, root, folder):
        self.root = root
        self.desk = Desk(folder)
        self.day = date.today()
        self.tab = 0
        self.rows = {}
        root.title("TutorCRM")
        if os.name == "nt":
            root.iconbitmap(default=str(Path(__file__).resolve().parent / "assets" / "app.ico"))
        root.configure(bg=BG)
        root.option_add("*Font", ("Segoe UI", 10))
        root.minsize(850, 560)
        root.geometry("1010x680")
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure("Treeview", background="white", fieldbackground="white", foreground=INK,
                        rowheight=38, borderwidth=0, font=("Segoe UI", 10))
        style.configure("Treeview.Heading", background="#e2eaf5", foreground=SUB,
                        padding=7, relief="flat", font=("Segoe UI", 9, "bold"))
        style.map("Treeview", background=[("selected", "#d9e7ff")], foreground=[("selected", NAVY)])

        bar = tk.Frame(root, bg=NAVY, padx=20, pady=12)
        bar.pack(fill="x")
        tk.Label(bar, text="TutorCRM", font=("Segoe UI", 17, "bold"), fg="white", bg=NAVY).pack(side="left")
        self.mode = tk.Label(bar, fg="#a3dcff", bg=NAVY)
        self.mode.pack(side="left", padx=16)
        self.switch_button = button(bar, "", self.switch)
        self.switch_button.pack(side="right")
        if os.name == "nt":
            button(bar, "Папка с базами", lambda: os.startfile(folder)).pack(side="right", padx=8)

        body = tk.Frame(root, bg=BG, padx=20, pady=14)
        body.pack(fill="both", expand=True)
        nav = tk.Frame(body, bg=BG)
        nav.pack(fill="x")
        self.tabs = []
        for i, title in enumerate(TABS):
            tab = button(nav, title, lambda i=i: self.show(i))
            tab.pack(side="left", padx=(0, 5))
            self.tabs.append(tab)
        button(nav, "+ Занятие", self.lesson, True).pack(side="right")
        button(nav, "+ Ученик", self.student).pack(side="right", padx=8)

        self.week = tk.Frame(body, bg=BG)
        self.days = []
        for i in range(7):
            self.week.columnconfigure(i, weight=1, uniform="day")
            day = button(self.week, "", lambda i=i: self.choose(self.monday + timedelta(days=i)))
            day.grid(row=1, column=i, sticky="ew", padx=2)
            self.days.append(day)
        tools = tk.Frame(self.week, bg=BG)
        tools.grid(row=0, column=0, columnspan=7, sticky="ew", pady=8)
        self.date_button = button(tools, "", self.change_day)
        self.date_button.pack(side="left")
        button(tools, "Неделя →", lambda: self.choose(self.day + timedelta(days=7))).pack(side="right")
        button(tools, "Сегодня", lambda: self.choose(date.today())).pack(side="right", padx=6)
        button(tools, "← Неделя", lambda: self.choose(self.day - timedelta(days=7))).pack(side="right")

        self.stats = tk.Frame(body, bg=BG)
        self.stats.pack(fill="x", pady=(12, 8))
        self.numbers = []
        for i, color in enumerate((NAVY, "#087661", "#99450c")):
            self.stats.columnconfigure(i, weight=1, uniform="stat")
            label = tk.Label(self.stats, bg="white", fg=color, pady=9, font=("Segoe UI", 11, "bold"))
            label.grid(row=0, column=i, sticky="ew", padx=2)
            self.numbers.append(label)

        actions = tk.Frame(body, bg=BG)
        actions.pack(side="bottom", fill="x", pady=(10, 0))
        button(actions, "Обновить", self.refresh).pack(side="left")
        self.hint = tk.Label(actions, bg=BG, fg=SUB, wraplength=330, justify="left")
        self.hint.pack(side="left", padx=10)
        self.primary = button(actions, "", self.act, True)
        self.cancel = button(actions, "Отменить урок", lambda: self.finish("cancelled"))
        panel = tk.Frame(body, bg="white")
        panel.pack(fill="both", expand=True)
        self.table = ttk.Treeview(panel, show="headings", selectmode="browse", height=5)
        scrollbar = ttk.Scrollbar(panel, command=self.table.yview)
        self.table.config(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.table.pack(fill="both", expand=True)
        self.table.bind("<<TreeviewSelect>>", self.selection)
        self.table.bind("<Return>", lambda event: self.act())
        self.table.tag_configure("due", foreground="#99450c")
        self.table.tag_configure("cancelled", foreground="#78899d")
        root.bind("<F5>", lambda event: self.refresh())
        self.refresh()

    def show(self, tab):
        self.tab = tab
        self.refresh()

    def choose(self, day):
        if not 2000 <= day.year <= 2100:
            raise ValueError("Выберите дату с 2000 по 2100 год.")
        self.day = day
        self.show(0)

    def change_day(self):
        return Editor(self.root, "Перейти к дате", [("day", "Дата, ДД.ММ.ГГГГ", self.day.strftime(DATE))],
                      lambda day: self.choose(parse_day(day)))

    def switch(self):
        self.desk.activate(not self.desk.demo)
        self.choose(date.today())

    def refresh(self):
        state = self.desk.read()
        self.students = state["students"]
        lessons = state["lessons"]
        demo = self.desk.demo
        self.mode.config(text="Деморежим · пример" if demo else "Рабочая база")
        self.switch_button.config(text="Перейти в рабочую базу" if demo else "Открыть деморежим")
        for i, tab in enumerate(self.tabs):
            tab.config(bg=NAVY if i == self.tab else "white", fg="white" if i == self.tab else INK)

        if self.tab == 0:
            self.week.pack(fill="x", before=self.stats)
            self.monday = self.day - timedelta(days=self.day.weekday())
            counts = Counter(l["day"] for l in lessons if l["status"] != "cancelled")
            self.date_button.config(text=self.day.strftime(DATE) + "  ·  Изменить дату")
            for i, widget in enumerate(self.days):
                day = self.monday + timedelta(days=i)
                widget.config(text=f"{DAYS[i]}  {day:%d.%m}\nУроков  {counts[day.isoformat()]}",
                              fg="white" if day == self.day else INK,
                              bg=BLUE if day == self.day else "white")
            lessons = [row for row in lessons if row["day"] == self.day.isoformat()]
            count = f"Уроков за день    {counts[self.day.isoformat()]}"
        else:
            self.week.pack_forget()
            count = f"Учеников    {len(self.students)}"
        self.numbers[0].config(text=count)
        self.numbers[1].config(text="Внесено    " + money(sum(row["paid"] for row in lessons)))
        self.numbers[2].config(text="К оплате    " + money(sum(row["due"] for row in lessons)))

        self.table.delete(*self.table.get_children())
        if self.tab == 1:
            columns = [("Ученик", 210), ("Предмет", 200), ("За урок", 120), ("К оплате", 120)]
        else:
            columns = [("Время", 108), ("Ученик", 115), ("Предмет", 110), ("Статус", 105),
                       ("Цена", 76), ("Внесено", 76), ("Остаток", 76)]
            if self.tab == 2:
                columns.insert(0, ("Дата", 86))
        self.table.config(columns=[str(i) for i in range(len(columns))])
        for i, (name, width) in enumerate(columns):
            self.table.heading(str(i), text=name, anchor="w")
            self.table.column(str(i), width=width, minwidth=55, anchor="w")
        self.rows = {}
        if self.tab == 1:
            debts = Counter()
            for row in lessons:
                debts[row["student_id"]] += row["due"]
            for row in self.students:
                debt = debts[row["id"]]
                self.insert(row, [row["name"], row["subject"], money(row["fee"]), money(debt)],
                            "due" if debt else "done")
        else:
            for row in lessons:
                if self.tab == 2 and not row["due"]:
                    continue
                tag = "due" if row["due"] else row["status"]
                title = {"due": "К оплате", "done": "Оплачено", "planned": "В планах",
                         "cancelled": "Отменено"}[tag]
                start = row["start"]
                values = [f"{clock(start)}–{clock(start + row['duration'])}", row["name"],
                          row["subject"], title, money(row["fee"]), money(row["paid"]), money(row["due"])]
                if self.tab == 2:
                    values.insert(0, date.fromisoformat(row["day"]).strftime(DATE))
                self.insert(row, values, tag)
        self.selection()

    def insert(self, row, values, tag):
        key = self.table.insert("", "end", values=values, tags=(tag,))
        self.rows[key] = row

    def selected(self):
        keys = self.table.selection()
        return self.rows.get(keys[0]) if keys else None

    def selection(self, event=None):
        self.primary.pack_forget()
        self.cancel.pack_forget()
        row = self.selected()
        text = "Выберите строку для действий"
        if not self.rows:
            text = ("Нет занятий на эту дату", "Добавьте первого ученика", "Задолженностей нет")[self.tab]
        if row:
            text = row["name"] + " · " + row["subject"]
            action = None
            if self.tab == 1:
                action = "Назначить урок"
            elif row["status"] == "planned":
                action = "Проведено"
                self.cancel.pack(side="right", padx=(8, 0))
            elif row["due"]:
                action = "Внести оплату"
            if action:
                self.primary.config(text=action)
                self.primary.pack(side="right")
        self.hint.config(text=text)

    def student(self):
        def save(**values):
            self.desk.student(**values)
            self.show(1)
        return Editor(self.root, "Новый ученик", [
            ("name", "Имя", ""), ("subject", "Предмет", ""), ("fee", "За занятие, ₽", "1000")
        ], save)

    def lesson(self, selected=None):
        if not self.students:
            messagebox.showinfo("TutorCRM", "Сначала добавьте ученика.")
            return self.student()
        students = self.students
        def save(student, **values):
            item = students[editor.inputs["student"].current()]
            self.choose(self.desk.lesson(item["id"], **values))
        editor = Editor(self.root, "Новое занятие", [
            ("student", "Ученик", [s["name"] for s in students]),
            ("day", "Дата, ДД.ММ.ГГГГ", self.day.strftime(DATE)),
            ("start", "Начало, ЧЧ:ММ", "15:00"),
            ("duration", "Длительность, мин", "60"),
            ("fee", "За занятие, ₽", ""),
        ], save)
        combo = editor.inputs["student"]
        if selected:
            combo.current(students.index(selected))
        def price(event=None):
            editor.values["fee"].set(students[combo.current()]["fee"])
        combo.bind("<<ComboboxSelected>>", price)
        price()
        return editor

    def finish(self, status):
        row = self.selected()
        if not row or self.tab == 1 or row["status"] != "planned":
            return
        question = "Отметить урок проведённым?" if status == "done" else "Отменить занятие?"
        if messagebox.askyesno("TutorCRM", f"{row['name']} · {clock(row['start'])}\n{question}"):
            self.desk.finish(row["id"], status)
            self.refresh()

    def act(self):
        row = self.selected()
        if not row:
            return
        if self.tab == 1:
            return self.lesson(row)
        if row["status"] == "planned":
            self.finish("done")
        elif row["due"]:
            def save(amount):
                self.desk.pay(row["id"], amount)
                self.refresh()
            return Editor(self.root, "Оплата занятия", [
                ("amount", f"{row['name']} · к оплате {money(row['due'])}", str(row["due"]))
            ], save)


def self_test():
    from unittest.mock import patch

    with tempfile.TemporaryDirectory() as tmp:
        root = tk.Tk()
        root.withdraw()
        ui = Window(root, Path(tmp))
        root.update()
        assert ui.desk.demo and len(ui.students) == 4
        ui.switch()
        assert not ui.students and not ui.rows
        editor = ui.student()
        editor.values["name"].set("Ирина")
        editor.values["subject"].set("Физика")
        editor.submit()
        assert ui.tab == 1 and len(ui.rows) == 1

        def select_first():
            ui.table.selection_set(next(iter(ui.rows)))
            ui.selection()

        select_first()
        editor = ui.act()
        editor.submit()
        assert ui.tab == 0 and len(ui.rows) == 1
        select_first()
        with patch.object(messagebox, "askyesno", return_value=True):
            ui.act()
        ui.show(2)
        select_first()
        editor = ui.act()
        editor.values["amount"].set("400")
        editor.submit()
        assert next(iter(ui.rows.values()))["due"] == 600
        ui.switch()
        assert len(ui.students) == 4
        ui.switch()
        assert len(ui.students) == 1 and next(iter(ui.rows.values()))["due"] == 600
        assert "uvicorn" not in sys.modules and "webbrowser" not in sys.modules
        root.destroy()


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        try:
            self_test()
        except Exception:
            import traceback
            Path("self-test-error.txt").write_text(traceback.format_exc(), encoding="utf-8")
            raise SystemExit(1)
    else:
        root = tk.Tk()
        root.withdraw()
        root.report_callback_exception = lambda cls, err, tb: messagebox.showerror("TutorCRM", str(err))
        try:
            Window(root, Path(os.getenv("LOCALAPPDATA", Path.home())) / "TutorCRM")
            root.deiconify()
            root.mainloop()
        except Exception as exc:
            messagebox.showerror("TutorCRM", str(exc))
            raise SystemExit(1)
