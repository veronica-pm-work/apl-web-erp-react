"""Общие функции разбора Excel и выборка деталей для приёмки с кооперации.

Сам разбор трёх форматов («Маршрут по операциям», «Контроль производства», «Маршрут по компонентам»)
находится в production_import.py. Здесь — нормализация, шапка и parse_workbook(): детали, у которых
в маршруте есть работа ВК (is_vk_code: ВК, ВК(…), ОТК(ВК); не ВКО и не простой ОТК).
"""
import re
from dataclasses import dataclass, field


class ExcelFormatError(Exception):
    """Файл не подходит по структуре; текст сообщения показывается пользователю."""


# Латинские «двойники» кириллических букв (ОТК, набранное латиницей, тоже считается ОТК)
_LATIN_TO_CYR = str.maketrans("ABCEHKMOPTXY", "АВСЕНКМОРТХУ")


def norm(value) -> str:
    """Регистр, пробелы, точки, дефисы, ё/е и латинские двойники -> единый вид."""
    if value is None:
        return ""
    s = str(value).upper().replace("Ё", "Е").translate(_LATIN_TO_CYR)
    return re.sub(r"[\s. _\-]+", "", s)


# Операции входного контроля ОТК / ОТК(ВК)
QC_CODES = ("ОТК", "ОТК(ВК)")
QC_NORM = {norm(c) for c in QC_CODES}
OTK = norm("ОТК")  # оставлено для совместимости
VKO = norm("ВКО")  # входной контроль МАТЕРИАЛА — не деталь кооперации (решение владельца 24.11.2026)


def external_codes() -> set:
    """Коды работ, которые IT отметил «выполняет подрядчик» (op_config.external: ОК, ГЦ, ХЦ, ТО, Д…). Кэш на запрос."""
    from flask import has_app_context, has_request_context, request

    if not has_app_context():
        return set()

    def load():
        try:
            from .models import OpConfig

            return {c.code for c in OpConfig.query.filter_by(external=True)}
        except Exception:  # noqa: BLE001 — таблицы ещё нет (до create_all)
            return set()

    if not has_request_context():
        return load()
    if "_apl_external" not in request.__dict__:
        request.__dict__["_apl_external"] = load()
    return request.__dict__["_apl_external"]


def is_vk_code(code) -> bool:
    """Работа цепочки деталей ВК (решение владельца 24.11.2026): в коде есть «ВК» (ВК, ВК(…), ОТК(ВК)), кроме ВКО,
    или работу выполняет подрядчик (галочка IT «выполняет подрядчик» в «Операциях и отделах»: ОК, ГЦ, ХЦ, ТО, Д…).
    Простой ОТК — габаритный контроль ОТК (журнал QSP), не деталь ВК. Деталь, у которой в маршруте есть хотя бы одна
    такая работа, идёт в приёмку с кооперации."""
    c = norm(code)
    return ("ВК" in c and c != VKO) or c in external_codes()

# Подписи в шапке выгрузок (длинные раньше коротких: «Заказ партнера» раньше «Заказ»)
HEADER_LABELS = ("Заказ партнера", "Дата отгрузки", "Дата выпуска", "Наименование", "Количество",
                 "Партнер", "Партия", "Проект", "Заказ", "Код", "Вес")
_LABEL_RE = re.compile(r"(?:^|\s)(" + "|".join(re.escape(x) for x in HEADER_LABELS) + r"):")


@dataclass
class ParsedPart:
    drawing: str
    qty: float
    material: str = ""


@dataclass
class ParseResult:
    parts: list = field(default_factory=list)       # list[ParsedPart]
    warnings: list = field(default_factory=list)    # list[str]
    parts_total: int = 0                            # всего деталей / позиций в файле
    sheet: str = ""
    header_row: int = 0                             # номер строки заголовка (с 1)
    project_hint: str = ""                          # «Проект: 26100/01» из шапки, если есть
    fmt: str = ""                                   # "route" | "control" | "components"
    header: dict = field(default_factory=dict)      # шапка: подпись -> значение
    operations: list = field(default_factory=list)  # [[код, позиций], ...]


def _to_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


def _to_number(value):
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).replace(" ", "").replace(" ", "").replace(",", "."))
    except ValueError:
        return None


def parse_header_lines(rows) -> dict:
    """Шапка: в одной ячейке может быть несколько «Подпись: значение»."""
    header = {}
    for row in rows:
        text = _to_text(row[0] if row else None)
        marks = list(_LABEL_RE.finditer(text))
        if not marks or marks[0].start() > 0:  # строка должна начинаться с подписи
            continue
        for i, m in enumerate(marks):
            end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
            header.setdefault(m.group(1), text[m.end():end].strip())
    return header


def parse_workbook(stream) -> ParseResult:
    """Читает .xlsx любого из трёх форматов и возвращает детали с работой ВК (is_vk_code)."""
    from .production_import import parse_production

    d = parse_production(stream)
    return ParseResult(
        parts=[ParsedPart(p["drawing"], p["qty"], p.get("material", "")) for p in d.parts], warnings=d.warnings,
        parts_total=d.parts_total, sheet=d.sheet, header_row=d.header_row, project_hint=d.project_hint,
        fmt=d.fmt, header=d.header, operations=d.operations,
    )
