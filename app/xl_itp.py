"""Выгрузка ITP в НОВЫЙ файл Excel по образцу ITP_template_blank.xlsx (файл-образец не открывается и не меняется):
листы «Титул» (данные проекта, согласование, ревизии, инспекторы, общие положения), «ITP» (требования A–L,
выполнение M–S, как в образце), «Q-Docu» (чек-лист итоговой документации), «Легенда» (коды точек и статусы)."""
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

BLUE = "1F5FA8"
HEAD = PatternFill("solid", fgColor=BLUE)
SEC = PatternFill("solid", fgColor="E7EEF8")
INSP = PatternFill("solid", fgColor="F1F3F6")
CODE_FILL = {"H": "F9DDDD", "W": "FDEFC8", "R": "E7EEF8", "SP": "D9ECE8"}
ST_FILL = {"Принято": "D9ECE8", "NCR": "F9DDDD", "В работе": "E7EEF8", "Н/П": "E6EAEF"}
THIN = Side(style="thin", color="D3D9E1")
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
WRAP = Alignment(wrap_text=True, vertical="top")
WHITE = Font(color="FFFFFF", bold=True)


def _code_fill(v):
    for k in ("H", "W", "SP", "R"):
        if k in (v or ""):
            return PatternFill("solid", fgColor=CODE_FILL[k])
    return None


def _head_row(ws, row, titles, widths=None):
    for col, t in enumerate(titles, 1):
        c = ws.cell(row=row, column=col, value=t)
        c.fill, c.font, c.alignment, c.border = HEAD, WHITE, Alignment(wrap_text=True, vertical="center"), BOX
    if widths:
        for col, w in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(col)].width = w


def build_itp_workbook(itp, data):
    from .itp import APPROVALS, GENERAL, INSPECTORS, LEGEND, PROJ_FIELDS, REVISIONS, STATUSES, counts

    wb = Workbook()
    # ---------------- Титул
    ws = wb.active
    ws.title = "Титул"
    p = data.get("proj", {})
    ws["A1"] = "ПЛАН КОНТРОЛЯ И ИСПЫТАНИЙ (ITP)  ·  INSPECTION & TEST PLAN"
    ws["A1"].font = Font(bold=True, size=14, color=BLUE)
    ws["A2"] = f"{p.get('equip') or itp.title or '—'}  ·  ITP № {p.get('itp') or itp.number}"
    ws["A2"].font = Font(bold=True)
    ws["A4"] = "1. Данные проекта  ·  Project data"
    ws["A4"].font = Font(bold=True, color=BLUE)
    r = 5
    for k, label in PROJ_FIELDS:
        ws.cell(row=r, column=1, value=label).font = Font(color="5B6876")
        ws.cell(row=r, column=2, value=p.get(k, "")).border = BOX
        r += 1
    r += 1
    ws.cell(row=r, column=1, value="2. Согласование ITP  ·  Approvals").font = Font(bold=True, color=BLUE)
    r += 1
    for col, t in enumerate(["Действие / Role", "ФИО / Name", "Подпись / Signature", "Дата / Date"], 1):
        c = ws.cell(row=r, column=col, value=t)
        c.fill, c.font, c.border = HEAD, WHITE, BOX
    for key, label in APPROVALS:
        r += 1
        a = data.get("appr", {}).get(key, {})
        for col, v in enumerate([label, a.get("n", ""), a.get("s", ""), a.get("d", "")], 1):
            ws.cell(row=r, column=col, value=v).border = BOX
    r += 2
    ws.cell(row=r, column=1, value="3. История ревизий  ·  Revision history").font = Font(bold=True, color=BLUE)
    r += 1
    for col, t in enumerate(["Rev.", "Описание / Description", "Дата / Date", "Подготовил / Prepared",
                             "Утвердил / Approved"], 1):
        c = ws.cell(row=r, column=col, value=t)
        c.fill, c.font, c.border = HEAD, WHITE, BOX
    for idx, rv in enumerate(REVISIONS):
        r += 1
        d = data.get("rev", {}).get(str(idx), {})
        for col, v in enumerate([rv, d.get("desc", ""), d.get("date", ""), d.get("p", ""), d.get("a", "")], 1):
            ws.cell(row=r, column=col, value=v).border = BOX
    r += 2
    ws.cell(row=r, column=1, value="4. Инспекторы сторон  ·  Assigned inspectors").font = Font(bold=True, color=BLUE)
    r += 1
    for col, t in enumerate(["Сторона / Party", "ФИО / Name", "Инициалы / Initials", "Должность, контакт"], 1):
        c = ws.cell(row=r, column=col, value=t)
        c.fill, c.font, c.border = HEAD, WHITE, BOX
    for idx, party in enumerate(INSPECTORS):
        r += 1
        a = data.get("insp", {}).get(str(idx), {})
        for col, v in enumerate([party, a.get("n", ""), a.get("in", ""), a.get("c", "")], 1):
            ws.cell(row=r, column=col, value=v).border = BOX
    r += 2
    ws.cell(row=r, column=1, value="5. Общие положения  ·  General information").font = Font(bold=True, color=BLUE)
    for n, t in enumerate(GENERAL, 1):
        r += 1
        ws.cell(row=r, column=1, value=f"{n}.  {t}").alignment = WRAP
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=5)
        ws.row_dimensions[r].height = 32
    for col, w in enumerate([44, 40, 22, 22, 22], 1):
        ws.column_dimensions[get_column_letter(col)].width = w

    # ---------------- ITP
    ws = wb.create_sheet("ITP")
    c = counts(data)
    ws["A1"] = f"ПЛАН КОНТРОЛЯ И ИСПЫТАНИЙ (ITP) № {p.get('itp') or itp.number}  ·  {p.get('equip') or itp.title or ''}"
    ws["A1"].font = Font(bold=True, size=13, color=BLUE)
    ws["A2"] = (f"Проект: {p.get('project', '')}   Заказ / PO: {p.get('po', '')}   TAG: {p.get('tag', '')}   "
                f"Поставщик: {p.get('supplier', '')}   Состояние на дату: {p.get('asof', '')}")
    ws["A3"] = (f"Выполнение: {c['pct']}%   Всего пунктов: {c['total']}   Принято: {c['ok']}   NCR: {c['ncr']}   "
                f"Не применимо: {c['na']}   Открытые H покупателя: {c['h']}   Открытые W покупателя: {c['w']}")
    ws["A5"], ws["F5"], ws["M5"] = "ТРЕБОВАНИЯ  ·  REQUIREMENTS", "ТОЧКИ КОНТРОЛЯ  ·  INSPECTION POINTS", \
        "ЗАПОЛНЯЕТ ИНСПЕКТОР  ·  EXECUTION RECORD"
    for a in ("A5", "F5", "M5"):
        ws[a].font = Font(bold=True, color=BLUE)
    heads = ["№", "Операция контроля\nActivity", "Норматив\nSpecification reference", "Критерий приёмки\nAcceptance criteria",
             "Отчётный документ\nVerifying record", "Поставщик\nSupplier", "Покупатель\nPurchaser", "3-я сторона\n3rd party",
             "Заказчик\nClient", "Ответственный\nResponsible", "Q-Docu", "Примечание\nRemarks", "Статус\nStatus",
             "Дата\nDate", "№ отчёта / документа\nReport No.", "Инициалы\nпоставщика", "Инициалы\nпокупателя",
             "Инициалы\n3-я ст. / заказчик", "№ NCR / комментарий\nNCR No. / comment"]
    _head_row(ws, 6, heads, [6, 34, 22, 22, 20, 10, 10, 10, 10, 14, 8, 24, 11, 11, 16, 10, 10, 10, 24])
    ws.row_dimensions[6].height = 44
    r = 6
    qrows = []
    for si, s in enumerate(data.get("sections", []), 1):
        r += 1
        ws.cell(row=r, column=1, value=str(si)).font = Font(bold=True)
        ws.cell(row=r, column=2, value=(s.get("title") or "").upper()).font = Font(bold=True, color=BLUE)
        for col in range(1, 20):
            ws.cell(row=r, column=col).fill = SEC
        for ii, it in enumerate(s.get("items", []), 1):
            if not (it.get("act") or "").strip():
                continue
            r += 1
            no = f"{si}.{ii}"
            st = it.get("st") or "Открыто"
            vals = [no, it.get("act"), it.get("spec"), it.get("acc"), it.get("rec"), it.get("sup"), it.get("pur"),
                    it.get("tp"), it.get("cl"), it.get("resp"), "Да" if it.get("q") else "", it.get("rem"), st,
                    it.get("date"), it.get("rep"), it.get("iS"), it.get("iP"), it.get("iT"), it.get("cmt")]
            for col, v in enumerate(vals, 1):
                cell = ws.cell(row=r, column=col, value=v or "")
                cell.alignment, cell.border = WRAP, BOX
                if 6 <= col <= 9:
                    f = _code_fill(v)
                    cell.alignment = Alignment(horizontal="center", vertical="top")
                    cell.font = Font(bold=True)
                    if f:
                        cell.fill = f
                elif col >= 13:
                    cell.fill = INSP
            if st in ST_FILL:
                ws.cell(row=r, column=13).fill = PatternFill("solid", fgColor=ST_FILL[st])
            if it.get("q"):
                qrows.append((no, it, st))
    ws.freeze_panes = "C7"
    ws.page_setup.orientation = "landscape"

    # ---------------- Q-Docu
    ws = wb.create_sheet("Q-Docu")
    ws["A1"] = "ИТОГОВАЯ ДОКУМЕНТАЦИЯ ПО КАЧЕСТВУ (Q-Docu)  ·  чек-лист комплекта"
    ws["A1"].font = Font(bold=True, size=13, color=BLUE)
    got = sum(1 for no, it, _ in qrows if data.get("q", {}).get(it["id"], {}).get("rcv") == "Получен")
    na = sum(1 for no, it, _ in qrows if data.get("q", {}).get(it["id"], {}).get("rcv") == "Н/П")
    ws["A2"] = f"Получено {got} из {len(qrows) - na}"
    _head_row(ws, 4, ["№ ITP", "Документ / Record", "Операция контроля", "Статус в ITP", "Получен?", "№ документа"],
              [8, 34, 40, 14, 14, 24])
    for i, (no, it, st) in enumerate(qrows, 5):
        q = data.get("q", {}).get(it["id"], {})
        for col, v in enumerate([no, it.get("rec"), it.get("act"), st, q.get("rcv") or "Ожидается", q.get("doc", "")], 1):
            cell = ws.cell(row=i, column=col, value=v or "")
            cell.alignment, cell.border = WRAP, BOX

    # ---------------- Легенда
    ws = wb.create_sheet("Легенда")
    ws["A1"] = "Коды точек контроля и статусы  ·  Legend"
    ws["A1"].font = Font(bold=True, size=13, color=BLUE)
    _head_row(ws, 3, ["Код", "Inspection point", "Точка контроля", "Что делать"], [8, 18, 22, 90])
    for i, (code, en, ru, text) in enumerate(LEGEND, 4):
        for col, v in enumerate([code, en, ru, text], 1):
            cell = ws.cell(row=i, column=col, value=v)
            cell.alignment, cell.border = WRAP, BOX
        f = _code_fill(code)
        if f:
            ws.cell(row=i, column=1).fill = f
    r = 4 + len(LEGEND) + 1
    _head_row(ws, r, ["Статус", "Status", "", ""])
    for i, (ru, en) in enumerate(STATUSES, r + 1):
        ws.cell(row=i, column=1, value=ru).border = BOX
        ws.cell(row=i, column=2, value=en).border = BOX
    return wb
