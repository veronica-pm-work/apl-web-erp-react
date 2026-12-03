"""DXF деталей в «Лазерной резке» (27.11.2026, идея владельца — docs/11_manual 11.12).

* analyze(path)  — читает DXF (ezdxf): длина реза, пробивки (число отдельных контуров), габариты, картинка SVG.
  Если в файле есть слой Outline (так пишет DXF ANDRITZ, apl-python/dxf_prep) — берётся только он,
  иначе все линии/дуги/окружности/полилинии/сплайны, кроме слоёв с надписями и размерами.
* match_component(name, text, rows) — к какой позиции ведомости относится файл:
  1) имя «pos<Nr>_<чертёж>.dxf» (DXF ANDRITZ), 2) надпись «pos=pos.<Nr>» в файле, 3) № чертежа в имени файла.
* folder_name(project, row) — папка в ZIP по толщине и марке, как LR: «26120-01 S5 1,4301 EN10088-2».
Только расчёт и картинка — программу для станка делает его CAM.
"""
import math
import re

TEXT_LAYERS = re.compile(r"mark|text|dim|title|frame|рамк|текст|размер", re.I)
CURVES = ("LINE", "ARC", "CIRCLE", "ELLIPSE", "LWPOLYLINE", "POLYLINE", "SPLINE")
TOL = 0.05  # мм: концы отрезков ближе — один контур


def _entities(msp):
    ents = [e for e in msp if e.dxftype() in CURVES]
    outline = [e for e in ents if e.dxf.hasattr("layer") and e.dxf.layer.lower() == "outline"]
    if outline:
        return outline
    return [e for e in ents if not (e.dxf.hasattr("layer") and TEXT_LAYERS.search(e.dxf.layer))]


def _polylines(ents, dist):
    """Каждый элемент → (список точек, замкнут?)."""
    from ezdxf import path as ezpath

    out = []
    for e in ents:
        try:
            p = ezpath.make_path(e)
        except Exception:  # noqa: BLE001 — неизвестный / битый элемент пропускаем
            continue
        pts = [(v.x, v.y) for v in p.flattening(dist)]
        if len(pts) < 2:
            continue
        closed = e.dxftype() == "CIRCLE" or math.dist(pts[0], pts[-1]) <= TOL
        out.append((pts, closed))
    return out


def _count_contours(polys) -> int:
    """Пробивки: замкнутые элементы — по одной; открытые цепляются концами (union-find), каждая цепь — одна."""
    closed = sum(1 for _, c in polys if c)
    opened = [pts for pts, c in polys if not c]
    parent = list(range(len(opened)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    key = lambda pt: (round(pt[0] / TOL), round(pt[1] / TOL))  # noqa: E731
    seen = {}
    for i, pts in enumerate(opened):
        for end in (pts[0], pts[-1]):
            k = key(end)
            if k in seen:
                a, b = find(i), find(seen[k])
                if a != b:
                    parent[a] = b
            else:
                seen[k] = i
    return closed + len({find(i) for i in range(len(opened))})


def _svg(polys, x0, y0, w, h) -> str:
    pad = max(w, h) * 0.04 or 1
    paths = []
    for pts, closed in polys:
        d = "M" + " L".join(f"{x - x0:.2f} {y0 + h - y:.2f}" for x, y in pts) + (" Z" if closed else "")
        paths.append(f'<path d="{d}" vector-effect="non-scaling-stroke"/>')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" class="dxf-svg" viewBox="{-pad:.2f} {-pad:.2f} '
            f'{w + 2 * pad:.2f} {h + 2 * pad:.2f}" preserveAspectRatio="xMidYMid meet">'
            f'<g fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" '
            f'vector-effect="non-scaling-stroke">{"".join(paths)}</g></svg>')


def _loops(polys) -> list:
    """Замкнутые контуры: замкнутые элементы как есть, открытые (отрезки, дуги) сцепляются концами (допуск TOL)."""
    loops = [pts for pts, c in polys if c]
    rest = [list(pts) for pts, c in polys if not c]
    while rest:
        cur = rest.pop(0)
        grown = True
        while grown and math.dist(cur[0], cur[-1]) > TOL:
            grown = False
            for i, seg in enumerate(rest):
                if math.dist(cur[-1], seg[0]) <= TOL:
                    cur += seg[1:]
                elif math.dist(cur[-1], seg[-1]) <= TOL:
                    cur += seg[-2::-1]
                else:
                    continue
                rest.pop(i)
                grown = True
                break
        if math.dist(cur[0], cur[-1]) <= TOL and len(cur) > 3:
            loops.append(cur)
    return loops


def net_area(polys) -> float | None:
    """Площадь детали, мм²: наибольший замкнутый контур минус остальные (отверстия). Нет замкнутого — None."""
    loops = _loops(polys)
    if not loops:
        return None
    areas = sorted((abs(sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(lp, lp[1:] + lp[:1]))) / 2
                    for lp in loops), reverse=True)
    return round(max(areas[0] - sum(areas[1:]), 0.0), 1)


def _simplify(pts, tol):
    """Рамер — Дуглас — Пекер: убрать лишние точки контура (для раскладки), tol — мм."""
    if len(pts) < 4:
        return pts
    (x1, y1), (x2, y2) = pts[0], pts[-1]
    L = math.dist(pts[0], pts[-1]) or 1e-9
    i, dmax = 0, -1.0
    for k in range(1, len(pts) - 1):
        d = abs((x2 - x1) * (y1 - pts[k][1]) - (x1 - pts[k][0]) * (y2 - y1)) / L
        if d > dmax:
            i, dmax = k, d
    if dmax <= tol:
        return [pts[0], pts[-1]]
    return _simplify(pts[:i + 1], tol)[:-1] + _simplify(pts[i:], tol)


def outer_outline(path: str, tol: float = 0.5) -> list | None:
    """Внешний контур детали для раскладки (27.11.2026): наибольший замкнутый контур, упрощённый, от точки (0, 0).
    Нет замкнутого — None."""
    import ezdxf

    try:
        msp = ezdxf.readfile(path).modelspace()
    except Exception:  # noqa: BLE001
        return None
    loops = _loops(_polylines(_entities(msp), 0.2))
    if not loops:
        return None
    lp = max(loops, key=lambda p: abs(sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(p, p[1:] + p[:1]))))
    if math.dist(lp[0], lp[-1]) <= TOL:
        lp = lp[:-1]
    i0 = max(range(len(lp)), key=lambda i: math.dist(lp[0], lp[i]))  # контур делим пополам — RDP по двум половинам
    pts = _simplify(lp[:i0 + 1], tol)[:-1] + _simplify(lp[i0:] + [lp[0]], tol)[:-1]
    x0, y0 = min(x for x, _ in pts), min(y for _, y in pts)
    return [(round(x - x0, 3), round(y - y0, 3)) for x, y in pts]


def analyze(path: str) -> dict:
    """{'cut_len', 'pierces', 'bbox_w', 'bbox_h', 'svg', 'text', 'error'} — text: надписи файла (для поиска позиции)."""
    import ezdxf

    res = {"cut_len": None, "pierces": None, "bbox_w": None, "bbox_h": None, "area": None, "svg": "", "text": "",
           "error": ""}
    try:
        doc = ezdxf.readfile(path)
    except Exception as exc:  # noqa: BLE001
        res["error"] = f"не читается как DXF: {type(exc).__name__}"[:300]
        return res
    msp = doc.modelspace()
    res["text"] = " ".join((e.plain_text() if e.dxftype() == "MTEXT" else e.dxf.text)
                           for e in msp if e.dxftype() in ("MTEXT", "TEXT"))[:2000]
    ents = _entities(msp)
    polys = _polylines(ents, 0.02)
    if not polys:
        res["error"] = "в файле нет контура (линий, дуг, окружностей)"
        return res
    xs = [x for pts, _ in polys for x, _y in pts]
    ys = [y for pts, _ in polys for _x, y in pts]
    x0, y0, w, h = min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)
    res["cut_len"] = round(sum(math.dist(a, b) for pts, _ in polys for a, b in zip(pts, pts[1:])), 1)
    res["pierces"] = _count_contours(polys)
    res["area"] = net_area(polys)  # окно DXF технолога (27.11.2026): вес = площадь × толщина × плотность
    res["bbox_w"], res["bbox_h"] = round(w, 1), round(h, 1)
    # для картинки — грубее, чтобы SVG был маленьким
    res["svg"] = _svg(_polylines(ents, max(0.05, max(w, h) / 1500)), x0, y0, w, h)
    return res


POS_LABEL = re.compile(r"pos\.?\s*([0-9A-Za-zА-Яа-я.\-]+?)\s*[,;]", re.I)  # надпись раскроя «25075/01 pos. 129, 1 pc.»
QTY_LABEL = re.compile(r"(\d+)\s*pc", re.I)


def _plain(e) -> str:
    return e.plain_text() if e.dxftype() == "MTEXT" else e.dxf.text


def split_nested(path: str) -> list:
    """Файл раскроя на несколько деталей («25075-01 S10 S235JR EN10025-2.dxf»: на листе детали с надписями «pos. 129, 1 pc.»)
    → [{'pos', 'qty', 'data': байты DXF одной детали}]. Контуры собираются из сцепленных элементов; контур внутри другого —
    отверстие; надпись относится к контуру, внутри габарита которого стоит (иначе — к ближайшему). Нет надписей «pos.» — [] (файл берётся как есть)."""
    import io

    import ezdxf

    try:
        doc = ezdxf.readfile(path)
    except Exception:  # noqa: BLE001
        return []
    msp = doc.modelspace()
    labels = []
    for e in msp:
        if e.dxftype() in ("MTEXT", "TEXT"):
            t = _plain(e)
            m = POS_LABEL.search(t + ",")
            if m:
                q = QTY_LABEL.search(t)
                labels.append((m.group(1), int(q.group(1)) if q else None, (e.dxf.insert.x, e.dxf.insert.y)))
    if not labels:
        return []
    ents = _entities(msp)
    items = []  # (элемент, точки, замкнут)
    for e in ents:
        pl = _polylines([e], 0.05)
        if pl:
            items.append((e, pl[0][0], pl[0][1]))
    parent = list(range(len(items)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    key = lambda pt: (round(pt[0] / TOL), round(pt[1] / TOL))  # noqa: E731
    seen = {}
    for i, (_, pts, closed) in enumerate(items):
        if closed:
            continue
        for end in (pts[0], pts[-1]):
            k = key(end)
            if k in seen:
                a, b = find(i), find(seen[k])
                if a != b:
                    parent[a] = b
            else:
                seen[k] = i
    comps = {}
    for i in range(len(items)):
        comps.setdefault(find(i), []).append(i)
    boxes = []
    for idx in comps.values():
        xs = [x for i in idx for x, _ in items[i][1]]
        ys = [y for i in idx for _, y in items[i][1]]
        boxes.append((min(xs), min(ys), max(xs), max(ys), idx))
    boxes.sort(key=lambda b: -((b[2] - b[0]) * (b[3] - b[1])))
    outers = []  # [bbox, [индексы элементов]]
    for x0, y0, x1, y1, idx in boxes:
        for o in outers:
            ox0, oy0, ox1, oy1 = o[0]
            if x0 >= ox0 - TOL and y0 >= oy0 - TOL and x1 <= ox1 + TOL and y1 <= oy1 + TOL:
                o[1].extend(idx)
                break
        else:
            outers.append([(x0, y0, x1, y1), list(idx)])

    def dist(box, pt):
        dx = max(box[0] - pt[0], 0, pt[0] - box[2])
        dy = max(box[1] - pt[1], 0, pt[1] - box[3])
        return math.hypot(dx, dy)

    owner = {}  # номер контура → [(pos, qty)]
    for pos, qty, pt in labels:
        inside = [n for n, o in enumerate(outers) if dist(o[0], pt) == 0]
        n = min(inside, key=lambda k: (outers[k][0][2] - outers[k][0][0]) * (outers[k][0][3] - outers[k][0][1])) if inside \
            else min(range(len(outers)), key=lambda k: dist(outers[k][0], pt))
        owner.setdefault(n, []).append((pos, qty))
    result, taken = [], set()
    for n, labs in sorted(owner.items()):
        pos = labs[0][0]
        if pos in taken:
            continue
        taken.add(pos)
        new = ezdxf.new("R2010")
        new.layers.add("Outline")
        nm = new.modelspace()
        for i in outers[n][1]:
            ent = items[i][0]
            try:
                nm.add_foreign_entity(ent)
            except Exception:  # noqa: BLE001 — элемент, который не переносится, пропускаем
                continue
        for e in nm:
            e.dxf.layer = "Outline"
        buf = io.StringIO()
        new.write(buf)
        qty = next((q for p, q in labs if q), None)
        result.append({"pos": pos, "qty": qty, "data": buf.getvalue().encode("utf-8")})
    return result


POS_NAME = re.compile(r"pos\.?\s*([0-9A-Za-zА-Яа-я.\-]+?)_", re.I)
POS_TEXT = re.compile(r"pos=pos\.\s*([0-9A-Za-zА-Яа-я.\-]+?)\s*[,;\s]", re.I)


def match_component(name: str, text: str, rows):
    """Строка ведомости (dict из production._laser_rows) для файла или None."""
    by_nr = {}
    for r in rows:
        by_nr.setdefault(r["comp"].nr.strip(), []).append(r)
    stem = re.sub(r"\.dxf$", "", name, flags=re.I)
    for rx, src in ((POS_NAME, stem + "_"), (POS_TEXT, text + " ")):
        m = rx.search(src)
        if m and m.group(1) in by_nr:
            cands = by_nr[m.group(1)]
            if len(cands) == 1:
                return cands[0]
            for r in cands:  # одинаковый Nr в разных изделиях части — уточняем по № чертежа
                if r["comp"].code and r["comp"].code in stem:
                    return r
    m = re.search(r"\d{5}-\d+\s*P(\d+)$", stem, re.I)  # «25075-01P186.dxf» — одна деталь, Nr в конце имени
    if m and m.group(1) in by_nr and len(by_nr[m.group(1)]) == 1:
        return by_nr[m.group(1)][0]
    low = stem.lower()
    hits = [r for r in rows if r["comp"].code and r["comp"].code.lower() in low]
    if len(hits) == 1:
        return hits[0]
    if hits:  # самый длинный (точный) № чертежа
        hits.sort(key=lambda r: -len(r["comp"].code))
        if len(hits[0]["comp"].code) > len(hits[1]["comp"].code):
            return hits[0]
    return None


def _num(v) -> str:
    return f"{v:g}".replace(".", ",")


def folder_name(project, row) -> str:
    """Папка в ZIP: «26120-01 S5 1,4301 EN10088-2» (номер проекта, толщина, марка, стандарт без «Plate S5»)."""
    std = re.sub(r"^\s*(plate|лист)\s*", "", row["standard"] or "", flags=re.I)
    std = re.sub(r"^S\d+(?:[.,]\d+)?\s*", "", std, flags=re.I).strip()
    parts = [project.number.replace("/", "-")]
    if row["thick"] is not None:
        parts.append("S" + _num(row["thick"]))
    if row["grade"]:
        parts.append(row["grade"].replace(".", ","))
    if std:
        parts.append(std)
    return safe_name(" ".join(parts)) or "other"


def safe_name(s: str) -> str:
    return re.sub(r'[\\/:*?"<>|]+', "-", s).strip(" .")[:120]
