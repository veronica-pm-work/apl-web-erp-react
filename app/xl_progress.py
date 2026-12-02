"""Выгрузка Progress report в НОВЫЙ файл Excel по образцу Progress_Report_Template_blank.xlsx (образец не
открывается и не меняется): лист «Report» (сводка, позиции, комментарии), лист заказчика (ANDRITZ / VALMET / GENERIC —
только нужный), «S-curve» (данные кривой). Язык — как выбран в отчёте (EN / RU / ET)."""
from openpyxl import Workbook
from openpyxl.chart import LineChart, Reference
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

BLUE = "1F5FA8"
HEAD = PatternFill("solid", fgColor=BLUE)
SOFT = PatternFill("solid", fgColor="E7EEF8")
THIN = Side(style="thin", color="D3D9E1")
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
WHITE = Font(color="FFFFFF", bold=True)
RAG = {"DONE": "D9ECE8", "GREEN": "D9ECE8", "AMBER": "FDEFC8", "RED": "F9DDDD"}
DATE = "DD.MM.YYYY"


def _head(ws, row, titles):
    for col, t in enumerate(titles, 1):
        c = ws.cell(row=row, column=col, value=t)
        c.fill, c.font, c.border = HEAD, WHITE, BOX
        c.alignment = Alignment(wrap_text=True, vertical="center")


def _cell(ws, row, col, v, fmt=None, bold=False):
    c = ws.cell(row=row, column=col, value=v)
    c.border = BOX
    c.alignment = Alignment(wrap_text=True, vertical="top")
    if fmt:
        c.number_format = fmt
    if bold:
        c.font = Font(bold=True)
    return c


def build_progress_workbook(r, lang):
    from .progress import headline, tr

    T = lambda s: tr(s, lang)  # noqa: E731
    s, itp = r["setup"], r["itp"]
    wb = Workbook()
    ws = wb.active
    ws.title = "Report"
    ws["A1"] = f"{T('Progress report')} — {itp.number}{(' · ' + itp.title) if itp.title else ''}"
    ws["A1"].font = Font(bold=True, size=14, color=BLUE)
    ws["A2"] = headline(r)
    ws["A2"].font = Font(bold=True)
    info = [(T("Project"), f"{itp.number} {itp.title or ''}".strip()), (T("Supplier"), s.get("supplier") or "APL"),
            (T("PO No."), s.get("po", "")), (T("Report No."), s.get("repno", "")), (T("Cut-off"), r["cut"]),
            ("Customer", r["cust"]), (T("Report due"), r["due"])]
    for i, (k, v) in enumerate(info, 4):
        ws.cell(row=i, column=1, value=k).font = Font(color="5B6876")
        c = _cell(ws, i, 2, v, DATE if hasattr(v, "year") else None)
    row = 4 + len(info) + 1
    figs = [(T("Actual"), r["t_act"], "0.0%"), (T("Planned"), r["t_plan"], "0.0%"),
            (T("Variance"), r["t_act"] - r["t_plan"], "+0.0%;-0.0%"),
            (T("Delivery vs contract"), r["delay"], "+0;-0;0"), (T("Status"), r["status"], None)]
    for col, (k, v, f) in enumerate(figs, 1):
        c = ws.cell(row=row, column=col, value=k)
        c.fill, c.font, c.border = SOFT, Font(bold=True, color=BLUE), BOX
        c = _cell(ws, row + 1, col, v, f, True)
        if k == T("Status") and v in RAG:
            c.fill = PatternFill("solid", fgColor=RAG[v])
    row += 3
    _head(ws, row, [T("Item"), T("Description"), T("Weight in PO"), T("Contract delivery"), T("Planned"), T("Actual"),
                    T("Forecast delivery"), T("Delay"), T("Status")])
    for it in r["pos"]:
        row += 1
        vals = [(it["id"], None), (it["desc"], None), (it["wpo"], "0%"), (it["contract"], DATE), (it["plan"], "0.0%"),
                (it["act"], "0.0%"), (it["fc"], DATE), (it["delay"], "+0;-0;0"), (it["rag"], None)]
        for col, (v, f) in enumerate(vals, 1):
            c = _cell(ws, row, col, v, f)
        ws.cell(row=row, column=9).fill = PatternFill("solid", fgColor=RAG.get(it["rag"], "FFFFFF"))
    row += 1
    _cell(ws, row, 1, T("Total"), bold=True)
    _cell(ws, row, 5, r["t_plan"], "0.0%", True)
    _cell(ws, row, 6, r["t_act"], "0.0%", True)
    text = r["text"].get(lang, {})
    for key, label in (("done", "Done this period"), ("next", "Next period"), ("prob", "Problems and actions")):
        row += 2
        ws.cell(row=row, column=1, value=T(label)).font = Font(bold=True, color=BLUE)
        row += 1
        c = ws.cell(row=row, column=1, value=text.get(key, ""))
        c.alignment = Alignment(wrap_text=True, vertical="top")
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=9)
        ws.row_dimensions[row].height = 60
    for col, w in enumerate([16, 40, 12, 16, 11, 11, 16, 10, 10], 1):
        ws.column_dimensions[get_column_letter(col)].width = w

    # ---------------- лист заказчика
    ws = wb.create_sheet(r["cust"])
    ws["A1"] = r["title"]
    ws["A1"].font = Font(bold=True, size=13, color=BLUE)
    ws["A3"], ws["B3"] = T("Project"), itp.number
    ws["D3"], ws["E3"] = T("Supplier"), s.get("supplier") or "APL"
    ws["A4"], ws["B4"] = T("PO No."), s.get("po", "")
    ws["D4"], ws["E4"] = T("Cut-off"), r["cut"]
    ws["E4"].number_format = DATE
    ws["A5"], ws["B5"] = T("Report No."), s.get("repno", "")
    _head(ws, 7, [T("Item"), T("Step"), T("Weight %"), T("Planned start"), T("Planned finish"), T("Actual %"),
                  T("Forecast / actual finish"), T("Planned % today"), T("Delay"), T("Comment")])
    row = 7
    for it in r["pos"]:
        for st in it["steps"]:
            row += 1
            vals = [(it["id"], None), (st["label"], None), (st["w"], "0"), (st["bs"], DATE), (st["bf"], DATE),
                    (st["act"], "0%"), (st["ff"], DATE), (st["plan"], "0%"), (st["delay"], "+0;-0;0"),
                    (st["note"], None)]
            for col, (v, f) in enumerate(vals, 1):
                _cell(ws, row, col, v, f)
    for col, w in enumerate([16, 46, 9, 14, 14, 10, 16, 12, 9, 34], 1):
        ws.column_dimensions[get_column_letter(col)].width = w
    ws.freeze_panes = "C8"

    # ---------------- S-curve
    ws = wb.create_sheet("S-curve")
    _head(ws, 1, ["Date", T("plan"), T("actual")])
    for i, p in enumerate(r["curve"], 2):
        _cell(ws, i, 1, p["d"], DATE)
        _cell(ws, i, 2, p["plan"], "0.0%")
        _cell(ws, i, 3, p["act"], "0.0%")
    n = len(r["curve"])
    if n >= 2:
        ch = LineChart()
        ch.title = T("S-curve")
        ch.y_axis.number_format = "0%"
        ch.add_data(Reference(ws, min_col=2, min_row=1, max_col=3, max_row=n + 1), titles_from_data=True)
        ch.set_categories(Reference(ws, min_col=1, min_row=2, max_row=n + 1))
        ch.height, ch.width = 9, 20
        ws.add_chart(ch, "E2")
    ws.column_dimensions["A"].width = 14
    return wb
