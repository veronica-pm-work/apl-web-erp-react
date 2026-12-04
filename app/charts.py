"""«Диаграммы» (22.11.2026): визуализация сроков и хода частей проектов для руководителя проекта.

Только из данных, которые уже есть в базе (новых таблиц нет):
* Ганта — фазы между плановыми датами вех («Плановые даты», project_plan), факт вех (planning.facts), сегодня,
  отгрузка по файлу (Product.ship_date);
* Готовность по этапам — заготовка, детали ВК, сборка, проверка ОТК, все работы (как в карточке проекта);
* Отклонения от плана — на сколько дней веха выполнена раньше / позже плана; просроченные невыполненные вехи;
* Темп и прогноз (burn-up) — сколько работ выполнено по дням (даты отметок), всего работ, прогноз даты окончания
  по темпу последних PACE_DAYS дней.
Рисуется на сервере (HTML + встроенный SVG, без внешних библиотек — сервер может быть без интернета); стиль —
docs/DESIGN.md. Права: модуль `charts` (по умолчанию — руководитель проекта); только просмотр.
"""
from datetime import date, datetime, timedelta

from flask import Blueprint, render_template, request
from flask_login import current_user

from .menu import module_required
from .planning import MILESTONES, rows as plan_rows  # noqa: F401
from .timeutil import now_utc, to_local

bp = Blueprint("charts", __name__)

PACE_DAYS = 14
VIEWS = [("gantt", "Диаграмма Ганта"), ("metrics", "Метрики"), ("stages", "Готовность по этапам"),
         ("slip", "Отклонения от плана"), ("pace", "Темп и прогноз")]
SHORT = {"launch": "Запуск", "blanks": "Заготовка", "coop": "Детали ВК", "assembly": "Сборка", "otk": "ОТК",
         "ship": "Отгрузка"}


def _today() -> date:
    return to_local(now_utc()).date()


def _parse(s):
    """«23.11.2026» / «2026-11-23» → date; иначе None (отгрузка по файлу — текст)."""
    for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d.%m.%y"):
        try:
            return datetime.strptime((s or "").strip(), fmt).date()
        except ValueError:
            continue
    return None


def _pct(d, start, days) -> float:
    return round(max(0.0, min(100.0, (d - start).days * 100.0 / days)), 2)


# ---------------------------------------------------------------- Ганта

def gantt(data, today):
    """Окно времени, шкала (месяцы, недели) и строки: фазы между плановыми датами вех и маркеры."""
    dates = [today]
    for r in data:
        r["ship_file"] = _parse(r["pr"].ship_date)
        dates += [c["plan"].plan_date for c in r["cells"] if c["plan"]]
        dates += [c["fact"] for c in r["cells"] if isinstance(c["fact"], date)]
        dates += [r["ship_file"]] if r["ship_file"] else []
        dates += [r["lead"].plan_date] if r["lead"] else []
    start = min(dates) - timedelta(days=3)
    start -= timedelta(days=start.weekday())  # с понедельника
    end = max(max(dates) + timedelta(days=7), start + timedelta(weeks=8))
    days = (end - start).days or 1
    # 04.12.2026: подписи недель и месяцев не налезают друг на друга — не чаще ~14 подписей на шкалу
    n_weeks = days // 7 + 1
    wk_step = max(1, -(-n_weeks // 14))
    weeks = [{"x": _pct(start + timedelta(weeks=i), start, days), "d": start + timedelta(weeks=i), "lbl": i % wk_step == 0}
             for i in range(n_weeks)]
    months, m = [], date(start.year, start.month, 1)
    while m <= end:
        months.append({"x": _pct(max(m, start), start, days), "t": m.strftime("%m.%Y"), "lbl": True})
        m = date(m.year + (m.month == 12), m.month % 12 + 1, 1)
    mo_step = max(1, -(-len(months) // 12))
    for i, mo in enumerate(months):
        mo["lbl"] = i % mo_step == 0
    if wk_step > 1 or len(months) > 8:  # длинная шкала: недельные подписи скрываем, оставляем месяцы
        for w in weeks:
            w["lbl"] = False
    for r in data:
        planned = [c for c in r["cells"] if c["need"] and c["plan"]]
        bars, prev = [], None
        for c in planned:
            d = c["plan"].plan_date
            if prev is not None and d >= prev[0]:
                done = bool(c["fact"])
                state = "done" if done else ("late" if c["late"] else ("cur" if prev[1] else "next"))
                bars.append({"x": _pct(prev[0], start, days), "w": max(_pct(d, start, days) - _pct(prev[0], start, days), 0.6),
                             "state": state, "label": SHORT[c["key"]],
                             "tip": f"{c['label']}: {prev[0].strftime('%d.%m')} → {d.strftime('%d.%m')}"})
            prev = (d, bool(c["fact"]))
        r["bars"] = bars
        r["marks"] = [{"x": _pct(c["plan"].plan_date, start, days), "key": c["key"],
                       "state": "done" if c["fact"] else ("late" if c["late"] else "next"),
                       "tip": f"{c['label']} — план {c['plan'].plan_date.strftime('%d.%m.%Y')}"
                              + (f", выполнено {c['fact'].strftime('%d.%m.%Y')}" if isinstance(c["fact"], date) else
                                 (", выполнено" if c["fact"] else (", просрочено" if c["late"] else "")))}
                      for c in planned]
        r["facts"] = [{"x": _pct(c["fact"], start, days),
                       "tip": f"{c['label']}: выполнено {c['fact'].strftime('%d.%m.%Y')}"
                              + (f" ({'+' if c['slip'] > 0 else ''}{c['slip']} дн. к плану)" if c["slip"] else "")}
                      for c in r["cells"] if isinstance(c["fact"], date) and start <= c["fact"] <= end]
        # без плановых дат — рамка «по файлу»: от запуска (факт) до отгрузки по файлу заказа, пунктиром
        launch = next((c["fact"] for c in r["cells"] if c["key"] == "launch" and isinstance(c["fact"], date)), None)
        r["file_bar"] = None
        if not bars and launch and r["ship_file"] and r["ship_file"] > launch:
            x0, x1 = _pct(launch, start, days), _pct(r["ship_file"], start, days)
            r["file_bar"] = {"x": x0, "w": max(x1 - x0, 0.6), "late": r["ship_file"] < today,
                             "tip": f"По файлу заказа: запуск {launch.strftime('%d.%m')} → отгрузка "
                                    f"{r['ship_file'].strftime('%d.%m.%Y')}; плановых дат этапов нет"}
        r["ship_x"] = _pct(r["ship_file"], start, days) if r["ship_file"] else None
        r["lead_x"] = _pct(r["lead"].plan_date, start, days) if r["lead"] else None
    return {"start": start, "end": end, "weeks": weeks, "months": months, "today_x": _pct(today, start, days)}


# ---------------------------------------------------------------- готовность по этапам

def stages(data):
    from .blanks import blank_progress
    from .production import _otk_progress, assembly_progress
    from .summary import project_stats

    st = project_stats()
    for r in data:
        p = r["p"]
        otk = _otk_progress(p)
        r["otk_skip"] = bool(getattr(p, "otk_skip", None))  # «Приёмка ОТК не нужна» — не 0%, а «не требуется»
        r["stages"] = [("Заготовка", blank_progress(p)), ("Детали ВК", [p.inspected_count, len(p.parts)]),
                       ("Сборка", assembly_progress(p)), ("Проверка ОТК", [0, 0] if r["otk_skip"] else otk),
                       ("Все работы", st[p.id].work if p.id in st else [0, 0])]
        cur = next((c for c in r["cells"] if c["need"] and not c["fact"]), None)
        r["now"] = cur["label"] if cur else "все этапы выполнены"
        # 04.12.2026: «Готовность по этапам» информативнее — плановая дата текущего этапа, просрочка, узкое место
        r["now_plan"] = cur["plan"].plan_date if cur and cur["plan"] else None
        r["now_late"] = bool(cur and cur["late"])
        left = [(t, a[1] - a[0]) for t, a in r["stages"][:-1] if a[1] > a[0]]
        r["bottleneck"] = max(left, key=lambda x: x[1]) if left else None


# ---------------------------------------------------------------- отклонения

def slips(data, today):
    """Строки: часть проекта · веха → дней раньше (−) / позже (+) плана; просроченные — дней сверх плана (идёт)."""
    out = []
    for r in data:
        for c in r["cells"]:
            if c["slip"] is not None:
                out.append({"r": r, "label": SHORT[c["key"]], "days": c["slip"], "open": False})
            elif c["late"]:
                out.append({"r": r, "label": SHORT[c["key"]], "days": (today - c["plan"].plan_date).days, "open": True})
    top = max([abs(x["days"]) for x in out] + [5])
    for x in out:
        x["w"] = round(abs(x["days"]) * 50.0 / top, 2)  # половина ширины — максимум
    return out, top


# ---------------------------------------------------------------- темп и прогноз

def _op_day(o):
    if o.state != "d":
        return None
    ds = ([o.done_at] if o.done_at else []) + [m.done_at for m in o.marks]
    return to_local(max(ds)).date() if ds else None


def pace(data, today, w=640, h=170):
    """burn-up: накопленное число выполненных работ по дням, линия «всего», прогноз по темпу последних дней."""
    for r in data:
        ops = [o for pr in r["p"].products for c in pr.components for o in c.ops]
        total = len(ops)
        days = sorted(d for d in (_op_day(o) for o in ops) if d)
        done = sum(1 for o in ops if o.state == "d")
        r["pace"] = None
        if not total:
            continue
        first = min(days[0] if days else today, r["p"].launch and to_local(r["p"].launch.launched_at).date() or today)
        recent = sum(1 for d in days if d > today - timedelta(days=PACE_DAYS))
        rate = recent / PACE_DAYS
        left = total - done
        fc = today + timedelta(days=int(left / rate + 0.999)) if rate > 0 and left > 0 else (today if not left else None)
        plan_ship = next((c["plan"].plan_date for c in r["cells"] if c["key"] == "ship" and c["plan"]), None)
        end = max(x for x in (today + timedelta(days=7), fc, plan_ship, r.get("ship_file")) if x)
        if fc and (fc - first).days > 365:
            end = today + timedelta(days=180)
        span = max((end - first).days, 1)

        def X(d):
            return round(36 + (w - 48) * min(max((d - first).days, 0), span) / span, 1)

        def Y(n):
            return round(h - 24 - (h - 40) * n / total, 1)

        pts, n, by = [], 0, {}
        for d in days:
            by[d] = by.get(d, 0) + 1
        n0 = done - len(days)  # выполнено без даты отметки — с начала
        n = n0
        pts.append((X(first), Y(n0)))
        for d in sorted(by):
            n += by[d]
            pts.append((X(d), Y(n)))
        pts.append((X(today), Y(n)))
        r["pace"] = {
            "w": w, "h": h, "total": total, "done": done, "rate": round(rate, 1), "left": left, "fc": fc,
            "plan_ship": plan_ship, "late": bool(fc and plan_ship and fc > plan_ship),
            "line": " ".join(f"{x},{y}" for x, y in pts),
            "area": f"{X(first)},{Y(0)} " + " ".join(f"{x},{y}" for x, y in pts) + f" {X(today)},{Y(0)}",
            "total_y": Y(total), "x0": X(first), "x1": X(end), "y0": Y(0), "today_x": X(today),
            "fc_line": f"{X(today)},{Y(done)} {X(fc)},{Y(total)}" if fc and fc > today else None,
            "fc_x": X(fc) if fc else None, "ship_x": X(plan_ship) if plan_ship else None,
            "first": first, "end": end, "points": [(X(d), Y(n0 + sum(by[k] for k in by if k <= d)), d, by[d])
                                                  for d in sorted(by)],
        }


@bp.get("/charts")
@module_required("charts")
def index():
    view = request.args.get("v", "gantt")
    view = view if view in dict(VIEWS) else "gantt"
    today = _today()
    from .itp import pm_sees

    from .summary import project_stats

    done_mode = request.args.get("done") == "1"  # «Выполненные» (24.11.2026): завершённые изделия — план и факт
    stats = project_stats()
    data = [r for r in plan_rows(show_all=done_mode) if pm_sees(current_user, r["p"])  # РП — свои и ничьи
            and (not done_mode or (stats[r["p"].id].completed and not stats[r["p"].id].bom_archived))]
    n_done = 0 if done_mode else sum(1 for r in plan_rows(show_all=True) if stats[r["p"].id].completed and not stats[r["p"].id].bom_archived
                                     and pm_sees(current_user, r["p"]))
    mine_ids = {r["p"].id for r in data if any(m.user_id == current_user.id and m.role_key == "pm" for m in r["p"].members)}
    who = request.args.get("who", "mine" if mine_ids else "all")
    shown = [r for r in data if who == "all" or r["p"].id in mine_ids]
    ctx = chart_ctx(view, shown, today, done_mode=done_mode, n_done=n_done, who=who, n_mine=len(mine_ids),
                    n_all=len(data))
    return render_template("charts.html", **ctx)


def chart_ctx(view, shown, today, **extra) -> dict:
    """Данные «Диаграмм» для показанных частей проектов (страница и вкладка «Диаграммы» карточки заказа, 25.11.2026)."""
    from .workspace import risk_crit_counts

    grp = request.args.get("g", "")  # дорожная карта: дорожки по заказчику
    if grp == "partner":
        shown.sort(key=lambda r: ((r["pr"].partner or "яяя").lower(), r["p"].number))
    ctx = {"done_mode": False, "n_done": 0, "who": "all", "n_mine": 0, "n_all": len(shown), **extra,
           "grp": grp, "crit": risk_crit_counts(), "view": view, "views": VIEWS, "rows": shown,
           "today": today, "milestones": MILESTONES, "short": SHORT, "pace_days": PACE_DAYS}
    if view == "gantt":
        ctx["g"] = gantt(shown, today) if shown else None
    elif view == "stages":
        stages(shown)
    elif view == "metrics":
        for r in shown:
            m = project_metrics(r["p"], r["cells"])
            r["donuts"] = [(k, t, m[k][0], m[k][1], donut(*m[k])) for k, t in DONUTS]
            r["dl"] = donut_parts(m["deadlines"])
            r["tree"] = assembly_tree(r["p"])
    elif view == "slip":
        ctx["slips"], ctx["slip_top"] = slips(shown, today)
    else:
        for r in shown:
            r["ship_file"] = _parse(r["pr"].ship_date)
        pace(shown, today)
    return ctx


# ---------------------------------------------------------------- метрики проекта (вид «Метрики» и отчёт заказчику)

def assembly_tree(project, max_level=2) -> list:
    """Сборки уровней 1…max_level: готовность = выполненные работы / все работы сборки и всех её позиций (поддерево по
    «Nr уровня» и порядку строк). Без уровней в файле — каждая сборка отдельно (только свои работы)."""
    out = []
    for pr in project.products:
        comps = pr.components_sorted
        for i, c in enumerate(comps):
            if not c.is_assembly:
                continue
            lvl = c.level or 1
            if lvl > max_level:
                continue
            sub = [c]
            if c.level is not None:
                for d in comps[i + 1:]:
                    if d.level is None or d.level <= c.level:
                        break
                    sub.append(d)
            ops = [o for x in sub for o in x.ops]
            done = sum(1 for o in ops if o.state == "d")
            sbo = next((o for o in c.ops if o.code == "СБО"), None)
            out.append({"nr": c.nr, "code": c.code, "name": c.name or "", "level": lvl, "done": done, "total": len(ops),
                        "pct": done / len(ops) if ops else 0.0, "assembled": bool(sbo and sbo.state == "d"),
                        "parts": len(sub) - 1})
    return out


def project_metrics(project, cells=None) -> dict:
    """Круговые метрики: детали вырезаны (заготовка), сборки собраны, проверки ОТК пройдены, детали ВК получены;
    сроки этапов (выполнено в срок / с опозданием / просрочено / впереди / без плана)."""
    from .blanks import blank_progress
    from .production import _otk_progress, assembly_progress

    parts = project.parts
    m = {"cut": blank_progress(project), "asm": assembly_progress(project), "otk": _otk_progress(project),
         "coop": [sum(1 for x in parts if x.received_at), len(parts)]}
    dl = {"ontime": 0, "late_done": 0, "overdue": 0, "ahead": 0, "noplan": 0}
    for c in cells or []:
        if not c["need"]:
            continue
        if c["fact"]:
            if not c["plan"]:
                dl["noplan"] += 1  # выполнен, но плановой даты не было — «в срок» сказать нельзя
            else:
                dl["late_done" if c["slip"] and c["slip"] > 0 else "ontime"] += 1
        elif c["late"]:
            dl["overdue"] += 1
        elif c["plan"]:
            dl["ahead"] += 1
        else:
            dl["noplan"] += 1
    m["deadlines"] = dl
    return m


DONUTS = [("cut", "Детали вырезаны"), ("asm", "Сборки собраны"), ("otk", "Проверки ОТК пройдены"),
          ("coop", "Детали ВК получены")]
DEADLINE_PARTS = [("ontime", "в срок", "st-ok"), ("late_done", "с опозданием", "st-act"),
                  ("overdue", "просрочено", "st-late"), ("ahead", "впереди", "pr"), ("noplan", "без плановой даты", "bd")]


def donut(done, total, r=42, w=12):
    """Параметры SVG-кольца: длина окружности и дуга выполненного."""
    import math

    circ = 2 * math.pi * r
    pct = done / total if total else 0
    return {"r": r, "w": w, "c": round(circ, 2), "dash": round(circ * pct, 2), "pct": round(pct * 100)}


def donut_parts(parts: dict, r=42):
    """Сегменты кольца для сроков: [(ключ, подпись, токен, n, длина дуги, смещение)]."""
    import math

    circ = 2 * math.pi * r
    total = sum(parts.values()) or 1
    out, off = [], 0.0
    for k, label, tok in DEADLINE_PARTS:
        n = parts.get(k, 0)
        ln = circ * n / total
        out.append((k, label, tok, n, round(ln, 2), round(-off, 2)))
        off += ln
    return {"c": round(circ, 2), "r": r, "segs": out, "total": sum(parts.values())}
