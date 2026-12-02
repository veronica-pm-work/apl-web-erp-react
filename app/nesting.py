"""Раскладка (27.11.2026, решение владельца: «сделай похоже на ironnest, чтобы считать и трубы, и листы»).

* Листы — раскладка деталей по контуру (DXF) на листы заданного размера: открытая библиотека `ironnest` (MPL-2.0,
  Rust-ядро — форк jagua-rs; используется как есть, без изменений). Детали — внешний контур из DXF
  (`dxf_view.outer_outline`), отверстия деталей не используются (в отверстия ничего не кладём). Режим «быстро»
  (NFP + fast) — 1–3 с; «точнее» — дольше, плотнее.
* Трубы / прутки / профиль — линейный раскрой хлыстов: «первый подходящий по убыванию длины» (FFD), с шириной реза
  (пила / трубный лазер) и обрезкой торца хлыста. Источник длин — список «длина количество [метка]» или позиции
  части проекта с работой ТЛ / П (длина из «Заготовки» L=…), сгруппированные по материалу.
Сравнение вариантов и лицензии — `docs/sources/calc_reference.md` раздел 5.
"""
import math

SHEETS = {"3000 × 1500": (3000, 1500), "2500 × 1250": (2500, 1250), "4000 × 2000": (4000, 2000),
          "6000 × 1500": (6000, 1500), "6000 × 2000": (6000, 2000), "2000 × 1000": (2000, 1000)}
BARS = (6000, 12000)


# ---------------------------------------------------------------- трубы / прутки: линейный раскрой

def linear(pieces, stock: float, kerf: float = 3.0, trim: float = 0.0) -> dict:
    """pieces = [(длина, метка)] → {bars: [{cuts: [(длина, метка)], rest}], too_long, n_bars, use %, need_m, net_m}.
    На хлысте: обрезка торца trim, между кусками — ширина реза kerf."""
    work = stock - trim
    order = sorted(pieces, key=lambda p: -p[0])
    too_long = [p for p in order if p[0] > work]
    bars = []
    for ln, lab in (p for p in order if p[0] <= work):
        for b in bars:
            need = ln + kerf
            if b["rest"] >= need:
                b["rest"] -= need
                b["cuts"].append((ln, lab))
                break
        else:
            bars.append({"cuts": [(ln, lab)], "rest": work - ln})
    net = sum(p[0] for p in order if p[0] <= work)
    n = len(bars)
    return {"bars": bars, "too_long": too_long, "n_bars": n, "stock": stock, "kerf": kerf, "trim": trim,
            "use": net / (n * stock) * 100 if n else 0, "need_m": n * stock / 1000, "net_m": net / 1000}


def cuts_text(bar) -> str:
    """«2 × 2500 (поз.33) + 860» — одинаковые куски подряд свёрнуты."""
    from itertools import groupby

    out = []
    for (ln, lab), grp in groupby(bar["cuts"]):
        n = len(list(grp))
        out.append((f"{n} × " if n > 1 else "") + f"{ln:g}" + (f" ({lab})" if lab else ""))
    return " + ".join(out)


def parse_lines(text: str) -> list:
    """«1102 4 поз.85» / «1102x4» / «1102;4» → [(1102.0, 'поз.85'), …] × количество."""
    import re

    out = []
    for line in (text or "").splitlines():
        m = re.match(r"\s*(\d+(?:[.,]\d+)?)\s*(?:[x×*;,]?\s*(\d+)(?![.,\d]))?\s*(.*)$", line)
        if not m or not m.group(1):
            continue
        ln, q = float(m.group(1).replace(",", ".")), int(m.group(2) or 1)
        out += [(ln, m.group(3).strip()[:40])] * min(q, 5000)
    return out


def project_pieces(project_id: int) -> dict:
    """Позиции части проекта с работой ТЛ (трубный лазер) или П (пила): длина из «Заготовки» L=… → {материал: [(L, метка)]}."""
    from .models import Component, ComponentOperation, Product
    from .production import parse_blank

    groups = {}
    ops = (ComponentOperation.query.join(Component).join(Product)
           .filter(Product.project_id == project_id, ComponentOperation.code.in_(["ТЛ", "П"])).all())
    seen = set()
    for op in ops:
        c = op.component
        if c.id in seen:
            continue
        seen.add(c.id)
        ln, _ = parse_blank(c.blank)
        if not isinstance(ln, float) or ln <= 0:
            continue
        groups.setdefault(c.material or "—", []).extend([(ln, f"{c.nr} {op.code}")] * max(int(round(c.qty or 1)), 1))
    return groups


# ---------------------------------------------------------------- листы: раскладка по контуру (ironnest)

def _rot(pts, deg, dx, dy):
    a = math.radians(deg)
    ca, sa = math.cos(a), math.sin(a)
    return [(x * ca - y * sa + dx, x * sa + y * ca + dy) for x, y in pts]


def _area(p):
    return abs(sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(p, p[1:] + p[:1]))) / 2


def sheets(parts, sw: float, sh: float, gap: float = 10.0, rotations=(0, 90, 180, 270), precise=False) -> dict:
    """parts = [(имя, контур [(x,y)], кол-во)] → {sheets: [{placed: [(имя, полигон)], use %}], unplaced: [имя], …}.
    Ошибка библиотеки / нет библиотеки — {error}."""
    try:
        import ironnest
    except ImportError:
        return {"error": "библиотека раскладки ironnest не установлена (pip install ironnest)"}
    items = [p[1] for p in parts]
    qty = [int(p[2]) for p in parts]
    if not items or not sum(qty):
        return {"error": "нет деталей с замкнутым контуром"}
    sheet_area = sw * sh
    need = sum(_area(it) * q for it, q in zip(items, qty))
    n_max = min(60, max(2, int(need / sheet_area * 2) + 2))
    box = [(0, 0), (sw, 0), (sw, sh), (0, sh)]
    kw = dict(strategy="sampling", separation_effort="full", restarts=3) if precise else \
        dict(strategy="nfp", separation_effort="fast", restarts=1)
    try:
        per, unplaced = ironnest.nest_multi(items, qty, [(box, [])] * n_max, float(gap), list(rotations), 1,
                                            32 if precise else 16, **kw)
    except (ValueError, RuntimeError) as exc:
        return {"error": f"раскладка не выполнена: {exc}"}
    out = []
    for pl in per:
        if not pl:
            continue
        placed = [(parts[i][0], _rot(items[i], r, x, y)) for i, x, y, r in pl]
        out.append({"placed": placed, "use": sum(_area(p) for _, p in placed) / sheet_area * 100,
                    "n": len(placed)})
    total_use = sum(s["use"] for s in out) / len(out) if out else 0
    return {"sheets": out, "unplaced": [parts[i][0] for i in unplaced], "sw": sw, "sh": sh, "gap": gap,
            "n_sheets": len(out), "use": total_use, "parts_area": need / 1e6, "error": ""}


def sheet_svg(res, s, width=560, legend=None) -> str:
    """Лист с разложенными деталями (контур — currentColor, лист — серой рамкой, номер детали в центре)."""
    sw, sh = res["sw"], res["sh"]
    k = width / sw
    h = sh * k
    out = [f'<svg class="nest-svg" viewBox="0 0 {width + 2:.0f} {h + 2:.0f}" xmlns="http://www.w3.org/2000/svg">',
           f'<rect x="1" y="1" width="{width:.1f}" height="{h:.1f}" fill="none" stroke="currentColor" '
           'stroke-opacity=".35" stroke-width="1.5"/><g fill="currentColor" fill-opacity=".10" stroke="currentColor" '
           'stroke-width="1" vector-effect="non-scaling-stroke">']
    names = legend or sorted({n for _s in res["sheets"] for n, _ in _s["placed"]})  # номера — общие для всех листов
    for name, poly in s["placed"]:
        pts = " ".join(f"{x * k + 1:.1f},{h - y * k + 1:.1f}" for x, y in poly)
        out.append(f'<polygon points="{pts}"><title>{name}</title></polygon>')
    out.append("</g><g font-size=\"9\" text-anchor=\"middle\" fill=\"currentColor\">")
    for name, poly in s["placed"]:
        cx = sum(x for x, _ in poly) / len(poly) * k + 1
        cy = h - sum(y for _, y in poly) / len(poly) * k + 1
        out.append(f'<text x="{cx:.1f}" y="{cy + 3:.1f}">{names.index(name) + 1}</text>')
    out.append("</g></svg>")
    return "".join(out)


def bar_svg(bar, stock, width=560) -> str:
    """Хлыст: куски — прямоугольники с длиной, остаток — штриховкой."""
    k = width / stock
    out = [f'<svg class="nest-bar" viewBox="0 0 {width + 2:.0f} 26" xmlns="http://www.w3.org/2000/svg">',
           f'<rect x="1" y="3" width="{width:.1f}" height="20" fill="none" stroke="currentColor" stroke-opacity=".35"/>']
    x = 1.0
    for ln, lab in bar["cuts"]:
        w = ln * k
        out.append(f'<rect x="{x:.1f}" y="3" width="{w:.1f}" height="20" fill="currentColor" fill-opacity=".14" '
                   f'stroke="currentColor"><title>{ln:g} {lab}</title></rect>')
        if w > 26:
            out.append(f'<text x="{x + w / 2:.1f}" y="17" font-size="9" text-anchor="middle" fill="currentColor">{ln:g}</text>')
        x += w + 0.6
    out.append("</svg>")
    return "".join(out)
