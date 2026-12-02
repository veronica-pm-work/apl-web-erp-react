"""Единый разбор трёх выгрузок учётной системы в одну структуру: изделие -> позиции -> операции.

Форматы (определяются по заголовкам таблицы, порядок проверки важен):
* «Контроль производства»  — деталь, под ней её операции (колонка «Nr» = порядок операции, план/факт/работник);
* «Маршрут по компонентам» — дерево (Nr уровня), операции по порядку в колонках «1», «2», «3» …;
* «Маршрут по операциям»   — операция, под ней её детали (порядка операций нет).
Шапка у всех одинаковая («Код: …», «Проект: …» и т.д.), внизу «Исполнитель: …».
Позиция определяется парой (Nr ком., код детали).
"""
import re
from dataclasses import dataclass, field
from datetime import date, datetime

from openpyxl import load_workbook

from .excel_import import ExcelFormatError, _to_number, _to_text, is_vk_code, norm, parse_header_lines

FMT_LABELS = {
    "control": "Контроль производства",
    "components": "Маршрут по компонентам",
    "route": "Маршрут по операциям",
    "trace": "Traceability List (PDF)",  # разбор — app/pdf_import.py
}
STOP = {norm("Всего"), norm("Исполнитель")}
HEADER_SCAN_ROWS = 60


def _spec(**cols):
    return {key: (label, norm(label)) for key, label in cols.items()}


FORMATS = [  # (формат, обязательные колонки, необязательные колонки)
    ("control",
     _spec(drawing="Код изд.", code="Код", qty_plan="Кол.план."),
     _spec(nr="Nr ком.", seq="Nr", name="Наименование изд.", qty_item="Кол.изд.", plan_date="Дата план",
           qty_fact="Кол.факт", worker="Работник", note="Примечание")),
    ("components",
     _spec(nr="Nr ком.", code="Код", level="Nr уровня", qty="Количество"),
     _spec(name="Наименование", material="Наименование мат.", blank="Заготовка", weight="Вес",
           mat_note="Примечание мат.", note="Примечание", serials="Серийные номера", cert="Сертификат",
           ctype="Тип")),
    ("route",
     _spec(code="Код", nr="Nr ком.", drawing="Код изд.", qty="Кол.изд."),
     _spec(name="Наименование изд.", material="Наименование мат.", blank="Заготовка мат.",
           mat_note="Примечание мат.")),
]

# Поля позиции, которые переносятся в базу
COMPONENT_FIELDS = ("name", "level", "material", "blank", "qty", "weight", "mat_note", "note", "serials",
                    "cert", "ctype")


@dataclass
class ProductionData:
    fmt: str = ""
    sheet: str = ""
    header_row: int = 0
    header: dict = field(default_factory=dict)
    technologist: str = ""
    components: list = field(default_factory=list)   # [{nr, code, name, ..., ops: [{seq, code, qty_plan, ...}]}]
    operations: list = field(default_factory=list)   # [[код как в файле, позиций], ...]
    parts: list = field(default_factory=list)        # детали ВК для приёмки: [{drawing, material, qty}]
    parts_total: int = 0
    warnings: list = field(default_factory=list)

    @property
    def project_hint(self) -> str:
        return (self.header.get("Проект") or "").split(" ")[0].strip()

    def to_dict(self) -> dict:
        return {
            "fmt": self.fmt, "fmt_label": FMT_LABELS.get(self.fmt, self.fmt), "sheet": self.sheet,
            "header_row": self.header_row, "header": self.header, "technologist": self.technologist,
            "components": self.components, "operations": self.operations, "parts": self.parts,
            "parts_total": self.parts_total, "warnings": self.warnings, "project_hint": self.project_hint,
        }


def _cell(row, idx):
    return row[idx] if idx is not None and idx < len(row) else None


def _text(row, idx) -> str:
    v = _cell(row, idx)
    if isinstance(v, (datetime, date)):
        return v.strftime("%d.%m.%Y")
    return _to_text(v)


def _num(row, idx):
    return _to_number(_cell(row, idx))


def _int(row, idx):
    n = _num(row, idx)
    return int(n) if n is not None and float(n).is_integer() else None


def _find_header(rows, required, optional):
    best = (0, None, {})
    for r_idx, row in enumerate(rows[:HEADER_SCAN_ROWS]):
        names = [norm(v) for v in row]
        cols = {key: names.index(wanted) for key, (_, wanted) in {**required, **optional}.items() if wanted in names}
        hits = sum(1 for k in required if k in cols)
        if hits == len(required):
            return r_idx, cols
        if hits > best[0]:
            best = (hits, r_idx, cols)
    return None, best


class _Builder:
    """Собирает позиции; одна позиция = (Nr ком., код детали)."""

    def __init__(self, data: ProductionData):
        self.data = data
        self.by_key = {}

    def component(self, nr, code, **fields):
        key = (nr, code)
        comp = self.by_key.get(key)
        if comp is None:
            comp = {"nr": nr, "code": code, "ops": [], **{f: None for f in COMPONENT_FIELDS}}
            self.by_key[key] = comp
            self.data.components.append(comp)
        for f, v in fields.items():
            if v not in (None, "") and comp.get(f) in (None, ""):
                comp[f] = v
        return comp, key

    def op(self, comp, code, seq=None, qty_plan=None, qty_fact=None, worker="", plan_date=""):
        comp["ops"].append({"seq": seq, "code": code, "qty_plan": qty_plan, "qty_fact": qty_fact,
                            "worker": worker, "plan_date": plan_date})

    def vk_parts(self):
        """Детали ВК (решение владельца 24.11.2026): позиция, у которой в маршруте есть ХОТЯ БЫ ОДНА работа ВК
        (is_vk_code), — одна деталь, сколько бы таких работ у неё ни было (ВК(ЛР) + ОТК(ВК) — одна строка). Позиции с
        одинаковыми чертежом и материалом складываются; тот же чертёж с другим материалом — отдельная деталь."""
        d = self.data
        groups = {}  # (чертёж, материал) -> [кол-во, позиций]
        for comp in d.components:
            vk_ops = [op for op in comp["ops"] if is_vk_code(op["code"])]
            if not vk_ops:
                continue
            key = (comp["code"], " ".join((comp.get("material") or "").split()))
            entry = groups.setdefault(key, [0.0, 0])
            # количество позиции — один раз (ВК(ЛР) + ОТК(ВК) не удваивают): по каждой работе ВК — сумма её строк
            # (позиция могла повториться в файле), берётся наибольшая; нет количества в строках работ — кол-во позиции
            by_code = {}
            for op in vk_ops:
                k = norm(op["code"])
                by_code[k] = by_code.get(k, 0.0) + (op["qty_plan"] or 0.0)
            entry[0] += max(by_code.values()) or comp.get("qty") or 0.0
            entry[1] += 1
        mats = {}
        for (drawing, material), (qty, n) in groups.items():
            d.parts.append({"drawing": drawing, "material": material, "qty": qty})
            mats.setdefault(drawing, []).append(material or "—")
            if n > 1:
                d.warnings.append(f"Деталь ВК {drawing}{' (' + material + ')' if material else ''} встречается в {n} "
                                  f"позициях — количества сложены ({qty:g}).")
        for drawing, ms in mats.items():
            if len(ms) > 1:
                d.warnings.append(f"Деталь ВК {drawing}: разные материалы ({', '.join(ms)}) — в приёмке с кооперации "
                                  "это отдельные строки.")

    def finish(self, op_order=None):
        d = self.data
        self.vk_parts()
        counts, raw = {}, {}
        for comp in d.components:
            for op in comp["ops"]:
                k = norm(op["code"])
                raw.setdefault(k, op["code"])
                counts[k] = counts.get(k, 0) + 1
        order = [norm(c) for c in op_order] if op_order else list(raw)
        d.operations = [[raw[k], counts[k]] for k in dict.fromkeys(order) if k in counts]


def parse_production(stream) -> ProductionData:
    wb = load_workbook(stream, read_only=True, data_only=True)
    problems = []
    try:
        for ws in wb.worksheets:
            try:
                ws.reset_dimensions()
            except Exception:
                pass
            rows = list(ws.iter_rows(values_only=True))
            tried = {}
            for fmt, required, optional in FORMATS:
                h_idx, found = _find_header(rows, required, optional)
                if h_idx is not None:
                    data = ProductionData(fmt=fmt, sheet=ws.title, header_row=h_idx + 1)
                    data.header = parse_header_lines(rows[:h_idx])
                    for row in rows[h_idx + 1:]:
                        if norm(_to_text(_cell(row, 0))) == norm("Исполнитель"):
                            data.technologist = _text(row, 1)
                    PARSERS[fmt](data, rows, h_idx, found)
                    if not data.project_hint:  # старый «Контроль производства»: «Проект: 26100/01» без других подписей
                        for row in rows[:h_idx]:
                            m = re.match(r"\s*Проект:\s*(\S+)", _to_text(_cell(row, 0)))
                            if m:
                                data.header["Проект"] = m.group(1)
                                break
                    return data
                tried[fmt] = found
            problems.append((ws.title, tried, rows))
    finally:
        wb.close()

    title, tried, rows = problems[0] if problems else ("", {f: (0, None, {}) for f, _, _ in FORMATS}, [])
    parts = []
    for fmt, required, _ in FORMATS:
        miss = [label for k, (label, _) in required.items() if k not in tried[fmt][2]]
        parts.append(f"для «{FMT_LABELS[fmt]}» — " + ", ".join(f"«{m}»" for m in miss))
    best = max(tried.values(), key=lambda b: b[0])
    row = rows[best[1]] if best[1] is not None else ()
    seen = ", ".join(f"«{_to_text(v)}»" for v in row if _to_text(v)) or "нет"
    raise ExcelFormatError(
        "Файл не похож ни на «Маршрут по операциям», ни на «Контроль производства», ни на «Маршрут по компонентам». "
        "Не найдены колонки: " + "; ".join(parts) + f". Заголовки, которые удалось прочитать (лист «{title}»): {seen}."
    )


def _parse_control(data, rows, h_idx, c):
    """Деталь, под ней её операции."""
    b = _Builder(data)
    current = None
    fallback, no_qty = [], []

    for row in rows[h_idx + 1:]:
        if norm(_to_text(_cell(row, 0))) in STOP:
            break
        drawing, code = _text(row, c["drawing"]), _text(row, c["code"])
        if drawing and norm(drawing) != norm("Код изд."):
            data.parts_total += 1
            qty = _num(row, c["qty_plan"])
            if not qty:  # в строке детали «Кол.план» = 0 -> количество из «Кол.изд.»
                alt = _num(row, c.get("qty_item"))
                if alt:
                    qty = alt
                    fallback.append(drawing)
            if not qty:
                no_qty.append(drawing)
            nr = _text(row, c.get("nr"))
            if (nr, drawing) in b.by_key:
                data.warnings.append(f"Позиция {nr or '—'} / {drawing} повторяется в файле — количества сложены.")
                b.by_key[(nr, drawing)]["qty"] = (b.by_key[(nr, drawing)]["qty"] or 0) + (qty or 0)
            current, _ = b.component(nr, drawing, name=_text(row, c.get("name")), qty=qty,
                                     note=_text(row, c.get("note")))
            if code:
                b.op(current, code, seq=_int(row, c.get("seq")), qty_plan=qty)
        elif current is not None and code:
            b.op(current, code, seq=_int(row, c.get("seq")), qty_plan=_num(row, c["qty_plan"]),
                 qty_fact=_num(row, c.get("qty_fact")), worker=_text(row, c.get("worker")),
                 plan_date=_text(row, c.get("plan_date")))
    b.finish()
    qc = {p["drawing"] for p in data.parts}
    used = [d for d in fallback if d in qc]
    if used:
        data.warnings.append("У деталей " + ", ".join(used) + " в строке детали «Кол.план.» пусто или 0 — "
                             "количество взято из колонки «Кол.изд.».")
    bad = [d for d in no_qty if d in qc]
    if bad:
        data.warnings.append("Не удалось определить количество у деталей: " + ", ".join(bad) + " (указано 0).")


# «Тип» позиции в «Маршруте по компонентам» -> работа, если маршрут пуст: 01 Tooraine ja materjalid — покупное (ПК),
# 07 Postavka zakazchika — поставка заказчика (ПЗ)
IMPLIED_BY_TYPE = {"01": "ПК", "07": "ПЗ"}
CUT_CODES = {"ЛР", "ТЛ", "П", "Н", "ПЛА", "ПЛР", "АК", "АКА"}  # первая работа детали из заготовки


def fix_route(comp, is_assembly: bool, purchased_check: bool, notes: dict) -> None:
    """Опечатки маршрута технолога (одинаково для Excel и PDF):
    * сборка с маршрутом «С СК …» — первая С должна быть СБО;
    * (только Excel) покупная стандартная деталь без заготовки, маршрут начинается не с резки (например «Т»):
      в начало добавляется ПК — в PDF такие позиции записаны «ПК Т»."""
    ops = comp["ops"]
    codes = [norm(o["code"]) for o in ops]
    if is_assembly and len(codes) >= 2 and codes[0] == norm("С") and codes[1] == norm("СК"):
        ops[0]["code"] = "СБО"
        notes.setdefault("С → СБО у сборок", []).append(comp["nr"])
    if purchased_check and codes and not (comp.get("blank") or "").strip() and comp.get("material") \
            and codes[0] not in CUT_CODES and codes[0] not in (norm("ПК"), norm("ПЗ"), norm("СБО")):
        first = ops[0]["seq"]
        ops.insert(0, {"seq": (first - 1) if isinstance(first, int) else None, "code": "ПК",
                       "qty_plan": ops[0]["qty_plan"], "qty_fact": None, "worker": "", "plan_date": ""})
        notes.setdefault("покупная стандартная деталь — добавлена ПК", []).append(comp["nr"])


def notes_warning(notes: dict) -> list:
    return [f"Исправлено по правилам маршрута ({k}): поз. " + ", ".join(v) + "." for k, v in notes.items()]


# Коды работ учётной системы -> код справочника (сверено по PDF Traceability List того же проекта)
OP_ALIASES = {"01900002": "ДСЦ"}


def _parse_components(data, rows, h_idx, c):
    """Дерево компонентов; операции по порядку в колонках с заголовками 1, 2, 3 …"""
    b = _Builder(data)
    implied, notes = {}, {}
    op_cols = sorted((int(_to_text(v)), i) for i, v in enumerate(rows[h_idx]) if _to_text(v).isdigit())
    for row in rows[h_idx + 1:]:
        if norm(_to_text(_cell(row, 0))) in STOP:
            break
        code = _text(row, c["code"])
        if not code:
            continue
        level = _int(row, c["level"])
        if level == 0:  # строка самого изделия (оно описано шапкой)
            continue
        qty = _num(row, c["qty"])
        comp, _ = b.component(
            _text(row, c["nr"]), code, name=_text(row, c.get("name")), level=level,
            material=_text(row, c.get("material")), blank=_text(row, c.get("blank")), qty=qty,
            weight=_num(row, c.get("weight")), mat_note=_text(row, c.get("mat_note")), note=_text(row, c.get("note")),
            serials=_text(row, c.get("serials")), cert=_text(row, c.get("cert")), ctype=_text(row, c.get("ctype")))
        for seq, idx in op_cols:
            op_code = _text(row, idx)
            op_code = OP_ALIASES.get(op_code, op_code)
            if op_code:
                b.op(comp, op_code, seq=seq, qty_plan=qty)
        # В выгрузке учётной системы у покупных и поставки заказчика маршрута нет — работа по «Типу», как в PDF
        ctype = _text(row, c.get("ctype"))
        fix_route(comp, ctype.startswith("06"), not ctype.startswith("06"), notes)
        if not comp["ops"] and ctype[:2] in IMPLIED_BY_TYPE:
            b.op(comp, IMPLIED_BY_TYPE[ctype[:2]], seq=1, qty_plan=qty)
            implied[IMPLIED_BY_TYPE[ctype[:2]]] = implied.get(IMPLIED_BY_TYPE[ctype[:2]], 0) + 1
    if implied:
        data.warnings.append("В файле нет маршрута у покупных и поставки заказчика — работа добавлена по колонке "
                             "«Тип»: " + ", ".join(f"{k} — {n} поз." for k, n in implied.items()) + ".")
    data.warnings += notes_warning(notes)
    data.parts_total = len(data.components)
    b.finish()


def _parse_route(data, rows, h_idx, c):
    """Операция, под ней её детали; деталь может стоять в строке самой операции (например ТР)."""
    b = _Builder(data)
    op_order, current = [], None

    def take(row):
        drawing = _text(row, c["drawing"])
        if not drawing:
            return
        qty = _num(row, c["qty"])
        comp, _ = b.component(_text(row, c["nr"]), drawing, name=_text(row, c.get("name")), qty=qty,
                              material=_text(row, c.get("material")), blank=_text(row, c.get("blank")),
                              mat_note=_text(row, c.get("mat_note")))
        b.op(comp, current, qty_plan=qty)

    for row in rows[h_idx + 1:]:
        code = _text(row, c["code"])
        if code:
            if norm(code) in STOP:
                break
            current = code
            op_order.append(code)
            take(row)
        elif current is not None:
            take(row)
    data.parts_total = len(data.components)
    b.finish(op_order)


PARSERS = {"control": _parse_control, "components": _parse_components, "route": _parse_route}
