"""«Логистика деталей» (23.11.2026, решение владельца): перемещение готовых деталей с участков заготовки
(лазер, механика, вальцы…) в бригаду.

* Мастер (право `logist.order`) видит запущенные части проектов с назначенной бригадой и детали, у которых все работы
  заготовительного участка выполнены; отмечает нужные и даёт задание «переместить в бригаду» (логисту — письмо на
  адрес NOTIFY_LOGIST и личный e-mail, Telegram — если настроен бот и указан chat id логиста).
* Логист (право `logist.done`; рабочий заготовительного участка в подгруппе «Логистика деталей») видит свои задания:
  «Начал перемещение» → «Выполнено» (детали в бригаде).
* Бригада (слесари, назначенные на часть проекта) видит задания по своему проекту в «Сборке».
"""
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from .extensions import db
from .fields import can_edit
from .menu import can, module_required
from .models import ROLE_BLANK, Assignment, Component, MoveTask, MoveTaskItem, Product, Project, User, UserContact
from .timeutil import fmt, now_utc

bp = Blueprint("lg", __name__)


def _station_of(op) -> str:
    from .blanks import OVERVIEW

    for _, title, codes in OVERVIEW:
        if op.code in codes:
            return title
    return op.code_raw


def ready_parts(project) -> list:
    """Детали части проекта, прошедшие все работы заготовительного участка и ещё не в задании логисту:
    [(позиция, откуда — участок последней работы)]."""
    from .blanks import OVERVIEW

    codes = {c for _, _, cs in OVERVIEW for c in cs}
    taken = {it.component_id for t in project.move_tasks for it in t.items}
    out = []
    for pr in project.products:
        for c in pr.components_sorted:
            ops = [o for o in c.ops_sorted if o.code in codes]
            if ops and all(o.state == "d" for o in ops) and c.id not in taken:
                out.append((c, _station_of(ops[-1])))
    return out


def logists() -> list:
    """Сотрудники заготовительного участка, у которых есть закладка «Логистика деталей» (кроме руководителя)."""
    return [u for u in User.query.filter_by(role=ROLE_BLANK).order_by(User.full_name, User.username)
            if not u.is_head and can(u, "logist")]


def tasks_for_brigade(user) -> list:
    """Задания логисту по частям проектов, на которые назначен слесарь (бригада видит, что детали едут к ней)."""
    from .summary import project_stats

    st = project_stats()  # отгружено / закрыто — бригаде не показываем
    pids = [a.project_id for a in Assignment.query.filter_by(user_id=user.id) if not st[a.project_id].completed]
    if not pids:
        return []
    return MoveTask.query.filter(MoveTask.project_id.in_(pids)).order_by(MoveTask.done_at.isnot(None),
                                                                         MoveTask.id.desc()).limit(30).all()


def _notify(task) -> list:
    """Письмо (журнал писем проекта) и Telegram логисту. Возвращает предупреждения для экрана."""
    from . import notifications
    from .mailtpl import render

    warn = []
    lg = task.assignee
    contact = db.session.get(UserContact, lg.id) if lg else None
    items = "\n".join(f"  • {it.component.code} (поз. {it.component.nr}{' — ' + it.component.name if it.component.name else ''}), "
                      f"{(it.component.qty or 0):g} шт — с участка: {it.source}" for it in task.items)
    base = notifications.current_app.config.get("BASE_URL") or notifications.request.host_url.rstrip("/")
    subject, body = render("move_task", project=task.project.number, target=task.target, items=items,
                           count=len(task.items), master=task.created_by.display_name if task.created_by else "",
                           note=task.note or "—", link=f"{base}/logist")
    to = ", ".join(a for a in (notifications.recipient("NOTIFY_LOGIST"), (contact.email if contact else "") or "") if a)
    if to:
        n = notifications._send_once(task.project, f"move:{task.id}", to, subject, body)
        if n is not None and n.status != "sent":
            warn.append(f"письмо не ушло ({n.error})")
    else:
        warn.append("нет адреса логиста (IT: «Почта уведомлений» → Логист деталей или личный e-mail)")
    if notifications.current_app.config.get("TELEGRAM_BOT_TOKEN") and contact and contact.telegram:
        try:
            notifications.send_telegram(contact.telegram, f"{subject}\n\n{items}\nКуда: {task.target}")
        except Exception as exc:  # noqa: BLE001 — Telegram не должен ломать страницу
            warn.append(f"Telegram: {exc}")
    return warn


@bp.get("/logist")
@module_required("logist")
def index():
    from .summary import project_stats

    order = can_edit("logist", "order")
    done_right = can_edit("logist", "done")
    projects = []
    if order:
        stats = project_stats()
        for p in Project.query.order_by(Project.number).all():
            if p.launch is None or stats[p.id].completed:
                continue
            projects.append({"p": p, "brigade": [a.user for a in p.assignments], "ready": ready_parts(p)})
    q = MoveTask.query.filter(MoveTask.done_at.is_(None))
    if done_right and not order:  # логист — свои и общие задания
        q = q.filter((MoveTask.assignee_id == current_user.id) | (MoveTask.assignee_id.is_(None)))
    stats = project_stats()  # задания по отгруженным / закрытым изделиям — не «в работе» (24.11.2026)
    active = [t for t in q.order_by(MoveTask.id).all() if not stats[t.project_id].completed]
    done = MoveTask.query.filter(MoveTask.done_at.isnot(None)).order_by(MoveTask.done_at.desc()).limit(20).all()
    return render_template("logist.html", projects=projects, active=active, done=done, can_order=order,
                           can_done=done_right, logists=logists() if order else [])


@bp.post("/logist/task")
@module_required("logist")
def create_task():
    if not can_edit("logist", "order"):
        abort(403)
    p = db.get_or_404(Project, request.form.get("project_id", type=int) or -1)
    ids = set(request.form.getlist("comp", type=int))
    ready = {c.id: src for c, src in ready_parts(p)}
    chosen = [cid for cid in ids if cid in ready]
    if not chosen:
        flash(f"{p.number}: отметьте детали, которые нужно переместить.", "warning")
        return redirect(url_for("lg.index", _anchor=f"p-{p.id}"))
    lg = db.session.get(User, request.form.get("assignee_id", type=int) or -1)
    if lg is not None and lg not in logists():
        abort(400)
    brigade = " / ".join(a.user.display_name for a in p.assignments) or "бригада не назначена"
    t = MoveTask(project=p, created_by=current_user, assignee=lg, target=f"в бригаду: {brigade}"[:200],
                 note=(request.form.get("note") or "").strip()[:500])
    t.items = [MoveTaskItem(component_id=cid, source=ready[cid][:60]) for cid in chosen]
    db.session.add(t)
    db.session.commit()
    warn = _notify(t)
    flash(f"{p.number}: задание логисту — деталей {len(chosen)}"
          + (f" ({lg.display_name})" if lg else "") + "." + (" " + "; ".join(warn) if warn else ""),
          "warning" if warn else "success")
    return redirect(url_for("lg.index"))


@bp.post("/logist/task/<int:task_id>")
@module_required("logist")
def task_step(task_id):
    """Логист: «Начал перемещение» / «Выполнено»; мастер: «Отменить» (пока не выполнено)."""
    t = db.get_or_404(MoveTask, task_id)
    step = request.form.get("step")
    if step == "cancel":
        if not can_edit("logist", "order") or t.done_at:
            abort(403)
        n = t.project.number
        db.session.delete(t)
        db.session.commit()
        flash(f"{n}: задание отменено.", "success")
        return redirect(url_for("lg.index"))
    if not can_edit("logist", "done") and not can_edit("logist", "order"):
        abort(403)
    if t.assignee_id and t.assignee_id != current_user.id and not can_edit("logist", "order"):
        abort(403)
    if step == "start" and not t.started_at:
        t.started_at = now_utc()
        if t.assignee is None:
            t.assignee = current_user
    elif step == "done" and not t.done_at:
        t.started_at = t.started_at or now_utc()
        t.done_at, t.done_by = now_utc(), current_user
        flash(f"{t.project.number}: детали перемещены ({len(t.items)}) — отмечено «Выполнено».", "success")
    db.session.commit()
    return redirect(url_for("lg.index"))


@bp.post("/logist/task/<int:task_id>/taken")
@login_required
def taken(task_id):
    """Бригадир (слесарь, назначенный на часть проекта): «Бригада забрала сама» — по отмеченным деталям задания;
    логист их не везёт. Все детали задания забраны или доставлены — задание выполнено."""
    from .models import MoveItemTaken

    t = db.get_or_404(MoveTask, task_id)
    if not Assignment.query.filter_by(project_id=t.project_id, user_id=current_user.id).first():
        abort(403)
    ids = set(request.form.getlist("item", type=int)) or {it.id for it in t.items}
    n = 0
    for it in t.items:
        if it.id in ids and it.taken is None and not t.done_at:
            it.taken = MoveItemTaken(by=current_user)
            n += 1
    if t.items and all(it.taken is not None for it in t.items) and not t.done_at:
        t.done_at, t.done_by = now_utc(), current_user
    db.session.commit()
    flash(f"{t.project.number}: отмечено «бригада забрала сама» — деталей {n}. Логист их не везёт.", "success")
    return redirect(url_for("prod.assembly"))
