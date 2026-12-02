"""Оформление отчётов Excel в стиле APL Production (22.11.2026): шапка компании синей полосой, заголовок, блок
«подпись — значение», таблицы с синей шапкой и серебристой «зеброй», тонкие серые рамки, полосы выполнения (data bar),
печать A4 (по ширине страницы), номер страницы в колонтитуле. Используют: отчёт заказчику о статусе проекта
(app/workspace.py), «Кодировка товаров» (app/admin.py)."""
import io

from openpyxl import Workbook
from openpyxl.formatting.rule import DataBarRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

BLUE, BLUE_SOFT, SILVER, LINE, INK, MUTED = "1F5FA8", "E7EEF8", "F1F3F6", "D3D9E1", "1B2633", "5B6876"
OK, OK_SOFT, ACT, ACT_SOFT, LATE, LATE_SOFT = "1D6658", "D9ECE8", "7A5400", "FDEFC8", "A12222", "F9DDDD"
_thin = Side(style="thin", color=LINE)
BORDER = Border(left=_thin, right=_thin, top=_thin, bottom=_thin)
FONT = "Calibri"


class Report:
    """Лист отчёта, который заполняется сверху вниз: header → kv → table → note. ncols — ширина бланка в колонках."""

    def __init__(self, title: str, ncols: int, widths=None, sheet="Отчёт", landscape=False):
        self.wb = Workbook()
        self.ws = self.wb.active
        self.ws.title = sheet[:31]
        self.n = ncols
        self.row = 1
        for i, w in enumerate(widths or [16] * ncols, start=1):
            self.ws.column_dimensions[get_column_letter(i)].width = w
        ws = self.ws
        ws.sheet_view.showGridLines = False
        ws.page_setup.orientation = "landscape" if landscape else "portrait"
        ws.page_setup.paperSize = ws.PAPERSIZE_A4
        ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_margins.left = ws.page_margins.right = 0.5
        ws.oddFooter.right.text = "&P / &N"
        ws.oddFooter.left.text = "APL Production"
        self.title = title

    def _merge(self, r, c1=1, c2=None):
        c2 = c2 or self.n
        if c2 > c1:
            self.ws.merge_cells(start_row=r, start_column=c1, end_row=r, end_column=c2)

    def header(self, company: str, title: str, subtitle: str = ""):
        ws = self.ws
        for c in range(1, self.n + 1):
            ws.cell(self.row, c).fill = PatternFill("solid", fgColor=BLUE)
        cell = ws.cell(self.row, 1, company)
        cell.font = Font(name=FONT, size=11, bold=True, color="FFFFFF")
        cell.alignment = Alignment(vertical="center", indent=1)
        ws.row_dimensions[self.row].height = 24
        self._merge(self.row)
        self.row += 2
        cell = ws.cell(self.row, 1, title)
        cell.font = Font(name=FONT, size=18, bold=True, color=INK)
        ws.row_dimensions[self.row].height = 28
        self._merge(self.row)
        self.row += 1
        if subtitle:
            cell = ws.cell(self.row, 1, subtitle)
            cell.font = Font(name=FONT, size=10, color=MUTED)
            self._merge(self.row)
            self.row += 1
        self.row += 1

    def section(self, text: str):
        cell = self.ws.cell(self.row, 1, text)
        cell.font = Font(name=FONT, size=12, bold=True, color=BLUE)
        cell.border = Border(bottom=Side(style="medium", color=BLUE))
        for c in range(2, self.n + 1):
            self.ws.cell(self.row, c).border = Border(bottom=Side(style="medium", color=BLUE))
        self._merge(self.row)
        self.ws.row_dimensions[self.row].height = 20
        self.row += 2

    def kv(self, pairs, per_row=2):
        """Блок «подпись — значение»: серебристые рамки, подпись мелко серым, значение крупно (по per_row в строке)."""
        span = max(self.n // per_row, 1)
        for i in range(0, len(pairs), per_row):
            for j, (label, value) in enumerate(pairs[i:i + per_row]):
                c1 = 1 + j * span
                c2 = c1 + span - 1
                lab = self.ws.cell(self.row, c1, label)
                lab.font = Font(name=FONT, size=9, color=MUTED)
                val = self.ws.cell(self.row + 1, c1, value if value not in (None, "") else "—")
                val.font = Font(name=FONT, size=12, bold=True, color=INK)
                val.alignment = Alignment(horizontal="left", wrap_text=True, vertical="top")
                for r in (self.row, self.row + 1):
                    for c in range(c1, c2 + 1):
                        self.ws.cell(r, c).fill = PatternFill("solid", fgColor=SILVER)
                    self._merge(r, c1, c2)
                if isinstance(value, (int, float)) is False and hasattr(value, "strftime"):
                    val.number_format = "DD.MM.YYYY"
            self.ws.row_dimensions[self.row + 1].height = 20
            self.row += 3

    def table(self, head, rows, formats=None, bars=None, status_col=None, total=None, wrap=()):
        """Таблица: синяя шапка, «зебра», рамки. formats {колонка: формат}, bars {колонка: max} — полоса выполнения,
        status_col — номер колонки со статусом ok / act / late (окрашивается), total — строка итога."""
        ws = self.ws
        top = self.row
        for i, h in enumerate(head, start=1):
            c = ws.cell(self.row, i, h)
            c.font = Font(name=FONT, size=10, bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor=BLUE)
            c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            c.border = BORDER
        ws.row_dimensions[self.row].height = 30
        self.row += 1
        for k, row in enumerate(rows):
            st = None
            for i, v in enumerate(row, start=1):
                if status_col and i == status_col and isinstance(v, tuple):
                    st, v = v
                c = ws.cell(self.row, i, v)
                c.font = Font(name=FONT, size=10, color=INK)
                c.border = BORDER
                c.alignment = Alignment(vertical="center", wrap_text=i in wrap)
                if k % 2:
                    c.fill = PatternFill("solid", fgColor=SILVER)
                if formats and i in formats:
                    c.number_format = formats[i]
                    c.alignment = Alignment(horizontal="center", vertical="center")
            if st:
                c = ws.cell(self.row, status_col)
                fg, bg = {"ok": (OK, OK_SOFT), "act": (ACT, ACT_SOFT), "late": (LATE, LATE_SOFT)}.get(st, (INK, SILVER))
                c.font = Font(name=FONT, size=10, bold=True, color=fg)
                c.fill = PatternFill("solid", fgColor=bg)
                c.alignment = Alignment(horizontal="center", vertical="center")
            self.row += 1
        if total:
            for i, v in enumerate(total, start=1):
                c = ws.cell(self.row, i, v)
                c.font = Font(name=FONT, size=10, bold=True, color=INK)
                c.fill = PatternFill("solid", fgColor=BLUE_SOFT)
                c.border = BORDER
                if formats and i in formats:
                    c.number_format = formats[i]
            self.row += 1
        for col, mx in (bars or {}).items():
            letter = get_column_letter(col)
            ws.conditional_formatting.add(f"{letter}{top + 1}:{letter}{self.row - 1}",
                                          DataBarRule(start_type="num", start_value=0, end_type="num", end_value=mx,
                                                      color=OK))
        self.row += 1
        return top

    def note(self, text: str, height=60, label=""):
        if label:
            c = self.ws.cell(self.row, 1, label)
            c.font = Font(name=FONT, size=9, color=MUTED)
            self.row += 1
        c = self.ws.cell(self.row, 1, text)
        c.font = Font(name=FONT, size=10, color=INK)
        c.alignment = Alignment(wrap_text=True, vertical="top")
        for col in range(1, self.n + 1):
            cc = self.ws.cell(self.row, col)
            cc.border = BORDER
        self._merge(self.row)
        self.ws.row_dimensions[self.row].height = height
        self.row += 2

    def freeze(self, cell: str):
        self.ws.freeze_panes = cell

    def save(self) -> io.BytesIO:
        buf = io.BytesIO()
        self.wb.save(buf)
        buf.seek(0)
        return buf


XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def add_sheet(base: Report, title: str, ncols: int, widths=None, landscape=False) -> Report:
    """Ещё один лист в книге отчёта (те же настройки печати и оформление)."""
    rep = Report.__new__(Report)
    rep.wb, rep.n, rep.row, rep.title = base.wb, ncols, 1, title
    rep.ws = base.wb.create_sheet(title[:31])
    for i, w in enumerate(widths or [16] * ncols, start=1):
        rep.ws.column_dimensions[get_column_letter(i)].width = w
    ws = rep.ws
    ws.sheet_view.showGridLines = False
    ws.page_setup.orientation = "landscape" if landscape else "portrait"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_margins.left = ws.page_margins.right = 0.5
    ws.oddFooter.right.text = "&P / &N"
    ws.oddFooter.left.text = "APL Production"
    return rep


def doughnut(data_ws, data_row, labels, values, colors, title=None, size_cm=4.2, legend=False):
    """Кольцевая диаграмма Excel без рамки: данные — в скрытом листе data_ws со строки data_row; цвета сегментов — hex.
    Название и цифры лучше писать в ячейках над / под кольцом (так ничего не наезжает)."""
    from openpyxl.chart import DoughnutChart, Reference
    from openpyxl.chart.series import DataPoint
    from openpyxl.chart.shapes import GraphicalProperties
    from openpyxl.chart.layout import Layout, ManualLayout
    from openpyxl.drawing.line import LineProperties

    for i, (lab, v) in enumerate(zip(labels, values)):
        data_ws.cell(data_row + i, 1, lab)
        data_ws.cell(data_row + i, 2, v)
    ch = DoughnutChart(holeSize=58)
    ch.add_data(Reference(data_ws, min_col=2, min_row=data_row, max_row=data_row + len(values) - 1), titles_from_data=False)
    ch.set_categories(Reference(data_ws, min_col=1, min_row=data_row, max_row=data_row + len(values) - 1))
    s = ch.series[0]
    for i, col in enumerate(colors):
        pt = DataPoint(idx=i)
        pt.graphicalProperties.solidFill = col
        pt.graphicalProperties.line.solidFill = "FFFFFF"
        s.dPt.append(pt)
    if title:
        ch.title = title
    if legend:
        ch.legend.position = "r"
    else:
        ch.legend = None
    ch.roundedCorners = False
    ch.graphical_properties = GraphicalProperties(ln=LineProperties(noFill=True))
    ch.plot_area.layout = Layout(manualLayout=ManualLayout(x=0.04, y=0.04, w=0.92, h=0.92, xMode="edge", yMode="edge"))
    ch.width = ch.height = size_cm
    return ch


def place(ws, chart, row, col=1, x_off_cm=0.0):
    """Поставить диаграмму в ячейку (row, col) — левый верхний угол в начале колонки (точно для экрана и печати)."""
    from openpyxl.drawing.spreadsheet_drawing import AnchorMarker, OneCellAnchor
    from openpyxl.drawing.xdr import XDRPositiveSize2D

    emu = 360000
    chart.anchor = OneCellAnchor(_from=AnchorMarker(col=col - 1, colOff=int(x_off_cm * emu), row=row - 1, rowOff=0),
                                 ext=XDRPositiveSize2D(int(chart.width * emu), int(chart.height * emu)))
    ws.add_chart(chart)