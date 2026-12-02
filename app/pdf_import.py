"""Загрузка проекта из PDF «Traceability List» (ведомость прослеживаемости) в ту же структуру, что и Excel:
изделие -> позиции -> операции (production_import.ProductionData).

Устройство файла (образец: files/26121-02  Tracebility List.pdf):
* шапка: Order № (= номер проекта, например 26121/02), Customer, Product, Drawing №, Quantity, Delivery Date,
  Contract №, Designer, Production Engineer, Welding Engineer, Foreman;
* таблица: № | DRAWING № | POS. | NAME | TYPE/STANDARD | GRADE | S | L | B | кол-во | ROUTE (операции по порядку) |
  REMARKS | CHANGED | USED | HEAT №; на следующих страницах таблица продолжается без шапки.
* строка сборки (TYPE = ASSEMBLY): DRAWING № — чертёж самой сборки; строка детали: DRAWING № — чертёж, на котором
  деталь стоит под номером POS. Поэтому код детали = «<чертёж> поз.<POS>», код сборки = её чертёж.
* первая строка с чертежом изделия из шапки — само изделие (как «Nr уровня» 0 в Excel), позицией не считается.

Таблица читается pdfplumber по линиям сетки. Некоторые PDF (как образец) pdfminer не открывает — тогда файл
сначала пересохраняется через pdfium.
"""
import io

from .excel_import import ExcelFormatError, _to_number, norm
from .production_import import ProductionData, _Builder, fix_route, notes_warning

FMT = "trace"
LABEL = "Traceability List (PDF)"

# подпись в шапке PDF -> подпись шапки Excel (Product.HEADER_FIELDS) или служебный ключ
HEADER_MAP = {
    "Order №": "Проект", "Customer": "Партнер", "Product": "Наименование", "Drawing №": "Код",
    "Quantity": "Количество", "Delivery Date": "Дата отгрузки", "Contract №": "Заказ партнера",
    "Serial №": "Серийный №", "Designer": "Конструктор", "Production Engineer": "Технолог",
    "Welding Engineer": "Инженер-сварщик", "Foreman": "Мастер",
}
_HEADER_NORM = {norm(k): v for k, v in HEADER_MAP.items()}
EMPTY = {"", "-", "—"}


def _clean(v) -> str:
    return " ".join(str(v or "").split())


def _value(v) -> str:
    v = _clean(v)
    return "" if v in EMPTY else v


def _open(raw: bytes):
    import pdfplumber

    try:
        pdf = pdfplumber.open(io.BytesIO(raw))
        _ = pdf.pages  # pdfminer читает структуру при первом обращении
        return pdf
    except Exception:  # noqa: BLE001 — неудачная структура файла: пересохраняем через pdfium и пробуем снова
        import pypdfium2 as pdfium

        buf = io.BytesIO()
        pdfium.PdfDocument(raw).save(buf)
        buf.seek(0)
        return pdfplumber.open(buf)


def _tables(raw: bytes) -> list:
    """[(номер страницы, строки таблицы)] — все таблицы со всех страниц."""
    try:
        pdf = _open(raw)
    except Exception as exc:  # noqa: BLE001
        raise ExcelFormatError("Не удалось открыть PDF. Убедитесь, что это не скан и файл не повреждён.") from exc
    with pdf:
        result = []
        for i, page in enumerate(pdf.pages, 1):
            for t in page.extract_tables():
                if t and len(t[0]) >= 10:
                    result.append((i, [[_clean(c) for c in row] for row in t]))
        return result


def _parse_header(rows) -> dict:
    """Пары «подпись — значение» в строках шапки: значение — следующая непустая ячейка, если она не подпись."""
    header = {}
    for row in rows:
        cells = [c for c in row if c]
        for i, c in enumerate(cells):
            key = _HEADER_NORM.get(norm(c))
            if key is None:
                continue
            nxt = cells[i + 1] if i + 1 < len(cells) else ""
            header[key] = "" if norm(nxt) in _HEADER_NORM else _value(nxt)
    return header


def _columns(head, sub) -> dict:
    """Номера колонок по заголовку таблицы (две строки: верхняя и NAME/TYPE/GRADE/S/L/B)."""
    top = [norm(c) for c in head]
    low = [norm(c) for c in sub]

    def idx(names, label):
        return names.index(norm(label)) if norm(label) in names else None

    c = {"num": idx(top, "№"), "drawing": idx(top, "DRAWING №"), "name": idx(low, "NAME"),
         "type": idx(low, "TYPE/STANDARD"), "grade": idx(low, "GRADE"), "s": idx(low, "S"), "l": idx(low, "L"),
         "b": idx(low, "B"), "route": idx(top, "ROUTE"), "remarks": idx(top, "REMARKS"),
         "changed": idx(top, "CHANGED"), "heat": idx(top, "HEAT №")}
    missing = [k for k in ("drawing", "route", "remarks") if c[k] is None]
    if missing:
        raise ExcelFormatError("PDF не похож на «Traceability List»: в таблице не найдены колонки "
                               "«DRAWING №», «ROUTE», «REMARKS».")
    c["pos"] = c["drawing"] + 1  # «POS.» напечатано вертикально — берём колонку сразу за чертежом
    # количество — колонка без подписи между размерами (B) и маршрутом (ROUTE)
    c["qty"] = c["route"] - 1 if c["b"] is None or c["route"] - 1 > c["b"] else None
    return c


def _blank(s, l, b) -> str:
    """Заготовка в виде, который понимает «Лазерная резка»: 979.8*974.3, Ø70, L=827.8."""
    l, b = l.replace(",", "."), b.replace(",", ".")
    if l and b:
        return f"{l}*{b}"
    if l:
        return l if l.startswith(("Ø", "ø")) else f"L={l}"
    return ""


def parse_traceability_pdf(raw: bytes) -> ProductionData:
    tables = _tables(raw)
    if not tables:
        raise ExcelFormatError("В PDF не найдена таблица. Нужен «Traceability List» с сеткой таблицы "
                               "(скан или картинка не подходит).")
    page, rows = tables[0]
    # «Drawing №» есть и в шапке — заголовок таблицы тот, где рядом стоит «ROUTE»
    want = {norm("DRAWING №"), norm("ROUTE")}
    h = next((i for i, r in enumerate(rows) if want <= {norm(c) for c in r}), None)
    if h is None or h + 1 >= len(rows):
        raise ExcelFormatError("PDF не похож на «Traceability List»: не найден заголовок таблицы «DRAWING №».")
    cols = _columns(rows[h], rows[h + 1])
    width = len(rows[h])

    data = ProductionData(fmt=FMT, sheet=f"стр. {page}", header_row=h + 1)
    head = _parse_header(rows[:h])
    if not head.get("Проект") and rows and rows[0] and rows[0][0]:
        head["Проект"] = rows[0][0]  # номер в левом верхнем углу
    data.technologist = head.pop("Конструктор", "")  # имя из файла, пока технолог не выберет конструктора
    data.header = head

    body = rows[h + 2:]
    for p, more in tables[1:]:
        # последняя страница бывает без крайней колонки («CHANGED») — колонки слева совпадают
        if width - 1 <= len(more[0]) <= width:
            body += more
        else:
            data.warnings.append(f"Таблица на странице {p} другой ширины — пропущена, проверьте позиции вручную.")

    b = _Builder(data)
    notes = {}
    product_code = norm(head.get("Код", ""))

    def cell(row, key):
        i = cols.get(key)
        return row[i] if i is not None and i < len(row) else ""

    for row in body:
        num, drawing = cell(row, "num"), cell(row, "drawing")
        if not drawing or not num.isdigit():
            continue
        pos = _value(cell(row, "pos"))
        is_asm = norm(cell(row, "type")) == norm("ASSEMBLY")
        has_route = any(row[i] for i in range(cols["route"], min(cols["remarks"], len(row))))
        if not pos and norm(drawing) == product_code and not has_route:
            continue  # строка самого изделия без маршрута (оно описано шапкой); главная сборка с маршрутом — позиция
        code = drawing if is_asm or not pos else f"{drawing} поз.{pos}"
        qty = _to_number(cell(row, "qty").replace(",", ".")) if cols["qty"] is not None else None
        material = "" if is_asm else _clean(f"{cell(row, 'type')} {cell(row, 'grade')}")
        comp, _ = b.component(
            num, code[:120], name=cell(row, "name"), material=material, qty=qty,
            blank=_blank(cell(row, "s"), cell(row, "l"), cell(row, "b")),
            mat_note=_value(cell(row, "remarks")), note=_value(cell(row, "changed")),
            cert=_value(cell(row, "heat")), ctype="Сборка" if is_asm else "")
        seq = 0
        for i in range(cols["route"], cols["remarks"]):
            op_code = row[i] if i < len(row) else ""
            if op_code:
                seq += 1
                b.op(comp, op_code, seq=seq, qty_plan=qty)  # детали ВК — в b.finish() (vk_parts)
        fix_route(comp, is_asm, False, notes)  # «С СК» у сборки -> «СБО СК»
        if qty is None:
            data.warnings.append(f"Позиция {num} ({code}): не найдено количество.")
    data.warnings += notes_warning(notes)
    data.parts_total = len(data.components)
    b.finish()
    return data
