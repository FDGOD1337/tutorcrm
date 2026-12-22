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

from tutorcrm.desk import Desk, parse_day, price
from month_ui import Month, swatch
from actions_ui import ContextActions, bind_rows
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


class Window(ContextActions, Base):
    preset_title, preset_icon = "Занятия", "calendar"
    preset_items = [
        ("fee", "Ставка нового ученика, ₽", "1000"),
        ("duration", "Длительность, мин", "60"),
        ("start", "Начало, ЧЧ:ММ", "15:00"),
    ]
    preset_hint = "Значения подставляются в новые формы. Стоимость занятий существующих учеников не изменится."
    instructions = [
        "Правый клик по записи открывает действия. Delete — удаление с подтверждением. "
        "Последнее удаление можно отменить до закрытия или переключения базы.",
        "«Месяц» показывает занятия по цветам учеников. Выберите дату для перехода к урокам.",
        "Укажите цену за час или за занятие в карточке. Почасовая цена зависит от длительности.",
        "Выберите урок и нажмите «Изменить». Для разовой цены введите сумму вручную.",
        "Для серии укажите число недель. Перенос и отмена затрагивают один урок.",
        "Для исправления выберите проведённый урок и откройте «Платежи».",
        "В рабочей базе копия и восстановление находятся в настройках занятий.",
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
        for i, title in enumerate(("Расписание", "Ученики", "К оплате", "Итоги", "Месяц")):
            b = button(title, lambda i=i: self.show_tab(i), "tab")
            b.setCheckable(True)
            self.tabs.append(b)
            row.insertWidget(1 if i == 4 else row.count(), b)
        row.addStretch()
        row.addWidget(button("Ученик", lambda: self.student().exec(), symbol="plus"))
        row.addWidget(button("Занятие", self.new_lesson, "primary", "plus"))
        self.body.addWidget(nav)
        self.restore_action = button("Отменить последнее удаление", self.undo_deletion, "subtle")
        self.body.addWidget(self.restore_action)
        self.month = Month(self)
        self.body.addWidget(self.month.widget, 1)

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
        self.search = QLineEdit()
        self.search.setPlaceholderText("Поиск по имени или предмету")
        self.search.setAccessibleName(self.search.placeholderText())
        self.search.setClearButtonEnabled(True)
        dimensions(self.search, width=280, height=36)
        self.search.textChanged.connect(self.filter_students)
        self.archive_filter = button("Архив", self.toggle_archive, "tab")
        self.archive_filter.setCheckable(True)
        row.addWidget(self.archive_filter)
        row.addWidget(self.search)
        row.addWidget(button("Обновить", self.refresh, symbol="reload"))
        layout.addWidget(title_bar)
        self.table = Schedule(self)
        bind_rows(self.table, self.row_commands, self.delete_selected)
        self.table.doubleClicked.connect(self.double_click)
        layout.addWidget(self.table, 1)
        self.empty = label("", "muted")
        self.empty.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.empty, 1)
        actions, row = box(True)
        self.hint = label("", "muted")
        self.hint.setWordWrap(True)
        row.addWidget(self.hint, 1)
        self.remove_button = button("Удалить", self.delete_selected, "danger")
        self.remove_button.setToolTip("Удалить выбранную запись (Delete)")
        row.addWidget(self.remove_button)
        self.archive_action = button("В архив", self.archive_student)
        row.addWidget(self.archive_action)
        self.reschedule = button("Изменить", self.edit_lesson, symbol="calendar")
        self.cancel = button("Отменить урок", lambda: self.finish("cancelled"))
        self.primary = button("", self.act, "primary")
        self.history = button("История", self.show_history)
        self.edit = button("Изменить", self.edit_student)
        self.receipts = button("Платежи", self.show_payments)
        self.undo = button("Вернуть в план", self.reopen)
        for action in (self.history, self.edit, self.receipts, self.undo):
            row.addWidget(action)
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
        self.archive_filter.setChecked(False)
        self.clear_search()
        self.choose(date.today())

    def refresh(self):
        data = self.desk.read()
        self.students = data["students"]
        self.lessons = data["lessons"]
        lessons = data["lessons"]
        self.mode.setText("Деморежим" if self.desk.demo else "Рабочая база")
        self.switch_button.setText("В рабочую базу" if self.desk.demo else "В деморежим")
        for i, b in enumerate(self.tabs):
            b.setChecked(i == self.tab)
        self.restore_action.setVisible(self.desk.last_deleted is not None)
        if self.desk.last_deleted:
            kind = {"student": "ученика", "lesson": "занятия", "payment": "платежа"}[self.desk.last_deleted[0]]
            self.restore_action.setText("Отменить последнее удаление " + kind)
        self.archive_filter.setVisible(self.tab == 1)
        self.search.setVisible(self.tab == 1)
        self.week.setVisible(self.tab == 0)
        self.main_panel.setVisible(self.tab not in (3, 4))
        self.stats_widget.setVisible(self.tab not in (3, 4))
        self.month.widget.setVisible(self.tab == 4)
        self.summary.widget.setVisible(self.tab == 3)
        if self.tab == 4:
            self.month.populate()
            return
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
                "Оплачено за уроки" if self.tab == 0 else "Внесено",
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
        if self.tab == 1:
            self.filter_students()
            return
        self.rows = [l for l in lessons if self.tab == 0 or l["due"]]
        self.fill_lessons()
        self.finish_table()

    def toggle_archive(self):
        self.clear_search()
        self.filter_students()

    def clear_search(self):
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)

    def filter_students(self):
        if self.tab != 1:
            return
        query = self.search.text().strip().casefold()
        archived = self.archive_filter.isChecked()
        self.rows = [s for s in self.students if bool(s["archived"]) == archived
                     and query in (s["name"] + " " + s["subject"]).casefold()]
        values = []
        debts = Counter()
        paid = Counter()
        for lesson in self.lessons:
            debts[lesson["student_id"]] += lesson["due"]
            paid[lesson["student_id"]] += lesson["paid"]
        self.title.setText("Архив учеников" if archived else ("Результаты поиска" if query else "Ученики"))
        self.stats[0][1].setText(str(len(self.rows)))
        self.stats[1][1].setText(money(sum(paid[s["id"]] for s in self.rows)))
        self.stats[2][1].setText(money(sum(debts[s["id"]] for s in self.rows)))
        for s in self.rows:
            due = debts[s["id"]]
            values.append(
                [
                    s["name"],
                    s["subject"],
                    money(s["fee"]) + (" / ч" if s["hourly"] else ""),
                    money(due),
                    ("Есть долг", "warn") if due else ("Нет долга", "ok"),
                ]
            )
        self.table.fill(
            ["Ученик", "Предмет", "Ставка", "К оплате", "Статус"],
            values,
            [0, 0, 130, 130, 140],
            (2, 3),
        )
        self.finish_table()

    def fill_lessons(self):
        values = []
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

    def finish_table(self):
        values = self.rows
        self.table.setVisible(bool(values))
        self.empty.setVisible(not values)
        self.empty.setText(
            ["На этот день занятий нет", "Добавьте первого ученика", "Задолженностей нет"][self.tab]
        )
        if self.tab == 1 and not values:
            if self.search.text().strip():
                self.empty.setText("Совпадений нет. Измените запрос или очистите поиск.")
            elif self.archive_filter.isChecked():
                self.empty.setText("В архиве нет учеников.")
            elif self.students:
                self.empty.setText("Все ученики в архиве. Откройте архив или добавьте ученика.")
        self.table.selectionModel().selectionChanged.connect(self.selection)
        self.selection()

    def selected(self):
        rows = self.table.selectionModel().selectedRows()
        return self.rows[rows[0].row()] if rows else None

    def selection(self):
        if self.tab not in (0, 1, 2):
            return
        item = self.selected()
        self.remove_button.setVisible(bool(item and (self.tab == 1 or not item["paid"])))
        self.archive_action.setVisible(bool(item and self.tab == 1))
        if item and self.tab == 1:
            self.archive_action.setText("Вернуть из архива" if item["archived"] else "В архив")
        self.history.setVisible(bool(item and self.tab == 1))
        self.edit.setVisible(bool(item and self.tab == 1))
        self.receipts.setVisible(bool(item and self.tab in (0, 2) and item["paid"]))
        self.undo.setVisible(bool(item and self.tab == 0 and item["status"] != "planned" and not item["paid"]))
        self.reschedule.setVisible(bool(item and self.tab == 0 and item["status"] != "cancelled"))
        self.cancel.hide()
        self.primary.hide()
        text = "Правый клик по строке открывает действия."
        if self.tab == 0:
            text = "Правый клик — действия с уроком. Двойной щелчок — изменение. Запланированный урок можно перетащить."
        if item:
            text = item["name"] + " · " + item["subject"]
            action = None
            if self.tab == 1:
                action = None if item["archived"] else "Назначить урок"
            elif item["status"] == "planned":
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

    def select_id(self, key):
        if self.tab not in (0, 1, 2):
            return
        for i, row in enumerate(self.rows):
            if row["id"] == key:
                self.table.selectRow(i)
                self.table.scrollTo(self.table.model().index(i, 0))
                return

    def edit_student(self):
        self.student(self.selected()).exec()

    def student(self, original=None):
        def save(billing, color, **fields):
            hue = hues[color]
            if original and hue is None:
                hue = (original["id"] * 137 + 77) % 360
            key = self.desk.student(**fields, original=original, hourly=billing == 0, hue=hue)
            self.clear_search()
            self.archive_filter.setChecked(bool(original and original["archived"]))
            self.show_tab(1)
            self.select_id(key)

        modes = ["За час", "За занятие"]
        hues = [None] + [215, 156, 347, 28, 267, 185, 56, 320, 94, 4, 236, 126]
        names = ["Автоматически", "Синий", "Изумрудный", "Розовый", "Оранжевый",
                 "Фиолетовый", "Бирюзовый", "Жёлтый", "Малиновый", "Зелёный",
                 "Красный", "Индиго", "Мятный"]
        editor = Editor(
            self,
            "Карточка ученика" if original else "Новый ученик",
            [
                ("name", "Имя", original["name"] if original else ""),
                ("subject", "Предмет", original["subject"] if original else ""),
                ("billing", "Расчёт стоимости", modes),
                ("fee", "Ставка для новых занятий, ₽", original["fee"] if original else self.options["fee"]),
                ("color", "Цвет в календаре", names),
            ],
            save,
        )

        colors = editor.inputs["color"]
        for i, hue in enumerate(hues[1:], 1):
            colors.setItemIcon(i, swatch(hue))
        if original:
            editor.inputs["billing"].setCurrentIndex(0 if original["hourly"] else 1)
            colors.setCurrentIndex(hues.index(original["hue"]) if original["hue"] in hues else 0)
            colors.setItemIcon(0, swatch((original["id"] * 137 + 77) % 360))
        return editor

    def new_lesson(self):
        if not any(not s["archived"] for s in self.students):
            if self.student().exec() != QDialog.Accepted:
                return
        selected = self.selected() if self.tab == 1 else None
        self.lesson(selected if selected and not selected["archived"] else None).exec()

    def edit_lesson(self):
        item = self.selected()
        if item and self.tab == 0 and item["status"] != "cancelled":
            self.lesson(original=item).exec()

    def lesson(self, selected=None, original=None):
        students = [s for s in self.students if not s["archived"]
                    or (original and original["student_id"] == s["id"])]

        def save(student, **fields):
            key = students[student]["id"]
            rate = current_rate() if not manual else None
            if original:
                self.choose(self.desk.edit_lesson(original, key, hourly_rate=rate, **fields))
                self.select_id(original["id"])
            else:
                self.choose(self.desk.lesson(key, hourly_rate=rate, **fields))

        fields = [
            ("student", "Ученик", [s["name"] for s in students]),
            ("day", "Дата", date.fromisoformat(original["day"]) if original else self.day),
            ("start", "Начало, ЧЧ:ММ", clock(original["start"]) if original else self.options["start"]),
            ("duration", "Длительность, мин", original["duration"] if original else self.options["duration"]),
            ("fee", "Стоимость занятия, ₽", original["fee"] if original else ""),
        ]
        if not original:
            fields.append(("weeks", "Сколько недель подряд, включая первую (1–52)", "1"))
        editor = Editor(self, "Изменить занятие" if original else "Новое занятие", fields, save)
        combo = editor.inputs["student"]
        if original:
            combo.setCurrentIndex(next(i for i,s in enumerate(students) if s["id"] == original["student_id"]))
            combo.setEnabled(not original["paid"])
        elif selected:
            combo.setCurrentIndex(students.index(selected))
        repeat = editor.inputs.get("weeks")
        amount = editor.inputs["fee"]
        length = editor.inputs["duration"]
        info = label("", "muted")
        info.setWordWrap(True)
        editor.form.insertWidget(editor.form.count() - 2, info)
        manual = False
        use_current = False

        def existing():
            return original and students[combo.currentIndex()]["id"] == original["student_id"] and not use_current

        def current_rate():
            if existing():
                return original["hourly_rate"]
            s = students[combo.currentIndex()]
            return s["fee"] if s["hourly"] else None

        def preview():
            rate = current_rate()
            if not manual:
                try:
                    value = price(rate, length.text()) if rate else (
                        original["fee"] if existing() else students[combo.currentIndex()]["fee"]
                    )
                except ValueError:
                    amount.clear()
                    info.setText("Введите длительность от 15 до 240 минут.")
                    return
                amount.setText(str(value))
            n = repeat.text().strip() if repeat else "1"
            if not n.isdecimal() or len(n) > 2 or not 1 <= int(n) <= 52:
                info.setText("Укажите целое число от 1 до 52.")
                return
            first = editor.inputs["day"].date().toPython()
            last = first + timedelta(weeks=int(n) - 1)
            fee = amount.text().strip()
            basis = "Своя цена" if manual else (money(rate) + " / ч" if rate else "Цена за занятие")
            cost = money(int(fee) * int(n)) if fee.isdecimal() and len(fee) <= 7 else "Проверьте цену"
            series = f"  ·  по {last:%d.%m.%Y}" if int(n) > 1 else ""
            info.setText(f"{basis}{series}  ·  Всего {cost}")

        def set_manual():
            nonlocal manual
            manual = True
            preview()

        def recalculate():
            nonlocal manual, use_current
            manual = False
            use_current = True
            preview()

        def student_changed():
            nonlocal manual, use_current
            manual = use_current = False
            preview()

        reset = button("Рассчитать по текущей ставке", recalculate, "subtle")
        editor.form.insertWidget(editor.form.count() - 2, reset)
        combo.currentIndexChanged.connect(student_changed)
        if repeat:
            repeat.setMaxLength(2)
            repeat.textChanged.connect(preview)
        editor.inputs["day"].dateChanged.connect(preview)
        amount.textEdited.connect(set_manual)
        length.textChanged.connect(preview)
        preview()
        return editor

    def payment(self, item):
        def save(amount, paid_on):
            self.desk.pay(item["id"], amount, paid_on, original=item)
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

    def reopen(self, item=None):
        item = item or self.selected()
        if item and self.confirm(
            f"Вернуть занятие в план?\n{item['name']} · {clock(item['start'])}\n"
            "Начисление за проведённый урок будет снято."
        ):
            try:
                self.desk.reopen(item)
            except ValueError as exc:
                QMessageBox.warning(self, "Нельзя вернуть занятие", str(exc))
            self.refresh()
            if self.tab == 0:
                self.select_id(item["id"])

    def show_history(self):
        self.history_dialog(self.selected()).exec()

    def history_dialog(self, student):
        from records_ui import History

        lessons = [x for x in reversed(self.lessons) if x["student_id"] == student["id"]]
        return History(self, student, lessons)

    def show_payments(self, item=None):
        from records_ui import Payments

        Payments(self, item or self.selected()).exec()

    def correction(self, item):
        def save(amount, paid_on):
            self.desk.correct_payment(item, amount, paid_on)

        return Editor(self, "Исправить платёж", [
            ("amount", "Сумма, ₽", item["amount"]),
            ("paid_on", "Дата поступления", date.fromisoformat(item["paid_on"])),
        ], save)

    def restore_dialog(self, parent):
        from PySide6.QtWidgets import QFileDialog

        source = QFileDialog.getOpenFileName(
            parent, "Восстановить рабочую базу", "", "Копия TutorCRM (*.sqlite3)"
        )[0]
        if not source:
            return
        answer = QMessageBox.question(
            parent, "Заменить рабочие данные?",
            f"Выбрана копия {Path(source).name}.\n\nВсе ученики, занятия и платежи рабочей базы "
            "будут заменены. Текущая база сохранится в отдельной копии. "
            "Закройте другие окна TutorCRM. Продолжить?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        try:
            backup = self.desk.restore(source)
        except (OSError, sqlite3.Error, ValueError) as exc:
            QMessageBox.warning(parent, "Восстановление не выполнено",
                                f"Проверьте файл копии и доступ к папке.\n{exc}")
            return
        self.clear_search()
        self.archive_filter.setChecked(False)
        self.choose(date.today())
        QMessageBox.information(parent, "Рабочая база восстановлена",
                                f"Предыдущие данные сохранены в файле\n{backup}")

    def confirm(self, text):
        return (
            QMessageBox.question(
                self, "Подтверждение", text, QMessageBox.Yes | QMessageBox.No, QMessageBox.No
            )
            == QMessageBox.Yes
        )

    def move_lesson(self, item, day):
        if self.confirm(
            f"Перенести урок на {day:%d.%m.%Y}?\n{item['name']} · {clock(item['start'])}"
        ):
            self.desk.move(item, day.strftime(DATE))
            self.choose(day)

    def finish(self, status, item=None):
        item = item or self.selected()
        if item and item["status"] == "planned":
            prompt = "Отметить урок проведённым?" if status == "done" else "Отменить занятие?"
            if self.confirm(f"{prompt}\n{item['name']} · {clock(item['start'])}"):
                try:
                    self.desk.finish(item["id"], status, original=item)
                except ValueError as exc:
                    QMessageBox.warning(self, "Статус не изменён", str(exc))
                    return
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
        from records_ui import Payments

        popup = Payments(win, win.selected())
        popup.show()
        app.processEvents()
        popup.table.clearSelection()
        assert popup.current() is None and not popup.actions.itemAt(2).widget().isEnabled()
        popup.table.selectRow(0)
        correction = win.correction(popup.current())
        correction.inputs["amount"].setText("700")
        correction.submit()
        assert correction.result() == QDialog.Accepted
        popup.changed()
        assert win.selected()["due"] == 300
        popup.reject()
        win.show_tab(1)
        win.search.setText("ФИЗ")
        win.table.selectRow(0)
        history = win.history_dialog(win.selected())
        history.show()
        app.processEvents()
        assert not history.grab().isNull()
        history.jump()
        assert win.selected()["paid"] == 700
        editor = win.student()
        editor.inputs["name"].setText("Яна")
        editor.inputs["subject"].setText("Химия")
        editor.inputs["fee"].setText("1800")
        editor.submit()
        assert win.selected()["name"] == "Яна"
        lesson = win.lesson(win.selected())
        assert lesson.inputs["student"].currentText() == "Яна"
        assert lesson.inputs["fee"].text() == "1800"
        lesson.inputs["duration"].setText("90")
        assert lesson.inputs["fee"].text() == "2700"
        lesson.inputs["start"].setText("09:00")
        lesson.submit()
        assert lesson.result() == QDialog.Accepted
        item = next(x for x in win.rows if x["name"] == "Яна")
        win.select_id(item["id"])
        edit = win.lesson(original=item)
        edit.inputs["duration"].setText("45")
        edit.submit()
        assert win.selected()["id"] == item["id"] and win.selected()["fee"] == 1350
        win.show_tab(4)
        app.processEvents()
        assert not win.month.widget.grab().isNull()
        assert len(win.month.entries[tomorrow]) == 2
        win.month.open_day(win.month.grid.currentIndex())
        assert win.tab == 0 and win.day == tomorrow
        win.select_id(item["id"])
        assert win.remove_button.isVisible()
        win.remove_button.click()
        assert all(row["id"] != item["id"] for row in win.rows)
        win.restore_action.click()
        assert win.selected()["id"] == item["id"] and win.selected()["fee"] == 1350
        win.show_tab(1)
        win.table.selectRow(0)
        win.archive_action.click()
        assert len(win.rows) == 1
        win.archive_filter.click()
        assert len(win.rows) == 1 and win.rows[0]["archived"]
        backup = Path(tmp) / "Копия.sqlite3"
        win.desk.backup(backup)
        saved = win.desk.read()
        win.desk.student("Лев", "Геометрия", 900)
        previous = win.desk.restore(backup)
        assert previous.exists() and Desk(tmp).read() == saved
        win.close()


if __name__ == "__main__":
    launch(Window, check)
