"""Excel «Общая картина изделий» для презентации (25.11.2026, руководитель проекта): оформление APL (app/xlreport.py).

Лист «Общая картина»: шапка, ключевые цифры, кольцевые диаграммы «Состояние» (отстают / есть риск / по плану) и
«Выполнено в среднем», горизонтальная диаграмма «Готовность по изделиям» (полоса 100 % и выполнено), «Что требует
внимания» (причины по красным и жёлтым). Лист «Изделия»: таблица — состояние цветом, этап, проценты полосками, даты.
Данные диаграмм — в скрытом листе «_data».
"""
from openpyxl.styles import Alignment, Font, PatternFill

from .xlreport import (ACT, ACT_SOFT, BLUE, INK, LATE, LATE_SOFT, MUTED, OK, OK_SOFT, FONT, Report, add_sheet,
                       doughnut, place)

STATE = {"red": ("late", "отстаёт"), "yellow": ("act", "есть риск"), "green": ("ok", "по плану")}


def _bars(data, data_row, rows):
    """Горизонтальная диаграмма «Готовность по изделиям»: светлая полоса — 100 %, синяя — выполнено."""
    from openpyxl.chart import BarChart, Reference
    from openpyxl.chart.label import DataLabelList
    from openpyxl.chart.shapes import GraphicalProperties
    from openpyxl.chart.text import RichText
    from openpyxl.drawing.line import LineProperties
    from openpyxl.drawing.text import CharacterProperties, Paragraph, ParagraphProperties

    data.cell(data_row, 4, "")
    data.cell(data_row, 5, "всего")
    data.cell(data_row, 6, "выполнено")
    for k, r in enumerate(rows, start=1):
        name = f"{r['p'].number} {r['pr'].name or r['pr'].code or ''}".strip()
        data.cell(data_row + k, 4, (name[:38] + "…") if len(name) > 39 else name)
        data.cell(data_row + k, 5, 1)
        data.cell(data_row + k, 6, round(r["pct"] / 100, 4))
    n = len(rows)
    ch = BarChart()
    ch.type, ch.grouping, ch.overlap, ch.gapWidth = "bar", "clustered", 100, 40
    ch.add_data(Reference(data, min_col=5, max_col=6, min_row=data_row, max_row=data_row + n), titles_from_data=True)
    ch.set_categories(Reference(data, min_col=4, min_row=data_row + 1, max_row=data_row + n))
    total_s, done_s = ch.series
    total_s.graphicalProperties.solidFill, total_s.graphicalProperties.line.noFill = "DCE6F4", True
    done_s.graphicalProperties.solidFill, done_s.graphicalProperties.line.noFill = BLUE, True

    def rich(size, color, bold=False):
        return RichText(p=[Paragraph(pPr=ParagraphProperties(defRPr=CharacterProperties(sz=size, b=bold, solidFill=color)),
                                     endParaRPr=CharacterProperties())])

    dl = DataLabelList()
    dl.showVal, dl.showSerName, dl.showCatName, dl.showLegendKey = True, False, False, False
    dl.position, dl.numFmt, dl.txPr = "inEnd", "0%", rich(900, "FFFFFF", True)
    done_s.dLbls = dl
    ch.x_axis.scaling.orientation = "maxMin"
    ch.x_axis.delete, ch.x_axis.majorTickMark = False, "none"
    ch.x_axis.txPr = rich(900, INK)
    ch.x_axis.spPr = GraphicalProperties(ln=LineProperties(solidFill="D3D9E1"))
    ch.y_axis.delete = True
    ch.y_axis.scaling.min, ch.y_axis.scaling.max = 0, 1
    ch.y_axis.majorGridlines = None
    ch.legend = None
    ch.graphical_properties = GraphicalProperties(ln=LineProperties(noFill=True))
    ch.width, ch.height = 24, max(3.2, 0.9 * n + 1.2)
    return ch


def build(rows, s, who_text, when) -> Report:
    launched = [r for r in rows if r["launched"]]
    rep = Report("Общая картина изделий", 12, widths=[10, 12, 26, 16, 12, 22, 11, 11, 11, 11, 11, 13],
                 sheet="Общая картина", landscape=True)
    rep.header("APL Production", "Общая картина изделий", f"{who_text} · на {when}")
    rep.kv([("В производстве", s["launched"]), ("Готовятся к запуску", s["prep"]),
            ("Выполнено в среднем", f"{s['avg']} %"), ("Отгрузок в ближайшие 14 дней", len(s["soon"])),
            ("Отстают", s["red"]), ("Отгрузка просрочена", s["late_ship"])], per_row=3)
    data = rep.wb.create_sheet("_data")
    data.sheet_state = "hidden"
    ws = rep.ws
    if launched:
        rep.section("Состояние и готовность")
        top = rep.row
        for col, text in ((1, "Состояние изделий"), (4, "Выполнено в среднем")):
            c = ws.cell(top, col, text)
            c.font = Font(name=FONT, size=10, bold=True, color=MUTED)
        st = [sum(1 for r in launched if r["light"] == k) for k in ("red", "yellow", "green")]
        place(ws, doughnut(data, 1, ["отстают", "есть риск", "по плану"], st, [LATE, "E0A100", OK], size_cm=4.6),
              top + 1, 1)
        place(ws, doughnut(data, 5, ["выполнено", "осталось"], [s["avg"], 100 - s["avg"]], [BLUE, "DCE6F4"], size_cm=4.6),
              top + 1, 4)
        legend = [(LATE, LATE_SOFT, f"отстают: {st[0]}"), (ACT, ACT_SOFT, f"есть риск: {st[1]}"),
                  (OK, OK_SOFT, f"по плану: {st[2]}"), (BLUE, "E7EEF8", f"выполнено {s['avg']} %")]
        for i, (fg, bg, text) in enumerate(legend):
            c = ws.cell(top + 1 + i * 2, 7, text)
            c.font = Font(name=FONT, size=11, bold=True, color=fg)
            c.fill = PatternFill("solid", fgColor=bg)
            ws.merge_cells(start_row=top + 1 + i * 2, start_column=7, end_row=top + 1 + i * 2, end_column=9)
        rep.row = top + 11
        rep.section("Готовность по изделиям")
        ch = _bars(data, 10, launched)
        place(ws, ch, rep.row, 1)
        rep.row += int(ch.height / 0.5) + 2
    attention = [r for r in launched if r["light"] != "green"]
    if attention:
        rep.section("Что требует внимания")
        rep.table(["Изделие", "Заказчик", "Состояние", "Причины"],
                  [[r["p"].number, r["pr"].partner or "", STATE[r["light"]], "; ".join(r["why"])] for r in attention],
                  status_col=3, wrap=(4,))
        for rr in range(rep.row - len(attention) - 1, rep.row - 1):  # причины — на всю ширину справа
            ws.merge_cells(start_row=rr, start_column=4, end_row=rr, end_column=12)
    # лист «Изделия» — таблица для работы
    t = add_sheet(rep, "Изделия", 13, widths=[9, 12, 28, 16, 12, 22, 11, 11, 11, 11, 11, 13, 11], landscape=True)
    t.header("APL Production", "Изделия: этапы и сроки", f"{who_text} · на {when}")
    body = []
    for r in rows:
        state = STATE[r["light"]] if r["launched"] else ("act", "готовится")
        body.append([r["order"], r["p"].number, r["pr"].name or r["pr"].code or "", r["pr"].partner or "", state,
                     r["now"], r["pct"] / 100, *[(r["stage_pct"][k] / 100 if r["stage_pct"][k] is not None else "—")
                                                 for k in ("blank", "coop", "asm", "otk")],
                     r["plan_ship"], r["days"] if r["days"] is not None else ""])
    pct = {7: "0%", 8: "0%", 9: "0%", 10: "0%", 11: "0%", 12: "DD.MM.YYYY"}
    t.table(["Заказ", "Изделие", "Название", "Заказчик", "Состояние", "Этап сейчас", "Выполнено", "Заготовка",
             "Детали ВК", "Сборки", "Проверка ОТК", "Плановая отгрузка", "До отгрузки, дн."],
            body, formats=pct, bars={7: 1, 8: 1, 9: 1, 10: 1, 11: 1}, status_col=5, wrap=(3, 6))
    t.freeze(f"A{t.row - len(body) - 1}")
    for c in ws[1]:
        c.alignment = Alignment(vertical="center", indent=1)
    rep.wb.move_sheet(data, offset=len(rep.wb.sheetnames) - 1 - rep.wb.sheetnames.index("_data"))  # служебный — в конец
    rep.wb.active = 0
    return rep
