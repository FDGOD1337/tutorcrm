"""Native TutorCRM period report."""

from datetime import date, timedelta
from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog, QMessageBox, QProgressBar
from preferences import Choice
from actions_ui import bind_rows
from scaling import dimensions
from ui import box, label, button, Grid
from tutorcrm.periods import report, status
from tutorcrm.workbook import export


def duration(minutes):
    hours, rest = divmod(minutes, 60)
    return f"{hours} ч" + (f" {rest} мин" if rest else "")


def money(value):
    return f"{value:,} ₽".replace(",", " ")


def stamp(day):
    return date.fromisoformat(day).strftime("%d.%m.%Y")


def when(start):
    return "%02d:%02d" % divmod(start, 60)


class Summary:
    def __init__(self, owner):
        self.owner = owner
        self.period = "week"
        self.detail = 0
        self.anchor = date.today()
        self.widget, body = box(gap=12)
        tools, row = box(True, "card", 10, 4)
        body.addWidget(tools)
        self.periods = {}
        for key, title in [("week", "Неделя"), ("month", "Месяц"), ("year", "Год")]:
            b = button(title, lambda k=key: self.change(k), "tab")
            b.setCheckable(True)
            self.periods[key] = b
            row.addWidget(b)
        row.addStretch()
        self.steps = []
        for step, symbol in [(-1, "left"), (1, "right")]:
            b = button("", lambda n=step: self.move(n), "square", symbol)
            dimensions(b, width=36, height=36)
            b.setToolTip("Предыдущий период" if step < 0 else "Следующий период")
            b.setAccessibleName(b.toolTip())
            self.steps.append(b)
            row.addWidget(b)
            if step < 0:
                self.caption = button(
                    "", lambda: self.owner.date_dialog(self.anchor, self.go).exec(), "subtle"
                )
                self.caption.setToolTip("Выбрать дату")
                row.addWidget(self.caption)
        row.addWidget(button("Сегодня", lambda: self.go(date.today())))
        row.addStretch()
        self.person = Choice()
        dimensions(self.person, width=164)
        self.person.setAccessibleName("Фильтр по ученику")
        self.person.currentIndexChanged.connect(lambda: self.refresh())
        row.addWidget(self.person)
        cards, line = box(True, gap=12)
        body.addWidget(cards)
        self.labels = []
        for i, head in enumerate(["Проведено", "Начислено", "Поступило", "Долг по урокам"]):
            tile, col = box(kind="tint" if i == 1 else "card", margin=14, gap=4)
            col.addWidget(label(head, "field"))
            value = label("", "metric")
            note = label("", "small")
            col.addWidget(value)
            col.addWidget(note)
            self.labels.append((value, note))
            line.addWidget(tile, 1)
        plan, col = box(kind="card", margin=13, gap=9)
        body.addWidget(plan)
        top, line = box(True)
        self.forecast = label("", "heading")
        self.forecast.setToolTip(
            "Начислено за проведённые уроки плюс стоимость запланированных с сегодняшнего дня."
        )
        line.addWidget(self.forecast)
        line.addStretch()
        self.plan = label("", "muted")
        line.addWidget(self.plan)
        self.pending = button("", lambda: self.show_detail(3), "subtle")
        line.addWidget(self.pending)
        col.addWidget(top)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        dimensions(self.progress, height=7)
        self.progress.setRange(0, 1000)
        self.progress.setAccessibleName("Доля проведённых занятий в прогнозе по сумме")
        col.addWidget(self.progress)
        panel, col = box(kind="card", margin=14, gap=9)
        body.addWidget(panel, 1)
        toolbar, row = box(True, gap=6)
        col.addWidget(toolbar)
        self.modes = []
        for i, name in enumerate(["По ученикам", "Занятия", "Поступления", "Уточнить"]):
            b = button(name, lambda i=i: self.show_detail(i), "tab")
            b.setCheckable(True)
            self.modes.append(b)
            row.addWidget(b)
        row.addStretch()
        b = button("", owner.refresh, "square", "reload")
        dimensions(b, width=36, height=36)
        b.setToolTip("Обновить (F5)")
        row.addWidget(b)
        self.save = button("В Excel", self.download, "primary", "save")
        row.addWidget(self.save)
        self.table = Grid()
        self.table.doubleClicked.connect(self.jump)
        bind_rows(self.table, self.commands, self.delete_selected)
        col.addWidget(self.table, 1)
        self.empty = label("", "muted")
        self.empty.setAlignment(Qt.AlignCenter)
        col.addWidget(self.empty, 1)
        self.hint = label("", "muted")
        self.hint.setWordWrap(True)
        col.addWidget(self.hint)

    def start(self, day):
        self.anchor = day
        self.detail = 0
        self.person.blockSignals(True)
        self.person.setCurrentIndex(0)
        self.person.blockSignals(False)

    def change(self, key):
        self.period = key
        self.refresh()

    def go(self, day):
        self.anchor = day
        self.refresh()

    def move(self, n):
        target = (
            self.data.first - timedelta(days=1) if n < 0 else self.data.last + timedelta(days=1)
        )
        if 2000 <= target.year <= 2100:
            self.go(target)

    def refresh(self):
        key = self.person.currentData()
        self.person.blockSignals(True)
        self.person.clear()
        self.person.addItem("Все ученики", None)
        for s in self.owner.students:
            self.person.addItem(s["name"], s["id"])
        self.person.setCurrentIndex(max(0, self.person.findData(key)))
        self.person.blockSignals(False)
        d = self.data = report(
            self.owner.desk.path, self.anchor, self.period, self.person.currentData()
        )
        for k, b in self.periods.items():
            b.setChecked(k == self.period)
        self.steps[0].setEnabled(d.first > date(2000, 1, 1))
        self.steps[1].setEnabled(d.last < date(2100, 12, 31))
        self.caption.setText(f"{d.first:%d.%m.%Y} — {d.last:%d.%m.%Y}")
        t = d.totals
        values = [
            (str(t.done), duration(t.minutes) + " занятий"),
            (money(t.earned), "По дате занятия"),
            (money(t.received), "По дате платежа"),
            (money(t.due), f"Остаток на {d.today:%d.%m.%Y}"),
        ]
        for (v, note), (value, sub) in zip(self.labels, values):
            v.setText(value)
            note.setText(sub)
        self.forecast.setText("Прогноз за период   " + money(t.forecast))
        self.plan.setText(
            f"В планах  {t.planned}  ·  {duration(t.upcoming_minutes)}  ·  {money(t.expected)}      Отменено  {t.cancelled}"
        )
        self.progress.setValue(round(1000 * t.earned / t.forecast) if t.forecast else 0)
        self.progress.setToolTip(f"Начислено {money(t.earned)} из {money(t.forecast)} по прогнозу")
        self.pending.setText(f"Уточнить  {t.pending}")
        self.pending.setVisible(bool(t.pending))
        self.modes[3].setVisible(bool(t.pending))
        self.save.setEnabled(bool(d.people))
        self.show_detail(1 if self.detail == 3 and not t.pending else self.detail)

    def show_detail(self, mode):
        self.detail = mode
        for i, b in enumerate(self.modes):
            b.setChecked(i == mode)
        d = self.data
        if mode == 0:
            self.items = d.people
            rows = [
                [
                    s["name"],
                    t.done,
                    duration(t.minutes),
                    t.planned,
                    money(t.earned),
                    money(t.received),
                    money(t.due),
                    money(t.forecast),
                ]
                for s, t in d.people
            ]
            self.table.fill(
                [
                    "Ученик",
                    "Проведено",
                    "Время",
                    "В плане",
                    "Начислено",
                    "Поступило",
                    "Долг",
                    "Прогноз",
                ],
                rows,
                [0, 96, 108, 83, 109, 106, 96, 108],
                range(1, 8),
            )
            hint = "Дважды нажмите на ученика, чтобы открыть его занятия. Долг учитывает все оплаты за уроки периода."
        elif mode == 2:
            self.items = d.payments
            rows = [
                [
                    stamp(p["received"]),
                    p["name"],
                    stamp(p["day"]),
                    when(p["start"]),
                    money(p["amount"]),
                ]
                for p in self.items
            ]
            self.table.fill(
                ["Дата платежа", "Ученик", "Дата занятия", "Начало", "Получено"],
                rows,
                [156, 0, 156, 120, 144],
                (4,),
            )
            hint = "Здесь учтены и платежи за другие периоды. Двойной щелчок открывает занятие."
        else:
            self.items = [l for l in d.lessons if mode != 3 or l["pending"]]

            def tag(l):
                return status(l), (
                    "warn"
                    if l["pending"]
                    else {"done": "ok", "planned": "info", "cancelled": "neutral"}[l["status"]]
                )

            rows = [
                [
                    stamp(l["day"]),
                    when(l["start"]),
                    l["name"],
                    duration(l["duration"]),
                    tag(l),
                    money(l["fee"]),
                    money(l["due"]) if l["due"] else "—",
                ]
                for l in self.items
            ]
            self.table.fill(
                ["Дата", "Начало", "Ученик", "Время", "Статус", "Ставка", "Долг"],
                rows,
                [108, 82, 0, 108, 132, 113, 113],
                (5, 6),
            )
            hint = "Двойной щелчок открывает урок в расписании. Прошлые уроки без отметки исключены из прогноза."
        self.table.setVisible(bool(rows))
        self.empty.setVisible(not rows)
        self.empty.setText(
            [
                "За этот период занятий и оплат нет",
                "За этот период нет занятий",
                "За этот период нет платежей",
                "Все прошлые занятия отмечены",
            ][mode]
        )
        self.hint.setText(hint if rows else "")

    def receipt(self, item):
        return dict(id=item["id"], lesson_id=item["lesson_id"], amount=item["amount"],
                    created_at=item["created_at"], paid_on=item["received"])

    def correct_payment(self, item):
        if self.owner.correction(self.receipt(item)).exec():
            self.owner.refresh()

    def delete_selected(self):
        rows = self.table.selectionModel().selectedRows()
        if not rows or self.detail == 0:
            return
        item = self.items[rows[0].row()]
        if self.detail == 2:
            if self.owner.confirm(f"Удалить платёж {money(item['amount'])}?\n"
                                  f"{item['name']} · {stamp(item['received'])}. Долг увеличится."):
                self.owner.do_delete("payment", self.receipt(item))
        else:
            self.owner.delete_lesson(item)

    def commands(self, index):
        item = self.items[index.row()]
        if self.detail == 0:
            return [("Занятия за период", lambda: self.jump(index)),
                    ("История ученика", lambda: self.owner.history_dialog(item[0]).exec())]
        if self.detail == 2:
            return [("Открыть занятие", lambda: self.jump(index)),
                    ("Исправить платёж", lambda: self.correct_payment(item)), None,
                    ("Удалить платёж…", self.delete_selected)]
        return self.owner.lesson_commands(item)

    def jump(self, index):
        if not index.isValid():
            return
        item = self.items[index.row()]
        if self.detail == 0:
            self.person.setCurrentIndex(self.person.findData(item[0]["id"]))
            self.show_detail(1 if self.data.lessons else 2)
        else:
            lesson_id = item["lesson_id"] if self.detail == 2 else item["id"]
            self.owner.choose(date.fromisoformat(item["day"]))
            for i, l in enumerate(self.owner.rows):
                if l["id"] == lesson_id:
                    self.owner.table.selectRow(i)
                    break

    def download(self):
        path = QFileDialog.getSaveFileName(
            self.owner,
            "Сохранить отчёт",
            f"TutorCRM_{self.data.first}_{self.data.last}.xlsx",
            "Excel (*.xlsx)",
            options=QFileDialog.DontConfirmOverwrite,
        )[0]
        if not path:
            return
        if not path.lower().endswith(".xlsx"):
            path += ".xlsx"
        try:
            export(self.data, Path(path), self.owner.desk.demo)
        except FileExistsError:
            QMessageBox.warning(self.owner, "Отчёт", "Файл уже существует. Выберите другое имя.")
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self.owner, "Не удалось сохранить отчёт", str(exc))
        else:
            QMessageBox.information(self.owner, "Отчёт сохранён", path)
