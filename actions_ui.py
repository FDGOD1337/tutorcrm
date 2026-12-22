"""Context actions shared by schedule, student list, month and detail dialogs."""
from datetime import date

from PySide6.QtCore import Qt
from PySide6.QtGui import QShortcut
from PySide6.QtWidgets import QMenu, QMessageBox


def shortcut(widget, keys, callback):
    binding = QShortcut(keys, widget)
    binding.setContext(Qt.WidgetShortcut)
    binding.activated.connect(callback)
    binding.setAutoRepeat(False)


def show_menu(widget, point, commands):
    menu = QMenu(widget)
    try:
        callbacks = {}
        for entry in commands:
            if entry is None:
                menu.addSeparator()
                continue
            title, callback = entry
            action = menu.addAction(title.replace("&", "&&"))
            action.setEnabled(callback is not None)
            callbacks[action] = callback
        choice = menu.exec(widget.viewport().mapToGlobal(point))
        if choice in callbacks and callbacks[choice]:
            callbacks[choice]()
    finally:
        menu.deleteLater()


def bind_rows(table, commands, remove=None):
    def open_menu(point=None):
        if point is None:
            rows = table.selectionModel().selectedRows()
            if not rows:
                return
            index = rows[0]
            point = table.visualRect(index).center()
        else:
            index = table.indexAt(point)
            if not index.isValid():
                table.clearSelection()
                return
            table.selectRow(index.row())
        show_menu(table, point, commands(index))

    table.setContextMenuPolicy(Qt.CustomContextMenu)
    table.customContextMenuRequested.connect(open_menu)
    shortcut(table, "Shift+F10", open_menu)
    if remove:
        shortcut(table, "Delete", remove)


class ContextActions:
    def row_commands(self, index):
        item = self.selected()
        if not item:
            return []
        if self.tab == 1:
            commands = [("Изменить ученика", self.edit_student), ("История занятий", self.show_history)]
            if not item["archived"]:
                commands.append(("Назначить занятие", self.act))
            commands.extend([None, ("Вернуть из архива" if item["archived"] else "В архив", self.archive_student),
                             ("Удалить ученика…", self.delete_selected)])
            return commands
        return self.lesson_commands(item)

    def lesson_commands(self, item, *, include_open=True):
        title = f"{item['name']} · {date.fromisoformat(item['day']):%d.%m} · " + "%02d:%02d" % divmod(item["start"], 60)
        commands = [(title, None), None]
        if include_open and self.tab != 0:
            commands.append(("Открыть в расписании", lambda: self.open_lesson(item)))
        if item["status"] != "cancelled":
            commands.append(("Изменить занятие", lambda: self.lesson(original=item).exec()))
        if item["status"] == "planned":
            commands.extend([("Отметить проведённым", lambda: self.finish("done", item)),
                             ("Отменить занятие", lambda: self.finish("cancelled", item))])
        elif not item["paid"]:
            commands.append(("Вернуть в план", lambda: self.reopen(item)))
        if item["due"]:
            commands.append(("Внести оплату", lambda: self.payment(item).exec()))
        if item["paid"]:
            commands.append(("Платежи", lambda: self.show_payments(item)))
        commands.extend([None, ("Удалить занятие…", lambda: self.delete_lesson(item))])
        return commands

    def open_lesson(self, item):
        self.choose(date.fromisoformat(item["day"]))
        self.select_id(item["id"])

    def double_click(self, index):
        item = self.selected()
        if not item:
            return
        if self.tab == 1:
            self.show_history()
        elif self.tab == 2:
            self.payment(item).exec()
        elif item["status"] != "cancelled":
            self.edit_lesson()
        else:
            self.reopen()

    def delete_selected(self):
        item = self.selected()
        if not item:
            return
        if self.tab == 1:
            if any(x["student_id"] == item["id"] for x in self.lessons):
                if item["archived"]:
                    QMessageBox.information(self, "История сохранена",
                                            "У ученика есть занятия. Удаление карточки заблокировано.")
                elif self.confirm("У ученика есть занятия. Удалять историю нельзя.\n"
                                  f"Переместить {item['name']} в архив? Занятия и долги сохранятся."):
                    self.archive_student()
                return
            if self.confirm(f"Удалить карточку ученика «{item['name']}»?\nЗанятий нет."):
                self.do_delete("student", item)
        elif self.tab in (0, 2):
            self.delete_lesson(item)

    def archive_student(self):
        student = self.selected()
        if not student:
            return
        self.desk.set_archived(student, not student["archived"])
        self.refresh()

    def delete_lesson(self, item):
        if item["paid"]:
            QMessageBox.information(self, "Занятие с оплатой",
                                    "Удаление заблокировано. Откройте «Платежи» и проверьте записи. "
                                    "Удаляйте только ошибочные платежи.")
            return False
        when = date.fromisoformat(item["day"]).strftime("%d.%m.%Y")
        start = "%02d:%02d" % divmod(item["start"], 60)
        note = (f"Начисление и долг уменьшатся на {item['due']} ₽." if item["due"] else
                "Остальные занятия останутся без изменений.")
        if not self.confirm(f"Удалить одно занятие из истории?\n{item['name']} · {when} · {start}\n{note}"):
            return False
        return self.do_delete("lesson", item)

    def do_delete(self, kind, item):
        try:
            self.desk.delete(kind, item)
        except (ValueError, LookupError) as exc:
            QMessageBox.warning(self, "Удаление не выполнено", str(exc))
            return False
        self.refresh()
        return True

    def undo_deletion(self):
        previous = self.desk.last_deleted
        if not previous:
            return
        try:
            key = self.desk.undo_delete()
        except ValueError as exc:
            QMessageBox.warning(self, "Не удалось вернуть запись", str(exc))
            return
        kind, row = previous[:2]
        if kind == "student":
            self.clear_search()
            self.archive_filter.setChecked(previous[3])
            self.show_tab(1)
            self.select_id(key)
        else:
            self.refresh()
            lesson_id = row["lesson_id"] if kind == "payment" else key
            self.open_lesson(next(x for x in self.lessons if x["id"] == lesson_id))
