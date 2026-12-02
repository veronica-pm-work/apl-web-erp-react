"""«Добавить в заказ» (25.11.2026, решение владельца) — один шаг одобрения для изделий, пришедших не по цепочке задач.

* BOM: конструктор или технолог загрузил → «Отправить руководителю проекта» → руководитель проекта (нет его —
  маркетинг) «Добавить в заказ» → BOM сразу уходит в технологический отдел (главный технолог назначает технолога; BOM
  технолога — уже у него). Руководитель проекта, загрузивший BOM сам, одобряет себя сам (кнопка «Отправить в ТО»).
* Маршрутка «в обход»: технолог загрузил изделие к заказу, который не передавали в ТО (или создан шаблон заказа), —
  изделие ждёт «Добавить в заказ».
* Через N дней (IT, «Права доступа», Setting order_add.days, по умолчанию 2) — одно напоминание одобряющему, и одобрить
  может ещё главный технолог. ITP / WPS («не нужен») отмечает одобряющий; «конструктор — я» — главный технолог.
* Пока ждёт или отклонено — «Чертежи выданы в производство» нельзя (views.release_problems).
* Автоархив: BOM, который загрузивший никуда не отправил, — в его архив через 30 дней.
"""
from datetime import timedelta

from flask import Blueprint, abort, flash, redirect, request, url_for
from flask_login import current_user, login_required

from .extensions import db
from .models import ROLE_MARKETING, ROLE_TECHHEAD, OrderAdd, Project, Setting
from .timeutil import now_utc

bp = Blueprint("oadd", __name__)

DAYS_DEFAULT = 2
BOM_ARCHIVE_DAYS = 30


def days() -> int:
    s = db.session.get(Setting, "order_add.days")
    try:  # 0 — руководитель ТО может добавить в заказ сразу (решение владельца 25.11.2026)
        return max(0, min(60, int(s.value))) if s and s.value != "" and s else DAYS_DEFAULT
    except ValueError:
        return DAYS_DEFAULT


def order_of(project):
    return project.itp_link.itp if project.itp_link is not None else None


def overdue(req, now=None) -> bool:
    return req.pending and (now or now_utc()) - req.requested_at >= timedelta(days=days())


def may_approve(user, req) -> bool:
    """Руководитель проекта заказа; нет его — маркетинг; через N дней — и главный технолог (и суперпользователь)."""
    if user is None or not user.is_authenticated or not req.pending:
        return False
    if user.is_super:
        return True
    itp = order_of(req.project)
    pm = itp.member("pm") if itp is not None else None
    if pm is not None and pm.user_id == user.id:
        return True
    if pm is None and user.role == ROLE_MARKETING:
        return True
    return user.role == ROLE_TECHHEAD and overdue(req)


def request_add(project, kind, user, note=""):
    """Изделие ждёт «Добавить в заказ» (повторная просьба после отказа — заново)."""
    req = project.order_add
    if req is None:
        req = project.order_add = OrderAdd(kind=kind)
    req.kind, req.requested_at, req.requested_by = kind, now_utc(), user
    req.decided_at = req.decided_by_id = req.reminded_at = None
    req.decision, req.note = "", (note or "")[:300]
    db.session.flush()
    _mail_request(req)
    return req


def approve_self(project, kind, user):
    """Одобрено сразу (руководитель проекта загрузил BOM сам / изделие пришло по цепочке)."""
    req = project.order_add or OrderAdd(kind=kind)
    project.order_add = req
    req.kind, req.requested_at, req.requested_by = kind, now_utc(), user
    req.decided_at, req.decided_by, req.decision = now_utc(), user, "add"
    return req


def pending_for(itp) -> list:
    return [p.order_add for p in itp.projects if p.order_add is not None and p.order_add.pending]


def blocked(project) -> str:
    """Почему изделие нельзя выдать в производство из-за «Добавить в заказ» ('' — можно)."""
    req = project.order_add
    if req is None:
        return ""
    if req.pending:
        return "изделие ждёт «Добавить в заказ» (руководитель проекта / маркетинг)"
    if req.decision == "reject":
        return "добавление в заказ отклонено"
    return ""


def _who_mails(req):
    from .itp import _personal
    from .notifications import recipient

    itp = order_of(req.project)
    pm = itp.member("pm") if itp is not None else None
    return _personal(pm.user) if pm is not None else recipient("NOTIFY_MARKETING")


def _send(req, kind, to, subject, body):
    from .notifications import _send_once

    if to:
        return _send_once(req.project, kind, to, subject, body)
    return None


def _link(req):
    from flask import current_app

    base = (current_app.config.get("BASE_URL") or "").rstrip("/")
    itp = order_of(req.project)
    return f"{base}/itp/{itp.id}" if itp is not None else f"{base}/projects/{req.project_id}"


def _mail_request(req):
    what = "BOM" if req.kind == "bom" else "маршрутная карта"
    itp = order_of(req.project)
    by = req.requested_by.display_name if req.requested_by else ""
    _send(req, f"oadd:{req.requested_at:%Y%m%d%H%M}", _who_mails(req),
          f"Добавить в заказ {itp.number if itp else ''}: {req.project.number}",
          f"{by} просит добавить в заказ {itp.number if itp else ''} изделие {req.project.number} ({what}).\n"
          f"Откройте заказ и нажмите «Добавить в заказ» или «Отклонить»: {_link(req)}")


def reminders(now=None) -> int:
    """Через N дней без решения — одно напоминание одобряющему и главному технологу (теперь может одобрить и он)."""
    from .notifications import recipient

    now = now or now_utc()
    n = 0
    for req in OrderAdd.query.filter(OrderAdd.decided_at.is_(None), OrderAdd.reminded_at.is_(None)).all():
        if not overdue(req, now):
            continue
        req.reminded_at = now
        subj = f"Напоминание: изделие {req.project.number} ждёт «Добавить в заказ»"
        body = (f"Изделие {req.project.number} ждёт решения больше {days()} дн. Теперь добавить или отклонить может и "
                f"руководитель технологического отдела: {_link(req)}")
        _send(req, "oadd_rem", _who_mails(req), subj, body)
        _send(req, "oadd_rem_th", recipient("NOTIFY_TECHHEAD"), subj, body)
        n += 1
    if n:
        db.session.commit()
    return n


def auto_archive_boms(now=None) -> int:
    """BOM, который загрузивший никуда не отправил (ни руководителю проекта, ни в ТО), — в его архив через 30 дней."""
    from .models import BomArchive, BomInfo

    now = now or now_utc()
    edge = now - timedelta(days=BOM_ARCHIVE_DAYS)
    n = 0
    for b in BomInfo.query.filter(BomInfo.sent_at.is_(None), BomInfo.uploaded_at < edge).all():
        p = b.project
        if p.bom_archive is not None or (p.order_add is not None and p.order_add.pending) or p.release is not None:
            continue
        p.bom_archive = BomArchive(by_id=b.uploaded_by_id)
        n += 1
    if n:
        db.session.commit()
    return n


def tick(now=None):
    reminders(now)
    auto_archive_boms(now)
    from .chain import sync

    sync(now)  # задачи цепочки заказа (25.11.2026)
    from .shipping import ship_skip_apply

    ship_skip_apply(now=now)  # «Упаковка и отгрузка не нужны» — готовые изделия в архив (25.11.2026)


# ---------------------------------------------------------------- обязательные поля заказа (шаблон «заказа нет»)

def missing_order_fields(itp) -> list:
    """Шаблон заказа (технолог выбрал «заказа нет»): без заказчика, оборудования и срока поставки по договору изделие
    в производство не выдаётся (решение владельца 25.11.2026). Заполняют руководитель ТО и маркетинг."""
    if itp is None or itp.empty is None:
        return []
    out = []
    if not (itp.customer or "").strip():
        out.append("заказчик")
    if not (itp.title or "").strip():
        out.append("оборудование (название)")
    if itp.order is None or itp.order.contract_date is None:
        out.append("поставка по договору")
    return out


# ---------------------------------------------------------------- решение

def _apply_design(itp, p, req, choice, now):
    """Что с заказом после «Добавить в заказ» (25.11.2026). Заказ ещё не передавали дальше — передаётся сейчас:
    need — нужна проработка конструктора (руководитель КО назначит); none — без проработки (в ТО); self — руководитель
    ТО «конструктор» (без проработки); пусто — по изделию: выбран конструктор КО — он конструктор заказа, иначе в ТО."""
    from .itp import send_itp_mail
    from .models import ROLE_DESIGN, ItpMember
    from .notifications import recipient

    if itp.member("design") is not None or itp.handed_to == "design":
        return
    if choice == "need":
        itp.handed_to, itp.handed_at, itp.handed_by = "design", now, current_user
        send_itp_mail(itp, "design", recipient("NOTIFY_DESIGN_HEAD"), "itp_design")
        return
    if not itp.handed_to:
        itp.handed_to, itp.handed_at, itp.handed_by = "tech", now, req.requested_by or current_user
    if choice == "self" and current_user.role == ROLE_TECHHEAD:
        db.session.add(ItpMember(itp=itp, role_key="design", user=current_user, assigned_by=current_user))
    elif not choice:
        designer = next((pr.designer for pr in p.products if pr.designer is not None and pr.designer.role == ROLE_DESIGN),
                        None)
        if designer is not None:
            db.session.add(ItpMember(itp=itp, role_key="design", user=designer, assigned_by=current_user))


@bp.post("/order-add/<int:project_id>")
@login_required
def decide(project_id):
    """«Добавить в заказ» / «Отклонить»; одобряющий отмечает «ITP не нужен», «WPS не нужен»; главный технолог —
    «конструктор — я» (если конструктора у заказа нет)."""
    from .models import ItpMember, ItpSkip, ItpWpsSkip

    p = db.get_or_404(Project, project_id)
    req = p.order_add
    if req is None or not may_approve(current_user, req):
        abort(403)
    itp = order_of(p)
    back = request.form.get("next") or (url_for("itp.view", itp_id=itp.id) if itp else url_for("main.project",
                                                                                             project_id=p.id))
    now = now_utc()
    if request.form.get("decision") == "reject":
        req.decided_at, req.decided_by, req.decision = now, current_user, "reject"
        req.note = (request.form.get("note") or "")[:300]
        unlinked = ""
        if req.kind == "route" and p.itp_link is not None:  # маршрутка отвязывается от заказа (25.11.2026)
            db.session.delete(p.itp_link)
            if p.link_info is not None:
                db.session.delete(p.link_info)
            db.session.flush()
            if itp is not None and itp.empty is not None and not [lk for lk in itp.links if lk.project_id != p.id]:
                db.session.delete(itp)  # шаблон заказа без изделий больше не нужен
                back = url_for("main.project", project_id=p.id)
            unlinked = " Изделие отвязано от заказа — технолог может привязать его к другому заказу или удалить."
        db.session.commit()
        flash(f"{p.number}: добавление в заказ отклонено.{unlinked}", "success")
        return redirect(back)
    req.decided_at, req.decided_by, req.decision = now, current_user, "add"
    if itp is not None:
        if request.form.get("itp_skip") == "1":
            if itp.empty is not None:
                itp.empty.not_needed_at, itp.empty.not_needed_by_id = now, current_user.id
            elif itp.skip is None:
                itp.skip = ItpSkip(by=current_user)
        if request.form.get("wps_skip") == "1" and itp.wps_skip is None:
            itp.wps_skip = ItpWpsSkip(by=current_user)
        # руководитель ТО — руководителем проекта заказа без РП (решение владельца 25.11.2026)
        if request.form.get("pm_self") == "1" and current_user.role == ROLE_TECHHEAD and itp.member("pm") is None:
            db.session.add(ItpMember(itp=itp, role_key="pm", user=current_user, assigned_by=current_user))
        _apply_design(itp, p, req, request.form.get("design", ""), now)
    b = p.bom
    sent = ""
    if b is not None and not b.sent_at:  # BOM добавлен в заказ — сразу в технологический отдел
        b.sent_at, b.sent_by = now, current_user
        if p.bom_archive is not None:
            db.session.delete(p.bom_archive)
        sent = " BOM отправлен в технологический отдел."
    db.session.commit()
    if sent and not b.tech_id:
        from .bom import _mail
        from .notifications import recipient

        _mail(p, "bom_sent", recipient("NOTIFY_TECHHEAD"), "bom_sent", who=current_user.display_name,
              count=sum(len(pr.components) for pr in p.products))
    from .chain import safe_sync

    safe_sync()  # заказ мог уйти в КО / ТО — задачи цепочки
    flash(f"{p.number}: добавлено в заказ {itp.number if itp else ''}.{sent}", "success")
    return redirect(back)
