"""Детали внешней кооперации (ВК): количества по партиям и итоговые отметки (решение владельца 24.11.2026).

* Деталь ВК — позиция маршрутки, у которой есть хотя бы одна работа ВК (excel_import.is_vk_code: ВК, ВК(…), ОТК(ВК);
  не ВКО и не простой ОТК). Одна строка `part` = чертёж + материал в части проекта; одинаковые складываются.
* Склад принимает частями (part_receipt), ОТК проверяет частями (part_check.qty: пройден / не пройден + акт ОТК),
  брак снабжение заказывает повторно (part_reorder), мастер отдаёт в бригаду частями (part_issue_lot).
* Итоговые отметки детали ставятся и снимаются сами (sync_part): received_at — всё количество на складе без брака;
  inspected_at — всё количество прошло контроль (тогда же закрываются работы ВК позиции в маршруте); issue — всё
  отдано в бригаду. На них по-прежнему опираются статусы проекта, «Сводная», аналитика.
* Технолог может убрать деталь из списка ВК (part_exclude) — «не проверять», пока снабжение её не заказало;
  маршрутка при этом не меняется; «Вернуть» — деталь снова в списке.
"""
from .extensions import db
from .models import Part, PartCheck, PartExclude, PartIssue, PartIssueLot, PartReceipt, PartReorder, Setting, _q
from .timeutil import now_utc


def mat_key(material) -> str:
    """Материал для сравнения: пробелы схлопнуты (как при разборе маршрутки)."""
    return " ".join((material or "").split())


def parse_qty(raw, default: float, maximum: float):
    """Количество из формы: пусто — default; иначе число > 0 и не больше maximum. None — ошибка."""
    raw = (raw or "").strip().replace(",", ".").replace(" ", "")
    if not raw:
        return default if default > 0 else None
    try:
        v = _q(float(raw))
    except ValueError:
        return None
    return v if 0 < v <= _q(maximum) else None


def _last(items, attr):
    items = [x for x in items if getattr(x, attr)]
    return max(items, key=lambda x: getattr(x, attr)) if items else None


def sync_part(part) -> None:
    """Итоговые отметки детали по партиям. Вызывать после любой приёмки / проверки / выдачи / отмены."""
    from .extra import close_coop_ops

    plan = _q(part.qty_plan)
    # всё на складе (без брака)
    full = plan > 0 and _q(part.qty_received - part.qty_failed) >= plan
    if full and part.received_at is None:
        last = _last(part.receipts, "received_at")
        part.received_at, part.received_by = (last.received_at, last.received_by) if last else (now_utc(), None)
    elif not full:
        part.received_at = part.received_by = None
    # всё прошло входной контроль -> работы ВК позиции выполнены
    passed = plan > 0 and part.qty_passed >= plan
    if passed and part.inspected_at is None:
        last = _last([c for c in part.checks if c.verdict == PartCheck.PASS], "checked_at")
        part.inspected_at, part.inspected_by = (last.checked_at, last.checked_by) if last else (now_utc(), None)
        close_coop_ops(part, True, part.inspected_at, part.inspected_by)
    elif not passed and part.inspected_at is not None:
        part.inspected_at = part.inspected_by = None
        close_coop_ops(part, False)
    # всё отдано в бригаду
    issued = plan > 0 and part.qty_issued >= plan
    if issued and part.issue is None:
        last = _last(part.issue_lots, "issued_at")
        part.issue = PartIssue(issued_at=last.issued_at if last else now_utc(), issued_by=last.issued_by if last else None)
    elif not issued and part.issue is not None:
        part.issue = None


def add_receipt(part, qty, when, user) -> PartReceipt:
    r = PartReceipt(part=part, qty=qty, received_at=when, received_by=user)
    db.session.add(r)
    db.session.flush()
    sync_part(part)
    return r


def add_check(part, verdict, qty, note, when, user) -> PartCheck:
    c = PartCheck(part=part, verdict=verdict, qty=qty, note=note, checked_by=user, checked_at=when)
    db.session.add(c)
    db.session.flush()
    sync_part(part)
    return c


def add_issue(part, qty, when, user) -> PartIssueLot:
    x = PartIssueLot(part=part, qty=qty, issued_at=when, issued_by=user)
    db.session.add(x)
    db.session.flush()
    sync_part(part)
    return x


def add_reorders(part, when, user, expected) -> list:
    """Повторный заказ всего брака детали, по которому замену ещё не заказали."""
    out = []
    for c in part.fails_to_reorder:
        c.reorder = PartReorder(ordered_at=when, ordered_by=user, expected=expected)
        out.append(c.reorder)
    db.session.flush()
    return out


AUTO_NOTE = "проект уже завершён (архив) — деталь ВК закрыта автоматически при повторной загрузке маршрутки"


def auto_complete(part, user) -> None:
    """Деталь ВК, появившаяся в ЗАВЕРШЁННОЙ части проекта (повторная загрузка по новым правилам, например окраска ОК —
    работа подрядчика): вся цепочка закрывается сразу с пометкой — проект остаётся в архиве (решение владельца
    24.11.2026)."""
    from .models import PartCheckInfo, PartOrder, PartSheet

    now = now_utc()
    part.sheet = part.sheet or PartSheet(sent_by=user, sent_at=now)
    part.order = part.order or PartOrder(ordered_by=user, ordered_at=now, note=AUTO_NOTE[:200])
    if part.qty_to_receive > 0:
        add_receipt(part, part.qty_to_receive, now, user)
    if part.qty_wait_qc > 0:
        chk = add_check(part, PartCheck.PASS, part.qty_wait_qc, AUTO_NOTE, now, user)
        chk.info = PartCheckInfo(no_protocol=True)
    if part.qty_to_issue > 0:
        add_issue(part, part.qty_to_issue, now, user)


# ---------------------------------------------------------------- приёмщики ОТК

def part_vk_codes(part) -> set:
    """Коды работ кооперации у позиций детали ВК (ВК(…), ОТК(ВК), работы подрядчика)."""
    from .excel_import import is_vk_code
    from .extra import _part_ops

    return {o.code for o in _part_ops(part.project_id, part.drawing_no, part.material) if is_vk_code(o.code)}


def part_receivers(part) -> set:
    """id приёмщиков ОТК детали (по её работам кооперации, «Операции и отделы»); пусто — не назначен исполнитель."""
    from .models import OpReceiver

    codes = part_vk_codes(part)
    return {r.user_id for r in OpReceiver.query.filter(OpReceiver.code.in_(list(codes)))} if codes else set()


# ---------------------------------------------------------------- исключённые технологом детали

def excluded_keys(project) -> set:
    return {(x.drawing_no, mat_key(x.material)) for x in project.part_excludes}


def is_excluded(project_id, drawing, material=None) -> bool:
    q = PartExclude.query.filter_by(project_id=project_id, drawing_no=drawing)
    if material is not None:
        q = q.filter_by(material=mat_key(material))
    return q.first() is not None


def exclude_part(part, user) -> PartExclude:
    """Убрать деталь из списка ВК (без заказа и партий — проверяет вызывающий). Маршрутка (позиции и их работы)
    НЕ меняется — деталь только выходит из цепочки ВК (решение владельца 24.11.2026)."""
    x = PartExclude(project_id=part.project_id, drawing_no=part.drawing_no, material=mat_key(part.material),
                    qty_plan=part.qty_plan, excluded_by=user)
    db.session.add(x)
    db.session.delete(part)
    db.session.flush()
    return x


def restore_part(x) -> Part:
    """«Вернуть» убранную деталь в список ВК (возвращаются только детали ВК, которые технолог убрал)."""
    part = Part(project_id=x.project_id, drawing_no=x.drawing_no, material=x.material, qty_plan=x.qty_plan)
    db.session.add(part)
    db.session.delete(x)
    db.session.flush()
    return part


# ---------------------------------------------------------------- перенос старых данных (один раз)

def seed_coop_lots_v1() -> None:
    """Один раз (24.11.2026): старые отметки «принято / проверено / отдано» — в партии на всё количество, чтобы старые
    детали считались так же, как новые. Старый брак считается уже заказанным повторно (так работала прежняя цепочка)."""
    if db.session.get(Setting, "coop_lots_v1") is not None:
        return
    for part in Part.query.all():
        plan = part.qty_plan or 0
        if not part.receipts:
            for c in part.checks:
                if c.verdict == PartCheck.FAIL:  # брак: та приёмка была, потом снята
                    db.session.add(PartReceipt(part=part, qty=plan, received_at=c.received_at or c.checked_at,
                                               received_by_id=c.received_by_id))
            if part.received_at:
                db.session.add(PartReceipt(part=part, qty=plan, received_at=part.received_at,
                                           received_by_id=part.received_by_id))
        for c in part.checks:
            if c.qty is None:
                c.qty = plan
            if c.verdict == PartCheck.FAIL and c.reorder is None:
                c.reorder = PartReorder(ordered_at=c.checked_at, ordered_by_id=None, expected="")
        if part.inspected_at and not any(c.verdict == PartCheck.PASS for c in part.checks):
            db.session.add(PartCheck(part=part, verdict=PartCheck.PASS, qty=plan, note="",
                                     checked_at=part.inspected_at, checked_by_id=part.inspected_by_id))
        if part.issue is not None and not part.issue_lots:
            db.session.add(PartIssueLot(part=part, qty=plan, issued_at=part.issue.issued_at,
                                        issued_by_id=part.issue.issued_by_id))
    db.session.add(Setting(key="coop_lots_v1", value="1"))
    db.session.commit()
