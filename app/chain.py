"""Цепочка заказа через «Задачи» (25.11.2026, решение владельца; этап 2).

Задачи создаются и закрываются сами по состоянию карточки заказа (как авто-задачи «заполнить ITP»):
* маркетинг / РП «Чертежи переданы в конструкторский отдел» → руководителю КО: «назначить конструктора (или себя)»;
* назначен конструктор (в «Команде» заказа; руководитель может выбрать себя — тогда дальше по отделу не идёт) →
  конструктору: «проработать чертежи»; его «Готово» = «Чертежи проработаны» → заказ в технологическом отделе;
* заказ в ТО (передан сразу в ТО или конструктор закончил) → главному технологу: «назначить технолога (или себя)»;
* назначен технолог → технологу: «загрузить маршрутку (TRL)»; «Готово» засчитывается, только если к заказу привязано
  хотя бы одно изделие-маршрутка (BOM не в счёт — отдельный путь).
Снять сотрудника в «Команде» — его задача исчезает (данные остаются); переназначить — задача переходит к новому.
Задачи «назначить» закрываются сами, когда назначили; выполненные — в архиве у каждого (общее правило «Задач»).
Задачи видны в «Мои задачи» (у кого нет «Рабочего пространства») и в «Рабочем пространстве».
"""
from datetime import timedelta

from .extensions import db
from .models import ROLE_DESIGN, ROLE_TECHHEAD, Itp, OrderAutoTask, User, WsTask, WsTaskDelegate
from .timeutil import now_utc, to_local

PREFIX = "ch:"
TITLES = {"dh": "назначить конструктора (или себя) — «Команда» заказа",
          "d": "проработать чертежи — «Готово» = «Чертежи проработаны»",
          "th": "назначить технолога (или себя) — «Команда» заказа",
          "t": "загрузить маршрутку (TRL) к заказу — «Готово», когда изделие привязано"}


def _design_heads():
    return [u for u in User.query.filter_by(role=ROLE_DESIGN).all() if u.dept_role_code == "design_head" or u.is_head]


def _tech_heads():
    return User.query.filter_by(role=ROLE_TECHHEAD).all()


def _parse(key):
    _, kind, itp_id, uid = key.split(":")
    return kind, int(itp_id), int(uid)


def wanted() -> dict:
    """{ключ: (кому, заголовок, кто передал)} — какие задачи цепочки сейчас должны быть открыты."""
    from .itp import archived_template

    out = {}
    dheads, theads = None, None
    for i in Itp.query.filter(Itp.closed_at.is_(None)).all():
        if archived_template(i):
            continue
        by = i.handed_by_id or i.created_by_id
        if i.handed_to == "design" and not i.design_done_at:
            d = i.member("design")
            if d is None:
                dheads = dheads if dheads is not None else _design_heads()
                for h in dheads:
                    out[f"{PREFIX}dh:{i.id}:{h.id}"] = (h.id, f"Заказ {i.number}: {TITLES['dh']}", by)
            else:
                out[f"{PREFIX}d:{i.id}:{d.user_id}"] = (d.user_id, f"Заказ {i.number}: {TITLES['d']}", by)
        if i.tech_open:
            t = i.member("tech")
            if t is None:
                theads = theads if theads is not None else _tech_heads()
                for h in theads:
                    out[f"{PREFIX}th:{i.id}:{h.id}"] = (h.id, f"Заказ {i.number}: {TITLES['th']}", by)
            else:
                out[f"{PREFIX}t:{i.id}:{t.user_id}"] = (t.user_id, f"Заказ {i.number}: {TITLES['t']}", by)
    return out


def _progressed(kind, itp) -> bool:
    """Задача ушла, потому что шаг сделан (закрыть «выполнено»), а не потому что сотрудника сняли (удалить)."""
    if itp is None:
        return False
    if itp.closed_at is not None:
        return True
    if kind == "dh":
        return itp.member("design") is not None or itp.handed_to != "design"
    if kind == "d":
        return itp.design_done_at is not None
    if kind == "th":
        return itp.member("tech") is not None
    return False


def sync(now=None) -> int:
    """Привести задачи цепочки к состоянию заказов. → сколько изменено."""
    now = now or now_utc()
    today = to_local(now).date()
    want = wanted()
    have = {a.key: a for a in OrderAutoTask.query.filter(OrderAutoTask.key.like(PREFIX + "%")).all()}
    n = 0
    for key, (uid, title, by) in want.items():
        a = have.get(key)
        if a is not None and a.task is not None:
            continue  # открыта или уже выполнена («Готово» технолога) — не трогаем
        t = WsTask(owner_id=uid, title=title[:300], status="next", priority=1, due=today + timedelta(days=2),
                   notes="Цепочка заказа: создано автоматически из карточки заказа («Управление заказами»).")
        db.session.add(t)
        db.session.flush()
        db.session.add(WsTaskDelegate(task_id=t.id, by_id=by or uid))  # видно в «Мои задачи»
        if a is None:
            db.session.add(OrderAutoTask(key=key, task_id=t.id))
        else:
            a.task_id = t.id
        n += 1
    for key, a in have.items():
        if key in want or a.task is None or a.task.status == "done":
            continue
        kind, itp_id, _ = _parse(key)
        itp = db.session.get(Itp, itp_id)
        if _progressed(kind, itp):
            a.task.status, a.task.done_at = "done", now
        else:  # сотрудника сняли / переназначили / заказ удалён — задача исчезает (данные заказа остаются)
            db.session.delete(a.task)
            db.session.delete(a)
        n += 1
    if n:
        db.session.commit()
    return n


def safe_sync():
    try:
        sync()
    except Exception:  # noqa: BLE001 — цепочка задач не должна ломать основное действие
        db.session.rollback()
        from flask import current_app

        current_app.logger.exception("Цепочка задач заказа: ошибка синхронизации")


def check_done(task, user):
    """«Готово» по задаче цепочки: (можно?, сообщение). Конструктор — это «Чертежи проработаны» (делается здесь же);
    технолог — нужна привязанная к заказу маршрутка; «назначить» — назначают в «Команде» заказа."""
    a = OrderAutoTask.query.filter_by(task_id=task.id).first()
    if a is None or not a.key.startswith(PREFIX):
        return True, ""
    kind, itp_id, _ = _parse(a.key)
    itp = db.session.get(Itp, itp_id)
    if itp is None:
        return True, ""
    if kind in ("dh", "th"):
        return False, (f"Заказ {itp.number}: эта задача закроется сама, когда вы назначите сотрудника (или себя) — "
                       "«Управление заказами» → заказ → «Команда».")
    if kind == "d":
        if itp.handed_to == "design" and not itp.design_done_at:
            from .itp import mail_tech_stage

            itp.design_done_at, itp.design_done_by = now_utc(), user
            db.session.flush()
            try:
                mail_tech_stage(itp)
            except Exception:  # noqa: BLE001
                pass
        return True, f"Заказ {itp.number}: чертежи проработаны — заказ передан в технологический отдел."
    routes = [lk.project for lk in itp.links if lk.project.bom is None and lk.project.products
              and not (lk.project.order_add is not None and lk.project.order_add.decision == "reject")]
    if not routes:
        return False, (f"Заказ {itp.number}: «Готово» — после загрузки маршрутки (TRL): привяжите к заказу хотя бы одно "
                       "изделие.")
    return True, f"Заказ {itp.number}: маршрутка загружена ({', '.join(p.number for p in routes[:5])})."
