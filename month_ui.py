"""Native month grid. Each cell opens the corresponding day in the schedule."""
from calendar import Calendar
from collections import defaultdict
from datetime import date, timedelta

from PySide6.QtCore import Qt, QRect
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QHeaderView, QStyledItemDelegate, QTableWidget, QTableWidgetItem,
)
from scaling import dimensions, pixels
from actions_ui import show_menu
from ui import box, button, label

MONTHS = "Январь Февраль Март Апрель Май Июнь Июль Август Сентябрь Октябрь Ноябрь Декабрь".split()


def swatch(hue):
    icon = QPixmap(14, 14)
    icon.fill(QColor.fromHsv(hue, 160, 210))
    return QIcon(icon)


def event_text(item):
    return "%02d:%02d  %s" % (*divmod(item["start"], 60), item["name"])


class Events(QStyledItemDelegate):
    def __init__(self, month):
        super().__init__(month.grid)
        self.month = month

    def paint(self, painter, option, index):
        day = index.data(Qt.UserRole)
        if not day:
            return
        owner = self.month.owner
        colors = owner.colors
        dark = owner.dark
        scale = owner.scale
        def px(value):
            return pixels(value, scale)

        painter.save()
        rect = option.rect
        painter.setClipRect(rect)
        painter.fillRect(rect, QColor(colors["soft" if option.state & self.month.selected else "panel"]))
        painter.setPen(QColor(colors["line"]))
        painter.drawLine(rect.topLeft(), rect.topRight())
        font = option.font
        font.setPixelSize(px(13))
        font.setBold(True)
        painter.setFont(font)
        today = day == date.today()
        title = QRect(rect.x()+px(5), rect.y()+px(3), px(25), px(20))
        if today:
            painter.setRenderHint(painter.RenderHint.Antialiasing)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(colors["accent"]))
            painter.drawRoundedRect(title, px(9), px(9))
        painter.setPen(QColor(colors["ink" if today else "fg"]))
        painter.drawText(title, Qt.AlignCenter, str(day.day))
        entries = self.month.entries[day]
        font.setPixelSize(px(12))
        font.setBold(False)
        painter.setFont(font)
        slots = max(1, (rect.height()-px(26)) // px(21))
        if len(entries) > slots:
            painter.setPen(QColor(colors["muted"]))
            painter.drawText(rect.adjusted(0,px(5),-px(8),0), Qt.AlignTop | Qt.AlignRight,
                             f"+{len(entries)-slots} ещё")
        for i, item in enumerate(entries[:slots]):
            hue = self.month.hues[item["student_id"]]
            bg = QColor.fromHsv(hue, 132 if dark else 36, 92 if dark else 251)
            fg = QColor.fromHsv(hue, 75 if dark else 213, 255 if dark else 108)
            chip = QRect(rect.x()+px(3), rect.y()+px(25)+i*px(21), rect.width()-px(6), px(19))
            painter.setPen(Qt.NoPen)
            painter.setBrush(bg)
            painter.drawRoundedRect(chip, px(4), px(4))
            painter.fillRect(chip.adjusted(0,px(2),-chip.width()+px(3),-px(2)),
                             QColor.fromHsv(hue, 165, 215))
            painter.setPen(fg)
            text = painter.fontMetrics().elidedText(event_text(item), Qt.ElideRight, chip.width()-px(10))
            painter.drawText(chip.adjusted(px(7),0,0,0), Qt.AlignVCenter | Qt.AlignLeft, text)
        painter.restore()


class Month:
    def __init__(self, owner):
        from PySide6.QtWidgets import QStyle
        self.selected = QStyle.State_Selected
        self.owner = owner
        self.widget, layout = box(kind="card", margin=14, gap=8)
        tools, row = box(True)
        self.caption = label("", "heading")
        row.addWidget(self.caption)
        row.addStretch()
        row.addWidget(button("Сегодня", lambda: self.go(date.today())))
        self.steps = []
        for delta, symbol in ((-1, "left"), (1, "right")):
            b = button("", lambda n=delta: self.move(n), "square", symbol)
            dimensions(b, width=36, height=36)
            b.setToolTip("Предыдущий месяц" if delta < 0 else "Следующий месяц")
            b.setAccessibleName(b.toolTip())
            row.addWidget(b)
            self.steps.append(b)
        layout.addWidget(tools)
        grid = self.grid = QTableWidget(0, 7)
        grid.setHorizontalHeaderLabels(["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"])
        grid.verticalHeader().hide()
        grid.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        grid.verticalHeader().setSectionResizeMode(QHeaderView.Stretch)
        grid.setShowGrid(False)
        grid.setSelectionMode(QAbstractItemView.SingleSelection)
        grid.setEditTriggers(QAbstractItemView.NoEditTriggers)
        grid.setItemDelegate(Events(self))
        grid.setContextMenuPolicy(Qt.CustomContextMenu)
        grid.customContextMenuRequested.connect(self.context_menu)
        grid.clicked.connect(self.open_day)
        grid.activated.connect(self.open_day)
        layout.addWidget(grid, 1)
        layout.addWidget(label("Выберите день, чтобы открыть расписание. Правый клик по занятию — действия. Цвет обозначает ученика.", "muted"))

    def hit_lesson(self, index, point):
        day = index.data(Qt.UserRole)
        rect = self.grid.visualRect(index)
        scale = self.owner.scale
        x = point.x() - rect.x()
        y = point.y() - rect.y() - pixels(25, scale)
        if not pixels(3, scale) <= x < rect.width() - pixels(3, scale) or y < 0:
            return None
        i, offset = divmod(y, pixels(21, scale))
        slots = max(1, (rect.height() - pixels(26, scale)) // pixels(21, scale))
        entries = self.entries.get(day, [])
        if offset < pixels(19, scale) and i < min(slots, len(entries)):
            return entries[i]
        return None

    def context_menu(self, point):
        index = self.grid.indexAt(point)
        day = index.data(Qt.UserRole)
        if not day:
            return
        item = self.hit_lesson(index, point)
        if item:
            commands = self.owner.lesson_commands(item)
        else:
            def add():
                self.go(day)
                self.owner.new_lesson()
            commands = [("Открыть день", lambda: self.owner.choose(day)),
                        ("Назначить занятие", add)]
        show_menu(self.grid, point, commands)

    def open_day(self, index):
        day = index.data(Qt.UserRole)
        if day and self.owner.tab == 4:
            self.owner.choose(day)

    def go(self, day):
        self.owner.day = day
        self.populate()

    def move(self, step):
        first = self.owner.day.replace(day=1)
        target = first + timedelta(days=-1 if step < 0 else 32)
        if 2000 <= target.year <= 2100:
            self.go(target.replace(day=1))

    def populate(self):
        anchor = self.owner.day
        self.steps[0].setEnabled((anchor.year, anchor.month) != (2000, 1))
        self.steps[1].setEnabled((anchor.year, anchor.month) != (2100, 12))
        self.caption.setText(f"{MONTHS[anchor.month-1]} {anchor.year}")
        self.hues = {s["id"]: s["hue"] for s in self.owner.students}
        self.entries = defaultdict(list)
        prefix = anchor.isoformat()[:7]
        for lesson in self.owner.lessons:
            if lesson["status"] != "cancelled" and lesson["day"].startswith(prefix):
                self.entries[date.fromisoformat(lesson["day"])].append(lesson)
        weeks = Calendar().monthdayscalendar(anchor.year, anchor.month)
        self.grid.clearContents()
        self.grid.setRowCount(len(weeks))
        self.grid.verticalHeader().setMinimumSectionSize(pixels(54, self.owner.scale))
        for r, week in enumerate(weeks):
            for c, n in enumerate(week):
                cell = QTableWidgetItem()
                if n:
                    day = anchor.replace(day=n)
                    cell.setData(Qt.UserRole, day)
                    events = [event_text(item) for item in self.entries[day]]
                    cell.setText(day.strftime("%d.%m.%Y"))
                    cell.setToolTip("\n".join(events) or "Нет занятий")
                    cell.setData(Qt.AccessibleTextRole, cell.text() + " " + " ".join(events))
                else:
                    cell.setFlags(Qt.NoItemFlags)
                self.grid.setItem(r, c, cell)
                if n == anchor.day:
                    self.grid.setCurrentCell(r, c)
