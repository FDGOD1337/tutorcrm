"""Exercise the actual Qt context menus on an isolated work database."""
import os
import tempfile
from datetime import date
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt, QPoint, QTimer
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox

from desktop import Window
from records_ui import Payments


def click_menu(view, pos, title):
    seen = []

    def choose():
        menu = QApplication.activePopupWidget()
        if not isinstance(menu, QMenu):
            return
        for action in menu.actions():
            seen.append(action.text())
            if action.text() == title:
                QTest.mouseClick(menu, Qt.LeftButton, pos=menu.actionGeometry(action).center())
                return
        menu.close()

    event = QContextMenuEvent(QContextMenuEvent.Mouse, pos, view.viewport().mapToGlobal(pos))
    QTimer.singleShot(20, choose)
    QApplication.sendEvent(view.viewport(), event)
    assert title in seen, (title, seen)


def check(app, folder):
    w = Window(folder, test=True)
    w.show()
    w.switch()
    w.confirm = lambda *_: True
    d = w.desk
    a = d.student("Аня", "Алгебра", 1500)
    b = d.student("Яна", "Химия", 1000)
    for person, start in ((b, "10:00"), (a, "12:00"), (b, "14:00")):
        d.lesson(person, "02.02.2026", start, 60)
    w.choose(date(2026, 2, 2))
    app.processEvents()
    table = w.table
    table.selectRow(0)
    second = table.visualRect(table.model().index(1, 0)).center()
    w.confirm = lambda *_: False
    click_menu(table, second, "Удалить занятие…")
    assert w.selected()["id"] == 2 and len(w.rows) == 3
    w.confirm = lambda *_: True
    table.selectRow(0)
    click_menu(table, second, "Удалить занятие…")
    assert [r["id"] for r in w.rows] == [1, 3]
    w.restore_action.click()
    assert w.selected()["id"] == 2
    # The offscreen platform can defer activation until after the popup closes.
    # WidgetShortcut is intentionally scoped to the table, not the entire window.
    app.processEvents()
    w.activateWindow()
    assert QTest.qWaitForWindowActive(w, 3000), "Schedule window did not regain activation"
    table.setFocus(Qt.OtherFocusReason)
    app.processEvents()
    assert table.hasFocus(), f"Unexpected focus before Delete: {app.focusWidget()}"
    QTest.keyClick(table, Qt.Key_Delete)
    assert [r["id"] for r in w.rows] == [1, 3]
    w.undo_deletion()
    table.selectRow(0)
    bottom = QPoint(8, table.viewport().height() - 2)
    if not table.indexAt(bottom).isValid():
        table.customContextMenuRequested.emit(bottom)
        assert w.selected() is None
    w.show_tab(1)
    w.table.selectRow(1)
    d.finish(1, "done")
    w.refresh()
    w.table.selectRow(1)
    history = w.history_dialog(w.selected())
    history.show()
    app.processEvents()
    click_menu(history.table, history.table.visualRect(history.table.model().index(1, 0)).center(),
               "Вернуть в план")
    assert w.selected() is None and w.lessons[0]["status"] == "planned"
    w.show_tab(4)
    app.processEvents()
    month = w.month
    grid = month.grid
    index = grid.currentIndex()
    rect = grid.visualRect(index)
    assert month.hit_lesson(index, rect.topLeft() + QPoint(20, 10)) is None
    assert month.hit_lesson(index, rect.topLeft() + QPoint(20, 30))["id"] == 1
    click_menu(grid, rect.topLeft() + QPoint(20, 30), "Отметить проведённым")
    app.processEvents()
    click_menu(grid, rect.topLeft() + QPoint(20, 30), "Вернуть в план")
    assert w.lessons[0]["status"] == "planned"
    click_menu(grid, rect.topLeft() + QPoint(20, 30), "Удалить занятие…")
    assert [r["id"] for r in w.lessons] == [2, 3]
    w.undo_deletion()
    w.desk.finish(1, "done")
    w.desk.pay(1, 500)
    w.refresh()
    table.selectRow(0)
    popup = Payments(w, w.selected())
    popup.show()
    app.processEvents()
    with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
        click_menu(popup.table, popup.table.visualRect(popup.table.model().index(0, 0)).center(),
                   "Удалить платёж…")
    assert not d.payments(1)
    w.undo_deletion()
    assert w.selected()["paid"] == 500
    w.show_tab(1)
    table.selectRow(0)
    w.search.setFocus()
    w.search.setText("Аня")
    w.table.selectRow(0)
    w.search.selectAll()
    QTest.keyClick(w.search, Qt.Key_Delete)
    assert not w.search.text() and len(w.rows) == 2
    table.selectRow(0)
    w.archive_action.click()
    assert [s["id"] for s in w.rows] == [b]
    w.archive_filter.click()
    assert [s["id"] for s in w.rows] == [a]
    table.selectRow(0)
    w.archive_action.click()
    w.archive_filter.click()
    assert len(w.rows) == 2
    w.close()


if __name__ == "__main__":
    app = QApplication([])
    app.setStyle("Fusion")
    with tempfile.TemporaryDirectory() as folder:
        check(app, folder)
    print("Qt context actions OK")
