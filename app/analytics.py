"""«Аналитика» (22.11.2026): что показывают накопленные отметки — качество данных, выработка участков, время цикла
кооперации и ОТК, соблюдение плановых дат, узкие места. Только чтение; по умолчанию — у IT (модуль `analytics`,
IT может открыть его другим отделам в «Правах доступа»).
Показатель с малым числом наблюдений (< MIN_N) помечается «мало данных» — его нельзя считать достоверным.
Медиана — а не среднее: одна «забытая» отметка не искажает картину.
"""
from datetime import timedelta
from statistics import median

from flask import Blueprint, render_template, request

from .menu import module_required
from .models import ComponentOperation, ComponentOperationMark, OtkEntry, Part, PartCheck, Project
from .timeutil import now_utc, to_local

bp = Blueprint("an", __name__)
MIN_N = 5
PERIODS = (30, 90, 365)


def _days(a, b):
    return (b - a).total_seconds() / 86400 if a and b and b >= a else None


def _stat(values):
    v = [x for x in values if x is not None]
    return {"n": len(v), "med": median(v) if v else None, "max": max(v) if v else None, "few": len(v) < MIN_N}


def data_quality(since):
    from .planning import rows as plan_rows

    ops = ComponentOperation.query.all()
    done = [o for o in ops if o.state == "d"]
    in_system = [o for o in done if o.done_at or o.marks]
    from_file = [o for o in done if not (o.done_at or o.marks) and (o.qty_fact or o.fact_worker)]
    marks = [o.done_at for o in ops if o.done_at] + [m.done_at for m in ComponentOperationMark.query.all()]
    for p in Part.query.all():
        marks += [t for t in (p.received_at, p.inspected_at, p.sheet.sent_at if p.sheet else None,
                              p.order.ordered_at if p.order else None, p.issue.issued_at if p.issue else None) if t]
    weeks = {}
    for t in marks:
        if t >= since:
            d = to_local(t).date()
            wk = d - timedelta(days=d.weekday())
            weeks[wk] = weeks.get(wk, 0) + 1
    pr = plan_rows()
    waiting = [p for p in Part.query.all() if p.order and not p.received_at]
    return {"done": len(done), "in_system": len(in_system), "from_file": len(from_file),
            "system_pct": len(in_system) / len(done) * 100 if done else None,
            "weeks": sorted(weeks.items()), "marks_period": sum(weeks.values()),
            "plans_pct": sum(1 for r in pr if not r["missing"]) / len(pr) * 100 if pr else None, "plans_n": len(pr),
            "exp_pct": sum(1 for p in waiting if p.order.expected) / len(waiting) * 100 if waiting else None,
            "exp_n": len(waiting)}


def output(since):
    """Выработка участков за период: штук, дней с отметками, штук в день; по неделям."""
    from .loadplan import units

    unit_of = {c: (uid, t) for uid, t, codes in units() for c in codes}
    out = {}
    for o in ComponentOperation.query.filter(ComponentOperation.done_at.isnot(None), ComponentOperation.done_at >= since):
        u = unit_of.get(o.code)
        if not u:
            continue
        r = out.setdefault(u[0], {"title": u[1], "pcs": 0, "days": set(), "weeks": {}})
        q = o.qty_fact or o.qty_plan or o.component.qty or 1
        d = to_local(o.done_at).date()
        r["pcs"] += q
        r["days"].add(d)
        wk = d - timedelta(days=d.weekday())
        r["weeks"][wk] = r["weeks"].get(wk, 0) + q
    rows = []
    for uid, r in out.items():
        rows.append({"title": r["title"], "pcs": r["pcs"], "days": len(r["days"]),
                     "rate": r["pcs"] / len(r["days"]) if r["days"] else None,
                     "weeks": sorted(r["weeks"].items())[-6:], "few": len(r["days"]) < MIN_N})
    return sorted(rows, key=lambda x: -x["pcs"])


def coop(since):
    parts = [p for p in Part.query.all() if (p.sheet and p.sheet.sent_at >= since) or (p.received_at and p.received_at >= since)]
    steps = [("Ведомость → заказ", lambda p: _days(p.sheet.sent_at if p.sheet else None, p.order.ordered_at if p.order else None)),
             ("Заказ → приёмка", lambda p: _days(p.order.ordered_at if p.order else None, p.received_at)),
             ("Приёмка → входной контроль", lambda p: _days(p.received_at, p.inspected_at)),
             ("Контроль → выдача в бригаду", lambda p: _days(p.inspected_at, p.issue.issued_at if p.issue else None)),
             ("Всего: ведомость → выдача", lambda p: _days(p.sheet.sent_at if p.sheet else None,
                                                          p.issue.issued_at if p.issue else None))]
    checks = [c for c in PartCheck.query.all() if c.checked_at >= since]
    late = []
    today = to_local(now_utc()).date().isoformat()
    for p in Part.query.all():
        if p.order and not p.received_at and p.order.expected and p.order.expected < today:
            late.append(p)
    return {"steps": [(label, _stat([f(p) for p in parts])) for label, f in steps],
            "checks": len(checks), "fail": sum(1 for c in checks if c.verdict == "fail"), "late": late}


def otk(since):
    entries = [e for e in OtkEntry.query.all() if e.presented_at and e.presented_at >= since]
    wait = _stat([_days(e.presented_at, e.qc_at) for e in entries])
    judged = [e for e in entries if e.verdict_kind]
    first = [e for e in judged if e.verdict_kind == "pass" and not e.attempts]
    now = now_utc()
    return {"wait": wait, "judged": len(judged), "first_pct": len(first) / len(judged) * 100 if judged else None,
            "waiting_long": sum(1 for e in OtkEntry.query.all() if e.presented_at and not e.qc_at
                                and now - e.presented_at > timedelta(days=2))}


def deadlines():
    """Плановые даты против факта: по этапам — в срок / с опозданием, медиана опоздания; отгрузки в срок."""
    from datetime import date

    from .planning import MILESTONES, facts, plans_of
    from .summary import project_stats

    stats = project_stats()
    by = {k: {"label": t, "ok": 0, "late": [], "open_late": 0} for k, t in MILESTONES}
    today = to_local(now_utc()).date()
    for p in Project.query.all():
        plan = plans_of(p)
        if not plan:
            continue
        f = facts(p, stats.get(p.id))
        for k, _ in MILESTONES:
            pl = plan.get(k)
            if pl is None or f[k] == "na":
                continue
            if isinstance(f[k], date):
                slip = (f[k] - pl.plan_date).days
                if slip > 0:
                    by[k]["late"].append(slip)
                else:
                    by[k]["ok"] += 1
            elif not f[k] and pl.plan_date < today:
                by[k]["open_late"] += 1
    return [{**v, "n": v["ok"] + len(v["late"]), "slip": median(v["late"]) if v["late"] else None} for v in by.values()]


@bp.get("/analytics")
@module_required("analytics")
def index():
    from .loadplan import summary as load_summary

    period = request.args.get("d", type=int)
    period = period if period in PERIODS else 90
    since = now_utc() - timedelta(days=period)
    try:
        bottle = sorted((r for r in load_summary()["rows"] if r["pcs"]),
                        key=lambda r: -(r["fact_days"] or r["days"] or 0))[:5]
    except Exception:  # noqa: BLE001 — узкие места необязательны, страница должна открыться
        bottle = []
    return render_template("analytics.html", period=period, periods=PERIODS, q=data_quality(since),
                           out=output(since), coop=coop(since), otk=otk(since), dl=deadlines(), bottle=bottle,
                           min_n=MIN_N)
