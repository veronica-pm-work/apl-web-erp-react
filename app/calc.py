"""«Калькулятор технолога» (27.11.2026, решение владельца; `docs/05` раздел 50, `docs/sources/gavrilov_calcs.md`).

Развёртки листовых деталей по формулам С. Ф. Гаврилова («Расчёты конструктору», гл. «Расчёты развёрток»), с тем, что
владелец счёл полезным из библиотек MicroStep Asper (AirSel / PipeSel — сравнение в `docs/sources/gavrilov_calcs.md`):
деление конуса на сегменты (лист ограничен), линии гиба / разметки отдельным слоем.
Каждая фигура → картинка SVG (как у «Лазер: детали (DXF)»), таблица результатов, DXF (слои CUT — контур, MARK — разметка).

Размеры — мм. Толщина s: развёртка листа считается по СРЕДНЕМУ слою (средний слой при гибке не меняет длину, Гаврилов
с. 192); s = 0 — тонкий лист / разметка по наружной поверхности готовой трубы.
Модуль `calc` по умолчанию никому не открыт — IT включает лично («Индивидуальные» модули человека).
"""
import io
import math

from flask import Blueprint, abort, flash, redirect, render_template, request, send_file, url_for

from .menu import module_required

bp = Blueprint("calc", __name__)
STEEL = 7.85e-6  # кг / мм³ (7,85 т/м³)


def _area(poly) -> float:
    return abs(sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]))) / 2


def _bbox(polys):
    xs = [x for p in polys for x, _ in p]
    ys = [y for p in polys for _, y in p]
    return min(xs), min(ys), max(xs), max(ys)


def _result(cut, marks, rows, s):
    x0, y0, x1, y1 = _bbox(cut)
    area = sum(_area(p) for p in cut)
    rows = rows + [("Габарит заготовки", f"{x1 - x0:.1f} × {y1 - y0:.1f}", "мм"),
                   ("Площадь развёртки", f"{area / 1e6:.4f}", "м²")]
    if s:
        rows.append(("Масса (сталь 7,85)", f"{area * s * STEEL:.2f}", "кг"))
    return {"cut": cut, "marks": marks, "rows": rows}


# ---------------------------------------------------------------- 1. усечённый конус

def cone(D1, D2, H, s=0.0, n=1, marks=12):
    """Усечённый конус: D1, D2 — наружные диаметры оснований, H — высота, n — число сегментов развёртки."""
    d1, d2 = max(D1, D2) - s, min(D1, D2) - s
    if H <= 0 or d2 <= 0 or n < 1:
        raise ValueError("нужно H > 0, D > s, сегментов ≥ 1")
    k = (d1 - d2) / 2
    L = math.hypot(H, k)  # образующая
    if k < 1e-9:  # цилиндр — прямоугольник
        w = math.pi * d1 / n
        cut = [[(0, 0), (w, 0), (w, H), (0, H)]]
        return _result(cut, [], [("Цилиндр: развёртка сегмента", f"{w:.1f} × {H:.1f}", "мм")], s)
    Rb = (d1 / 2) * L / k
    Rm = Rb - L
    full = 360 * (d1 / 2) / Rb  # = d1·180/Rb
    seg = math.radians(full / n)
    steps = max(24, int(full / n))
    a0 = math.pi / 2 - seg / 2  # сегмент симметрично вверх
    outer = [(Rb * math.cos(a0 + seg * i / steps), Rb * math.sin(a0 + seg * i / steps)) for i in range(steps + 1)]
    inner = [(Rm * math.cos(a0 + seg * i / steps), Rm * math.sin(a0 + seg * i / steps)) for i in range(steps + 1)]
    cut = [outer + inner[::-1]]
    mk = [[(Rm * math.cos(a0 + seg * j / marks), Rm * math.sin(a0 + seg * j / marks)),
           (Rb * math.cos(a0 + seg * j / marks), Rb * math.sin(a0 + seg * j / marks))] for j in range(1, marks)]
    rows = [("Угол ось — образующая", f"{math.degrees(math.atan(k / H)):.4f}", "°"),
            ("Длина образующей", f"{L:.3f}", "мм"),
            ("Большой радиус развёртки Rb", f"{Rb:.3f}", "мм"),
            ("Малый радиус развёртки Rm", f"{Rm:.3f}", "мм"),
            ("Полный угол развёртки", f"{full:.4f}", "°"),
            ("Угол сегмента", f"{full / n:.4f}", "°"),
            ("Большая хорда сегмента", f"{2 * Rb * math.sin(seg / 2):.2f}", "мм"),
            ("Малая хорда сегмента", f"{2 * Rm * math.sin(seg / 2):.2f}", "мм")]
    return _result(cut, mk, rows, s)


# ---------------------------------------------------------------- 2. переход прямоугольник — круг (триангуляция)

def _place(P, Q, dP, dQ, opp):
    """Третья вершина треугольника по двум сторонам — с другой стороны ребра PQ, чем opp (развёртка полосы)."""
    dx, dy = Q[0] - P[0], Q[1] - P[1]
    d = math.hypot(dx, dy)
    a = (dP * dP - dQ * dQ + d * d) / (2 * d)
    h = math.sqrt(max(dP * dP - a * a, 0.0))
    mx, my = P[0] + a * dx / d, P[1] + a * dy / d
    c1 = (mx - h * dy / d, my + h * dx / d)
    c2 = (mx + h * dy / d, my - h * dx / d)
    side = lambda X: (Q[0] - P[0]) * (X[1] - P[1]) - (Q[1] - P[1]) * (X[0] - P[0])  # noqa: E731
    return c1 if side(c1) * side(opp) <= 0 else c2


def rect_round(A, B, D, H, s=0.0, n=8):
    """Переход «прямоугольник A×B (низ) — круг D (верх)», соосный, высота H. Шов — посередине стороны B.
    Метод треугольников (Гаврилов: «Расчёт развёртки математическим методом» — истинные длины отрезков)."""
    a, b, r = (A - s) / 2, (B - s) / 2, (D - s) / 2
    if min(a, b, r, H) <= 0:
        raise ValueError("нужно A, B, D больше толщины, H > 0")
    C = [(a, b, 0), (-a, b, 0), (-a, -b, 0), (a, -b, 0)]
    T = [(r * math.cos(2 * math.pi * k / (4 * n)), r * math.sin(2 * math.pi * k / (4 * n)), H) for k in range(4 * n + 1)]
    S = (a, 0, 0)
    dist = lambda p, q: math.dist(p, q)  # noqa: E731
    # первый треугольник S0 – T0 – C1
    p = {"S0": (0.0, 0.0), "T0": (0.0, dist(S, T[0]))}
    p["C0"] = _place(p["S0"], p["T0"], dist(S, C[0]), dist(T[0], C[0]), (1.0, 0.5))
    last = "S0"
    marks = []
    for q in range(4):
        cid = f"C{q}"
        for k in range(q * n, (q + 1) * n):  # веер из угла q
            p[f"T{k + 1}"] = _place(p[cid], p[f"T{k}"], dist(C[q], T[k + 1]), dist(T[k], T[k + 1]), p[last])
            last = f"T{k}"
            marks.append([p[cid], p[f"T{k + 1}"]])
        if q < 3:  # плоский треугольник до следующего угла
            nid = f"C{q + 1}"
            p[nid] = _place(p[cid], p[f"T{(q + 1) * n}"], dist(C[q], C[q + 1]), dist(T[(q + 1) * n], C[q + 1]),
                            p[f"T{(q + 1) * n - 1}"])
            last = cid
            marks.append([p[nid], p[f"T{(q + 1) * n}"]])
    p["S1"] = _place(p["C3"], p[f"T{4 * n}"], dist(C[3], S), dist(T[4 * n], S), p[f"T{4 * n - 1}"])
    marks = marks[:-1]  # последняя линия веера — край развёртки
    top = [p[f"T{k}"] for k in range(4 * n + 1)]
    cut = [[p["S0"], p["C0"], p["C1"], p["C2"], p["C3"], p["S1"]] + top[::-1]]
    rows = [("Сторона на шве (половина B)", f"{dist(S, C[0]):.2f}", "мм"),
            ("Длина шва (S–T)", f"{dist(S, T[0]):.2f}", "мм"),
            ("Ребро угол — круг (наибольшее)", f"{max(dist(C[0], t) for t in T[:n + 1]):.2f}", "мм"),
            ("Деление окружности", f"{4 * n}", "частей")]
    return _result(cut, marks, rows, s)


# ---------------------------------------------------------------- 3. срез трубы под углом

def pipe_cut(D, alpha, L, s=0.0, n=72):
    """Торец трубы, срезанный плоскостью под углом alpha к поперечному сечению; L — длина по короткой стороне.
    Гаврилов с. 192: Y = (R − R·cos Ut)·tan U, X = D·π·Ut/360 (D — средний для листа, наружный для разметки трубы)."""
    if not (0 <= alpha < 80) or D <= s:
        raise ValueError("угол 0…80°, D > s")
    Dm = D - s
    R = Dm / 2
    w = math.pi * Dm
    curve = [(Dm * math.pi * (360 * i / n) / 360, L + (R - R * math.cos(math.radians(360 * i / n))) *
              math.tan(math.radians(alpha))) for i in range(n + 1)]
    cut = [[(0, 0), (w, 0)] + curve[::-1]]
    marks = [[(x, 0), (x, y)] for x, y in curve[n // 12::n // 12][:-1]]  # 12 образующих разметки
    rows = [("Длина развёртки (окружность)", f"{w:.2f}", "мм"),
            ("Короткая сторона", f"{L:.2f}", "мм"),
            ("Длинная сторона", f"{L + Dm * math.tan(math.radians(alpha)):.2f}", "мм")]
    return _result(cut, marks, rows, s)


# ---------------------------------------------------------------- 4. врезка трубы в трубу

def pipe_branch(D, d, beta, Lb, s=0.0, n=72):
    """Врезка трубы d в трубу D под углом beta между осями (90° — тройник), оси пересекаются.
    Торец врезаемой: расчёт по внутренней поверхности (Гаврилов с. 222), шаблон — по наружной (обмотка);
    отверстие в основной трубе — по наружной поверхности. Lb — длина врезаемой от самой низкой точки торца."""
    if d > D or not (15 <= beta <= 90) or d <= 2 * s:
        raise ValueError("d ≤ D, угол 15…90°, d > 2s")
    R, r, ro = D / 2, d / 2 - s, d / 2
    sb, cb = math.sin(math.radians(beta)), math.cos(math.radians(beta))
    phis = [2 * math.pi * i / n for i in range(n + 1)]
    t = [(math.sqrt(R * R - (r * math.sin(f)) ** 2) - r * math.cos(f) * cb) / sb for f in phis]
    tmin = min(t)
    curve = [(ro * f, Lb + (ti - tmin)) for f, ti in zip(phis, t)]
    w = math.pi * d
    tmpl = [(0, 0), (w, 0)] + curve[::-1]
    hole = []
    for f in phis[:-1]:  # отверстие на развёртке наружной поверхности основной трубы
        y = ro * math.sin(f)
        z = math.sqrt(max(R * R - y * y, 0.0))
        tt = (z - ro * math.cos(f) * cb) / sb
        hole.append((R * math.asin(y / R), tt * cb - ro * math.cos(f) * sb))
    hx0, hy0, hx1, hy1 = _bbox([hole])
    gap = 0.1 * w + 20
    hole = [(x - hx0 + w + gap, y - hy0) for x, y in hole]
    cut = [tmpl, hole]
    marks = [[(x, 0), (x, y)] for x, y in curve[n // 12::n // 12][:-1]]
    rows = [("Шаблон врезаемой: длина (окружность d)", f"{w:.2f}", "мм"),
            ("Шаблон: высота кривой торца", f"{max(t) - tmin:.2f}", "мм"),
            ("Отверстие в основной: вдоль оси", f"{hy1 - hy0:.2f}", "мм"),
            ("Отверстие в основной: по окружности", f"{hx1 - hx0:.2f}", "мм")]
    res = _result([tmpl], marks, rows, s)
    res["cut"] = cut
    return res


def cone_ecc(D1, D2, H, Tx=0.0, c1=0.0, c2=0.0, s=0.0, n=1, seam=0.0, N=96):
    """Конус со смещением оси (как Asper AirSel KKRED, 27.11.2026 — для сравнения): основание D1 (центр 0), вершина D2
    (центр сдвинут на Tx), высота H; c1 / c2 — цилиндрические пояски внизу / вверху (отдельные развёртки);
    n сегментов; seam — положение шва, ° от стороны смещения. Метод треугольников (образующие при равных углах).
    При Tx = 0 совпадает с «Усечённым конусом» (Гаврилов)."""
    r1, r2 = (D1 - s) / 2, (D2 - s) / 2
    if min(r1, r2, H) <= 0 or n < 1:
        raise ValueError("нужно D > s, H > 0, сегментов ≥ 1")
    a0 = math.radians(seam)
    B = [(r1 * math.cos(a0 + 2 * math.pi * k / N), r1 * math.sin(a0 + 2 * math.pi * k / N), 0.0) for k in range(N + 1)]
    T = [(Tx + r2 * math.cos(a0 + 2 * math.pi * k / N), r2 * math.sin(a0 + 2 * math.pi * k / N), H) for k in range(N + 1)]
    per = N // n
    cut, marks, x_off, gens = [], [], 0.0, []
    for g in range(n):
        ks = range(g * per, N if g == n - 1 else (g + 1) * per)
        k0 = ks[0]
        b2 = {k0: (0.0, 0.0)}
        t2 = {k0: (0.0, math.dist(B[k0], T[k0]))}
        prev = (-1.0, t2[k0][1] / 2)
        for k in ks:
            b2[k + 1] = _place(b2[k], t2[k], math.dist(B[k], B[k + 1]), math.dist(T[k], B[k + 1]), prev)
            t2[k + 1] = _place(t2[k], b2[k + 1], math.dist(T[k], T[k + 1]), math.dist(B[k + 1], T[k + 1]), b2[k])
            prev = t2[k]
        keys = sorted(b2)
        poly = [b2[k] for k in keys] + [t2[k] for k in keys[::-1]]
        x0, y0, x1, _ = _bbox([poly])
        shift = x_off - x0
        poly = [(x + shift, y - y0) for x, y in poly]
        cut.append(poly)
        step = max(1, len(keys) // 8)
        marks += [[(b2[k][0] + shift, b2[k][1] - y0), (t2[k][0] + shift, t2[k][1] - y0)] for k in keys[step:-1:step]]
        gens += [math.dist(B[k], T[k]) for k in keys]
        x_off += (x1 - x0) + 30
    y = -30.0
    for c, r in ((c1, r1), (c2, r2)):  # пояски — прямоугольники πd × c под развёрткой конуса (отдельные детали)
        if c > 0:
            cut.append([(0, y - c), (2 * math.pi * r, y - c), (2 * math.pi * r, y), (0, y)])
            y -= c + 30
    rows = [("Образующая наименьшая", f"{min(gens):.2f}", "мм"), ("Образующая наибольшая", f"{max(gens):.2f}", "мм"),
            ("Смещение оси Tx", f"{Tx:g}", "мм"), ("Сегментов", f"{n}", "шт")]
    if c1 > 0:
        rows.append(("Поясок нижний (развёртка)", f"{2 * math.pi * r1:.1f} × {c1:g}", "мм"))
    if c2 > 0:
        rows.append(("Поясок верхний (развёртка)", f"{2 * math.pi * r2:.1f} × {c2:g}", "мм"))
    return _result(cut, marks, rows, s)


SHAPES = {
    "cone": {"t": "Усечённый конус", "fn": cone, "src": "Гаврилов, с. 201–206; Asper AirSel KKRED / KONUS",
             "par": [("D1", "Диаметр основания (наружный)", 1000), ("D2", "Диаметр вершины (наружный)", 500),
                     ("H", "Высота", 700), ("s", "Толщина листа (0 — тонкий)", 0), ("n", "Сегментов развёртки", 2)]},
    "cone_ecc": {"t": "Конус со смещением (как Asper)", "fn": cone_ecc,
                 "src": "Asper AirSel KKRED: Tx, пояски, сегменты, шов — метод треугольников; сравнение с Гавриловым",
                 "par": [("D1", "Диаметр основания (наружный)", 1000), ("D2", "Диаметр вершины (наружный)", 500),
                         ("H", "Высота", 700), ("Tx", "Смещение оси вершины Tx", 200),
                         ("c1", "Поясок внизу, высота (0 — нет)", 50), ("c2", "Поясок вверху, высота (0 — нет)", 50),
                         ("s", "Толщина листа", 0), ("n", "Сегментов развёртки", 2),
                         ("seam", "Шов: угол от стороны смещения, °", 0)]},
    "rect_round": {"t": "Переход прямоугольник — круг", "fn": rect_round,
                   "src": "Гаврилов, с. 188–191; Asper AirSel OKRED", "par": [
                       ("A", "Прямоугольник: сторона A", 600), ("B", "Прямоугольник: сторона B (шов)", 400),
                       ("D", "Диаметр круга", 300), ("H", "Высота", 400), ("s", "Толщина листа", 0),
                       ("n", "Делений на четверть круга", 8)]},
    "pipe_cut": {"t": "Срез трубы под углом", "fn": pipe_cut, "src": "Гаврилов, с. 192–194",
                 "par": [("D", "Диаметр трубы", 1000), ("alpha", "Угол среза к поперечному сечению, °", 30),
                         ("L", "Длина по короткой стороне", 200), ("s", "Толщина (0 — разметка по трубе)", 0)]},
    "pipe_branch": {"t": "Врезка трубы в трубу", "fn": pipe_branch,
                    "src": "Гаврилов, с. 194–200; Asper PipeSel PIPES", "par": [
                        ("D", "Основная труба D (наружный)", 219.1), ("d", "Врезаемая труба d (наружный)", 114.3),
                        ("beta", "Угол между осями, °", 90), ("Lb", "Длина врезаемой от низкой точки", 150),
                        ("s", "Толщина стенки врезаемой", 4)]},
}


def run(shape: str, form) -> tuple:
    sh = SHAPES[shape]
    vals, err = {}, ""
    for key, _, default in sh["par"]:
        raw = (form.get(key) or str(default)).replace(",", ".").strip()
        try:
            vals[key] = int(float(raw)) if key == "n" else float(raw)
        except ValueError:
            err = f"«{raw}» — не число"
    if err:
        return vals, None, err
    try:
        return vals, sh["fn"](**vals), ""
    except (ValueError, ZeroDivisionError) as exc:
        return vals, None, str(exc)


def svg(res, size=520) -> str:
    """Картинка: контур — линией currentColor (как DXF-модуль), разметка — пунктиром."""
    x0, y0, x1, y1 = _bbox(res["cut"] + res["marks"])
    w, h = max(x1 - x0, 1e-6), max(y1 - y0, 1e-6)
    k = (size - 20) / max(w, h)
    tf = lambda p: f"{(p[0] - x0) * k + 10:.1f},{(y1 - p[1]) * k + 10:.1f}"  # noqa: E731
    W, Hh = w * k + 20, h * k + 20
    out = [f'<svg class="calc-svg" viewBox="0 0 {W:.0f} {Hh:.0f}" xmlns="http://www.w3.org/2000/svg">',
           '<g fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" '
           'vector-effect="non-scaling-stroke">']
    out += [f'<polygon points="{" ".join(tf(p) for p in poly)}"/>' for poly in res["cut"]]
    out.append('</g><g fill="none" stroke="currentColor" stroke-width="0.8" stroke-dasharray="4 3" opacity=".55">')
    out += [f'<polyline points="{" ".join(tf(p) for p in line)}"/>' for line in res["marks"]]
    out.append("</g></svg>")
    return "".join(out)


def dxf_bytes(res) -> bytes:
    import ezdxf

    doc = ezdxf.new("R2010")
    doc.units = ezdxf.units.MM
    doc.layers.add("CUT", color=7)
    doc.layers.add("MARK", color=3, linetype="DASHED")
    msp = doc.modelspace()
    for poly in res["cut"]:
        msp.add_lwpolyline(poly, close=True, dxfattribs={"layer": "CUT"})
    for line in res["marks"]:
        msp.add_lwpolyline(line, dxfattribs={"layer": "MARK"})
    buf = io.StringIO()
    doc.write(buf)
    return buf.getvalue().encode("utf-8")


@bp.get("/calc")
@module_required("calc")
def index():
    return render_template("calc.html", shapes=SHAPES, shape=None)


@bp.get("/calc/<shape>")
@module_required("calc")
def shape_page(shape):
    if shape not in SHAPES:
        abort(404)
    vals, res, err = run(shape, request.args)
    return render_template("calc.html", shapes=SHAPES, shape=shape, sh=SHAPES[shape], vals=vals, res=res, err=err,
                           pic=svg(res) if res else "")


@bp.get("/calc/<shape>.dxf")
@module_required("calc")
def shape_dxf(shape):
    if shape not in SHAPES:
        abort(404)
    vals, res, err = run(shape, request.args)
    if not res:
        abort(400)
    name = shape + "_" + "_".join(f"{k}{v:g}" for k, v in vals.items()) + ".dxf"
    return send_file(io.BytesIO(dxf_bytes(res)), as_attachment=True, download_name=name, mimetype="application/dxf")


# ---------------------------------------------------------------- окно «Проверка DXF» технолога (27.11.2026)

# ---------------------------------------------------------------- справочники: материалы и толщины листа (27.11.2026)

# Плотность при 20 °C, кг/дм³ — EN 10088-1 (нерж.: 1.4301 7,9; 1.4401/1.4404 8,0; дуплекс 1.4462 / 1.4410 7,8),
# конструкционная сталь — 7,85. Цена €/кг — ПРИМЕРНАЯ (Excel «Расчёт цены резки»), проверить у снабжения.
MATERIALS = {  # название: (плотность, €/кг, источник плотности)
    "S235": (7.85, 1.20, "сталь 7,85"), "S355": (7.85, 1.30, "сталь 7,85"), "16Mo3 / P265": (7.85, 1.80, "сталь 7,85"),
    "1.4301 (304)": (7.90, 3.80, "EN 10088-1"), "1.4307 (304L)": (7.90, 3.90, "EN 10088-1"),
    "1.4541 (321)": (7.90, 4.20, "EN 10088-1"), "1.4401 (316)": (8.00, 5.00, "EN 10088-1"),
    "1.4404 (316L)": (8.00, 5.00, "EN 10088-1"), "1.4571 (316Ti)": (8.00, 5.20, "EN 10088-1"),
    "1.4462 (2205 дуплекс)": (7.80, 6.50, "EN 10088-1"), "1.4410 (2507 супердуплекс)": (7.80, 9.00, "EN 10088-1"),
    "1.4835 (253MA)": (7.80, 7.00, "уточнить по сертификату"), "Алюминий": (2.70, 4.50, "справочно 2,7"),
}
# Типовой складской ряд толщин листа, мм (EN 10029 задаёт допуски, а не ряд; дополнить по каталогу поставщика)
THICKNESSES = [0.5, 0.8, 1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10, 12, 15, 16, 20, 25, 30, 35, 40, 45, 50]

# Цена детали (27.11.2026): правила и стартовые значения — Excel «Расчёт цены резки» (price/build.py):
# материал = m·(1+отход)·€/кг − m·отход·лом; время = рез / скорость(толщина) + пробивки × время пробивки;
# резка = время × €/ч; цена = MAX(мин. цена; (материал + резка + доп.) × (1 + наценка)). Скорости — из расчёта Palu
# (ЗАМЕНИТЬ данными станков APL), ставки 60 €/ч, цены материалов — примерные (проверить у снабжения).
PRICE = {
    "machines": {
        "Плазма": {"rate": 60, "table": [(1, 7000, 0.3), (2, 7000, 0.3), (3, 6500, 0.2), (4, 5900, 0.3), (5, 4600, 0.3),
                                        (6, 4070, 0.3), (8, 3000, 0.3), (10, 2650, 0.4), (12, 2200, 0.5),
                                        (14, 1850, 0.5), (15, 1690, 0.8), (16, 1600, 0.9), (18, 500, 17),
                                        (20, 500, 20), (25, 460, 23), (30, 450, 20), (35, 430, 22), (40, 400, 23),
                                        (50, 360, 25), (60, 330, 25), (80, 300, 40), (100, 200, 37)]},
        "Лазер": {"rate": 60, "table": [(1, 3500, 0.3), (1.5, 3500, 0.4), (2, 3000, 0.5), (3, 2200, 1.5),
                                       (4, 2200, 3), (5, 2000, 3.5), (6, 2000, 4), (8, 1800, 6), (10, 1600, 6.5),
                                       (12, 1400, 7), (14, 950, 8), (15, 900, 13), (16, 900, 10), (18, 700, 10),
                                       (20, 600, 12)]},
    },
    "materials": {k: v[:2] for k, v in MATERIALS.items()},
    "waste": 25, "scrap": 0.20, "markup": 15, "min": 5.0, "vat": 24, "extra": 0.0,
    # способ 2 — как в отчётах CypNest (PriceReport, папка PDF → Plate): металл по весу + € за пробивку + € за метр реза
    "cyp_pierce": 0.10, "cyp_m": 1.00,
}

_QTY_RE = __import__("re").compile(r"(?:[_\s-](\d{1,4})\s*(?:шт|pcs|kpl)|[_\s-]x(\d{1,4})(?=\.|_|$))", 2)


def guess_qty(name: str) -> int:
    """Количество из имени файла: «…_4шт.dxf», «… 2 pcs.dxf», «…_x3.dxf»; иначе 1."""
    m = _QTY_RE.search(name)
    return int(m.group(1) or m.group(2)) if m else 1


def _upload():
    """Загруженные DXF / ZIP → (token, строки анализа, пропущенные). Разбор сохраняется для выгрузки Excel."""
    import json
    import os
    import uuid

    from .dxf_view import analyze
    from .production import _dxf_incoming
    from .production_store import uploads_dir

    files, skipped = _dxf_incoming(request.files.getlist("file"))
    if not files:
        return None, [], skipped
    token = uuid.uuid4().hex
    folder = uploads_dir("calcdxf", token)
    rows = []
    for i, (name, data) in enumerate(files):
        path = os.path.join(folder, f"{i}.dxf")
        with open(path, "wb") as fh:
            fh.write(data)
        rows.append({"name": name, "qty": guess_qty(name), **analyze(path)})
    rows.sort(key=lambda r: r["name"].lower())
    with open(os.path.join(folder, "rows.json"), "w", encoding="utf-8") as fh:
        json.dump([{k: v for k, v in r.items() if k not in ("svg", "text")} for r in rows], fh, ensure_ascii=False)
    return token, rows, skipped


def _page(mode):
    ctx = {"shapes": SHAPES, "shape": mode, "price": PRICE, "materials": MATERIALS, "thicknesses": THICKNESSES,
           "rows": None, "skipped": [], "token": ""}
    if request.method == "POST":
        token, rows, skipped = _upload()
        if not token:
            flash("Выберите DXF или ZIP с DXF." + (" " + "; ".join(skipped) if skipped else ""), "warning")
            return redirect(url_for("calc.dxf_check" if mode == "dxf" else "calc.price_page"))
        ctx.update(rows=rows, skipped=skipped, token=token)
    return render_template("calc.html", **ctx)


@bp.route("/calc/dxf", methods=["GET", "POST"])
@module_required("calc")
def dxf_check():
    """«Проверка DXF» (без цены): картинка, габарит, рез, пробивки, площадь нетто, вес по материалу и толщине."""
    return _page("dxf")


@bp.route("/calc/price", methods=["GET", "POST"])
@module_required("calc")
def price_page():
    """«Цена деталей»: то же + цена по правилам Excel цены резки; «⬇ Excel для заказчика»."""
    return _page("price")


def part_price(r: dict, p: dict) -> dict:
    """Расчёт одной детали — те же формулы, что в браузере (calc.html).
    Способ «time» (Excel цены резки): резка = (рез / скорость + пробивки × время пробивки) × ставка.
    Способ «cyp» (как CypNest): резка = пробивки × €/пробивку + рез, м × €/м. Материал и наценка — одинаково."""
    m1 = (r.get("area") or 0) * p["s"] * p["dens"] / 1e6
    t1 = ((r.get("cut_len") or 0) / p["v"] if p["v"] else 0) + (r.get("pierces") or 0) * p["pt"] / 60
    mat = m1 * (1 + p["w"]) * p["kg"] - m1 * p["w"] * p["scrap"]
    if p.get("method") == "cyp":
        cut = (r.get("pierces") or 0) * p["cp"] + (r.get("cut_len") or 0) / 1000 * p["cm"]
    else:
        cut = t1 / 60 * p["rate"]
    price = max(p["min"], (mat + cut + p["extra"]) * (1 + p["mu"]))
    return {"mass": m1, "time": t1, "mat": mat, "cut": cut, "price": round(price, 2)}


@bp.post("/calc/price/<token>.xlsx")
@module_required("calc")
def price_xlsx(token):
    """Excel: лист «Предложение» для заказчика (деталь, материал, толщина, кол-во, цена, сумма, НДС — формулами);
    с галочкой «с расчётом» — ещё лист «Расчёт» (вес, рез, время, материал, резка) — внутренний, заказчику не отдавать."""
    import json
    import os
    import re as _re

    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    from .production_store import uploads_dir

    if not _re.fullmatch(r"[0-9a-f]{32}", token):
        abort(404)
    path = os.path.join(uploads_dir("calcdxf", token), "rows.json")
    if not os.path.exists(path):
        abort(404)
    with open(path, encoding="utf-8") as fh:
        rows = json.load(fh)
    f = request.form
    num = lambda k, d=0.0: float((f.get(k) or str(d)).replace(",", ".") or d)  # noqa: E731
    p = {"s": num("s"), "dens": num("dens"), "kg": num("pkg"), "rate": num("prate"), "v": num("pv"), "pt": num("ppt"),
         "w": num("pw") / 100, "scrap": num("psc"), "extra": num("pex"), "mu": num("pmu") / 100, "min": num("pmin"),
         "vat": num("pvat") / 100, "method": f.get("method", "time"), "cp": num("pcp"), "cm": num("pcm")}
    mat_name, machine = f.get("pmat", ""), f.get("pm", "")
    F = "Arial"
    hdr = PatternFill("solid", fgColor="4A6FA5")
    thin = Side(style="thin", color="C0C0C0")
    box = Border(left=thin, right=thin, top=thin, bottom=thin)
    eur = '#,##0.00 "€"'
    wb = Workbook()
    ws = wb.active
    ws.title = "Предложение"
    ws["A1"] = "Hinnapakkumine / Предложение"
    ws["A1"].font = Font(name=F, bold=True, size=14, color="4A6FA5")
    for r, lab in enumerate(("Klient / Заказчик", "Pakkumise nr / № предложения", "Kuupäev / Дата"), start=3):
        ws.cell(r, 1, lab).font = Font(name=F, bold=True)
        ws.cell(r, 2).fill = PatternFill("solid", fgColor="D4E4F7")
    head = ["Nr", "Detail / Деталь", "Materjal / Материал", "Paksus / Толщина, мм", "Kogus / Кол-во",
            "Hind / Цена, €/шт", "Summa / Сумма, €"]
    top = 7
    for c, h in enumerate(head, 1):
        cell = ws.cell(top, c, h)
        cell.font = Font(name=F, bold=True, color="FFFFFF")
        cell.fill, cell.border = hdr, box
        cell.alignment = Alignment(wrap_text=True, vertical="center")
    calc_rows = []
    for i, r in enumerate(rows):
        q = int(num(f"q{i}", r.get("qty") or 1))
        res = part_price(r, p)
        calc_rows.append((r, q, res))
        rr = top + 1 + i
        vals = [i + 1, os.path.splitext(r["name"])[0], mat_name, p["s"], q, res["price"], f"=E{rr}*F{rr}"]
        for c, v in enumerate(vals, 1):
            cell = ws.cell(rr, c, v)
            cell.font, cell.border = Font(name=F, size=10), box
        ws.cell(rr, 6).number_format = ws.cell(rr, 7).number_format = eur
    last = top + len(rows)
    tot = [("Kokku / Итого без НДС", f"=SUM(G{top + 1}:G{last})"),
           (f"KM / НДС {p['vat'] * 100:g}%", f"=G{last + 1}*{p['vat']}"),
           ("Kokku / Итого с НДС", f"=G{last + 1}+G{last + 2}")]
    for k, (lab, fx) in enumerate(tot, 1):
        ws.cell(last + k, 6, lab).font = Font(name=F, bold=True)
        c = ws.cell(last + k, 7, fx)
        c.font, c.number_format = Font(name=F, bold=True), eur
    ws.cell(last + 5, 1, "Hinnad kehtivad 30 päeva. / Цены действительны 30 дней.").font = Font(name=F, size=9, italic=True)
    for col, w in zip("ABCDEFG", (5, 34, 26, 12, 10, 14, 16)):
        ws.column_dimensions[col].width = w
    if f.get("internal") == "1":
        wi = wb.create_sheet("Расчёт (внутр.)")
        wi.append(["Способ: " + ("CypNest (€/пробивку + €/м)" if p["method"] == "cyp" else "по времени станка"),
                   f"€/пробивку {p['cp']:g}", f"€/м {p['cm']:g}"])
        wi.append([f"Станок: {machine}", f"Материал: {mat_name}", f"Толщина {p['s']:g} мм", f"Плотность {p['dens']:g}",
                   f"{p['kg']:g} €/кг", f"Ставка {p['rate']:g} €/ч", f"Скорость {p['v']:g} мм/мин",
                   f"Пробивка {p['pt']:g} с", f"Отход {p['w'] * 100:g}%", f"Наценка {p['mu'] * 100:g}%"])
        wi.append(["Деталь", "Кол-во", "Габарит, мм", "Рез, м", "Пробивок", "Площадь, м²", "Вес 1 шт, кг",
                   "Время 1 шт, мин", "Материал, €", "Резка, €", "Цена 1 шт, €", "Сумма, €"])
        for r, q, res in calc_rows:
            wi.append([r["name"], q, f"{r.get('bbox_w') or 0:.1f} × {r.get('bbox_h') or 0:.1f}",
                       round((r.get("cut_len") or 0) / 1000, 3), r.get("pierces") or 0,
                       round((r.get("area") or 0) / 1e6, 4), round(res["mass"], 3), round(res["time"], 2),
                       round(res["mat"], 2), round(res["cut"], 2), res["price"], round(res["price"] * q, 2)])
        for row in wi.iter_rows():
            for c in row:
                c.font = Font(name=F, size=10)
        for c in wi[3]:
            c.font, c.fill = Font(name=F, bold=True, color="FFFFFF"), hdr
        wi.column_dimensions["A"].width = 34
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name="Pakkumine_hind.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ---------------------------------------------------------------- «Каталог фигур» (27.11.2026, app/shape_catalog.py)

@bp.get("/calc/catalog")
@module_required("calc")
def catalog():
    from .models import ShapeCatalog
    from .shape_catalog import LIBS, seed

    seed()
    lib = request.args.get("lib", "")
    flt = request.args.get("f", "")
    q = ShapeCatalog.query
    if lib in LIBS:
        q = q.filter_by(lib=lib)
    if flt == "done":
        q = q.filter(ShapeCatalog.calc_key != "")
    elif flt == "need":
        q = q.filter_by(need=True)
    items = q.order_by(ShapeCatalog.sort).all()
    pics = {}
    for k in {i.calc_key for i in items if i.calc_key in SHAPES}:
        _, res, _ = run(k, {})
        pics[k] = svg(res, size=160) if res else ""
    counts = {"all": ShapeCatalog.query.count(),
              "done": ShapeCatalog.query.filter(ShapeCatalog.calc_key != "").count(),
              "need": ShapeCatalog.query.filter_by(need=True).count()}
    return render_template("calc.html", shapes=SHAPES, shape="catalog", items=items, libs=LIBS, lib=lib, f=flt,
                           pics=pics, counts=counts)


@bp.post("/calc/catalog/<int:item_id>")
@module_required("calc")
def catalog_edit(item_id):
    """Технолог: «Нужно APL» (в очередь на реализацию) и примечание."""
    from flask_login import current_user

    from .extensions import db
    from .models import ShapeCatalog

    it = db.get_or_404(ShapeCatalog, item_id)
    it.need = request.form.get("need") == "1"
    it.note = (request.form.get("note") or "").strip()[:300]
    it.updated_by_id = current_user.id
    db.session.commit()
    return redirect(url_for("calc.catalog", lib=request.form.get("lib", ""), f=request.form.get("f", "")) + f"#s{it.id}")


# ---------------------------------------------------------------- «Раскладка»: листы и трубы (27.11.2026, app/nesting.py)

@bp.route("/calc/nest", methods=["GET", "POST"])
@module_required("calc")
def nest():
    import json
    import os
    import uuid

    from .blanks import launched_ids
    from .dxf_view import outer_outline
    from .models import Project
    from .nesting import BARS, SHEETS, bar_svg, cuts_text, linear, parse_lines, project_pieces, sheet_svg, sheets
    from .production import _dxf_incoming
    from .production_store import uploads_dir

    mode = request.values.get("m", "sheet")
    f = request.form
    num = lambda k, d: float((f.get(k) or str(d)).replace(",", ".") or d)  # noqa: E731
    ctx = {"shapes": SHAPES, "shape": "nest", "mode": mode, "sheet_sizes": SHEETS, "bars_std": BARS, "f": f,
           "projects": Project.query.filter(Project.id.in_(launched_ids() or [0])).order_by(Project.number).all(),
           "res": None, "groups": None, "svgs": [], "token": ""}
    if request.method == "POST" and mode == "sheet":
        files, skipped = _dxf_incoming(request.files.getlist("file"))
        if not files:
            flash("Выберите DXF или ZIP с DXF." + (" " + "; ".join(skipped) if skipped else ""), "warning")
            return redirect(url_for("calc.nest"))
        token = uuid.uuid4().hex
        folder = uploads_dir("calcnest", token)
        parts, bad = [], []
        for i, (name, data) in enumerate(files):
            path = os.path.join(folder, f"{i}.dxf")
            with open(path, "wb") as fh:
                fh.write(data)
            ol = outer_outline(path)
            if ol and len(ol) >= 3:
                parts.append((os.path.splitext(name)[0], ol, guess_qty(name)))
            else:
                bad.append(name)
        size = f.get("size", "3000 × 1500")
        sw, sh = SHEETS.get(size) or (num("sw", 3000), num("sh", 1500))
        rot = {"4": (0, 90, 180, 270), "2": (0, 180), "0": (0,)}.get(f.get("rot", "4"), (0, 90, 180, 270))
        res = sheets(parts, sw, sh, num("gap", 10), rot, precise=f.get("precise") == "1")
        if not res.get("error"):
            with open(os.path.join(folder, "nest.json"), "w", encoding="utf-8") as fh:
                json.dump(res, fh)
            ctx["legend"] = sorted({n for s_ in res["sheets"] for n, _ in s_["placed"]})
            ctx["svgs"] = [sheet_svg(res, s_, legend=ctx["legend"]) for s_ in res["sheets"]]
        ctx.update(res=res, token=token, bad=bad + skipped, parts=parts)
    elif request.method == "POST" and mode == "bar":
        stock = num("stock_custom", 0) or num("stock", 6000)
        if f.get("project"):
            groups = project_pieces(int(f.get("project")))
        else:
            groups = {f.get("label") or "Список": parse_lines(f.get("lines", ""))}
        ctx["groups"] = [(mat, linear(pcs, stock, num("kerf", 3), num("trim", 0))) for mat, pcs in groups.items() if pcs]
        ctx["bar_svg"], ctx["cuts_text"] = bar_svg, cuts_text
    return render_template("calc.html", **ctx)


@bp.get("/calc/nest/<token>.dxf")
@module_required("calc")
def nest_dxf(token):
    """DXF раскладки: листы рядом (слой SHEET — контур листа, CUT — детали), для просмотра / проверки."""
    import json
    import os
    import re as _re

    import ezdxf

    from .production_store import uploads_dir

    if not _re.fullmatch(r"[0-9a-f]{32}", token):
        abort(404)
    path = os.path.join(uploads_dir("calcnest", token), "nest.json")
    if not os.path.exists(path):
        abort(404)
    with open(path, encoding="utf-8") as fh:
        res = json.load(fh)
    doc = ezdxf.new("R2010")
    doc.units = ezdxf.units.MM
    doc.layers.add("SHEET", color=8)
    doc.layers.add("CUT", color=7)
    msp = doc.modelspace()
    for i, s_ in enumerate(res["sheets"]):
        dx = i * (res["sw"] + 200)
        msp.add_lwpolyline([(dx, 0), (dx + res["sw"], 0), (dx + res["sw"], res["sh"]), (dx, res["sh"])], close=True,
                           dxfattribs={"layer": "SHEET"})
        for _, poly in s_["placed"]:
            msp.add_lwpolyline([(x + dx, y) for x, y in poly], close=True, dxfattribs={"layer": "CUT"})
    buf = io.StringIO()
    doc.write(buf)
    return send_file(io.BytesIO(buf.getvalue().encode("utf-8")), as_attachment=True, download_name="raskladka.dxf",
                     mimetype="application/dxf")
