"""Выгрузка проекта (или всех незавершённых проектов) из базы в Excel.

Листы: «Позиции» (как «Маршрут по компонентам»), «Работы» (строка на работу по позиции: план, факт,
кто и когда), «Кооперация» (приёмка и входной контроль).
"""
import io

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .timeutil import fmt

STATE = {"w": "Ожидает", "p": "Частично", "d": "Выполнено"}
_HEAD = Font(bold=True)
_FILL = PatternFill("solid", fgColor="E9ECEF")


def _sheet(wb, title, header, rows, widths):
    ws = wb.create_sheet(title)
    ws.append(header)
    for cell in ws[1]:
        cell.font, cell.fill = _HEAD, _FILL
        cell.alignment = Alignment(vertical="top", wrap_text=True)
    for r in rows:
        ws.append(r)
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    return ws


def _num(v):
    return "" if v is None else v


def build_workbook(projects) -> bytes:
    from .fields import custom_fields, display, values_for

    wb = Workbook()
    wb.remove(wb.active)
    pos, work, coop = [], [], []
    # колонки IT в модулях кооперации (видимые отделу пользователя) — в лист «Кооперация»
    coop_fields = [f for m in ("acc", "qc", "coop") for f in custom_fields(m)]
    coop_vals = values_for(coop_fields, [part.id for p in projects for part in p.parts])
    for p in projects:
        for pr in p.products:
            for c in pr.components_sorted:
                ops = c.ops_sorted
                pos.append([p.number, pr.code, pr.name, c.nr, c.code, c.level if c.level is not None else "",
                            c.name, c.material, c.blank, _num(c.qty), _num(c.weight),
                            " → ".join(o.code_raw for o in ops),
                            "выполнено" if ops and all(o.state == "d" for o in ops) else
                            ("в работе" if any(o.state != "w" for o in ops) else ("ожидает" if ops else "")),
                            c.mat_note, c.note, c.serials, c.cert, c.ctype])
                for o in ops:
                    work.append([p.number, pr.code, c.nr, c.code, c.name, o.seq if o.seq is not None else "",
                                 o.code_raw, _num(o.qty_plan), _num(o.qty_fact), o.fact_worker, o.plan_date,
                                 o.done_by.display_name if o.done_by else
                                 "; ".join(m.done_by.display_name for m in o.marks if m.done_by),
                                 fmt(o.done_at) if o.done_at else "; ".join(fmt(m.done_at) for m in o.marks),
                                 STATE[o.state]])
        for part in p.parts:
            coop.append([p.number, part.drawing_no, part.qty_plan,
                         fmt(part.received_at) if part.received_at else "",
                         part.received_by.display_name if part.received_by else "",
                         fmt(part.inspected_at) if part.inspected_at else "",
                         part.inspected_by.display_name if part.inspected_by else ""]
                        + [display(f, coop_vals.get((f.id, part.id), "")) for f in coop_fields])

    _sheet(wb, "Позиции",
           ["Проект", "Изделие (код)", "Изделие", "№ компонента", "№ чертежа", "Уровень", "Наименование", "Материал", "Заготовка",
            "Кол-во", "Вес", "Операции по порядку", "Статус", "Примечание мат.", "Примечание", "Серийные номера",
            "Сертификат", "Тип"],
           pos, [12, 12, 24, 8, 26, 8, 28, 36, 16, 8, 8, 22, 12, 22, 22, 16, 22, 18])
    _sheet(wb, "Работы",
           ["Проект", "Изделие (код)", "№ компонента", "№ чертежа", "Наименование", "Порядок", "Операция", "План", "Факт",
            "Работник (из файла)", "Дата план", "Отметил", "Когда", "Статус"],
           work, [12, 12, 8, 26, 28, 8, 10, 8, 8, 22, 12, 18, 16, 12])
    _sheet(wb, "Кооперация",
           ["Проект", "Номер чертежа", "Кол-во", "Принято", "Кто принял", "Контроль пройден", "Кто проверил"]
           + [f.label for f in coop_fields],
           coop, [12, 26, 8, 16, 18, 16, 18] + [18] * len(coop_fields))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
