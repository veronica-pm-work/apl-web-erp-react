"""Правка отметок «сделано» в ведомостях (04.12.2026, решение владельца).

Рабочий участка, нажав «Отметить», сам количество уже не исправляет (ни уменьшить, ни снять). Вместо этого:
  * «Запрос мастеру» — что и почему исправить (можно указать, сколько должно быть) — мастер решает;
  * «Брак» — N штук испорчено: списываются сразу (деталь реально испорчена), работа открывается снова, мастер
    подтверждает или возвращает.
Чем выше должность, тем больше прав: 0 рабочий — только добавлять количество до «готово», запрос, брак;
1 мастер (и технолог) — исправлять, снимать, решать запросы, пока следующая операция не начата;
2 руководитель производства, IT, суперпользователь — исправлять и тогда, когда следующая операция уже начата.
Каждая правка вниз пишется в op_correction (кто, когда, было / стало). Проверки — на сервере."""
import logging

from flask import Blueprint, abort, flash, redirect, request, url_for
from flask_login import current_user, login_required

from .extensions import db
from .fields import can_edit
from .models import ROLE_BLANK, ROLE_IT, ROLE_LEAD, ROLE_TECH, ROLE_TECHHEAD, ComponentOperation, OpCorrection
from .timeutil import now_utc

log = logging.getLogger(__name__)
bp = Blueprint("corr", __name__)

LEVEL_WORKER, LEVEL_MASTER, LEVEL_LEAD = 0, 1, 2
KIND = {"request": "Запрос на исправление", "defect": "Брак", "fix": "Правка"}


def level(user=None) -> int:
    """0 рабочий, 1 мастер / технолог / руководитель отдела, 2 руководитель производства, IT, суперпользователь."""
    u = user or current_user
    if getattr(u, "is_super", False) or u.role in (ROLE_LEAD, ROLE_IT):
        return LEVEL_LEAD
    if u.role in (ROLE_TECH, ROLE_TECHHEAD) or u.is_head:
        return LEVEL_MASTER
    if u.role == ROLE_BLANK and not u.restricted:  # мастер заготовительного участка: без «своих закладок»
        return LEVEL_MASTER
    return LEVEL_WORKER


def _plan(op) -> float:
    return op.qty_plan if op.qty_plan is not None else (op.component.qty or 0)


def _next_started(op):
    from .blanks import next_op

    n = next_op(op)
    return n if n is not None and (n.qty_fact or n.done_at) else None


def block(op, new_qty: float, user=None) -> str:
    """Почему нельзя поставить new_qty (текст для человека) или пустая строка."""
    user = user or current_user
    cur = op.qty_fact or 0
    if new_qty == cur:
        return ""
    lvl = level(user)
    if lvl == LEVEL_WORKER:
        if new_qty < cur or op.done_at is not None:
            return ("Отметка уже сделана — рабочий её не меняет. Если ошиблись: «Запрос мастеру» (исправить) "
                    "или «Брак» (деталь испорчена) под строкой.")
        return ""
    if new_qty < cur and lvl == LEVEL_MASTER:
        n = _next_started(op)
        if n is not None:
            return (f"Следующая операция ({n.code_raw}) уже начата — уменьшить или снять отметку может "
                    "руководитель производства.")
    return ""


def log_fix(op, new_qty: float, user=None):
    """Автозапись: мастер / руководитель уменьшил или снял отметку (до commit вызвавшего)."""
    user = user or current_user
    cur = op.qty_fact or 0
    if new_qty < cur and level(user) >= LEVEL_MASTER:
        db.session.add(OpCorrection(op=op, kind="fix", qty=new_qty, old_qty=cur, state="auto", by=user,
                                    note="Отметка исправлена"))


def apply_qty(op, qty: float, user):
    """Ставит количество так же, как кнопка «Отметить» (кто сделал — прежний, если он был)."""
    qty = max(qty, 0)
    op.qty_fact = qty or None
    op.done_by = (op.done_by or user) if qty else None
    op.done_at = now_utc() if _plan(op) and qty >= _plan(op) else None
    if op.code == "ЛР":
        from .extra import close_marking_after_laser

        close_marking_after_laser(op, op.done_at is not None)


def can_mark(user=None) -> bool:
    from .blanks import STATIONS

    return any(can_edit(s, "cut", user) for s in list(STATIONS) + ["laser"])


def open_for(project) -> list:
    """Запросы и брак по части проекта, ждущие решения мастера."""
    ids = [o.id for pr in project.products for c in pr.components for o in c.ops]
    if not ids:
        return []
    return (OpCorrection.query.filter(OpCorrection.op_id.in_(ids), OpCorrection.state.in_(("open", "applied")))
            .order_by(OpCorrection.at).all())


def _back(op):
    from .auth import _is_safe_next

    nxt = request.form.get("next")
    return redirect(nxt if _is_safe_next(nxt) else url_for("main.index"))


def _notify(op, c):
    """Письмо мастеру (если почта настроена; ошибка почты работу не останавливает)."""
    try:
        from . import notifications as nt

        p = op.component.product.project
        what = "брак" if c.kind == "defect" else "запрос на исправление"
        body = (f"Часть проекта {p.number}, {op.component.code} — работа {op.code_raw}.\n"
                f"{current_user.display_name}: {what}" + (f", {c.qty:g} шт" if c.qty is not None else "") +
                (f"\nКомментарий: {c.note}" if c.note else "") +
                "\nРешение — в ведомости участка (блок «Запросы на исправление»).")
        nt._send_once(p, f"corr:{c.id}", nt.recipient("NOTIFY_MASTER"), f"{p.number}: {what} — {op.component.code}", body)
    except Exception:  # noqa: BLE001
        log.exception("Письмо о правке не отправлено")


def _num(raw):
    try:
        return float((raw or "").replace(",", ".")) if (raw or "").strip() else None
    except ValueError:
        return -1.0


@bp.post("/ops/<int:op_id>/correction")
@login_required
def create(op_id):
    """Рабочий: запрос мастеру на исправление или брак."""
    op = db.get_or_404(ComponentOperation, op_id)
    if not can_mark():
        abort(403)
    from .itp import CLOSED_MSG, order_closed

    if order_closed(op.component.product.project):
        flash(CLOSED_MSG, "danger")
        return _back(op)
    kind = request.form.get("kind")
    note = " ".join((request.form.get("note") or "").split())[:300]
    cur = op.qty_fact or 0
    if kind == "defect":
        n = _num(request.form.get("qty") or "1")
        if n is None or n < 1 or n != int(n):
            flash("Брак: укажите целое число штук, не меньше 1.", "danger")
        elif cur <= 0:
            flash(f"{op.component.code}: ещё ничего не отмечено сделанным — списывать нечего.", "danger")
        elif n > cur:
            flash(f"{op.component.code}: брак {n:g} шт больше, чем сделано ({cur:g}).", "danger")
        else:
            c = OpCorrection(op=op, kind="defect", qty=n, old_qty=cur, note=note, state="applied", by=current_user)
            db.session.add(c)
            apply_qty(op, cur - n, op.done_by or current_user)
            db.session.commit()
            _notify(op, c)
            flash(f"{op.component.code}: брак {n:g} шт списан, работа снова открыта (сделано {cur - n:g} из {_plan(op):g}). "
                  "Мастер получил сообщение.", "success")
        return _back(op)
    if kind != "request":
        abort(400)
    if len(note) < 3:
        flash("Напишите, что исправить (хотя бы несколько слов) — мастеру нужно понять, о чём запрос.", "danger")
        return _back(op)
    want = _num(request.form.get("qty"))
    if want is not None and (want < 0 or (_plan(op) and want > _plan(op))):
        flash(f"Сколько должно быть — число от 0 до {_plan(op):g}.", "danger")
        return _back(op)
    if any(x.state == "open" and x.kind == "request" and x.by_id == current_user.id for x in op.corrections):
        flash("Ваш запрос по этой строке уже у мастера — ждёт решения.", "warning")
        return _back(op)
    c = OpCorrection(op=op, kind="request", qty=want, old_qty=cur, note=note, state="open", by=current_user)
    db.session.add(c)
    db.session.commit()
    _notify(op, c)
    flash(f"{op.component.code}: запрос отправлен мастеру. Решение появится в этой строке.", "success")
    return _back(op)


@bp.post("/corrections/<int:cid>/decide")
@login_required
def decide(cid):
    """Мастер / руководитель: подтвердить или отклонить запрос / брак."""
    c = db.get_or_404(OpCorrection, cid)
    if level() < LEVEL_MASTER:
        abort(403)
    op = c.op
    if c.state not in ("open", "applied"):
        flash("Это уже решено.", "warning")
        return _back(op)
    from .itp import CLOSED_MSG, order_closed

    if order_closed(op.component.product.project):
        flash(CLOSED_MSG, "danger")
        return _back(op)
    approve = request.form.get("decision") == "approve"
    note = " ".join((request.form.get("note") or "").split())[:300]
    if not approve and len(note) < 3:
        flash("При отказе напишите причину — рабочий увидит её в строке.", "danger")
        return _back(op)
    if approve and c.kind == "request" and c.qty is not None:
        msg = block(op, c.qty)
        if msg:
            flash(msg, "danger")
            return _back(op)
        apply_qty(op, c.qty, current_user)
    elif not approve and c.kind == "defect":
        apply_qty(op, (op.qty_fact or 0) + (c.qty or 0), op.done_by or current_user)  # брак не подтверждён — вернуть
    c.state = "approved" if approve else "rejected"
    c.decided_by, c.decided_at, c.decision_note = current_user, now_utc(), note
    db.session.commit()
    flash(f"{op.component.code}: " + ("подтверждено." if approve else "отклонено — количество возвращено." if c.kind == "defect"
                                       else "отклонено."), "success")
    return _back(op)
