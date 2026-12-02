"""«Нормы и загрузка» (22.11.2026, v2): сколько работы в очереди каждого участка — в часах и рабочих днях.
Информационный модуль: на работу программы не влияет. Вводит координатор производства, замена — IT.

Как считается время работы позиции (способ — по коду работы, NormBasis; по умолчанию DEFAULT_BASIS):
* sheet (ЛР, ПЛА, ПЛР) — по резу листа: длина реза = периметр заготовки × «коэффициент контура»; время =
  длина / скорость реза по толщине + врезки × (время врезки на 1 мм × толщина) + снять / уложить. Таблица скоростей —
  ориентиры для волоконного лазера (азот, нержавейка); уточнить по паспорту станка. Плазма — та же таблица ×
  коэффициент. Источник подхода: время = длина реза / скорость + врезки × время врезки (практика сметных расчётов).
* saw (П) — по площади среза: площадь сечения (круг, квадрат, полоса, труба, уголок) / скорость пиления (см²/мин;
  нержавейка медленнее углеродистой) + установка на рез. Подход: время = площадь / скорость пиления (Machinery's
  Handbook).
* tube (ТЛ) — по сечению: периметр сечения × резов на деталь / скорость по толщине стенки + снять / уложить.
* kg (СБО, С, СК) — минут на 1 кг массы позиции (норма вводится). СВ (сверлильная, слесари) — на 1 шт.
* piece (остальные) — минут на 1 шт (норма вводится).
Если данных позиции не хватает (нет размеров, толщины) — берётся норма «на шт», если она задана.
«По факту» (без норм): сколько штук участок сделал за последние FACT_DAYS дней по отметкам → на сколько рабочих дней
его очередь. Это ориентир, который сам уточняется по мере отметок.
Очередь: невыполненные работы в запущенных мастером незавершённых частях проектов; остаток = план − факт.
Права: модуль `load`; все нормы и параметры — `load.norms` (координатор, IT); нормы участка — `load.norms_blank`
(заготовительный участок и параметры резки — руководитель участка), `load.norms_weld` (сварка — руководитель
сварочного отдела), `load.norms_asm` (сборка — по решению IT); мощность — `load.capacity` («Изменяет»).
"""
import math
import re
from datetime import timedelta

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user

from .extensions import db
from .fields import can_edit
from .menu import module_required
from .models import (ROLE_BLANK, ROLE_WELD, NormBasis, NormParam, OpNorm, Operation, StationCapacity, Subgroup,
                     User)
from .timeutil import now_utc, to_local

bp = Blueprint("load", __name__)

# СВ — сверлильная: делают слесари своей бригады → «Сборка» (22.11.2026; раньше ошибочно в «Сварке»)
ASM = ("asm", "Сборка", ("СБО", "С", "СВ"))
# сварка — один код СК: вид сварки технолог не указывает (метод — по чертежу и WPS, идея 28 в 11_manual)
WELD = ("weld", "Сварка", ("СК",))
# кто какие нормы правит (кроме «всех норм» load.norms — координатор, IT): заготовительный участок — его руководитель
# (мастер), сварка — руководитель сварочного отдела, сборка — по решению IT (например руководитель производства)
AREA_FIELDS = {"blank": "norms_blank", "weld": "norms_weld", "asm": "norms_asm"}
DEFAULT_HOURS = 8.0
TODAY_N = 8
FACT_DAYS = 30
BASES = {"piece": "минут на 1 шт", "kg": "минут на 1 кг", "sheet": "по резу листа (толщина, размер)",
         "saw": "по площади среза (пила)", "tube": "по сечению (трубный лазер)"}
DEFAULT_BASIS = {"ЛР": "sheet", "ПЛА": "sheet", "ПЛР": "sheet", "П": "saw", "ТЛ": "tube",
                 "СБО": "kg", "С": "kg", "СВ": "piece", "СК": "kg"}
# скорость реза, м/мин, по толщине (мм) — ориентир волоконного лазера ~6 кВт, азот, нержавейка; уточнить по станку
SPEED_T = [1, 2, 3, 4, 5, 6, 8, 10, 12, 15, 20, 25, 30]
SPEED_V = [30, 18, 10, 7, 5, 3.5, 2.2, 1.5, 1.0, 0.7, 0.4, 0.25, 0.18]
PARAMS = {  # ключ: (название, по умолчанию, единица, пояснение)
    **{f"v{t}": (f"{t} мм", v, "м/мин", "") for t, v in zip(SPEED_T, SPEED_V)},
    "contour": ("Коэффициент контура", 1.3, "×", "реальная длина реза / периметр заготовки (отверстия, вырезы)"),
    "pierces": ("Врезок на деталь", 2, "шт", "в среднем: наружный контур + отверстия"),
    "pierce_s": ("Время врезки", 0.3, "с/мм", "секунд на 1 мм толщины"),
    "handle": ("Снять / уложить", 0.3, "мин", "на одну деталь листа"),
    "plasma_k": ("Плазма к лазеру", 1.0, "×", "скорость плазмы относительно таблицы лазера"),
    "saw_ss": ("Нержавейка", 20, "см²/мин", "скорость пиления"),
    "saw_cs": ("Углеродистая сталь", 60, "см²/мин", "скорость пиления"),
    "saw_setup": ("Установка", 1.0, "мин", "на один рез"),
    "tube_cuts": ("Резов на деталь", 2, "шт", "обычно 2 — с двух концов"),
    "tube_handle": ("Снять / уложить", 0.5, "мин", "на одну деталь"),
}
PARAM_GROUPS = [("Резка листа — скорость по толщине", [f"v{t}" for t in SPEED_T]),
                ("Резка листа — врезки и обработка", ["contour", "pierces", "pierce_s", "handle", "plasma_k"]),
                ("Пила", ["saw_ss", "saw_cs", "saw_setup"]),
                ("Трубный лазер", ["tube_cuts", "tube_handle"])]


def units():
    from .blanks import OVERVIEW

    return list(OVERVIEW) + [ASM, WELD]


def area_of(code) -> str:
    """Участок кода для прав на нормы: blank — заготовительный участок, weld — сварка, asm — сборка, other — прочее."""
    if code in WELD[2]:
        return "weld"
    if code in ASM[2]:
        return "asm"
    from .blanks import OVERVIEW

    if any(code in codes for _, _, codes in OVERVIEW):
        return "blank"
    return "other"  # прочие работы (контроль, покупка…) — только «все нормы» (координатор, IT)


def can_edit_norm(code) -> bool:
    from flask import has_request_context

    if not has_request_context():
        return False  # расчёт вне запроса (письма, тесты) — без прав на правку
    field = AREA_FIELDS.get(area_of(code))
    return can_edit("load", "norms") or bool(field and can_edit("load", field))


def can_edit_params() -> bool:
    """Параметры расчёта (резка, пила, трубный лазер) — заготовительный участок."""
    return can_edit("load", "norms") or can_edit("load", "norms_blank")


def can_edit_any_norm() -> bool:
    return can_edit("load", "norms") or any(can_edit("load", f) for f in AREA_FIELDS.values())


def params() -> dict:
    p = {k: v[1] for k, v in PARAMS.items()}
    p.update({r.key: r.value for r in NormParam.query.all() if r.key in PARAMS})
    return p


def bases() -> dict:
    b = dict(DEFAULT_BASIS)
    b.update({r.code: r.basis for r in NormBasis.query.all() if r.basis in BASES})
    return b


def _speed(p, t):
    """Скорость реза (м/мин) по толщине — по таблице, между строками — линейно."""
    pts = [(tt, p[f"v{tt}"]) for tt in SPEED_T]
    if t <= pts[0][0]:
        return pts[0][1]
    for (t0, v0), (t1, v1) in zip(pts, pts[1:]):
        if t <= t1:
            return v0 + (v1 - v0) * (t - t0) / (t1 - t0)
    return pts[-1][1]


def _sheet_minutes(comp, code, p):
    from .production import parse_blank, parse_material

    _, _, thick = parse_material(comp.material)
    if not thick:
        return None
    length, width = parse_blank(comp.blank)
    if isinstance(length, float) and isinstance(width, float):
        per = 2 * (length + width)
    else:
        nums = [float(x.replace(",", ".")) for x in re.findall(r"[ØøФ]\s*(\d+(?:[.,]\d+)?)", comp.blank or "")]
        if not nums:
            return None
        per = math.pi * sum(nums)  # круг / кольцо: наружный и внутренний контур
    v = _speed(p, thick) * (p["plasma_k"] if code in ("ПЛА", "ПЛР") else 1)
    cut = per / 1000 * p["contour"] / v if v else 0
    return cut + p["pierces"] * p["pierce_s"] * thick / 60 + p["handle"]


def _section(comp):
    """(вид, площадь среза мм², периметр сечения мм, толщина стенки мм) из «Материала» позиции."""
    from .production import parse_material
    from .profiles import _dims, classify

    c = classify(comp.material)
    if c is None:
        return None
    std, _, _ = parse_material(comp.material)
    d = _dims(std)
    kind = c["kind"]
    if kind == "Круглая труба" and len(d) >= 2:
        D, t = d[0], d[1]
        return kind, math.pi / 4 * (D ** 2 - (D - 2 * t) ** 2), math.pi * D, t
    if kind == "Квадратная / прямоугольная труба" and len(d) >= 3:
        a, b, t = d[0], d[1], d[2]
        return kind, a * b - (a - 2 * t) * (b - 2 * t), 2 * (a + b), t
    if kind == "Уголок" and len(d) >= 3:
        a, b, t = d[0], d[1], d[2]
        return kind, t * (a + b - t), 2 * (a + b), t
    if kind == "Пруток" and d:
        low = (comp.material or "").lower()
        if "round" in low or "круг" in low:
            return kind, math.pi / 4 * d[0] ** 2, math.pi * d[0], d[0]
        a, b = d[0], d[1] if len(d) > 1 else d[0]
        return kind, a * b, 2 * (a + b), min(a, b)
    return None


def _saw_minutes(comp, p):
    from .production import parse_material

    s = _section(comp)
    if s is None:
        return None
    _, grade, _ = parse_material(comp.material)
    rate = p["saw_ss"] if (grade or "").startswith("1.4") else p["saw_cs"]
    return (s[1] / 100) / rate + p["saw_setup"] if rate else None


def _tube_minutes(comp, p):
    s = _section(comp)
    if s is None:
        return None
    v = _speed(p, s[3] or 3)
    return p["tube_cuts"] * (s[2] / 1000) / v + p["tube_handle"] if v else None


def op_minutes(op, basis, norms, p):
    """Минут на 1 штуку этой работы или None (не посчитать)."""
    comp, code = op.component, op.code
    if basis == "sheet":
        m = _sheet_minutes(comp, code, p)
    elif basis == "saw":
        m = _saw_minutes(comp, p)
    elif basis == "tube":
        m = _tube_minutes(comp, p)
    elif basis == "kg":
        n = norms.get(code)
        m = n.minutes * comp.weight if n and comp.weight else None
    else:
        m = None
    if m is None and basis != "kg":
        n = norms.get(code)  # запасной вариант — норма «на шт», если задана
        m = n.minutes if n else None
    return m


def _default_people(uid) -> int:
    if uid in ("asm", "weld"):
        return User.query.filter_by(role=ROLE_WELD).count()
    for sg in Subgroup.query.filter_by(dept_code=ROLE_BLANK).all():
        if uid in {m.module for m in sg.modules}:
            return len(sg.members)
    return 0


def _ops(project_ids):
    from .models import Component, ComponentOperation, Product

    if not project_ids:
        return []
    return (ComponentOperation.query.join(Component, Component.id == ComponentOperation.component_id)
            .join(Product, Product.id == Component.product_id).filter(Product.project_id.in_(list(project_ids))).all())


def summary():
    from .blanks import launched_ids
    from .summary import project_stats

    stats = project_stats()
    open_ids = [pid for pid in launched_ids() if pid in stats and not stats[pid].completed]
    norms = {n.code: n for n in OpNorm.query.all()}
    p, b = params(), bases()
    names = {o.code: (o.name_ru or o.name_en or "") for o in Operation.query.all()}
    caps = {c.unit: c for c in StationCapacity.query.all()}
    unit_of = {c: (uid, title) for uid, title, codes in units() for c in codes}
    # очередь: остаток штук и минут по коду
    q = {}
    for op in _ops(open_ids):
        if op.state == "d":
            continue
        plan = op.qty_plan if op.qty_plan is not None else (op.component.qty or 0)
        left = max((plan or 0) - (op.qty_fact or 0), 0) or (1 if not plan else 0)
        if not left:
            continue
        e = q.setdefault(op.code, {"pcs": 0, "min": 0.0, "pcs_n": 0})
        e["pcs"] += left
        m = op_minutes(op, b.get(op.code, "piece"), norms, p)
        if m is not None:
            e["min"] += m * left
            e["pcs_n"] += left
    # факт за FACT_DAYS дней: штук сделано и рабочих дней по отметкам
    since = now_utc() - timedelta(days=FACT_DAYS)
    fact = {}
    for op in _ops(list(stats)):
        if op.done_at and op.done_at >= since:
            uid = unit_of.get(op.code, (None,))[0]
            if uid:
                f = fact.setdefault(uid, {"pcs": 0, "days": set()})
                f["pcs"] += op.qty_fact or op.qty_plan or op.component.qty or 1
                f["days"].add(to_local(op.done_at).date())
    rows = []
    for uid, title, codes in units():
        pcs = sum(q.get(c, {}).get("pcs", 0) for c in codes)
        pcs_n = sum(q.get(c, {}).get("pcs_n", 0) for c in codes)
        hours = sum(q.get(c, {}).get("min", 0) for c in codes) / 60
        cap = caps.get(uid)
        people = cap.people if cap and cap.people is not None else _default_people(uid)
        per = cap.hours if cap and cap.hours else DEFAULT_HOURS
        day = people * per
        f = fact.get(uid)
        rate = (f["pcs"] / len(f["days"])) if f and f["days"] else None
        rows.append({"id": uid, "title": title, "codes": codes, "pcs": pcs, "hours": hours,
                     "cover": (pcs_n / pcs * 100) if pcs else None, "people": people, "per": per,
                     "auto_people": not (cap and cap.people is not None), "day": day,
                     "days": (hours / day) if day and hours else None,
                     "rate": rate, "fact_days": (pcs / rate) if rate else None,
                     "fact_n": len(f["days"]) if f else 0})
    codes = [{"code": c, "name": names.get(c, ""), "unit": unit_of.get(c, (None, "—"))[1], "pcs": e["pcs"],
              "norm": norms.get(c), "basis": b.get(c, "piece"), "cover": e["pcs_n"] / e["pcs"] * 100 if e["pcs"] else 0,
              "hours": e["min"] / 60, "edit": can_edit_norm(c), "area": area_of(c)}
             for c, e in sorted(q.items(), key=lambda kv: -kv[1]["pcs"])]
    todo = [c for c in codes if c["basis"] in ("piece", "kg") and c["norm"] is None and c["edit"]][:TODAY_N]
    total = sum(e["pcs"] for e in q.values())
    covered = sum(e["pcs_n"] for e in q.values())
    return {"rows": rows, "codes": codes, "todo": todo, "total": total,
            "cover": (covered / total * 100) if total else None, "n_codes": len(codes),
            "n_normed": sum(1 for c in codes if c["cover"] >= 99.5), "params": p, "fact_days": FACT_DAYS}


@bp.get("/load")
@module_required("load")
def index():
    return render_template("load.html", s=summary(), edit_norms=can_edit_any_norm(), edit_params=can_edit_params(),
                           edit_cap=can_edit("load", "capacity"), default_hours=DEFAULT_HOURS, bases=BASES,
                           param_meta=PARAMS, param_groups=PARAM_GROUPS)


def _num(raw):
    raw = (raw or "").strip().replace(",", ".")
    if not raw:
        return None
    try:
        v = float(raw)
    except ValueError:
        return "bad"
    return v if v >= 0 else "bad"


@bp.post("/load/norms")
@module_required("load")
def save_norms():
    """Нормы: norm_<код> (пусто + clear_<код> — снять), способ расчёта basis_<код>. Каждый код — только тот, кто
    вправе менять нормы его участка (иначе поле пропускается)."""
    if not can_edit_any_norm():
        abort(403)
    have = {n.code: n for n in OpNorm.query.all()}
    have_b = {r.code: r for r in NormBasis.query.all()}
    n_set = 0
    for key, raw in request.form.items():
        if key.startswith(("basis_", "norm_")) and not can_edit_norm(key.split("_", 1)[1]):
            continue  # нормы чужого участка
        if key.startswith("basis_"):
            code = key[6:]
            if raw in BASES:
                if raw == DEFAULT_BASIS.get(code, "piece"):
                    if code in have_b:
                        db.session.delete(have_b[code])
                        n_set += 1
                elif code in have_b:
                    if have_b[code].basis != raw:
                        have_b[code].basis = raw
                        n_set += 1
                else:
                    db.session.add(NormBasis(code=code, basis=raw))
                    n_set += 1
            continue
        if not key.startswith("norm_"):
            continue
        code = key[5:]
        v = _num(raw)
        if v == "bad":
            flash(f"{code}: нужна норма числом.", "danger")
            continue
        if v is None:
            if code in have and request.form.get(f"clear_{code}") == "1":
                db.session.delete(have[code])
                n_set += 1
            continue
        if code in have:
            if have[code].minutes != v:
                have[code].minutes, have[code].updated_by = v, current_user
                n_set += 1
        else:
            db.session.add(OpNorm(code=code, minutes=v, updated_by=current_user))
            n_set += 1
    db.session.commit()
    flash(f"Нормы сохранены (изменено: {n_set})." if n_set else "Нормы без изменений.", "success")
    return redirect(url_for("load.index", _anchor=request.form.get("back") or None))


@bp.post("/load/params")
@module_required("load")
def save_params():
    """Параметры расчёта (скорости реза, пиления…): p_<ключ>; пусто — значение по умолчанию."""
    if not can_edit_params():
        abort(403)
    have = {r.key: r for r in NormParam.query.all()}
    for key in PARAMS:
        v = _num(request.form.get(f"p_{key}"))
        if v == "bad" or (v is not None and v <= 0):
            flash(f"«{PARAMS[key][0]}»: нужно положительное число.", "danger")
            continue
        if v is None or v == PARAMS[key][1]:
            if key in have:
                db.session.delete(have[key])
        elif key in have:
            have[key].value, have[key].updated_by_id = v, current_user.id
        else:
            db.session.add(NormParam(key=key, value=v, updated_by_id=current_user.id))
    db.session.commit()
    flash("Параметры расчёта сохранены.", "success")
    return redirect(url_for("load.index", _anchor="params"))


@bp.post("/load/capacity")
@module_required("load")
def save_capacity():
    """Мощность: people_<участок>, hours_<участок>; пусто — по умолчанию (люди подгруппы, 8 часов)."""
    if not can_edit("load", "capacity"):
        abort(403)
    caps = {c.unit: c for c in StationCapacity.query.all()}
    for uid, _, _ in units():
        pp, h = _num(request.form.get(f"people_{uid}")), _num(request.form.get(f"hours_{uid}"))
        if "bad" in (pp, h):
            flash("Мощность: нужны числа (людей, часов в смене).", "danger")
            continue
        c = caps.get(uid)
        if pp is None and h is None:
            if c is not None:
                db.session.delete(c)
            continue
        if c is None:
            c = StationCapacity(unit=uid)
            db.session.add(c)
        c.people = int(pp) if pp is not None else None
        c.hours = h
        c.updated_by_id = current_user.id
    db.session.commit()
    flash("Мощность участков сохранена.", "success")
    return redirect(url_for("load.index", _anchor="cap"))
