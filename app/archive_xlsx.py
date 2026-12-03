"""«Архив проекта» (.xlsx) — завершённая часть проекта в оформлении выгрузки «Контроль производства»:
шапка изделия, под каждой позицией её работы по порядку. Вместо «Дата план» — «Дата»: когда работа отмечена
сделанной (у позиции — дата последней работы, т.е. когда позиция готова); «Работник» — пользователь системы,
который отметил. Лист на каждое изделие; отдельный лист «Журнал ОТК», если в журнале есть позиции.
"""
import io

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, Side

from .fields import display
from .timeutil import fmt

COMPANY = "Aktsiaselts APL Production"
TITLE = "Архив проекта"
TITLE_WORK = "Рабочий проект (не закончен)"  # не все работы отмечены — файл из базы на сегодня
HEADER = ["Nr", "Nr ком.", "Код изд.", "Наименование изд.", "Код", "Наименование", "Дата", "Кол.изд.",
          "Кол.план", "Ед.изд.", "Кол.факт", "Кол.ост.", "Готов.%", "Работник", "Примечание"]
WIDTHS = [6, 7, 24, 26, 12, 26, 11, 8, 8, 7, 8, 8, 8, 26, 30]
_F = Font(name="Arial", size=8)
_FB = Font(name="Arial", size=8, bold=True)
_FT = Font(name="Arial", size=10, bold=True)
_THIN = Side(style="thin")
_HB = Border(top=_THIN, bottom=_THIN)
_C, _R, _L = Alignment(horizontal="center"), Alignment(horizontal="right"), Alignment(horizontal="left")
# колонки: выравнивание (как в «Контроле производства»)
_ALIGN = {1: _C, 2: _C, 7: _C, 8: _R, 9: _R, 10: _C, 11: _R, 12: _R, 13: _C}


def _day(dt) -> str:
    return fmt(dt).split(" ")[0] if dt else ""


def _num(v):
    if v is None:
        return 0
    return int(v) if float(v).is_integer() else round(v, 3)


def op_done(op):
    """(дата, работники, примечание) отметки работы. Дата — когда работа выполнена (последняя отметка отдела)."""
    marks = [m for m in op.marks if m.done_at]
    when = op.done_at or (max(m.done_at for m in marks) if marks and op.state == "d" else None)
    who = []
    for u in [m.done_by for m in marks] + [op.done_by]:
        if u is not None and u.display_name not in who:
            who.append(u.display_name)
    note = []
    fw = op.fact_worker or ""
    if fw.startswith("авто"):
        note.append("автоматически (" + fw.split(":", 1)[-1].strip() + ")")
    elif fw and not who:
        who.append(fw)  # работник из файла «Контроль производства»
    if op.record is not None and op.record.heat_no:
        note.append(f"плавка {op.record.heat_no}")
    return when, ", ".join(who), "; ".join(note)


def _put(ws, row, values, bold=False):
    for i, v in enumerate(values, 1):
        c = ws.cell(row=row, column=i, value=v)
        c.font = _FB if bold else _F
        if i in _ALIGN:
            c.alignment = _ALIGN[i]
        if isinstance(v, str):
            c.number_format = "@"


def _product_sheet(ws, project, product, names, title, cfields=(), cvals=None, heats=False):
    """heats=True — маршрутка с плавками: отдельная колонка «Номер плавки» (у позиции — плавка первичной резки,
    у работы резки — внесённый номер)."""
    if heats:
        from .blanks import PRIMARY_CUT, primary_heat
        from .heats import needs_heat
        cfields = ()
        from .heat_insp import cert_number
        certs = {}  # плавка → НОМЕРА сертификатов 3.1, загруженных инспектором (не имена файлов; 05.12.2026)
        for hc in project.heat_certs:
            certs.setdefault((hc.heat_no or "").strip(), []).append(hc)

        def nos(heat):
            items = certs.get(heat, [])
            if not items:
                return "нет"
            found = [n for n in dict.fromkeys(cert_number(c, ocr=True, until=_cert_until) for c in items) if n]
            return ", ".join(found) or "номер не прочитан (повторите выгрузку)"

        def cert_text(heat):
            hs = [h.strip() for h in str(heat or "").split(";") if h.strip()]
            if not hs:
                return ""
            if len(hs) == 1:
                return nos(hs[0])
            return "; ".join(f"{h}: {nos(h)}" for h in hs)
    ws.cell(row=1, column=1, value=COMPANY).font = _F
    ws.cell(row=3, column=1, value=title).font = _FT
    head = [f"Код: {product.code}", f"Наименование: {product.name}",
            f"Количество: {product.qty_text}   Вес: {product.weight_text}", f"Партнер: {product.partner}",
            f"Заказ: {product.order_no}   Заказ партнера: {product.partner_order}   Дата отгрузки: {product.ship_date}",
            f"Проект: {project.number}   Партия: {product.batch}   Дата выпуска: {product.release_date}"]
    for i, text in enumerate(head, 5):
        ws.cell(row=i, column=1, value=text).font = _F
    r = 12
    _put(ws, r, HEADER + [f.label for f in cfields] + (["Номер плавки", "Сертификат 3.1"] if heats else []))  # + колонки IT (sum)
    for c in ws[r]:
        c.border, c.alignment = _HB, _C
    ws.freeze_panes = "A13"
    for comp in product.components:
        ops = sorted(comp.ops, key=lambda o: (o.seq is None, o.seq or 0, o.id))
        done = [op_done(o) for o in ops]
        ready = ops and all(o.state == "d" for o in ops)
        dates = [d[0] for d in done if d[0]]
        pct = round(sum(1 for o in ops if o.state == "d") * 100 / len(ops)) if ops else 0
        r += 1
        _put(ws, r, ["", comp.nr, comp.code, comp.name or "", "", "", _day(max(dates)) if ready and dates else "",
                     _num(comp.qty), 0, "tk", 0, 0, pct, "", comp.note or ""]
             + [display(f, (cvals or {}).get((f.id, comp.id), "")) for f in cfields]
             + ([primary_heat(comp)[0] if needs_heat(comp) else "", cert_text(primary_heat(comp)[0]) if needs_heat(comp) else ""] if heats else []))
        for n, (o, (when, who, note)) in enumerate(zip(ops, done), 1):
            plan = o.qty_plan if o.qty_plan is not None else (comp.qty or 0)
            fact = o.qty_fact if o.qty_fact is not None else (plan if o.state == "d" else 0)
            r += 1
            _put(ws, r, [n, "", "", "", o.code_raw, names.get(o.code, ""), _day(when) if o.state == "d" else "",
                         0, _num(plan), "", _num(fact), _num(max((plan or 0) - (fact or 0), 0)),
                         round(fact * 100 / plan) if plan else (100 if o.state == "d" else 0), who, note]
                 + ([(o.record.heat_no if o.record else "") if o.code in PRIMARY_CUT else "",
                     cert_text(o.record.heat_no if o.record else "") if o.code in PRIMARY_CUT else ""] if heats else []))
    r += 2
    ws.cell(row=r, column=1, value="Исполнитель").font = _F
    ws.cell(row=r, column=2, value=product.technologist_name).font = _F
    for i, w in enumerate(WIDTHS + [18] * len(cfields) + ([16, 30] if heats else []), 1):
        ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = w
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_title_rows = "12:12"


def _otk_sheet(wb, project):
    entries = [c.otk_entry for pr in project.products for c in pr.components if c.otk_entry is not None]
    if not entries:
        return
    ws = wb.create_sheet("Журнал ОТК")
    ws.cell(row=1, column=1, value=COMPANY).font = _F
    ws.cell(row=3, column=1, value=f"Журнал предъявления ОТК (QSP 08.02.F4) — проект {project.number}").font = _FT
    head = ["Nr ком.", "Код изд.", "Наименование изд.", "Кол.", "Предъявил", "Дата", "Заключение ОТК", "№ протокола",
            "ОТК", "Дата", "Решение конструктора", "Решение технолога"]
    _put(ws, 5, head)
    for c in ws[5]:
        c.border, c.alignment = _HB, _C
    for i, e in enumerate(entries, 6):
        c = e.component
        vals = [c.nr, c.code, c.name or "", _num(e.qty_shown) if e.qty_shown is not None else "",
                e.presented_by.display_name if e.presented_by else "", _day(e.presented_at), e.verdict or "",
                e.act.act_no if e.act and e.act.act_no else "", e.qc_by.display_name if e.qc_by else "",
                _day(e.qc_at), e.designer_decision or "", e.tech_decision or ""]
        for j, v in enumerate(vals, 1):
            cell = ws.cell(row=i, column=j, value=v)
            cell.font = _F
    for col, w in zip("ABCDEFGHIJKL", (7, 24, 26, 6, 22, 11, 30, 10, 22, 11, 30, 30)):
        ws.column_dimensions[col].width = w
    ws.page_setup.orientation = "landscape"


def _vk_sheet(wb, project):
    """Детали внешней кооперации: кто и когда принял, кто проверил ОТК, когда отданы в бригаду (+ колонки IT)."""
    if not project.parts:
        return
    from .fields import custom_fields, values_for

    cf = [f for m in ("acc", "qc", "coop") for f in custom_fields(m)]
    vals = values_for(cf, [x.id for x in project.parts])
    ws = wb.create_sheet("Детали ВК")
    ws.cell(row=1, column=1, value=COMPANY).font = _F
    ws.cell(row=3, column=1, value=f"Детали внешней кооперации — проект {project.number}").font = _FT
    head = ["Номер чертежа", "Кол-во", "Заказано", "Принято", "Кто принял", "Контроль пройден", "Кто проверил",
            "Отданы в бригаду"] + [f.label for f in cf]
    _put(ws, 5, head)
    for c in ws[5]:
        c.border, c.alignment = _HB, _C
    for i, x in enumerate(project.parts, 6):
        row = [x.drawing_no, _num(x.qty_plan), _day(x.order.ordered_at) if x.order and getattr(x.order, "ordered_at", None) else ("да" if x.order else ""),
               _day(x.received_at), x.received_by.display_name if x.received_by else "", _day(x.inspected_at),
               x.inspected_by.display_name if x.inspected_by else "",
               _day(x.issue.issued_at) if x.issue and getattr(x.issue, "issued_at", None) else ("да" if x.issue else "")]
        row += [display(f, vals.get((f.id, x.id), "")) for f in cf]
        for j, v in enumerate(row, 1):
            ws.cell(row=i, column=j, value=v).font = _F
    for j, w in enumerate([26, 8, 11, 11, 22, 14, 22, 14] + [18] * len(cf), 1):
        ws.column_dimensions[ws.cell(row=5, column=j).column_letter].width = w


def build_archive(project, completed: bool) -> bytes:
    """completed — все работы выполнены: «Архив проекта»; иначе «Рабочий проект (не закончен)» на сегодня."""
    from .models import Operation

    from .fields import custom_fields, values_for

    names = {o.code: o.name for o in Operation.query.all()}
    cfields = custom_fields("sum")
    cvals = values_for(cfields, [c.id for pr in project.products for c in pr.components])
    wb = Workbook()
    wb.remove(wb.active)
    for pr in project.products:
        title = (pr.code or project.number).replace("/", "-")[:31]
        _product_sheet(wb.create_sheet(title), project, pr, names, TITLE if completed else TITLE_WORK, cfields, cvals)
    if not project.products:
        wb.create_sheet(project.number.replace("/", "-")[:31])
    _vk_sheet(wb, project)
    _otk_sheet(wb, project)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


TITLE_HEATS = "Маршрутная карта с номерами плавок"


_cert_until = 0.0


def build_route_heats(project) -> bytes:
    """Маршрутка части проекта с отдельной колонкой «Номер плавки» (кнопка на странице проекта, когда все плавки
    заполнены). Лист на изделие, оформление «Контроля производства»."""
    import time

    from .models import Operation

    global _cert_until
    _cert_until = time.monotonic() + 40  # PDF сертификатов читаем не дольше 40 с; прочитанное запоминается (`.no`)
    names = {o.code: o.name for o in Operation.query.all()}
    wb = Workbook()
    wb.remove(wb.active)
    for pr in project.products:
        title = (pr.code or project.number).replace("/", "-")[:31]
        _product_sheet(wb.create_sheet(title), project, pr, names, TITLE_HEATS, heats=True)
    if not project.products:
        wb.create_sheet(project.number.replace("/", "-")[:31])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def archive_filename(project, completed: bool) -> str:
    from .timeutil import now_utc, to_local

    num = project.number.replace("/", ".")
    return f"{num} Архив проекта.xlsx" if completed else f"{num} Рабочий проект {to_local(now_utc()):%d.%m.%Y}.xlsx"
