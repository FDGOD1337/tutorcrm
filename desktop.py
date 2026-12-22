"""Offline weekly schedule and payments using Qt Widgets and SQLite."""

import os
import sqlite3
import tempfile
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

from PySide6.QtCore import QDate, QMimeData, Qt
from PySide6.QtGui import QDrag
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDateEdit,
    QDialog,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from tutorcrm.desk import Desk, parse_day
from report_ui import Summary
from scaling import dimensions, Form
from ui import Base, Grid, box, button, label, launch, open_path

DAYS = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")
MONTHS = "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()
DATE = "%d.%m.%Y"
ACCENTS = ("#255ACB", "#1749BC", "#E8F0FF", "#FFFFFF", "#8BB9FF", "#ACD0FF", "#233954", "#0F2244")


def money(value):
    return f"{value:,} ₽".replace(",", " ")


def clock(minutes):
    return f"{minutes//60:02}:{minutes%60:02}"


def day_title(day):
    return f"{day.day} {MONTHS[day.month-1]}"


class Editor(Form):
    def __init__(self, owner, title, fields, save):
        super().__init__(owner)
        self.setWindowTitle(title)
        self.save = save
        self.inputs = {}
        layout = self.form
        layout.setContentsMargins(24, 22, 24, 22)
        layout.setSpacing(9)
        layout.addWidget(label(title, "heading"))
        for key, caption, value in fields:
            layout.addSpacing(4)
            layout.addWidget(label(caption, "field"))
            if isinstance(value, list):
                widget = QComboBox()
                widget.addItems(value)
            elif isinstance(value, date):
                widget = QDateEdit(QDate(value.year, value.month, value.day))
                widget.setCalendarPopup(True)
                widget.setDisplayFormat("dd.MM.yyyy")
                widget.setDateRange(QDate(2000, 1, 1), QDate(2100, 12, 31))
            else:
                widget = QLineEdit(str(value))
            widget.setAccessibleName(caption)
            self.inputs[key] = widget
            layout.addWidget(widget)
        self.error = label()
        self.error.setStyleSheet("color:" + owner.colors["tones"]["bad"][1])
        self.error.setWordWrap(True)
        layout.addWidget(self.error)
        bar, row = box(True)
        row.addWidget(button("Назад", self.reject))
        row.addStretch()
        accept = button("Сохранить", self.submit, "primary")
        accept.setDefault(True)
        row.addWidget(accept)
        layout.addWidget(bar)

    def showEvent(self, event):
        self.fit_form(430)
        super().showEvent(event)

    def submit(self):
        data = {}
        for key, widget in self.inputs.items():
            if isinstance(widget, QComboBox):
                data[key] = widget.currentIndex()
            elif isinstance(widget, QDateEdit):
                data[key] = widget.date().toString("dd.MM.yyyy")
            else:
                data[key] = widget.text().strip()
        try:
            self.save(**data)
        except (ValueError, LookupError, sqlite3.Error) as exc:
            self.error.setText(str(exc))
            self.view.ensureWidgetVisible(self.error)
            return
        self.accept()


class Schedule(Grid):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragOnly)

    def startDrag(self, actions):
        lesson = self.owner.selected()
        if self.owner.tab != 0 or not lesson or lesson["status"] != "planned":
            return
        mime = QMimeData()
        mime.setData("application/x-tutorcrm-lesson", str(lesson["id"]).encode())
        drag = QDrag(self)
        drag.setMimeData(mime)
        mime_rect = self.visualRect(self.currentIndex())
        drag.setPixmap(self.viewport().grab(mime_rect))
        drag.exec(Qt.MoveAction)


class DayButton(QPushButton):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.setObjectName("day")
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        dimensions(self, min_height=58)
        self.setAcceptDrops(True)
        self.clicked.connect(lambda: owner.choose(self.day))

    def dragEnterEvent(self, event):
        if (
            event.source() is self.owner.table
            and self.day != self.owner.day
            and event.mimeData().hasFormat("application/x-tutorcrm-lesson")
        ):
            self.setStyleSheet("border:2px solid " + self.owner.colors["accent"])
            event.acceptProposedAction()

    def dragLeaveEvent(self, event):
        self.setStyleSheet("")

    def dropEvent(self, event):
        self.setStyleSheet("")
        lesson = self.owner.selected()
        if (
            event.source() is self.owner.table
            and lesson
            and self.owner.tab == 0
            and bytes(event.mimeData().data("application/x-tutorcrm-lesson"))
            == str(lesson["id"]).encode()
        ):
            event.acceptProposedAction()
            self.owner.move_lesson(lesson, self.day)


class Window(Base):
    preset_title, preset_icon = "Занятия", "calendar"
    preset_items = [
        ("fee", "Цена для нового ученика, ₽", "1000"),
        ("duration", "Длительность, мин", "60"),
        ("start", "Начало, ЧЧ:ММ", "15:00"),
    ]
    preset_hint = "Значения подставляются в новые формы. Стоимость занятий существующих учеников не изменится."
    instructions = [
        "Для серии уроков укажите число недель. Перенос и отмена затронут только выбранный урок.",
        "Отметьте занятие проведённым и внесите сумму и дату платежа. Допускается частичная оплата.",
        "«Итоги» показывают начисления по дате урока и поступления по дате платежа. Копия базы — в настройках занятий.",
    ]

    def validate_presets(self, values):
        from tutorcrm.desk import minutes, number

        number(values["fee"], "Стоимость")
        length = number(values["duration"], "Длительность", 15, 240)
        if minutes(values["start"]) + length > 1440:
            raise ValueError("Урок должен закончиться до конца дня.")

    def extra_shortcuts(self):
        return [
            ("Ctrl+R", "Итоги за период", lambda: self.show_tab(3)),
            ("Ctrl+N", "Новое занятие", self.new_lesson),
            ("Ctrl+Shift+N", "Новый ученик", lambda: self.student().exec()),
            ("Ctrl+T", "Перейти к сегодняшнему дню", lambda: self.choose(date.today())),
        ]

    def backup_dialog(self, parent):
        from PySide6.QtWidgets import QFileDialog
        from datetime import datetime

        name = f"{self.desk.path.stem}-{datetime.now():%Y-%m-%d_%H-%M-%S}.sqlite3"
        path = QFileDialog.getSaveFileName(
            parent,
            "Сохранить копию базы",
            name,
            "SQLite (*.sqlite3)",
            options=QFileDialog.DontConfirmOverwrite,
        )[0]
        if path:
            target = Path(path)
            if target.suffix.lower() != ".sqlite3":
                target = Path(str(target) + ".sqlite3")
            try:
                self.desk.backup(target)
            except FileExistsError:
                QMessageBox.warning(
                    parent, "Резервная копия", "Файл уже существует. Выберите другое имя."
                )
            except (OSError, sqlite3.Error) as exc:
                QMessageBox.warning(parent, "Не удалось сохранить копию", str(exc))
            else:
                QMessageBox.information(
                    parent, "Резервная копия", f"Копия базы сохранена.\n{target}"
                )

    def __init__(self, folder=None, test=False):
        super().__init__("TutorCRM", "Занятия и оплаты", ACCENTS, test)
        self.desk = Desk(folder or Path(os.getenv("LOCALAPPDATA", Path.home())) / "TutorCRM")
        self.day = date.today()
        self.tab = 0
        self.rows = []
        self.mode = label("", "tag")
        self.switch_button = button("", self.switch, symbol="swap")
        folder_button = button("", lambda: open_path(self.desk.folder), "square", "folder")
        folder_button.setToolTip("Папка с базами")
        dimensions(folder_button, width=36, height=36)
        for w in (self.mode, self.switch_button, folder_button):
            self.bar.insertWidget(self.bar.count() - 3, w)

        nav, row = box(True, gap=6)
        self.tabs = []
        for i, title in enumerate(("Расписание", "Ученики", "К оплате", "Итоги")):
            b = button(title, lambda i=i: self.show_tab(i), "tab")
            b.setCheckable(True)
            self.tabs.append(b)
            row.addWidget(b)
        row.addStretch()
        row.addWidget(button("Ученик", lambda: self.student().exec(), symbol="plus"))
        row.addWidget(button("Занятие", self.new_lesson, "primary", "plus"))
        self.body.addWidget(nav)

        self.week, calendar = box(kind="card", margin=15, gap=12)
        tools, line = box(True, gap=7)
        self.caption = label("", "heading")
        line.addWidget(self.caption)
        line.addStretch()
        line.addWidget(button("К дате", lambda: self.date_dialog().exec(), symbol="calendar"))
        line.addWidget(button("Сегодня", lambda: self.choose(date.today())))
        for direction, symbol in [(-1, "left"), (1, "right")]:
            step = button(
                "",
                lambda d=direction: self.choose(self.day + timedelta(days=7 * d)),
                "square",
                symbol,
            )
            step.setToolTip("Прошлая неделя" if direction < 0 else "Следующая неделя")
            dimensions(step, width=36, height=36)
            line.addWidget(step)
        calendar.addWidget(tools)
        days, strip = box(True, gap=8)
        self.days = [DayButton(self) for _ in DAYS]
        for b in self.days:
            strip.addWidget(b, 1)
        calendar.addWidget(days)
        self.body.addWidget(self.week)

        stats, numbers = box(True, gap=12)
        self.stats = []
        for i in range(3):
            tile, values = box(True, "tint" if i == 0 else "card", 15)
            title = label("", "muted")
            value = label("", "metric")
            values.addWidget(title)
            values.addStretch()
            values.addWidget(value)
            numbers.addWidget(tile, 1)
            self.stats.append((title, value))
        self.body.addWidget(stats)
        self.stats_widget = stats

        panel, layout = box(kind="card", margin=16, gap=10)
        self.body.addWidget(panel, 1)
        self.main_panel = panel
        self.summary = Summary(self)
        self.body.addWidget(self.summary.widget, 1)
        title_bar, row = box(True)
        self.title = label("", "heading")
        row.addWidget(self.title)
        row.addStretch()
        row.addWidget(button("Обновить", self.refresh, symbol="reload"))
        layout.addWidget(title_bar)
        self.table = Schedule(self)
        layout.addWidget(self.table, 1)
        self.empty = label("", "muted")
        self.empty.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.empty, 1)
        actions, row = box(True)
        self.hint = label("", "muted")
        self.hint.setWordWrap(True)
        row.addWidget(self.hint, 1)
        self.reschedule = button("Перенести", self.reschedule_dialog, symbol="calendar")
        self.cancel = button("Отменить урок", lambda: self.finish("cancelled"))
        self.primary = button("", self.act, "primary")
        row.addWidget(self.reschedule)
        row.addWidget(self.cancel)
        row.addWidget(self.primary)
        layout.addWidget(actions)
        self.restyle()
        self.refresh()
        self.resize(1080, 728)
        self.setMinimumSize(420, 300)
        from preferences import install

        install(self)

    def apply_options(self, previous):
        super().apply_options(previous)
        self.summary.table.verticalHeader().setDefaultSectionSize(
            self.table.verticalHeader().defaultSectionSize()
        )

    def show_tab(self, index):
        if index == 3 and self.tab != 3:
            self.summary.start(self.day)
        self.tab = index
        self.refresh()

    def choose(self, day):
        if not 2000 <= day.year <= 2100:
            raise ValueError("Выберите дату с 2000 по 2100 год.")
        self.day = day
        self.show_tab(0)

    def switch(self):
        self.desk.activate(not self.desk.demo)
        self.choose(date.today())

    def refresh(self):
        data = self.desk.read()
        self.students = data["students"]
        lessons = data["lessons"]
        self.mode.setText("Деморежим" if self.desk.demo else "Рабочая база")
        self.switch_button.setText("В рабочую базу" if self.desk.demo else "В деморежим")
        for i, b in enumerate(self.tabs):
            b.setChecked(i == self.tab)
        self.week.setVisible(self.tab == 0)
        self.main_panel.setVisible(self.tab != 3)
        self.stats_widget.setVisible(self.tab != 3)
        self.summary.widget.setVisible(self.tab == 3)
        if self.tab == 3:
            self.summary.refresh()
            return
        if self.tab == 0:
            counts = Counter(l["day"] for l in lessons if l["status"] != "cancelled")
            monday = self.day - timedelta(days=self.day.weekday())
            sunday = monday + timedelta(days=6)
            self.caption.setText(f"{day_title(monday)} — {day_title(sunday)} {sunday.year}")
            for i, b in enumerate(self.days):
                b.day = monday + timedelta(days=i)
                count = counts[b.day.isoformat()]
                suffix = "урок" if count == 1 else "урока" if 2 <= count <= 4 else "уроков"
                b.setText(
                    f"{DAYS[i]}   {b.day:%d.%m}\n" + (f"{count} {suffix}" if count else "Свободно")
                )
                b.setChecked(b.day == self.day)
                b.setEnabled(2000 <= b.day.year <= 2100)
            lessons = [l for l in lessons if l["day"] == self.day.isoformat()]
            first = ("Уроков за день", str(counts[self.day.isoformat()]))
        else:
            first = ("Учеников", str(len(self.students)))
        metrics = [
            first,
            (
                "За эти уроки" if self.tab == 0 else "Внесено",
                money(sum(l["paid"] for l in lessons)),
            ),
            ("К оплате", money(sum(l["due"] for l in lessons))),
        ]
        for (title, value), (caption, number) in zip(self.stats, metrics):
            title.setText(caption)
            value.setText(number)
        self.title.setText(
            [f"Занятия · {day_title(self.day)}", "Все ученики", "Занятия с долгом"][self.tab]
        )
        values = []
        if self.tab == 1:
            self.rows = self.students
            debts = Counter()
            for lesson in lessons:
                debts[lesson["student_id"]] += lesson["due"]
            for s in self.students:
                due = debts[s["id"]]
                values.append(
                    [
                        s["name"],
                        s["subject"],
                        money(s["fee"]),
                        money(due),
                        ("Есть долг", "warn") if due else ("Нет долга", "ok"),
                    ]
                )
            self.table.fill(
                ["Ученик", "Предмет", "За занятие", "К оплате", "Статус"],
                values,
                [0, 0, 130, 130, 140],
                (2, 3),
            )
        else:
            self.rows = [l for l in lessons if self.tab == 0 or l["due"]]
            heads = ["Время", "Ученик", "Предмет", "Статус", "Стоимость", "Внесено", "Остаток"]
            widths = [123, 0, 0, 133, 115, 106, 106]
            if self.tab == 2:
                heads.insert(0, "Дата")
                widths.insert(0, 104)
            for l in self.rows:
                title = {
                    "planned": ("В планах", "info"),
                    "cancelled": ("Отменено", "neutral"),
                    "done": ("К оплате", "warn") if l["due"] else ("Оплачено", "ok"),
                }[l["status"]]
                start = l["start"]
                row = [
                    f"{clock(start)} – {clock(start+l['duration'])}",
                    l["name"],
                    l["subject"],
                    title,
                    money(l["fee"]),
                    money(l["paid"]) if l["paid"] else "—",
                    money(l["due"]) if l["due"] else "—",
                ]
                if self.tab == 2:
                    row.insert(0, date.fromisoformat(l["day"]).strftime(DATE))
                values.append(row)
            self.table.fill(heads, values, widths, range(len(heads) - 3, len(heads)))
        self.table.setVisible(bool(values))
        self.empty.setVisible(not values)
        self.empty.setText(
            ["На этот день занятий нет", "Добавьте первого ученика", "Задолженностей нет"][self.tab]
        )
        self.table.selectionModel().selectionChanged.connect(self.selection)
        self.selection()

    def selected(self):
        rows = self.table.selectionModel().selectedRows()
        return self.rows[rows[0].row()] if rows else None

    def selection(self):
        item = self.selected()
        self.reschedule.hide()
        self.cancel.hide()
        self.primary.hide()
        text = "Выберите строку для действий."
        if self.tab == 0:
            text = "Выберите урок для действий или перетащите запланированный урок на другой день."
        if item:
            text = item["name"] + " · " + item["subject"]
            action = None
            if self.tab == 1:
                action = "Назначить урок"
            elif item["status"] == "planned":
                self.reschedule.show()
                self.cancel.show()
                action = "Проведено"
            elif item["due"]:
                action = "Внести оплату"
            if action:
                self.primary.setText(action)
                self.primary.show()
        self.hint.setText(text if self.rows else "")

    def date_dialog(self, initial=None, on_select=None):
        return Editor(
            self,
            "Выберите дату",
            [("day", "Дата", initial or self.day)],
            lambda day: (on_select or self.choose)(parse_day(day)),
        )

    def student(self):
        def save(**fields):
            self.desk.student(**fields)
            self.show_tab(1)

        return Editor(
            self,
            "Новый ученик",
            [
                ("name", "Имя", ""),
                ("subject", "Предмет", ""),
                ("fee", "Стоимость занятия, ₽", self.options["fee"]),
            ],
            save,
        )

    def new_lesson(self):
        if not self.students:
            if self.student().exec() != QDialog.Accepted:
                return
        self.lesson().exec()

    def lesson(self, selected=None):
        students = self.students

        def save(student, **fields):
            self.choose(self.desk.lesson(students[student]["id"], **fields))

        editor = Editor(
            self,
            "Новое занятие",
            [
                ("student", "Ученик", [s["name"] for s in students]),
                ("day", "Дата", self.day),
                ("start", "Начало, ЧЧ:ММ", self.options["start"]),
                ("duration", "Длительность, мин", self.options["duration"]),
                ("fee", "Стоимость, ₽", students[0]["fee"]),
                ("weeks", "Сколько недель подряд, включая первую (1–52)", "1"),
            ],
            save,
        )
        combo = editor.inputs["student"]
        combo.currentIndexChanged.connect(
            lambda i: editor.inputs["fee"].setText(str(students[i]["fee"]))
        )
        if selected:
            combo.setCurrentIndex(students.index(selected))
        repeat = editor.inputs["weeks"]
        info = label("", "muted")
        info.setWordWrap(True)
        editor.form.insertWidget(editor.form.count() - 2, info)

        def preview():
            n = repeat.text().strip()
            if not n.isdecimal() or len(n) > 2 or not 1 <= int(n) <= 52:
                info.setText("Укажите целое число от 1 до 52.")
                return
            first = editor.inputs["day"].date().toPython()
            last = first + timedelta(weeks=int(n) - 1)
            fee = editor.inputs["fee"].text().strip()
            cost = "  ·  " + money(int(fee) * int(n)) if fee.isdecimal() and len(fee) <= 7 else ""
            info.setText(
                ("Разовое занятие" if int(n) == 1 else f"Еженедельно по {last:%d.%m.%Y}") + cost
            )

        repeat.setMaxLength(2)
        repeat.textChanged.connect(preview)
        editor.inputs["day"].dateChanged.connect(preview)
        editor.inputs["fee"].textChanged.connect(preview)
        preview()
        return editor

    def payment(self, item):
        def save(amount, paid_on):
            self.desk.pay(item["id"], amount, paid_on)
            self.refresh()

        return Editor(
            self,
            "Оплата занятия",
            [
                ("amount", f"{item['name']} · к оплате {money(item['due'])}", item["due"]),
                ("paid_on", "Дата поступления", date.today()),
            ],
            save,
        )

    def confirm(self, text):
        return (
            QMessageBox.question(
                self, "Подтверждение", text, QMessageBox.Yes | QMessageBox.No, QMessageBox.No
            )
            == QMessageBox.Yes
        )

    def reschedule_dialog(self):
        item = self.selected()
        if not item or self.tab != 0 or item["status"] != "planned":
            return

        def save(day):
            self.desk.move(item, day)
            self.choose(parse_day(day))

        Editor(
            self,
            "Перенести занятие",
            [("day", item["name"] + " · " + clock(item["start"]), self.day)],
            save,
        ).exec()

    def move_lesson(self, item, day):
        if self.confirm(
            f"Перенести урок на {day:%d.%m.%Y}?\n{item['name']} · {clock(item['start'])}"
        ):
            self.desk.move(item, day.strftime(DATE))
            self.choose(day)

    def finish(self, status):
        item = self.selected()
        if item and self.tab == 0 and item["status"] == "planned":
            prompt = "Отметить урок проведённым?" if status == "done" else "Отменить занятие?"
            if self.confirm(f"{prompt}\n{item['name']} · {clock(item['start'])}"):
                self.desk.finish(item["id"], status)
                self.refresh()

    def act(self):
        item = self.selected()
        if not item:
            return
        if self.tab == 1:
            self.lesson(item).exec()
        elif item["status"] == "planned":
            self.finish("done")
        elif item["due"]:
            self.payment(item).exec()


def check(app):
    with tempfile.TemporaryDirectory() as tmp:
        win = Window(tmp, test=True)
        win.show()
        win.zoom_choice.textActivated.emit("125%")
        app.processEvents()
        assert win.gear.width() == 45 and win.options["zoom"] == "125%"
        win.zoom.change(0)
        assert win.gear.width() == 36 and win.options["zoom"] == "100%"
        from preferences import Preferences

        panel = Preferences(win, 2)
        panel.show()
        app.processEvents()
        assert panel.stack.currentIndex() == 2 and not panel.grab().isNull()
        panel.reject()
        app.processEvents()
        assert win.desk.demo and len(win.students) == 4
        win.theme.click()
        assert win.dark and not win.grab().isNull()
        win.switch()
        assert not win.students
        editor = win.student()
        editor.inputs["name"].setText("Ирина")
        editor.inputs["subject"].setText("Физика")
        editor.submit()
        win.table.selectRow(0)
        editor = win.lesson(win.selected())
        editor.submit()
        assert len(win.rows) == 1
        win.table.selectRow(0)
        win.confirm = lambda prompt: True
        assert win.table.model().flags(win.table.currentIndex()) & Qt.ItemIsDragEnabled
        tomorrow = win.day + timedelta(days=1)
        win.move_lesson(win.selected(), tomorrow)
        assert win.day == tomorrow
        win.table.selectRow(0)
        win.act()
        win.show_tab(2)
        win.table.selectRow(0)
        editor = win.payment(win.selected())
        editor.inputs["amount"].setText("400")
        editor.submit()
        assert win.rows[0]["due"] == 600
        win.switch()
        win.switch()
        win.show_tab(2)
        assert len(win.students) == 1 and win.rows[0]["due"] == 600
        win.choose(tomorrow)
        win.tabs[3].click()
        app.processEvents()
        panel = win.summary
        assert panel.data.totals.due == 600
        for period in ("month", "year", "week"):
            panel.periods[period].click()
            assert panel.data.totals.earned == 1000
        from tutorcrm.workbook import export
        from openpyxl import load_workbook

        dest = Path(tmp) / "Итоги.xlsx"
        export(panel.data, dest)
        book = load_workbook(dest)
        assert book["По ученикам"]["F5"].value == 600
        book.close()
        panel.go(date.today())
        panel.show_detail(2)
        assert panel.data.totals.received == 400
        panel.jump(panel.table.model().index(0, 0))
        assert win.tab == 0 and win.selected()["due"] == 600
        win.close()


if __name__ == "__main__":
    launch(Window, check)
