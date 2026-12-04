"""«Отгрузка» (22.11.2026): склад и мастер отмечают «Упаковано» и «Отгружено» (дата, № накладной / CMR) по части
проекта. Отгрузка — факт этапа «Отгрузка» в «Плановых датах». За SHIP_PHOTO_DAYS дней до плановой даты отгрузки
(«Плановые даты») — письмо ОТК: сделать фотографии изделия перед отгрузкой (адрес «ОТК» в «Почте уведомлений»).
Права: модуль `ship`; отметки — колонки шаблона `ship.packed`, `ship.shipped` («Изменяет»).
"""
from datetime import date, timedelta

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user

from .extensions import db
from .fields import can_edit
from .menu import module_required
from .models import Project, ProjectShipment
from .timeutil import now_utc, to_local

bp = Blueprint("ship", __name__)
SHIP_PHOTO_DAYS = 5


def rows(view="todo"):
    """todo — к отгрузке (запущенные / в работе, не отгружено); done — отгружено."""
    from .planning import plans_of
    from .summary import project_stats
    from .workspace import done_since

    stats = project_stats()
    out = []
    for p in Project.query.order_by(Project.number).all():
        if not p.products:
            continue
        sh = p.shipment
        shipped = bool(sh and sh.shipped_on)
        if (view == "done") != shipped:
            continue
        if view == "done" and sh.shipped_on < to_local(done_since()).date():
            continue  # отгружено раньше, чем IT велел показывать («Права доступа» → «Сколько месяцев…»), — только в базе
        st = stats.get(p.id)
        if view == "todo" and st is not None and (st.closed or st.bom_archived):
            continue  # закрыто кнопкой / предварительный BOM в архиве — отгружать нечего (24.11.2026)
        if view == "todo" and p.launch is None and not (st and st.work_done):
            continue  # ещё не в производстве
        plan = plans_of(p).get("ship")
        pack_ops = [o for pr in p.products for c in pr.components for o in c.ops if o.code == "УПК"]
        out.append({"p": p, "pr": p.products[0], "sh": sh, "ready": bool(st and st.work_done),
                    "work": st.work if st else [0, 0], "plan": plan.plan_date if plan else None,
                    "pack_ops": (sum(1 for o in pack_ops if o.state == "d"), len(pack_ops)), "view": view})
    key = (lambda r: (r["plan"] is None, r["plan"] or date.max, r["p"].number)) if view == "todo" else \
          (lambda r: r["sh"].shipped_on)
    return sorted(out, key=key, reverse=(view == "done"))


@bp.get("/ship")
@module_required("ship")
def index():
    view = "done" if request.args.get("v") == "done" else "todo"
    today = to_local(now_utc()).date()
    # из карточки заказа (кнопка «Отгрузка», 25.11.2026) — только изделия этого заказа
    itp = None
    itp_id = request.args.get("itp", type=int)
    if itp_id:
        from .models import Itp

        itp = db.get_or_404(Itp, itp_id)
        ids = {p.id for p in itp.projects}
        pick = lambda rs: [r for r in rs if r["p"].id in ids]  # noqa: E731
    else:
        pick = lambda rs: rs  # noqa: E731
    return render_template("ship.html", rows=pick(rows(view)), view=view, today=today, n_todo=len(pick(rows("todo"))),
                           n_done=len(pick(rows("done"))), edit_pack=can_edit("ship", "packed"),
                           edit_ship=can_edit("ship", "shipped"), photo_days=SHIP_PHOTO_DAYS, itp=itp)


def _sh(p):
    if p.shipment is None:
        p.shipment = ProjectShipment(project_id=p.id)
    return p.shipment


@bp.post("/ship/<int:project_id>/pack")
@module_required("ship")
def pack(project_id):
    if not can_edit("ship", "packed"):
        abort(403)
    p = db.get_or_404(Project, project_id)
    sh = _sh(p)
    if request.form.get("undo") == "1":
        sh.packed_at, sh.packed_by = None, None
        flash(f"{p.number}: отметка «Упаковано» снята.", "success")
    else:
        sh.packed_at, sh.packed_by = now_utc(), current_user
        flash(f"{p.number}: упаковано.", "success")
    db.session.commit()
    return _back(url_for("ship.index", _anchor=f"s-{p.id}"))


def _back(default):
    """Из вкладки «Отгрузка» карточки заказа — обратно туда (поле next), иначе на страницу «Отгрузка»."""
    from .auth import _is_safe_next

    nxt = request.form.get("next")
    return redirect(nxt if _is_safe_next(nxt) else default)


@bp.post("/ship/<int:project_id>/ship")
@module_required("ship")
def ship(project_id):
    if not can_edit("ship", "shipped"):
        abort(403)
    p = db.get_or_404(Project, project_id)
    sh = _sh(p)
    if request.form.get("undo") == "1":
        sh.shipped_on, sh.shipped_by = None, None
        db.session.commit()
        flash(f"{p.number}: отметка «Отгружено» снята.", "success")
        return _back(url_for("ship.index", v="done"))
    try:
        d = date.fromisoformat(request.form.get("on") or to_local(now_utc()).date().isoformat())
    except ValueError:
        flash("Неверная дата отгрузки.", "danger")
        return _back(url_for("ship.index", _anchor=f"s-{p.id}"))
    sh.shipped_on, sh.shipped_by = d, current_user
    sh.doc_no = (request.form.get("doc_no") or "").strip()[:80]
    sh.note = (request.form.get("note") or "").strip()[:300]
    if sh.packed_at is None:
        sh.packed_at, sh.packed_by = now_utc(), current_user
    db.session.commit()
    from .itp import auto_close_orders

    closed = auto_close_orders()  # все изделия заказа отгружены — заказ в архив сразу (решение владельца 24.11.2026)
    left = [f"{o.code} {c.code}" for pr in p.products for c in pr.components for o in c.ops if o.state != "d"]
    if left:  # отгрузка закрывает изделие, но незакрытые работы остаются в данных — предупреждаем (04.12.2026)
        flash(f"{p.number}: отгружено, но не закрыты работы ({len(left)}): " + ", ".join(left[:8]) + ("…" if len(left) > 8 else "")
              + ". Закройте их или сообщите технологу.", "warning")
    flash(f"{p.number}: отгружено {d.strftime('%d.%m.%Y')}" + (f", документ {sh.doc_no}" if sh.doc_no else "")
          + " — изделие в «Архиве проектов»." + (" Заказ отгружен полностью и закрыт (в архиве)." if closed else ""),
          "success")
    return _back(url_for("ship.index"))


SKIP_DOC = "отгрузка не нужна"


def ship_skip_apply(itp=None, now=None) -> int:
    """«Упаковка и отгрузка не нужны» у заказа (25.11.2026): изделие, у которого все работы выполнены, — «Упаковано» и
    «Отгружено» сами (№ документа SKIP_DOC) → архив. → сколько изделий."""
    from .models import ShipSkip
    from .summary import project_stats

    now = now or now_utc()
    itps = [itp] if itp is not None else [s.itp for s in ShipSkip.query.all()]
    stats = project_stats()
    n = 0
    for i in itps:
        if i is None or i.ship_skip is None:
            continue
        for p in i.projects:
            st = stats.get(p.id)
            if st is None or st.completed or not st.work_done:
                continue
            sh = _sh(p)
            sh.packed_at = sh.packed_at or now
            sh.shipped_on, sh.doc_no = to_local(now).date(), SKIP_DOC
            n += 1
    if n:
        db.session.commit()
        from .itp import auto_close_orders

        auto_close_orders()
    return n


def photo_reminders(now=None) -> list:
    """За SHIP_PHOTO_DAYS дней до плановой отгрузки (и позже, пока не отгружено) — письмо ОТК: сделать фотографии.
    Одно письмо на проект и плановую дату."""
    from .notifications import _link, _send_once, recipient
    from .planning import plans_of

    if not recipient("NOTIFY_QC"):
        return []
    today = to_local(now or now_utc()).date()
    out = []
    for p in Project.query.all():
        plan = plans_of(p).get("ship")
        if plan is None or (p.shipment and p.shipment.shipped_on):
            continue
        if today < plan.plan_date - timedelta(days=SHIP_PHOTO_DAYS):
            continue
        pr = p.products[0] if p.products else None
        days = (plan.plan_date - today).days
        from .mailtpl import render

        subject, body = render("ship_photo", project=p.number,
                               product=f" ({pr.name or pr.code}, {pr.partner})" if pr else "",
                               ship_date=plan.plan_date.strftime("%d.%m.%Y"),
                               when=f"через {days} дн." if days > 0 else "дата наступила", link=_link(p))
        n = _send_once(p, f"ship_photo:{plan.plan_date.isoformat()}", recipient("NOTIFY_QC"), subject, body)
        out += [n] if n else []
    return out
