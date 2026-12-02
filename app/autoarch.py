"""Автоархивирование запущенных частей проектов (IT, «Система → Закрытие проектов», решение владельца 25.11.2026).

* Отсчёт — от «Отправить в производство» (ProjectLaunch.launched_at); дата запуска показывается у каждого проекта.
* Действия (ACTIONS): лазерная резка, каждая ведомость участка, сборка (СБО), прочие работы маршрута, NDT, отгрузка.
  У каждого — общее правило «Да / Нет» + дней (AutoRule); у части проекта можно поставить своё (AutoRuleProject).
* Срок наступает → сначала предупреждение (AutoWarn + письмо ответственному), закрытие — не раньше чем через
  WARN_DAYS после предупреждения: включённое правило никогда не закрывает работы мгновенно.
* Закрытие: открытые работы действия — done_at = время закрытия, done_by пусто (= «авто»); ведомость участка — в архив
  участка; NDT — «NDT не нужен» (по журналу — «NDT нет, авто»); отгрузка — «Отгружено» сегодня, документ AUTO_DOC.
  Всё пишется в AutoClosed; «Вернуть» снимает только автоматические отметки и ставит у проекта «Нет» по этому действию.
* Проверка — раз в час вместе с напоминаниями (notifications.run_otk_reminders_if_due).
"""
import json
import logging
from datetime import timedelta

from sqlalchemy import and_, case, func, or_, select

from .excel_import import QC_NORM, norm
from .extensions import db
from .models import (AutoClosed, AutoRule, AutoRuleProject, AutoWarn, Component, ComponentOperation,
                     ComponentOperationMark, NdtSkip, Operation, OperationDept, Product, Project, ProjectLaunch,
                     StationArchive)
from .timeutil import now_utc, to_local

log = logging.getLogger(__name__)

WARN_DAYS = 2
AUTO_DOC = "авто-архив"


def _actions():
    from .blanks import STATIONS

    blk, prod = "Заготовительный участок", "Производство"
    acts = [{"key": "laser", "t": "Лазерная резка", "grp": blk, "kind": "ops", "codes": {norm("ЛР")},
             "to": ("NOTIFY_MASTER",), "days": 30, "station": True}]
    for sid, st in STATIONS.items():
        acts.append({"key": sid, "t": st["t"], "grp": blk, "kind": "ops", "codes": {norm(c) for c in st["codes"]},
                     "to": ("NOTIFY_MASTER",), "days": 30, "station": True})
    acts += [
        {"key": "asm", "t": "Сборка (СБО)", "grp": prod, "kind": "ops", "codes": {norm("СБО")}, "to": ("NOTIFY_LEAD",),
         "days": 45},
        {"key": "other", "t": "Прочие работы маршрута", "grp": prod, "kind": "ops", "codes": None,
         "to": ("NOTIFY_LEAD",), "days": 45},
        {"key": "ndt", "t": "NDT (карта контроля швов)", "grp": "Качество и сварка", "kind": "ndt",
         "to": ("NOTIFY_SVAR",), "days": 5},
        {"key": "ship", "t": "Отгрузка", "grp": "Склад", "kind": "ship", "to": ("NOTIFY_STOREKEEPER", "NOTIFY_MASTER"),
         "days": 20},
    ]
    return acts  # порядок = порядок групп на странице


def actions() -> list:
    return _actions()


def _by_key() -> dict:
    return {a["key"]: a for a in _actions()}


def classify(code: str, acts=None):
    """Ключ действия для кода работы; None — работы ОТК / кооперации (закрываются своими модулями)."""
    if code in QC_NORM:
        return None
    for a in acts or _actions():
        if a["kind"] == "ops" and a["codes"] and code in a["codes"]:
            return a["key"]
    return "other"


# ---------------------------------------------------------------- правила

def global_rules() -> dict:
    """{key: (on, days)} — общие правила (нет строки — выключено, дни по умолчанию)."""
    have = {r.key: r for r in AutoRule.query.all()}
    return {a["key"]: ((have[a["key"]].on, have[a["key"]].days) if a["key"] in have else (False, a["days"]))
            for a in _actions()}


def save_global(form, user) -> None:
    for a in _actions():
        k = a["key"]
        days = _days(form.get(f"d_{k}"), a["days"])
        r = db.session.get(AutoRule, k) or AutoRule(key=k, days=days)
        r.on, r.days, r.updated_by_id = form.get(f"on_{k}") == "1", days, user.id
        db.session.add(r)
    db.session.commit()


def save_project(project, form, user) -> None:
    """Своё правило у части проекта; «как общее» — строка удаляется."""
    g = global_rules()
    for a in _actions():
        k = a["key"]
        mode = form.get(f"on_{k}")
        if mode is None:
            continue  # действия нет в форме (у проекта оно уже закрыто)
        r = db.session.get(AutoRuleProject, (project.id, k))
        if mode == "g":
            if r is not None:
                db.session.delete(r)
            continue
        days = _days(form.get(f"d_{k}"), g[k][1])
        r = r or AutoRuleProject(project_id=project.id, key=k, days=days)
        r.on, r.days, r.updated_by_id = mode == "1", days, user.id
        db.session.add(r)
    db.session.commit()


def _days(raw, default) -> int:
    try:
        return max(0, min(3650, int(str(raw).strip())))
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------- что открыто

def _open_ops(pids) -> dict:
    """{project_id: {key: [op_id, ...]}} — невыполненные работы (то же правило «выполнено», что в summary)."""
    if not pids:
        return {}
    op = ComponentOperation
    marks_n = (select(func.count(func.distinct(ComponentOperationMark.dept_code)))
               .where(ComponentOperationMark.component_operation_id == op.id).scalar_subquery())
    need_n = (select(func.count(OperationDept.id)).join(Operation, Operation.id == OperationDept.operation_id)
              .where(Operation.code == op.code).scalar_subquery())
    done = case((or_(op.done_at.isnot(None), and_(op.qty_plan > 0, op.qty_fact >= op.qty_plan),
                     and_(need_n > 0, marks_n >= need_n)), 1), else_=0)  # NULL (нет факта) → 0, как в summary
    rows = (db.session.query(Product.project_id, op.id, op.code).select_from(op)
            .join(Component, Component.id == op.component_id).join(Product, Product.id == Component.product_id)
            .filter(Product.project_id.in_(pids), done == 0))
    acts = _actions()
    out = {}
    for pid, oid, code in rows:
        key = classify(code, acts)
        if key:
            out.setdefault(pid, {}).setdefault(key, []).append(oid)
    return out


def overview(now=None) -> list:
    """Запущенные части проектов в работе: дата запуска и по каждому незакрытому действию — правило и срок.
    [{"p", "launched_at", "items": [{key, t, n, on, days, own, due, close_at, warned}]}]"""
    from .summary import project_stats

    now = now or now_utc()
    stats = project_stats()
    launches = (ProjectLaunch.query.join(Project, Project.id == ProjectLaunch.project_id)
                .order_by(Project.number).all())
    launches = [la for la in launches if not (stats.get(la.project_id) and stats[la.project_id].completed)]
    pids = [la.project_id for la in launches]
    opened = _open_ops(pids)
    g = global_rules()
    own = {(r.project_id, r.key): r for r in AutoRuleProject.query.filter(AutoRuleProject.project_id.in_(pids))} \
        if pids else {}
    warns = {(w.project_id, w.key): w for w in AutoWarn.query.filter(AutoWarn.project_id.in_(pids))} if pids else {}
    result = []
    for la in launches:
        p = la.project
        items = []
        for a in _actions():
            k = a["key"]
            if a["kind"] == "ops":
                ids = opened.get(p.id, {}).get(k, [])
                n, what = len(ids), f"{len(ids)} раб."
            elif a["kind"] == "ndt":
                ids, n = [], int(not p.ndt_files and p.ndt_skip is None)
                what = "NDT не загружен"
            else:
                ids, n = [], int(p.shipment is None or p.shipment.shipped_on is None)
                what = "не отмечено «Отгружено»"
            if not n:
                continue
            r = own.get((p.id, k))
            on, days = (r.on, r.days) if r is not None else g[k]
            due = la.launched_at + timedelta(days=days)
            w = warns.get((p.id, k))
            close_at = max(due, (w.at if w else max(now, due - timedelta(days=WARN_DAYS))) + timedelta(days=WARN_DAYS)) \
                if on else None
            items.append({"key": k, "t": a["t"], "grp": a["grp"], "n": n, "what": what, "ids": ids, "on": on, "days": days,
                          "own": r is not None, "due": due, "close_at": close_at, "warned": w, "act": a,
                          "left": (to_local(close_at).date() - to_local(now).date()).days if close_at else None})
        result.append({"p": p, "launch": la, "launched_at": la.launched_at,
                       "age": (to_local(now).date() - to_local(la.launched_at).date()).days, "items": items})
    return result


def due_now_counts(now=None) -> dict:
    """{key: сколько проектов уже прошли срок (при включении правила — предупреждение сразу, закрытие через 2 дня)}."""
    now = now or now_utc()
    out = {}
    for row in overview(now):
        for it in row["items"]:
            if row["launched_at"] + timedelta(days=it["days"]) <= now:
                out[it["key"]] = out.get(it["key"], 0) + 1
    return out


# ---------------------------------------------------------------- проверка по расписанию

def any_enabled() -> bool:
    return (AutoRule.query.filter_by(on=True).first() is not None
            or AutoRuleProject.query.filter_by(on=True).first() is not None)


def tick(now=None) -> int:
    """Предупреждения и закрытия по сроку. → сколько действий закрыто."""
    if not any_enabled():
        return 0
    now = now or now_utc()
    closed = 0
    for row in overview(now):
        p = row["p"]
        for it in row["items"]:
            if not it["on"]:
                continue
            due = it["due"]
            w = it["warned"]
            if w is None and now >= due - timedelta(days=WARN_DAYS):
                db.session.add(AutoWarn(project_id=p.id, key=it["key"], at=now))
                db.session.commit()
                _warn_mail(p, it, now)
                continue
            if w is not None and now >= due and now >= w.at + timedelta(days=WARN_DAYS):
                close(p, it, now)
                closed += 1
    if closed:
        from .itp import auto_close_orders

        auto_close_orders()
    return closed


def _warn_mail(p, it, now) -> None:
    from .notifications import _send_once, recipient

    when = to_local(max(it["due"], now + timedelta(days=WARN_DAYS))).strftime("%d.%m.%Y")
    subj = f"{p.number}: «{it['t']}» закроется автоматически {when}"
    body = (f"Часть проекта {p.number}, отправлена в производство "
            f"{to_local(it['due'] - timedelta(days=it['days'])).strftime('%d.%m.%Y')}.\n"
            f"«{it['t']}»: {it['what']}. По настройке автоархивирования (IT) {when} это будет закрыто автоматически "
            f"и будет считаться выполненным (с пометкой «авто»).\n"
            f"Если работы ещё идут — отметьте их или попросите IT поставить «Нет» для этого проекта.")
    to = ", ".join(a for a in (recipient(k) for k in it["act"]["to"]) if a)
    if not to:
        return
    try:
        _send_once(p, f"aarch:{it['key']}", to, subj, body)
    except Exception:  # noqa: BLE001 — письмо не должно ломать проверку
        db.session.rollback()
        log.exception("Автоархивирование: письмо не отправлено")


def close(p, it, now=None) -> AutoClosed:
    """Закрыть действие у части проекта сейчас (по сроку или кнопкой IT)."""
    now = now or now_utc()
    a, data = it["act"], {}
    n = it["n"]
    if a["kind"] == "ops":
        ids = it["ids"]
        for op in ComponentOperation.query.filter(ComponentOperation.id.in_(ids)).all():
            op.done_at, op.done_by_id = now, None
        data["ops"] = ids
        if a.get("station") and StationArchive.query.filter_by(project_id=p.id, station=a["key"]).first() is None:
            db.session.add(StationArchive(project_id=p.id, station=a["key"], archived_by_id=None, archived_at=now))
            data["sa"] = True
    elif a["kind"] == "ndt":
        if p.ndt_skip is None:
            p.ndt_skip = NdtSkip(by_id=None, at=now)
    else:
        from .shipping import _sh

        sh = _sh(p)
        data["packed"] = sh.packed_at is None
        sh.packed_at = sh.packed_at or now
        sh.shipped_on, sh.doc_no = to_local(now).date(), AUTO_DOC
    ac = AutoClosed(project_id=p.id, key=a["key"], at=now, count=n, data=json.dumps(data))
    db.session.add(ac)
    db.session.commit()
    log.info("Автоархивирование: %s — %s закрыто (%s)", p.number, a["key"], n)
    return ac


def undo(ac, user) -> None:
    """«Вернуть»: снять только автоматические отметки этой записи; у проекта по действию — «Нет»."""
    data = json.loads(ac.data or "{}")
    p, k = ac.project, ac.key
    if data.get("ops"):
        for op in ComponentOperation.query.filter(ComponentOperation.id.in_(data["ops"]),
                                                  ComponentOperation.done_by_id.is_(None),
                                                  ComponentOperation.done_at == ac.at).all():
            op.done_at = None
    if data.get("sa"):
        StationArchive.query.filter_by(project_id=p.id, station=k, archived_by_id=None).delete()
    if k == "ndt" and p.ndt_skip is not None and p.ndt_skip.by_id is None:
        db.session.delete(p.ndt_skip)
    if k == "ship" and p.shipment is not None and p.shipment.doc_no == AUTO_DOC:
        p.shipment.shipped_on, p.shipment.doc_no = None, ""
        if data.get("packed"):
            p.shipment.packed_at = None
        from .models import Itp

        for i in Itp.query.filter(Itp.closed_at.isnot(None)).all():
            if p in i.projects:
                i.closed_at = None
    g = global_rules()
    r = db.session.get(AutoRuleProject, (p.id, k)) or AutoRuleProject(project_id=p.id, key=k, days=g[k][1])
    r.on, r.updated_by_id = False, user.id
    db.session.add(r)
    AutoWarn.query.filter_by(project_id=p.id, key=k).delete()
    db.session.delete(ac)
    db.session.commit()


def journal(limit=200) -> list:
    return AutoClosed.query.order_by(AutoClosed.id.desc()).limit(limit).all()


def title(key: str) -> str:
    a = _by_key().get(key)
    return a["t"] if a else key
