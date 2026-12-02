"""«Приёмка ОТК не нужна» у изделия (25.11.2026, решение владельца; пример — транспортные ложементы, мелочь).

Ставит руководитель проекта изделия или его заказа, руководитель технологического отдела (и суперпользователь); причина
обязательна. Все открытые проверки журнала QSP изделия — «Проверка пройдена» с пометкой «приёмка ОТК не нужна: <кто>,
<причина>», работы ОТК в маршруте закрываются (otk.close_otk_ops) — «Проверка ОТК» 100 %, этап «Приёмка ОТК» выполнен.
Новые проверки изделия (otk.sync_journal) закрываются так же. «Приёмка ОТК нужна — включить» — закрытое так снимается.
"""
from flask import Blueprint, abort, flash, redirect, request, url_for
from flask_login import current_user, login_required

from .extensions import db
from .models import ROLE_PM, ROLE_TECHHEAD, OtkCheckAttempt, OtkEntry, OtkSkip, Project
from .timeutil import now_utc

bp = Blueprint("otkskip", __name__)

ACT = "не нужна"


def may_skip(p, user=None) -> bool:
    user = user or current_user
    if user.is_super or user.role == ROLE_TECHHEAD:
        return True
    if user.role != ROLE_PM:
        return False
    if any(m.role_key == "pm" and m.user_id == user.id for m in p.members):
        return True
    itp = p.itp_link.itp if p.itp_link is not None else None
    pm = itp.member("pm") if itp is not None else None
    return pm is not None and pm.user_id == user.id


def note_of(skip) -> str:
    who = skip.by.display_name if skip.by else ""
    return f"приёмка ОТК не нужна — {who}: {skip.reason}"[:500]


def skip_pass(chk, skip, when=None) -> None:
    """Проверка изделия с «Приёмка ОТК не нужна» — «Проверка пройдена» с пометкой."""
    when = when or now_utc()
    e = chk.entry
    if not chk.presented_at:
        chk.presented_at = (e.presented_at if e is not None and e.presented_at else None) or when
        chk.presented_by = (e.presented_by if e is not None and e.presented_by else None) or skip.by
    n = chk.round  # текущее предъявление (после несоответствия — следующее)
    chk.attempts.append(OtkCheckAttempt(n=n, verdict=OtkEntry.PASS, act_no=ACT, note=note_of(skip), qc_at=when,
                                        qc_by=skip.by, presented_at=chk.presented_at, presented_by=chk.presented_by))


def _entries(p):
    return [c.otk_entry for pr in p.products for c in pr.components if c.otk_entry is not None]


def apply(p) -> int:
    from .otk import close_otk_ops, sync_entry

    n = 0
    for e in _entries(p):
        for c in e.active_checks:
            if c.result is None:
                skip_pass(c, p.otk_skip)
                n += 1
        db.session.flush()
        close_otk_ops(e)
        sync_entry(e)
    return n


def undo(p) -> int:
    """Снять то, что закрыто «Приёмка ОТК не нужна» (проверки снова ждут ОТК, работы ОТК снова не выполнены)."""
    from .otk import _reopen_op, sync_entry

    n = 0
    for e in _entries(p):
        for c in e.checks:
            last = c.result
            if last is not None and last.act_no == ACT and (last.note or "").startswith("приёмка ОТК не нужна"):
                db.session.delete(last)
                db.session.flush()
                db.session.expire(c)
                _reopen_op(c)
                n += 1
        db.session.flush()
        sync_entry(e)
    return n


@bp.post("/vt-skip/<int:project_id>")
@login_required
def vt_toggle(project_id):
    """«Контроль сварки (VT) не нужен» / «… нужен — включить» (25.11.2026): причина обязательна."""
    from .models import VtSkip

    p = db.get_or_404(Project, project_id)
    if not may_skip(p):
        abort(403)
    back = request.form.get("next") or url_for("main.project", project_id=p.id)
    if request.form.get("undo"):
        if p.vt_skip is not None:
            db.session.delete(p.vt_skip)
            db.session.commit()
            flash(f"{p.number}: контроль сварки (VT) снова нужен — сварку проверяет сварочный контролёр.", "success")
        return redirect(back)
    reason = " ".join((request.form.get("reason") or "").split())[:300]
    if not reason:
        flash(f"{p.number}: укажите причину, почему контроль сварки (VT) не нужен.", "warning")
        return redirect(back)
    if p.vt_skip is None:
        p.vt_skip = VtSkip(by=current_user, reason=reason)
        db.session.commit()
        flash(f"{p.number}: контроль сварки (VT) не нужен ({reason}) — сварка не ждёт сварочного контролёра.", "success")
    return redirect(back)


@bp.post("/otk-skip/<int:project_id>")
@login_required
def toggle(project_id):
    p = db.get_or_404(Project, project_id)
    if not may_skip(p):
        abort(403)
    back = request.form.get("next") or url_for("main.project", project_id=p.id)
    if request.form.get("undo"):
        if p.otk_skip is not None:
            n = undo(p)
            db.session.delete(p.otk_skip)
            db.session.commit()
            flash(f"{p.number}: приёмка ОТК снова нужна — снято закрытых так проверок: {n}.", "success")
        return redirect(back)
    reason = " ".join((request.form.get("reason") or "").split())[:300]
    if not reason:
        flash(f"{p.number}: укажите причину, почему приёмка ОТК не нужна (например: транспортные ложементы).", "warning")
        return redirect(back)
    if p.otk_skip is None:
        p.otk_skip = OtkSkip(by=current_user, reason=reason)
        db.session.flush()
        n = apply(p)
        db.session.commit()
        flash(f"{p.number}: приёмка ОТК не нужна ({reason}) — закрыто проверок: {n}; работы ОТК в маршруте выполнены.",
              "success")
    return redirect(back)
