"""Student history and receipt corrections, sharing the main table style."""
from datetime import date

from PySide6.QtWidgets import QMessageBox

from scaling import Form, pixels
from actions_ui import bind_rows
from ui import Grid, box, button, label


def rub(amount):
    return f"{amount:,} ₽".replace(",", " ")


def stamp(day):
    return date.fromisoformat(day).strftime("%d.%m.%Y")


class Records(Form):
    def __init__(self, owner, title, caption):
        super().__init__(owner)
        self.owner = owner
        self.colors = owner.colors
        self.setWindowTitle(title)
        self.form.setContentsMargins(20, 18, 20, 18)
        self.form.setSpacing(12)
        self.form.addWidget(label(title, "heading"))
        self.caption = label(caption, "muted")
        self.caption.setWordWrap(True)
        self.form.addWidget(self.caption)
        self.table = Grid()
        self.table.rescale(self.scale)
        self.table.setMinimumHeight(pixels(236, self.scale))
        self.form.addWidget(self.table, 1)
        bar, self.actions = box(True)
        self.actions.addWidget(button("Закрыть", self.reject))
        self.actions.addStretch()
        self.form.addWidget(bar)

    def showEvent(self, event):
        self.fit_form(790, 396)
        super().showEvent(event)

    def current(self):
        rows = self.table.selectionModel().selectedRows()
        return self.items[rows[0].row()] if rows else None

    def sync_actions(self):
        for i in range(2, self.actions.count()):
            self.actions.itemAt(i).widget().setEnabled(self.current() is not None)


class History(Records):
    def __init__(self, owner, student, lessons):
        completed = [x for x in lessons if x["status"] == "done"]
        debt = sum(x["due"] for x in completed)
        received = sum(x["paid"] for x in completed)
        caption = (f"Проведено  {len(completed)}    ·    Оплачено  {rub(received)}"
                   f"    ·    К оплате  {rub(debt)}") if lessons else "У ученика ещё нет занятий."
        super().__init__(owner, "История · " + student["name"], caption)
        self.items = lessons
        states = {"planned": ("В планах", "info"), "done": ("Проведено", "ok"),
                  "cancelled": ("Отменено", "neutral")}
        rows = [[stamp(x["day"]), "%02d:%02d" % divmod(x["start"], 60), states[x["status"]],
                 rub(x["fee"]), rub(x["paid"]), rub(x["due"])] for x in lessons]
        self.table.fill(["Дата", "Начало", "Статус", "Цена", "Внесено", "Долг"],
                        rows, [116, 88, 0, 116, 116, 116], (3, 4, 5))
        self.table.doubleClicked.connect(self.jump)
        bind_rows(self.table, self.commands, self.delete_current)
        self.actions.addWidget(button("Удалить", self.delete_current, "danger"))
        self.actions.addWidget(button("Открыть занятие", self.jump, "primary"))
        self.table.selectionModel().selectionChanged.connect(self.sync_actions)
        if lessons:
            self.table.selectRow(0)
        self.sync_actions()

    def commands(self, index):
        item = self.current()
        def run(callback):
            self.accept()
            callback()
        commands = self.owner.lesson_commands(item, include_open=False)
        choices = [("Открыть занятие", self.jump), None]
        for cmd in commands:
            if cmd is None or cmd[1] is None:
                choices.append(cmd)
            elif cmd[0] == "Удалить занятие…":
                choices.append((cmd[0], self.delete_current))
            else:
                choices.append((cmd[0], lambda f=cmd[1]: run(f)))
        return choices

    def delete_current(self):
        item = self.current()
        if item and self.owner.delete_lesson(item):
            self.accept()

    def jump(self):
        item = self.current()
        if item:
            self.owner.choose(date.fromisoformat(item["day"]))
            self.owner.select_id(item["id"])
            self.accept()


class Payments(Records):
    def __init__(self, owner, lesson):
        super().__init__(owner, "Платежи · " + lesson["name"], "")
        self.lesson = lesson
        self.table.doubleClicked.connect(self.correct)
        bind_rows(self.table, lambda index: [
            ("Исправить платёж", self.correct), None, ("Удалить платёж…", self.remove)
        ], self.remove)
        self.actions.addWidget(button("Удалить ошибочный", self.remove))
        self.actions.addWidget(button("Исправить", self.correct, "primary"))
        self.reload()

    def reload(self):
        self.items = self.owner.desk.payments(self.lesson["id"])
        paid = sum(row["amount"] for row in self.items)
        self.caption.setText(
            f"Урок {stamp(self.lesson['day'])}    ·    Стоимость  {rub(self.lesson['fee'])}"
            f"    ·    Внесено  {rub(paid)}    ·    Остаток  {rub(self.lesson['fee'] - paid)}"
        )
        rows = [[stamp(row["paid_on"]), rub(row["amount"])] for row in self.items]
        self.table.fill(["Дата поступления", "Сумма"], rows, [0, 0], (1,))
        self.table.selectionModel().selectionChanged.connect(self.sync_actions)
        if rows:
            self.table.selectRow(0)
        else:
            self.accept()

    def changed(self):
        self.owner.refresh()
        if self.owner.tab in (0, 2):
            self.owner.select_id(self.lesson["id"])
        self.reload()

    def correct(self):
        row = self.current()
        if row and self.owner.correction(row).exec():
            self.changed()

    def remove(self):
        row = self.current()
        if row and QMessageBox.question(
            self, "Удалить запись о платеже?",
            f"{stamp(row['paid_on'])} · {rub(row['amount'])}. Долг увеличится на эту сумму.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No
        ) == QMessageBox.Yes:
            if self.owner.do_delete("payment", row):
                self.reload()
