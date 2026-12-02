"""«Общая картина изделий» (25.11.2026, руководитель проекта; заменяет ему «Сводную по изделиям»).

Отвечает на три вопроса руководителя проекта:
* где всё — по каждому изделию: этап сейчас, общий процент (выполненные работы маршрута) и полоски по этапам
  (заготовка, детали ВК, сборки, проверка ОТК), плановая отгрузка;
* где горит — светофор (`workspace.project_lights`: просрочен этап, темп позже отгрузки, критический / высокий риск,
  нет плановых дат, детали ВК не пришли, не принято ОТК) с причинами; сверху — сводка по всем изделиям;
* что сказать — отметить изделия и «⬇ Отчёт по выбранным» (Excel: этап, проценты, даты, причины).
Две вкладки: «Запущенные» (мастер отправил в производство) и «Готовятся» (ещё не запущены — что мешает запуску).
Изделия сгруппированы по заказу. Видит пользователь только изделия, которые видит в остальных модулях (pm_sees).
"""
from datetime import date

from flask import Blueprint, render_template, request, send_file
from flask_login import current_user

from .menu import module_required
from .timeutil import now_utc, to_local

bp = Blueprint("pb", __name__)

STAGES = (("blank", "Заготовка"), ("coop", "Детали ВК"), ("asm", "Сборки"), ("otk", "Проверка ОТК"))
LIGHT_T = {"red": "отстаёт", "yellow": "есть риск", "green": "по плану"}


def _pct(a) -> int | None:
    return round(a[0] * 100 / a[1]) if a and a[1] else None


def _pm_of(p):
    """Руководитель проекта изделия: «Команда» изделия, иначе — заказа (ITP)."""
    m = next((m for m in p.members if m.role_key == "pm"), None)
    if m is None and p.itp_link is not None:
        m = p.itp_link.itp.member("pm")
    return m.user_id if m is not None else None


def board_rows(user, who="mine") -> list:
    """Изделия в работе, которые видит пользователь: данные карточки «Общей картины». Руководителю проекта
    (25.11.2026): who="mine" — только где он руководитель проекта; "free" — его + без руководителя проекта (ничьи
    изделия иначе «портят картинку»). Остальным — все, что видят."""
    from .blanks import blank_progress
    from .itp import pm_sees
    from .planning import rows as plan_rows
    from .production import _otk_progress, assembly_progress
    from .summary import project_stats
    from .workspace import project_lights

    stats = project_stats()
    today = to_local(now_utc()).date()
    from .models import ROLE_PM

    rows = [r for r in plan_rows() if pm_sees(user, r["p"])]
    if user.role == ROLE_PM:
        rows = [r for r in rows if _pm_of(r["p"]) == user.id or (who == "free" and _pm_of(r["p"]) is None)]
    lights = project_lights(rows) if rows else {}
    out = []
    for r in rows:
        p, st = r["p"], stats.get(r["p"].id)
        prog = {"blank": blank_progress(p), "coop": [p.inspected_count, len(p.parts)],
                "asm": assembly_progress(p), "otk": _otk_progress(p)}
        work = st.work if st else [0, 0]
        ship = next((c for c in r["cells"] if c["key"] == "ship"), None)
        plan_ship = ship["plan"].plan_date if ship and ship["plan"] else None
        now = next((c for c in r["cells"] if c["need"] and not c["fact"]), None)  # первый невыполненный этап
        itp = p.itp_link.itp if p.itp_link is not None else None
        sh = p.shipment
        L = lights.get(p.id, {"c": "green", "why": []})
        out.append({
            "p": p, "pr": r["pr"], "itp": itp, "order": itp.number if itp else p.number.split("/")[0],
            "launched": p.launch is not None, "released": p.release is not None,
            "light": L["c"], "why": L["why"], "work": work, "pct": _pct(work) or 0,
            "prog": prog, "stage_pct": {k: _pct(prog[k]) for k, _ in STAGES},
            "now": now["label"] if now else ("ждёт отгрузки" if st and st.work_done else "—"),
            "plan_ship": plan_ship, "days": (plan_ship - today).days if plan_ship else None,
            "packed": bool(sh and sh.packed_at), "late": r["late"], "missing": r["missing"],
            # «Готовятся»: что мешает запуску
            "parts_ordered": sum(1 for x in p.parts if x.order is not None), "parts": len(p.parts),
            "itp_chain": (itp.design_done_at is not None or itp.handed_to == "tech") if itp else None,
            "no_pm": _pm_of(p) is None,
        })
    order = {"red": 0, "yellow": 1, "green": 2}
    out.sort(key=lambda x: (x["order"], order[x["light"]], x["p"].number))
    return out


def summary(rows) -> dict:
    launched = [r for r in rows if r["launched"]]
    soon = [r for r in launched if r["days"] is not None and 0 <= r["days"] <= 14 and not r["packed"]]
    return {"launched": len(launched), "prep": len(rows) - len(launched),
            "red": sum(1 for r in rows if r["light"] == "red"), "yellow": sum(1 for r in rows if r["light"] == "yellow"),
            "green": sum(1 for r in rows if r["light"] == "green"),
            "avg": round(sum(r["pct"] for r in launched) / len(launched)) if launched else 0,
            "soon": sorted(soon, key=lambda r: r["days"]),
            "late_ship": sum(1 for r in launched if r["days"] is not None and r["days"] < 0 and not r["packed"])}


@bp.get("/board")
@module_required("pboard")
def index():
    from .models import ROLE_PM

    tab = "prep" if request.args.get("t") == "prep" else "run"
    who = "free" if request.args.get("who") == "free" else "mine"
    rows = board_rows(current_user, who)
    shown = [r for r in rows if r["launched"] == (tab == "run")]
    groups = {}
    for r in shown:
        groups.setdefault(r["order"], []).append(r)
    is_pm = current_user.role == ROLE_PM
    return render_template("pboard.html", tab=tab, who=who, is_pm=is_pm, groups=list(groups.items()), s=summary(rows),
                           stages=STAGES, light_t=LIGHT_T, n_rows=len(shown),
                           n_mine=len(board_rows(current_user, "mine")) if is_pm else 0,
                           n_free=len(board_rows(current_user, "free")) if is_pm else 0)


@bp.get("/board/xlsx")
@module_required("pboard")
def export():
    """«⬇ Отчёт по выбранным» — Excel: строка на изделие (этап, проценты по этапам, даты, светофор и причины)."""
    ids = {int(x) for x in request.args.getlist("id") if x.isdigit()}
    who = "free" if request.args.get("who") == "free" else "mine"
    allrows = board_rows(current_user, who)
    rows = [r for r in allrows if not ids or r["p"].id in ids]
    # 25.11.2026: красивый отчёт для презентации — диаграммы, оформление APL (app/xl_board.py)
    from .models import ROLE_PM
    from .xl_board import build

    who_text = ("Мои изделия" if who == "mine" else "Мои + без руководителя проекта") if current_user.role == ROLE_PM \
        else "Все изделия"
    if ids:
        who_text += f" · выбрано: {len(rows)}"
    rep = build(rows, summary(rows), f"{current_user.display_name} · {who_text}", f"{to_local(now_utc()):%d.%m.%Y %H:%M}")
    return send_file(rep.save(), as_attachment=True, download_name=f"Общая_картина_изделий_{date.today():%Y-%m-%d}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
