"""Журнал WPS по образцу «List of used WPS's» (files/Pic/26114.01 List of used WPS's.xls, 24.11.2026).

* read_wps(raw, filename) — разбор Excel (.xls — xlrd, .xlsx — openpyxl): шапка (Serial #, Order number, DWG,
  наименование, Designer, Welding coordinator, Customer), строки швов, низ (Quality inspector name, Date of acceptance).
  Колонки ищутся по словам в заголовке (английский образец или русские названия), а не по месту — файл может быть
  чуть другим.
* build_wps(head, welds) — НОВЫЙ файл .xlsx с раскладкой образца (образец в files/ не трогаем).
"""
import io
from datetime import date, datetime

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, Side

# (поле WpsWeld, заголовок образца, слова для поиска заголовка в загружаемом файле)
WELD_COLS = [
    ("weld_no", "weld number", ("weld number", "weld no", "weld nr", "№ шва", "номер шва")),
    ("wps_no", "WPS №", ("wps",)),
    ("thickness", "Material thickness", ("thickness", "толщин")),
    ("diameter", "Outside diameter", ("diameter", "диаметр")),
    ("stamp", "Welder stamp", ("stamp", "клейм")),
    ("heat_no", "Heat number of welding material", ("heat", "плавк")),
    ("weld_date", "Date of welding", ("date of welding", "дата свар", "date")),
    ("info", "Additional Information", ("additional", "vt ", "vt1", "vt-", "примеч", "доп. информ")),
]
WELD_FIELDS = [f for f, _, _ in WELD_COLS]
VT_TITLE = "VT 100%  EN 5817 C"

# шапка: (поле WpsJournal, подпись образца, слова для поиска подписи)
HEAD_LABELS = [
    ("serial", "Serial #", ("serial",)),
    ("designer", "Designer", ("designer", "конструктор")),
    ("coordinator", "Welding coordinator", ("welding coordinator", "coordinator", "координатор")),
    ("order_no", "Order number", ("order number", "order no", "№ заказа", "номер заказа")),
    ("dwg", "DWG", ("dwg", "drawing", "чертёж", "чертеж")),
    ("customer", "Customer", ("customer", "client", "заказчик")),
]
FOOT_LABELS = [
    ("inspector", "Quality inspector name", ("quality inspector", "контролёр", "контролер")),
    ("accepted", " Date of acceptance of the construction", ("date of acceptance", "дата приёмки", "дата приемки")),
]
HEAD_FIELDS = ["serial", "order_no", "dwg", "title", "designer", "coordinator", "customer", "inspector", "accepted"]


class WpsReadError(ValueError):
    pass


def _text(v) -> str:
    if v is None:
        return ""
    if isinstance(v, (datetime, date)):
        return v.strftime("%d.%m.%Y")
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return " ".join(str(v).split())


def _grids(raw: bytes, filename: str) -> list:
    """Все листы файла как таблицы строк."""
    if (filename or "").lower().endswith(".xls"):
        import xlrd

        try:
            book = xlrd.open_workbook(file_contents=raw)
        except Exception as exc:  # noqa: BLE001
            raise WpsReadError("Файл не читается как Excel (.xls).") from exc
        out = []
        for sh in book.sheets():
            rows = []
            for r in range(sh.nrows):
                row = []
                for c in range(sh.ncols):
                    cell = sh.cell(r, c)
                    if cell.ctype == xlrd.XL_CELL_DATE:
                        try:
                            row.append(xlrd.xldate.xldate_as_datetime(cell.value, book.datemode).strftime("%d.%m.%Y"))
                        except Exception:  # noqa: BLE001
                            row.append(_text(cell.value))
                    else:
                        row.append(_text(cell.value))
                rows.append(row)
            out.append(rows)
        return out
    try:
        wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001
        raise WpsReadError("Файл не читается как Excel (.xlsx или .xls).") from exc
    try:
        return [[[_text(v) for v in r] for r in ws.iter_rows(values_only=True)] for ws in wb.worksheets]
    finally:
        wb.close()


def _match(text: str, words) -> bool:
    t = text.lower()
    return any(w in t for w in words)


def _col_map(row) -> dict:
    """{поле: номер колонки} по строке заголовков."""
    found = {}
    for i, cell in enumerate(row):
        if not cell:
            continue
        for field, _, words in WELD_COLS:
            if field not in found and _match(cell, words):
                found[field] = i
                break
    return found


def _is_label(cell: str) -> bool:
    return any(_match(cell, w) for _, _, w in HEAD_LABELS + FOOT_LABELS)


def _right_value(row, i) -> str:
    """Первое заполненное значение правее подписи (не другая подпись)."""
    for v in row[i + 1:]:
        if v and not _is_label(v):
            return v
        if v:
            return ""
    return ""


def read_wps(raw: bytes, filename: str) -> dict:
    """→ {"head": {поле: значение}, "welds": [{поле: значение}]}. Пустые значения шапки не возвращаются."""
    for rows in _grids(raw, filename):
        hi = next((i for i, r in enumerate(rows[:40]) if len(_col_map(r)) >= 3), None)
        if hi is None:  # не по образцу: строка заголовков с «WPS»; незнакомые колонки — в «доп. информацию»
            hi = next((i for i, r in enumerate(rows[:40]) if "wps_no" in _col_map(r)
                       and sum(1 for c in r if c) >= 2), None)
        if hi is None:
            continue
        cols = _col_map(rows[hi])
        extra = [(i, c) for i, c in enumerate(rows[hi]) if c and i not in cols.values()]
        head = {}
        dwg_row = None
        for ri, r in enumerate(rows[:hi]):
            for ci, cell in enumerate(r):
                for field, _, words in HEAD_LABELS:
                    if cell and field not in head and _match(cell, words):
                        v = _right_value(r, ci)
                        if v:
                            head[field] = v.strip()
                        if field == "dwg":
                            dwg_row = ri
                        break
        if dwg_row is not None and dwg_row + 1 < hi:  # строка под DWG — наименование изделия (как в образце)
            t = next((v for v in rows[dwg_row + 1] if v and not _is_label(v)), "")
            if t:
                head["title"] = t
        welds = []
        for r in rows[hi + 1:]:
            line = " ".join(v for v in r if v)
            if any(_match(line, w) for _, _, w in FOOT_LABELS):
                for ci, cell in enumerate(r):
                    for field, _, words in FOOT_LABELS:
                        if cell and _match(cell, words):
                            v = _right_value(r, ci)
                            if v:
                                head[field] = v
                continue
            w = {f: (r[i] if i < len(r) else "") for f, i in cols.items()}
            more = "; ".join(f"{c}: {r[i]}" for i, c in extra if i < len(r) and r[i])
            if more:
                w["info"] = "; ".join(x for x in (w.get("info"), more) if x)
            if not any(w.values()):
                continue
            if not w.get("weld_no") and not w.get("wps_no") and not any(
                    w.get(f) for f in ("thickness", "diameter", "stamp", "heat_no", "weld_date")):
                if not welds:  # продолжение заголовка («Additional Information» под «VT 100%»)
                    continue
            welds.append({f: (w.get(f) or "")[:200] for f in WELD_FIELDS})
        return {"head": head, "welds": welds[:2000]}
    raise WpsReadError("В файле не найдена таблица журнала WPS (заголовки: weld number, WPS №, Material thickness…).")


# ---------------------------------------------------------------- выгрузка по образцу

def build_wps(head: dict, welds: list, min_rows: int = 15) -> bytes:
    """Новый .xlsx с раскладкой образца: шапка A1:I6, заголовок таблицы 7–11, строки швов, низ — ОТК."""
    wb = Workbook()
    ws = wb.active
    ws.title = "WJ"
    thin = Side(style="thin")
    box = Border(left=thin, right=thin, top=thin, bottom=thin)
    center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    left = Alignment(horizontal="left", vertical="center", wrap_text=True)
    for col, width in zip("ABCDEFGHI", (10, 22, 14, 12, 12, 18, 13, 14, 14)):
        ws.column_dimensions[col].width = width

    def put(rng, value, bold=False, align=center, size=10):
        first = rng.split(":")[0]
        if ":" in rng:
            ws.merge_cells(rng)
        c = ws[first]
        c.value = value
        c.font = Font(bold=bold, size=size)
        c.alignment = align
        for row in ws[rng] if ":" in rng else [[c]]:
            for x in row:
                x.border = box

    g = lambda k: head.get(k) or ""  # noqa: E731
    put("A1:I1", "List of used WPS's", bold=True, size=14)
    put("A2:B3", "Serial #", bold=True, align=left)
    put("C2:F3", g("serial"))
    put("G2:G3", "Designer", bold=True, align=left)
    put("H2:I3", g("designer"))
    put("A4:B4", "Order number", bold=True, align=left)
    put("C4:F4", g("order_no"))
    put("G4:H5", "Welding coordinator", bold=True, align=left)
    put("I4:I5", g("coordinator"))
    put("A5:B5", "DWG", bold=True, align=left)
    put("C5:F5", g("dwg"))
    put("A6:B6", "")
    put("C6:F6", g("title"), bold=True)
    put("G6", "Customer", bold=True, align=left)
    put("H6:I6", g("customer"))
    for col, (_, title, _) in zip("ABCDEFG", WELD_COLS[:7]):
        put(f"{col}7:{col}11", title, bold=True)
    put("H7:I7", VT_TITLE, bold=True)
    put("H8:I11", "Additional Information", bold=True)
    r = 12
    for w in list(welds) + [{}] * max(0, min_rows - len(welds)):
        for col, f in zip("ABCDEFG", WELD_FIELDS[:7]):
            put(f"{col}{r}", w.get(f, "") if isinstance(w, dict) else getattr(w, f, ""))
        put(f"H{r}:I{r}", w.get("info", "") if isinstance(w, dict) else getattr(w, "info", ""))
        r += 1
    r += 1
    put(f"A{r}:D{r}", "Quality inspector name", bold=True, align=left)
    put(f"E{r}:I{r}", g("inspector"))
    put(f"A{r + 1}:D{r + 1}", " Date of acceptance of the construction", bold=True, align=left)
    put(f"E{r + 1}:I{r + 1}", g("accepted"))
    ws.print_title_rows = "7:11"
    ws.page_setup.orientation = "portrait"
    ws.page_setup.fitToWidth = 1
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
