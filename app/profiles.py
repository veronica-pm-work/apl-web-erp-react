"""Профиль и пруток: что режет трубный лазер, а что — пила (кнопка «▦ Материал» на их ведомостях).

Правило владельца (22.11.2026): трубный лазер берёт трубы (круглые, квадратные, прямоугольные), уголок, швеллер,
балки UPE / IPE / UPA / HEA … — только если сечение помещается в зажим Ø220 мм; круглая труба — от Ø20 до Ø220.
Всё, что больше (или круглая труба меньше Ø20), и все прутки (круг, квадрат, полоса, шпилька) — на пилу.
Листы (Plate) сюда не входят — они у лазера и плазмы.
"""
import math
import re
from collections import OrderedDict

CHUCK = 220.0          # зажим трубного лазера, мм (окружность, в которую должно поместиться сечение)
ROUND_MIN = 20.0       # круглая труба меньше — на пилу

# ширина полки балок по высоте (EN 10365): {тип: {номер: (высота, ширина)}}
_IPE = {80: 46, 100: 55, 120: 64, 140: 73, 160: 82, 180: 91, 200: 100, 220: 110, 240: 120, 270: 135, 300: 150}
_UPE = {80: 50, 100: 55, 120: 60, 140: 65, 160: 70, 180: 75, 200: 80, 220: 85, 240: 90, 270: 95, 300: 100}
_UPN = {50: 38, 65: 42, 80: 45, 100: 50, 120: 55, 140: 60, 160: 65, 180: 70, 200: 75, 220: 80, 240: 85}
_UAP = {80: 45, 100: 50, 120: 55, 130: 55, 150: 65, 175: 70, 200: 75, 220: 80, 250: 80}
_HEA = {100: (96, 100), 120: (114, 120), 140: (133, 140), 160: (152, 160), 180: (171, 180), 200: (190, 200),
        220: (210, 220), 240: (230, 240)}
_HEB = {n: (n, n) for n in (100, 120, 140, 160, 180, 200, 220, 240)}
BEAMS = {"IPE": _IPE, "IPN": _IPE, "UPE": _UPE, "UPN": _UPN, "UPA": _UAP, "UAP": _UAP, "HEA": _HEA, "HEB": _HEB}

_NUM = r"(\d+(?:[.,]\d+)?)"
_DIMS = re.compile(_NUM + r"(?:\s*[*xх×]\s*" + _NUM + r")?(?:\s*[*xх×]\s*" + _NUM + r")?")

KIND_ORDER = ["Круглая труба", "Квадратная / прямоугольная труба", "Уголок", "Швеллер, балка", "Пруток",
              "Прочее"]


def _f(s):
    return float(s.replace(",", ".")) if s else None


def _dims(text):
    """Размеры сечения из текста без стандартов (EN10217-7 и т.п. убраны): «48.3*2» -> [48.3, 2.0]."""
    clean = re.sub(r"\b(EN|DIN|ISO|ASTM|AISI)\s?[\d.\-/]+\w*", " ", text, flags=re.I)
    m = _DIMS.search(clean)
    return [v for v in (_f(m.group(1)), _f(m.group(2)), _f(m.group(3))) if v is not None] if m else []


def classify(material: str):
    """«Round Pipe EN1.4301 (AISI 304) 48.3*2 EN10217-7» -> {kind, size, station ("tube"|"saw"), why, d}.
    None — лист (Plate) или пусто."""
    text = (material or "").strip()
    low = text.lower()
    if not text or re.match(r"\s*(plate|лист)", low):
        return None
    beam = re.search(r"\b(IPE|IPN|UPE|UPN|UPA|UAP|HEA|HEB)\W*(\d{2,3})", text, re.I)
    if re.search(r"\bangle\b|уголок", low):
        kind = "Уголок"
    elif beam or re.search(r"\bbeam\b|channel|швеллер|двутавр", low):
        kind = "Швеллер, балка"
    elif re.search(r"\bbar\b|\brod\b|stud|пруток|круг\b|шпильк|полоса", low):
        kind = "Пруток"
    elif re.search(r"round\s+(pipe|tube)|круглая\s+труба", low) or (
            re.search(r"\b(pipe|tube)\b|труба", low) and len(_dims(text)) == 2):
        kind = "Круглая труба"
    elif re.search(r"(square|rect\w*)\s+(pipe|tube)|\b(pipe|tube)\b|труба|профиль", low):
        kind = "Квадратная / прямоугольная труба"
    else:
        kind = "Прочее"

    d = None  # диаметр описанной окружности сечения, мм
    dims = _dims(text)
    if kind == "Круглая труба" and dims:
        d = dims[0]
    elif kind in ("Квадратная / прямоугольная труба", "Уголок") and len(dims) >= 2:
        d = math.hypot(dims[0], dims[1])
    elif kind == "Швеллер, балка":
        if beam:
            table = BEAMS[beam.group(1).upper()]
            hb = table.get(int(beam.group(2)))
            if isinstance(hb, tuple):
                d = math.hypot(*hb)
            elif hb:
                d = math.hypot(int(beam.group(2)), hb)
            else:
                d = float(beam.group(2))  # ширина полки неизвестна — по высоте
        elif len(dims) >= 2:
            d = math.hypot(dims[0], dims[1])

    if kind == "Пруток":
        station, why = "saw", "пруток"
    elif kind == "Прочее" or d is None:
        station, why = None, "размер не разобран"
    elif kind == "Круглая труба" and d < ROUND_MIN:
        station, why = "saw", f"Ø{d:g} меньше Ø{ROUND_MIN:g}"
    elif d > CHUCK:
        station, why = "saw", f"не входит в Ø{CHUCK:g}"
    else:
        station, why = "tube", ""
    return {"kind": kind, "station": station, "why": why, "d": d}


def station_materials(sid: str, project, codes=("ТЛ", "П")):
    """«▦ Материал» трубного лазера / пилы: разные профили и прутки части проекта, которые по правилу Ø220 идут на этот
    участок. Берутся позиции с работой ТЛ или П; позиция без разобранного размера остаётся у участка своей работы.
    Строка: тип, профиль (наименование без марки), марка, «по маршруту <код>» — если маршрутка ведёт на другой участок."""
    from .production import parse_material

    route_station = {"ТЛ": "tube", "П": "saw"}
    seen = OrderedDict()
    for pr in project.products:
        for comp in pr.components:
            own = [o.code for o in comp.ops if o.code in codes]
            if not own:
                continue
            c = classify(comp.material)
            if c is None:
                continue
            by_route = route_station[own[0]]
            station = c["station"] or by_route
            if station != sid:
                continue
            standard, grade, _ = parse_material(comp.material)
            key = (standard, grade)
            it = seen.get(key)
            if it is None:
                why = ""
                if not c["station"]:
                    why = c["why"]                       # размер не разобран — оставлено по маршрутке
                elif station == "saw" and c["kind"] != "Пруток":
                    why = c["why"]                       # профиль на пиле: почему не трубный лазер
                it = seen[key] = {"kind": c["kind"], "profile": standard, "grade": grade, "d": c["d"],
                                  "why": why, "route": set()}
            it["route"].add(own[0])
    out = list(seen.values())
    other = {"tube": "ТЛ", "saw": "П"}
    for it in out:
        foreign = sorted(it["route"] - {other[sid]})
        it["route_note"] = ("по маршруту " + ", ".join(foreign)) if foreign else ""
    out.sort(key=lambda x: (KIND_ORDER.index(x["kind"]), x["d"] or 0, x["profile"], x["grade"]))
    return out

def is_stud_bolt(comp) -> bool:
    """Шпилька «Stud bolt» (резьбовой пруток DIN 975 / 976 из A2 / A4): плавки у неё нет — маркируется класс и марка, сертификат 3.1
    только по заказу (решение владельца 03.12.2026). Поле плавки на пиле неактивно, в «нет плавки» не считается."""
    text = f"{getattr(comp, 'name', '') or ''} {getattr(comp, 'material', '') or ''}".lower()
    return bool(re.search(r"stud\s*bolt|stad\s*bolt|шпильк", text))
