"""«Плановые даты» (22.11.2026): руководитель проекта и маркетинг ставят плановые даты этапов части проекта;
рядом — фактическая дата по отметкам в программе. Нет плановых дат — раз в неделю письмо-напоминание
(«Почта уведомлений»: руководитель проекта, маркетинг).

Вехи (MILESTONES) и откуда берётся факт:
* launch   — запуск в производство: project_launch.launched_at;
* blanks   — заготовка готова: все работы участков заготовки (ЛР, ТЛ, П, ПЛА…) выполнены — последняя отметка;
* coop     — детали ВК проверены: все детали кооперации прошли входной контроль — part.inspected_at;
* assembly — сборка готова: все СБО выполнены — последняя отметка;
* otk      — приёмка ОТК: все позиции журнала ОТК приняты — otk_entry.qc_at;
* ship     — отгрузка: отметка «Отгружено» в модуле «Отгрузка» (project_shipment); без неё — проект закрыт / все работы.
Оценка руководителя производства (22.11.2026): дата «производство видит готовность к …» и комментарий — он знает
загрузку цеха; по ней руководитель проекта и маркетинг ставят согласованные даты (project_plan, веха `lead`;
комментарий — project_note, отдел `plan_lead`). Нет оценки при отсутствии дат — письмо руководителю производства.
Права: модуль `plan`; даты — `plan.dates`; оценка производства — `plan.lead` («Изменяет»).
"""
from datetime import date, datetime

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from .extensions import db
from .fields import can_edit, can_view
from .menu import module_required
from .models import Project, ProjectPlan, Setting
from .timeutil import now_utc, to_local

bp = Blueprint("plan", __name__)

MILESTONES = [
    ("launch", "Запуск в производство"),
    ("blanks", "Заготовка готова"),
    ("coop", "Детали ВК проверены"),
    ("assembly", "Сборка готова"),
    ("otk", "Приёмка ОТК"),
    ("paint", "Покраска (сторонняя)"),      # только если в заказе отмечена покраска по договору
    ("galv", "Горячее цинкование"),         # только если в заказе отмечено цинкование
    ("ship", "Отгрузка"),
]
KEYS = [k for k, _ in MILESTONES]
LEAD_NOTE = "plan_lead"  # project_note.dept_code — комментарий руководителя производства к оценке сроков
REMIND_KIND = "plan_missing"


def _day(dt):
    if dt is None:
        return None
    return to_local(dt).date() if isinstance(dt, datetime) else dt


def _last_done(ops):
    """Все работы выполнены → дата последней отметки (или True, если дат нет); иначе None."""
    if not ops or any(o.state != "d" for o in ops):
        return None
    dates = [o.done_at for o in ops if o.done_at] + [m.done_at for o in ops for m in o.marks]
    return _day(max(dates)) if dates else True


def facts(project, stats=None) -> dict:
    """{веха: дата | True (выполнено, дата неизвестна) | None (не выполнено) | "na" (этапа нет в проекте)}."""
    from .blanks import OVERVIEW
    from .summary import archive_kind

    blank_codes = {c for _, _, codes in OVERVIEW for c in codes}
    ops = [o for pr in project.products for c in pr.components for o in c.ops]
    out = {"launch": _day(project.launch.launched_at) if project.launch else None}
    bl = [o for o in ops if o.code in blank_codes]
    out["blanks"] = _last_done(bl) if bl else "na"
    if project.parts:
        out["coop"] = (_day(max(p.inspected_at for p in project.parts))
                       if all(p.inspected_at for p in project.parts) else None)
    else:
        out["coop"] = "na"
    asm = [o for o in ops if o.code == "СБО"]
    out["assembly"] = _last_done(asm) if asm else "na"
    entries = [c.otk_entry for pr in project.products for c in pr.components if c.otk_entry is not None]
    if entries:
        ok = all(e.verdict_kind == "pass" for e in entries)
        out["otk"] = _day(max(e.qc_at for e in entries if e.qc_at)) if ok and any(e.qc_at for e in entries) else None
    else:
        out["otk"] = "na"
    # отделка у сторонних организаций (заказ: покраска / горячее цинкование) — факт пока не отмечается в программе
    fin = project.itp_link.itp.finish if project.itp_link is not None else None
    done = {s.milestone: s.done_on for s in project.stages_done}
    for key in ("paint", "galv"):
        out[key] = None if fin is not None and getattr(fin, key) else "na"
        if out[key] is None and key in done:
            out[key] = done[key]  # «выполнено» — руководитель проекта или мастер
        elif out[key] is None and archive_kind(project) == "ship":
            out[key] = True  # настояще отгружено — отделка, значит, сделана
    sh = project.shipment
    kind = archive_kind(project)
    if kind == "ship":
        out["ship"] = sh.shipped_on
    elif kind in ("noship", "auto"):
        out["ship"] = "na"  # «отгрузка не нужна» / авто-архив: отгрузки не было — фактом отгрузки не считается (04.12.2026)
    elif project.closed is not None:
        out["ship"] = _day(project.closed.closed_at)
    elif stats is not None and stats.completed:
        out["ship"] = True
    else:
        out["ship"] = None
    return out


def plans_of(project) -> dict:
    return {p.milestone: p for p in project.plans}


def rows(show_all=False):
    """Части проектов в работе (не завершённые): план и факт по вехам, сколько вех без даты, просроченные."""
    from .summary import project_stats

    stats = project_stats()
    today = to_local(now_utc()).date()
    out = []
    for p in Project.query.order_by(Project.number).all():
        st = stats.get(p.id)
        if not p.products or (st is not None and st.completed and not show_all):
            continue
        fact, plan = facts(p, st), plans_of(p)
        cells = []
        missing = late = 0
        for key, label in MILESTONES:
            f, pl = fact[key], plan.get(key)
            need = f != "na"
            if need and pl is None and not f:
                missing += 1
            is_late = bool(pl and not f and f != "na" and pl.plan_date < today)
            late += is_late
            cells.append({"key": key, "label": label, "fact": f, "plan": pl, "late": is_late, "need": need,
                          "slip": (f - pl.plan_date).days if pl and isinstance(f, date) else None})
        pr = p.products[0]
        note = next((n for n in p.notes if n.dept_code == LEAD_NOTE), None)
        out.append({"p": p, "pr": pr, "cells": cells, "missing": missing, "late": late,
                    "lead": plan.get("lead"), "lead_note": note,
                    "pm": [m.user.display_name for m in p.members if m.role_key == "pm"]})
    return out


@bp.get("/plan")
@module_required("plan")
def index():
    from .itp import pm_sees

    data = [r for r in rows() if pm_sees(current_user, r["p"])]  # РП — свои и ничьи изделия, маркетинг — все
    if can_edit("plan", "lead") and not can_edit("plan", "dates"):
        return _lead_view(data)
    f = request.args.get("f", "all")
    shown = [r for r in data if f == "all" or (f == "missing" and r["missing"]) or (f == "late" and r["late"])]
    return render_template("plan.html", rows=shown, all_rows=data, f=f, milestones=MILESTONES,
                           edit=can_edit("plan", "dates"), edit_lead=can_edit("plan", "lead"),
                           show_lead=can_view("plan", "lead"))


def _lead_view(data):
    """Руководитель производства: простой вид — карточки частей проектов и один вопрос «к какой дате производство
    сделает?» (оценка + комментарий). Сначала — где ждут его оценку."""
    for r in data:
        cur = next((c for c in r["cells"] if c["need"] and not c["fact"]), None)
        r["stage"] = cur["label"] if cur else "все этапы выполнены"
        r["plan_ship"] = next((c["plan"] for c in r["cells"] if c["key"] == "ship"), None)
        r["need_lead"] = r["lead"] is None
    data.sort(key=lambda r: (not r["need_lead"], r["p"].number))
    f = request.args.get("f", "need" if any(r["need_lead"] for r in data) else "all")
    shown = [r for r in data if f == "all" or (f == "need" and r["need_lead"])]
    return render_template("plan_lead.html", rows=shown, all_rows=data, f=f,
                           n_need=sum(1 for r in data if r["need_lead"]))

@bp.post("/plan/<int:project_id>")
@module_required("plan")
def save(project_id):
    """Сохранить плановые даты части проекта (пустое поле — дата снимается)."""
    if not can_edit("plan", "dates"):
        abort(403)
    p = db.get_or_404(Project, project_id)
    have = plans_of(p)
    n = 0
    for key in KEYS:
        raw = (request.form.get(key) or "").strip()
        if raw:
            try:
                d = date.fromisoformat(raw)
            except ValueError:
                flash(f"{p.number}: неверная дата «{raw}».", "danger")
                continue
            pl = have.get(key)
            if pl is None:
                db.session.add(ProjectPlan(project=p, milestone=key, plan_date=d, set_by=current_user))
                n += 1
            elif pl.plan_date != d:
                pl.plan_date, pl.set_by = d, current_user
                n += 1
        elif key in have:
            db.session.delete(have[key])
            n += 1
    db.session.commit()
    flash(f"{p.number}: плановые даты сохранены" + (f" (изменено: {n})." if n else " — без изменений."), "success")
    from .auth import _is_safe_next

    nxt = request.form.get("next")  # из вкладки «Плановые даты» карточки заказа (25.11.2026) — обратно туда
    if _is_safe_next(nxt):
        return redirect(nxt)
    return redirect(url_for("plan.index", f=request.form.get("f") or None, _anchor=f"p-{p.id}"))


@bp.post("/plan/<int:project_id>/lead")
@module_required("plan")
def save_lead(project_id):
    """Оценка руководителя производства: дата готовности, как её видит производство, и комментарий."""
    from .models import ProjectNote

    if not can_edit("plan", "lead"):
        abort(403)
    p = db.get_or_404(Project, project_id)
    have = plans_of(p).get("lead")
    raw = (request.form.get("lead") or "").strip()
    if raw:
        try:
            d = date.fromisoformat(raw)
        except ValueError:
            flash("Неверная дата.", "danger")
            return redirect(url_for("plan.index", _anchor=f"p-{p.id}"))
        if have is None:
            db.session.add(ProjectPlan(project=p, milestone="lead", plan_date=d, set_by=current_user))
        else:
            have.plan_date, have.set_by = d, current_user
    elif have is not None:
        db.session.delete(have)
    text = " ".join((request.form.get("note") or "").split())[:1000]
    note = next((n for n in p.notes if n.dept_code == LEAD_NOTE), None)
    if text:
        note = note or ProjectNote(project=p, dept_code=LEAD_NOTE)
        note.text, note.updated_by = text, current_user
        db.session.add(note)
    elif note is not None:
        db.session.delete(note)
    db.session.commit()
    flash(f"{p.number}: оценка производства сохранена.", "success")
    return redirect(url_for("plan.index", f=request.form.get("f") or None, _anchor=f"p-{p.id}"))

# ---------------------------------------------------------------- напоминание: нет плановых дат

def plan_reminders(now=None) -> list:
    """Части проектов в работе, у которых не заданы плановые даты этапов, — письмо руководителю проекта и маркетингу
    (адреса из «Почты уведомлений»), не чаще раза в неделю на проект. Без адреса письмо не создаётся."""
    from .mailtpl import render
    from .notifications import _link, _send_once, recipient

    now = now or now_utc()
    year, week, _ = to_local(now).isocalendar()
    out = []
    for r in rows():
        if not r["missing"]:
            continue
        p = r["p"]
        absent = [c["label"] for c in r["cells"] if c["need"] and c["plan"] is None and not c["fact"]]
        ctx = {"project": p.number, "product": r["pr"].name or r["pr"].code, "partner": r["pr"].partner,
               "ship_file": r["pr"].ship_date or "—", "link": _link(p), "missing": ", ".join(absent)}
        subject, body = render("plan_missing", **ctx)
        for key, tag in (("NOTIFY_PM", "pm"), ("NOTIFY_MARKETING", "mkt")):
            if recipient(key):
                n = _send_once(p, f"{REMIND_KIND}:{year}-{week:02d}:{tag}", recipient(key), subject, body)
                out += [n] if n else []
        if r["lead"] is None and recipient("NOTIFY_LEAD"):  # руководитель производства знает загрузку цеха
            lsubject, lbody = render("plan_lead", **ctx)
            n = _send_once(p, f"{REMIND_KIND}:{year}-{week:02d}:lead", recipient("NOTIFY_LEAD"), lsubject, lbody)
            out += [n] if n else []
    return out


STAGE_MANUAL = ("paint", "galv")  # этапы, факт которых отмечают вручную


def can_mark_stage(user) -> bool:
    """«Выполнено» покраски / цинкования: руководитель проекта или мастер (руководитель заготовительного участка)."""
    from .models import ROLE_BLANK, ROLE_PM

    return user.role == ROLE_PM or (user.role == ROLE_BLANK and user.is_head)


@bp.post("/plan/<int:project_id>/done/<key>")
@login_required
def stage_done(project_id, key):
    """Отметить этап покраски / горячего цинкования выполненным (undo=1 — снять)."""
    from .models import StageDone

    if key not in STAGE_MANUAL or not can_mark_stage(current_user):
        abort(403)
    p = db.get_or_404(Project, project_id)
    row = next((s for s in p.stages_done if s.milestone == key), None)
    label = dict(MILESTONES)[key]
    if request.form.get("undo"):
        if row is not None:
            db.session.delete(row)
            flash(f"{p.number}: «{label}» — отметка снята.", "success")
    elif row is None:
        p.stages_done.append(StageDone(milestone=key, done_on=to_local(now_utc()).date(), by=current_user))
        flash(f"{p.number}: «{label}» — выполнено.", "success")
    db.session.commit()
    nxt = request.form.get("next")
    from .auth import _is_safe_next

    return redirect(nxt if _is_safe_next(nxt) else url_for("plan.index", _anchor=f"p-{p.id}"))
