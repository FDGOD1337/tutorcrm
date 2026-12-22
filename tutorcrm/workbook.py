"""Excel export from the same snapshot as the desktop report."""

from datetime import date, time, timedelta
from io import BytesIO
from pathlib import Path
from .periods import status


def export(data, target, demo=False):
    from openpyxl import Workbook
    from openpyxl.utils import get_column_letter
    from openpyxl.styles import Alignment, Font, PatternFill

    book = Workbook()
    book.properties.creator = "TutorCRM"
    book.remove(book.active)

    def sheet(title, headers, widths, rows, currency=(), durations=(), total=False):
        ws = book.create_sheet(title)
        ws.sheet_view.showGridLines = False
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_setup.orientation = "landscape"
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
        last = get_column_letter(len(headers))
        for i, width in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(i)].width = width
        subtitle = "Деморежим" if demo else "Рабочая база"
        for r, txt in enumerate(
            [
                f"TutorCRM   /   {title}    ·    {data.first:%d.%m.%Y} — {data.last:%d.%m.%Y}",
                f"{subtitle}    ·    Долг на {data.today:%d.%m.%Y}    ·    Начислено по дате занятия, получено по дате платежа",
            ],
            1,
        ):
            ws.merge_cells(f"A{r}:{last}{r}")
            c = ws.cell(r, 1, txt)
            c.font = Font(name="Calibri", size=15 if r == 1 else 11, bold=r == 1, color="173568")
            c.alignment = Alignment(vertical="center", indent=1)
            ws.row_dimensions[r].height = 30 if r == 1 else 24
        for i, values in enumerate([headers] + rows, 3):
            ws.row_dimensions[i].height = 24
            final = total and i == 3 + len(rows)
            for j, value in enumerate(values, 1):
                cell = ws.cell(i, j, value)
                if isinstance(value, str):
                    cell.data_type = "s"
                if i > 3:
                    if j in currency:
                        cell.number_format = '#,##0 "₽"'
                    elif j in durations:
                        cell.number_format = "[h]:mm"
                    elif isinstance(value, date):
                        cell.number_format = "dd.mm.yyyy"
                    elif isinstance(value, time):
                        cell.number_format = "hh:mm"
                bg = (
                    "2356B9"
                    if i == 3
                    else "D7E8FF" if final else ("F0F5FC" if i % 2 == 0 else "FFFFFF")
                )
                cell.fill = PatternFill("solid", fgColor=bg)
                cell.font = Font(
                    name="Calibri",
                    size=11,
                    bold=i == 3 or final,
                    color="FFFFFF" if i == 3 else "1C3256",
                )
                cell.alignment = Alignment(
                    vertical="center",
                    horizontal="left" if isinstance(value, str) else "right",
                    indent=1,
                )
        ws.freeze_panes = "B4"
        if len(rows) > int(total):
            ws.auto_filter.ref = f"A3:{last}{3+len(rows)-int(total)}"

    def summary(name, t):
        return [
            name,
            t.done,
            timedelta(minutes=t.minutes),
            t.earned,
            t.received,
            t.due,
            t.planned,
            timedelta(minutes=t.upcoming_minutes),
            t.expected,
            t.forecast,
            t.cancelled,
            t.pending,
        ]

    sheet(
        "По ученикам",
        [
            "Ученик",
            "Проведено",
            "Часы",
            "Начислено",
            "Получено",
            "Долг сейчас",
            "В планах",
            "Часы в плане",
            "Сумма в плане",
            "Прогноз",
            "Отменено",
            "Уточнить",
        ],
        [30, 17, 14, 19, 19, 19, 15, 19, 21, 19, 17, 16],
        [summary(s["name"], t) for s, t in data.people] + [summary("Итого", data.totals)],
        (4, 5, 6, 9, 10),
        (3, 8),
        True,
    )
    sheet(
        "Занятия",
        [
            "Ученик",
            "Предмет",
            "Дата",
            "Начало",
            "Минут",
            "Статус",
            "Ставка",
            "Начислено",
            "Оплачено всего",
            "Долг сейчас",
        ],
        [30, 25, 18, 14, 12, 19, 16, 19, 22, 19],
        [
            [
                l["name"],
                l["subject"],
                date.fromisoformat(l["day"]),
                time(*divmod(l["start"], 60)),
                l["duration"],
                status(l),
                l["fee"],
                l["fee"] if l["status"] == "done" else 0,
                l["paid"],
                l["due"],
            ]
            for l in data.lessons
        ],
        (7, 8, 9, 10),
    )
    sheet(
        "Поступления",
        ["Ученик", "Дата платежа", "Сумма", "Дата занятия", "Начало", "Номер платежа"],
        [30, 21, 19, 21, 16, 22],
        [
            [
                r["name"],
                date.fromisoformat(r["received"]),
                r["amount"],
                date.fromisoformat(r["day"]),
                time(*divmod(r["start"], 60)),
                r["id"],
            ]
            for r in data.payments
        ],
        (3,),
    )
    buf = BytesIO()
    book.save(buf)
    dest = Path(target)
    with dest.open("xb") as out:
        try:
            out.write(buf.getbuffer())
            out.flush()
        except OSError:
            out.close()
            dest.unlink(missing_ok=True)
            raise
