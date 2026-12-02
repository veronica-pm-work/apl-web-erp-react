"""BOM: код материала из справочника товаров, сводная ведомость материала и раскрой профиля (23.11.2026).

Код ищется по шаблонам кодов «Справочника товаров» (goods_item):
  лист PL*<марка>*<s> · труба круглая PR*<марка>*<D>*<t> · труба квадратная / прямоугольная PS*<марка>*<a>*<b>*<t> ·
  пруток круглый RB*<марка>*<d> · квадрат SB*<марка>*<a>*<a> · полоса FB*<марка>*<t>*<b> · уголок AB*<марка>*<a>*<b>*<t> ·
  балки и швеллеры IPE / HEA / HEB / HEM / INP / UPN / UPE<номер>*<марка>.
Марка: «1,4307» → «1.4307». Нет точного совпадения — ищется тот же профиль и размер той же группы стали (S235…, 1.43…)
и показывается со знаком «?» (проверить). Раскрой профиля (трубы, прутки, полоса, уголок, швеллеры, балки; лист — нет) —
«первый подходящий по убыванию» (FFD) на длину поставки профиля с шириной реза. Длина поставки — 6 м; если в группе
профиля есть деталь длиннее 6 м — 12 м (решение владельца 23.11.2026); детали длиннее 12 м — отдельно.
"""
import math
import re

from .models import GoodsItem

BEAMS = ("IPE", "HEA", "HEB", "HEM", "INP", "IPN", "UPN", "UNP", "UPE", "UPA")


def _n(x: str) -> str:
    """«33,7» → «33.7», «10.0» → «10»."""
    try:
        return f"{float(x.replace(',', '.')):g}"
    except ValueError:
        return x


def norm_mat(m: str) -> str:
    m = (m or "").strip().upper().replace(" ", "").replace("EN", "", 1 if (m or "").upper().startswith("EN") else 0)
    return re.sub(r"^1,(\d{4})", r"1.\1", m)


def classify(c) -> dict:
    """Позиция BOM → {kind: assembly | bought | sheet | linear | other, prof: подпись профиля, keys: шаблоны кода,
    len: длина детали мм, s, area}."""
    typ = (c.mat_note or "").replace(",", ".")
    ct = c.ctype or ""
    if ct.startswith("06"):
        return {"kind": "assembly"}
    if ct.startswith("01"):
        return {"kind": "bought", "prof": c.mat_note or c.name}
    mat = norm_mat(c.material)
    blank = c.blank or ""
    m_len = re.match(r"^L=([\d.]+)$", blank)
    m_pl = re.match(r"^([\d.]+)\*([\d.]+)$", blank)
    s = None
    if (c.note or "").startswith("S="):
        try:
            s = float(c.note[2:].replace(",", "."))
        except ValueError:
            s = None
    out = {"mat": mat, "len": float(m_len.group(1)) if m_len else None}
    if re.match(r"(?i)^plate|^лист|^sheet", typ) or (m_pl and s is not None):
        m = re.search(r"S\s*([\d.]+)", typ)
        th = _n(m.group(1)) if m else (_n(str(s)) if s is not None else "")
        area = float(m_pl.group(1)) * float(m_pl.group(2)) / 1e6 if m_pl else None
        return dict(out, kind="sheet", prof=f"Лист S{th}", s=float(th) if th else None, area=area,
                    keys=[f"PL*{mat}*{th}", f"PL*{mat}*M*{th}"], fam=("PL", (th,)),
                    fmt=sheet_format(float(th) if th else None, m_pl))
    m = re.search(r"Ø\s*([\d.]+)\s*[xх×*]\s*([\d.]+)", typ)
    if m and re.search(r"(?i)pipe|tube|труба", typ):
        d, t = _n(m.group(1)), _n(m.group(2))
        return dict(out, kind="linear", prof=f"Труба круглая Ø{d}×{t}", keys=[f"PR*{mat}*{d}*{t}"], fam=("PR", (d, t)))
    m = re.search(r"(?:SHS|RHS|square tube|rectangular tube|square pipe)\D*([\d.]+)\s*[xх×*]\s*([\d.]+)\s*[xх×*]\s*([\d.]+)",
                  typ, re.I)
    if m:
        a, b, t = (_n(x) for x in m.groups())
        name = "квадратная" if a == b else "прямоугольная"
        return dict(out, kind="linear", prof=f"Труба {name} {a}×{b}×{t}", keys=[f"PS*{mat}*{a}*{b}*{t}"],
                    fam=("PS", (a, b, t)))
    m = re.search(r"(?:round bar|пруток|круг)\D*([\d.]+)", typ, re.I)
    if m:
        d = _n(m.group(1))
        return dict(out, kind="linear", prof=f"Пруток круглый Ø{d}", keys=[f"RB*{mat}*{d}"], fam=("RB", (d,)))
    m = re.search(r"(?:square bar|квадрат)\D*([\d.]+)", typ, re.I)
    if m:
        a = _n(m.group(1))
        return dict(out, kind="linear", prof=f"Пруток квадратный {a}×{a}", keys=[f"SB*{mat}*{a}*{a}"], fam=("SB", (a, a)))
    m = re.search(r"(?:flat bar|полоса)\D*([\d.]+)\s*[xх×*]\s*([\d.]+)", typ, re.I)
    if m:
        a, b = sorted((_n(x) for x in m.groups()), key=float)
        return dict(out, kind="linear", prof=f"Полоса {a}×{b}", keys=[f"FB*{mat}*{a}*{b}"], fam=("FB", (a, b)))
    m = re.search(r"(?:angle|уголок|L)\s*([\d.]+)\s*[xх×*]\s*([\d.]+)\s*[xх×*]\s*([\d.]+)", typ, re.I)
    if m:
        a, b, t = (_n(x) for x in m.groups())
        return dict(out, kind="linear", prof=f"Уголок {a}×{b}×{t}", keys=[f"AB*{mat}*{a}*{b}*{t}"], fam=("AB", (a, b, t)))
    m = re.search(r"\b(" + "|".join(BEAMS) + r")\s*(\d{2,4})", typ, re.I)
    if m:
        kind = m.group(1).upper().replace("UNP", "UPN").replace("IPN", "INP")
        return dict(out, kind="linear", prof=f"{kind} {m.group(2)}", keys=[f"{kind}{m.group(2)}*{mat}"],
                    fam=(f"{kind}{m.group(2)}", ()))
    if out["len"] is not None:
        return dict(out, kind="linear", prof=c.mat_note or c.name, keys=[], fam=None)
    return dict(out, kind="other", prof=c.mat_note or c.name, keys=[], fam=None)


def sheet_format(s, dims):
    """Формат листа для детали (решение владельца 23.11.2026): лист толще 2 мм — 1500×6000 или 2000×6000.
    Деталь шире 1500 — «лист 2000×6000»; длиннее 6000 или шире 2000 — «нужен спец. лист» (красным).
    → None | ("2000", подпись) | ("special", подпись)."""
    if s is None or s <= 2 or not dims:
        return None
    a, b = float(dims.group(1)), float(dims.group(2))
    short, long_ = min(a, b), max(a, b)
    if long_ > 6000 or short > 2000:
        return ("special", f"нужен спец. лист ({long_:g}×{short:g} больше 2000×6000)")
    if short > 1500:
        return ("2000", "лист 2000×6000 (деталь шире 1500)")
    return None


def _cache() -> dict:
    """Кэш поиска кодов — на один HTTP-запрос (записи справочника привязаны к сессии БД этого запроса)."""
    from flask import has_request_context, request

    return request.__dict__.setdefault("_apl_goods", {}) if has_request_context() else {}


def goods_for(info) -> tuple:
    """(товар справочника или None, точно?) по шаблонам кода."""
    keys = info.get("keys") or []
    if not keys:
        return None, False
    ck = (tuple(keys), info.get("mat"))
    cache = _cache()
    if ck in cache:
        return cache[ck]
    g = GoodsItem.query.filter(GoodsItem.code.in_(keys), GoodsItem.active.is_(True)).first()
    res = (g, True) if g else (None, False)
    if g is None and info.get("fam"):
        prefix, dims = info["fam"]
        family = re.match(r"^(S\d{3}|1\.4\d|P\d{3})", info.get("mat") or "")
        q = GoodsItem.query.filter(GoodsItem.active.is_(True), GoodsItem.code.like(f"{prefix}*%" if dims else f"{prefix}*%"))
        for cand in q.limit(400):
            parts = cand.code.split("*")
            tail = [p for p in parts[2:] if p != "M"] if dims else []
            if dims and tail != list(dims):
                continue
            if family and not parts[1].upper().replace("EN", "").startswith(family.group(1)):
                continue
            res = (cand, False)
            break
    cache[ck] = res
    return res


def density(mat: str) -> float:
    """Плотность, т/м³ (= кг/дм³): сталь 7,85; нержавейка 1.43xx — 7,9, 1.44xx / 1.45xx (316, 316Ti) — 8,0;
    алюминий 2,7. Масса листа, кг = площадь м² × толщина мм × плотность."""
    m = (mat or "").upper()
    if m.startswith(("1.44", "1.45")):
        return 8.0
    if m.startswith("1.4"):
        return 7.9
    if "AW" in m or m.startswith("AL"):
        return 2.7
    return 7.85


_density = density


def rows(project) -> list:
    """Позиции BOM с классификацией и кодом справочника (для таблицы состава)."""
    out = []
    for pr in project.products:
        for c in pr.components_sorted:
            info = classify(c)
            g, exact = goods_for(info) if info["kind"] not in ("assembly",) else (None, False)
            out.append({"c": c, "info": info, "goods": g, "exact": exact})
    return out


SUPPLY = (6000.0, 12000.0)  # длина поставки профиля, мм


def cutting(project, kerf=3.0) -> list:
    """Раскрой профиля: [{prof, mat, goods, exact, bars: заготовки заводской длины с кусками, use %, too_long, need_m}]."""
    groups = {}
    for r in rows(project):
        info, c = r["info"], r["c"]
        if info["kind"] != "linear" or not info.get("len"):
            continue
        g = groups.setdefault((info["prof"], info["mat"]), {"prof": info["prof"], "mat": info["mat"], "goods": r["goods"],
                                                            "exact": r["exact"], "pieces": [], "keys": info["keys"]})
        for _ in range(int(round(c.qty or 0))):
            g["pieces"].append((info["len"], c.code))
    out = []
    for g in groups.values():
        pieces = sorted(g["pieces"], key=lambda x: -x[0])
        stock = SUPPLY[1] if pieces and pieces[0][0] > SUPPLY[0] else SUPPLY[0]
        too_long = [p for p in pieces if p[0] > stock]
        bars = []  # [остаток, [куски]]
        for ln, code in (p for p in pieces if p[0] <= stock):
            for b in bars:
                need = ln + (kerf if b[1] else 0)
                if b[0] >= need:
                    b[0] -= need
                    b[1].append((ln, code))
                    break
            else:
                bars.append([stock - ln, [(ln, code)]])
        net = sum(p[0] for p in pieces)
        used = sum(sum(x[0] for x in b[1]) for b in bars)
        kg_m = g["goods"].weight if g["goods"] is not None and g["goods"].unit == "m" and (g["goods"].weight or 0) > 1 \
            else None
        out.append(dict(g, stock=stock, bars=[{"cuts": b[1], "rest": b[0]} for b in bars], too_long=too_long,
                        n_bars=len(bars), need_m=len(bars) * stock / 1000 + sum(p[0] for p in too_long) / 1000,
                        net_m=net / 1000, use=used / (len(bars) * stock) * 100 if bars else 0, kg_m=kg_m))
    return sorted(out, key=lambda x: x["prof"])


def summary(project, kerf=3.0) -> list:
    """Сводная ведомость материала: [{code, name, prof, mat, unit, net, need, kg, exact}] — лист (м², кг), длинномерное
    (м нетто и м с раскроем), покупное (шт)."""
    out, sheets, bought = [], {}, {}
    for r in rows(project):
        info, c, qty = r["info"], r["c"], (r["c"].qty or 0)
        if info["kind"] == "sheet" and info.get("area") and info.get("s"):
            k = (info["prof"], info["mat"])
            x = sheets.setdefault(k, {"goods": r["goods"], "exact": r["exact"], "m2": 0.0, "kg": 0.0, "s": info["s"],
                                      "wide": 0, "special": 0})
            if info.get("fmt"):
                x["wide" if info["fmt"][0] == "2000" else "special"] += 1
            x["m2"] += info["area"] * qty
            x["kg"] += info["area"] * qty * info["s"] * _density(info["mat"])
        elif info["kind"] == "bought":
            k = (info["prof"], (c.material or ""))
            x = bought.setdefault(k, {"goods": r["goods"], "exact": r["exact"], "pcs": 0.0})
            x["pcs"] += qty
    for (prof, mat), x in sorted(sheets.items(), key=lambda kv: (kv[1]["s"] or 0, kv[0][1])):
        note = "; ".join(t for t in (f"лист 2000×6000: {x['wide']} дет." if x["wide"] else "",
                                     f"нужен спец. лист: {x['special']} дет." if x["special"] else "") if t)
        out.append({"kind": "Лист", "prof": prof, "mat": mat, "goods": x["goods"], "exact": x["exact"], "unit": "м²",
                    "net": x["m2"], "need": x["m2"], "kg": x["kg"], "rho": density(mat), "sheet_note": note,
                    "special": bool(x["special"]),
                    "formula": f"{x['m2']:.3f} м² × {x['s']:g} мм × {density(mat):g}"})
    for g in cutting(project, kerf):
        kg = g["need_m"] * g["kg_m"] if g["kg_m"] else _guess_kg_m(g["prof"], g["mat"], g["need_m"])
        out.append({"kind": "Длинномерное", "prof": g["prof"], "mat": g["mat"], "goods": g["goods"], "exact": g["exact"],
                    "unit": "м", "net": g["net_m"], "need": g["need_m"], "kg": kg, "bars": g["n_bars"],
                    "stock": g["stock"]})
    for (prof, mat), x in sorted(bought.items()):
        out.append({"kind": "Покупное", "prof": prof, "mat": mat, "goods": x["goods"], "exact": x["exact"], "unit": "шт",
                    "net": x["pcs"], "need": x["pcs"], "kg": None})
    return out


def _guess_kg_m(prof, mat, metres):
    """Масса длинномерного без веса в справочнике — по сечению (труба, пруток, профиль), иначе None."""
    rho = _density(mat)
    p = prof.replace("×", "x")
    m = re.search(r"Ø([\d.]+)x([\d.]+)", p)
    if m:
        d, t = float(m.group(1)), float(m.group(2))
        return math.pi * (d - t) * t * rho / 1000 * metres
    m = re.search(r"Труба \w+ ([\d.]+)x([\d.]+)x([\d.]+)", p)
    if m:
        a, b, t = (float(x) for x in m.groups())
        return (2 * (a + b) - 4 * t) * t * rho / 1000 * metres
    m = re.search(r"Пруток круглый Ø([\d.]+)", p)
    if m:
        d = float(m.group(1))
        return math.pi * d * d / 4 * rho / 1000 * metres
    return None
