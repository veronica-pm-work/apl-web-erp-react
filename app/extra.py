"""«Дополнительные операции»: работы, у которых нет своей ведомости участка.

* Сюда попадают все операции маршрута, кроме: работ участков заготовительного цеха (ЛР и STATIONS), сборки СБО
  («Сборка»), входного контроля и внешней кооперации (ОТК, ОТК(ВК), ВК, ВК(…) — закрываются цепочкой кооперации).
* Кто отмечает — отдел, который IT указал у работы в «Операциях и отделах» (например: С, СВ — слесари; СК — сварка;
  ПК — склад; ТР, АО, ОК — руководство производства и мастер). Отметка одна на работу: «Выполнено» (кто, когда).
  Слесарь видит только части проектов, где он в бригаде. Без права «Изменяет» — только просмотр всех работ.
* Слесарная (С) деталей, входящих в сборку, закрывается сама, когда слесарь отмечает сборку (СБО) «Сделано»
  (auto_fitting); снимается вместе с отметкой сборки.
* Работы цепочки кооперации (ОТК, ОТК(ВК), ВК, ВК(…); не ВКО) закрываются, когда ОТК отмечает «Контроль пройден»
  на всё количество детали (coop.sync_part -> close_coop_ops).
"""
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from .blanks import STATIONS, prev_op, split_code
from .excel_import import QC_NORM, is_vk_code
from .extensions import db
from .fields import can_edit
from .menu import module_required
from .models import (ROLE_BLANK, ROLE_WELD, Assignment, Component, ComponentOperation, Operation, Product, Project)
from .timeutil import now_utc

bp = Blueprint("ext", __name__)

# Приёмка на склад: покупные (ПК) и поставка заказчика (ПЗ) — свои закладки кладовщика
RECEIPTS = {"buy": {"t": "Приёмка покупных (ПК)", "code": "ПК", "what": "покупные позиции"},
            "cust": {"t": "Приёмка ПЗ (поставка заказчика)", "code": "ПЗ", "what": "позиции, которые поставляет заказчик"}}
OWN_SCREENS = {"ЛР", "СБО", *(c for s in STATIONS.values() for c in s["codes"]), *(r["code"] for r in RECEIPTS.values())}
AUTO_C = "авто: сборка "  # пометка в fact_worker у С, закрытой отметкой сборки


def is_coop_code(code: str) -> bool:
    """Работы цепочки деталей ВК: ОТК(ВК), ВК, ВК(…) и работы, которые выполняет подрядчик (excel_import.is_vk_code).
    Простой ОТК — габаритный контроль ОТК в журнале QSP (24.11.2026), не кооперация."""
    return is_vk_code(code)


def is_extra_code(code: str) -> bool:
    """В «Доп. операциях» — всё, кроме работ своих ведомостей, кооперации и работ, которые закрывает журнал QSP
    (ВИК, ДСЦ, УЗК, МПД, ГАМ, габаритный контроль). Испытания (ИГ, ИП, ИС) остаются: их отмечает производство."""
    from .otk import qc_closing_codes

    return (code not in OWN_SCREENS and not is_coop_code(code) and code not in qc_closing_codes()
            and code not in ignored_codes())


def orphan_coop(op) -> bool:
    """Работа внешней кооперации ВК(…) / ВК, по которой в части проекта НЕТ детали ВК (технолог убрал деталь из списка
    ВК — «проверять не надо», или старая загрузка): закрыть её через входной контроль нельзя, поэтому её отмечает
    отдел из справочника (снабжение — «получено от кооперации») в «Доп. операциях»."""
    if op.code in QC_NORM or not is_coop_code(op.code):
        return False
    from .models import Part

    comp = op.component
    return Part.query.filter_by(project_id=comp.product.project_id, drawing_no=comp.code).first() is None


def is_extra_op(op) -> bool:
    return is_extra_code(op.code) or orphan_coop(op)


def _active_project_ids(user=None) -> list:
    """Незавершённые части проектов; с user — только те, что он видит (itp.sees_project: мастер, руководитель
    производства — выданные в производство, слесарь — ещё и своей бригады)."""
    from .itp import sees_project
    from .summary import project_stats

    stats = project_stats()
    return [p.id for p in Project.query if p.products and not stats[p.id].completed
            and (user is None or sees_project(user, p))]


def _brigade_ids(user) -> set:
    return {a.project_id for a in Assignment.query.filter_by(user_id=user.id)}


def _ops(project_ids):
    if not project_ids:
        return []
    ops = (ComponentOperation.query.join(Component, Component.id == ComponentOperation.component_id)
           .join(Product, Product.id == Component.product_id).filter(Product.project_id.in_(project_ids)).all())
    return [o for o in ops if is_extra_op(o)]


def _depts() -> dict:
    return {o.code: (o.dept_codes, o.name or o.code_raw) for o in Operation.query.all()}


def work_depts(code, depts=None) -> list:
    """Кто отмечает работу: отделы из «Операций и отделов». Кода нет в справочнике или отдел не указан — мастер
    (заготовительный участок; решение владельца 24.11.2026), пока IT не назначит другой отдел."""
    return (depts or _depts()).get(code, ([], ""))[0] or [ROLE_BLANK]


def may_mark(user, op, depts=None, brigade=None) -> bool:
    """Может ли пользователь отметить работу: право «Изменяет», его отдел указан у работы; слесарь — свой проект."""
    if not can_edit("extra", "done", user):
        return False
    from .itp import order_closed

    if order_closed(op.component.product.project):  # заказ закрыт — отметок нет (04.12.2026)
        return False
    codes = work_depts(op.code, depts)
    if user.role not in codes:
        return False
    from .itp import sees_project

    if not sees_project(user, op.component.product.project):
        return False
    if user.role == ROLE_WELD:
        brigade = _brigade_ids(user) if brigade is None else brigade
        return op.component.product.project_id in brigade
    return True


def _visible(user):
    """Работы, которые видит пользователь: свои (по отделу) или все (только просмотр)."""
    ids = _active_project_ids(user)
    depts = _depts()
    if can_edit("extra", "done", user):
        brigade = _brigade_ids(user) if user.role == ROLE_WELD else None
        ops = [o for o in _ops(ids) if may_mark(user, o, depts, brigade)]
    else:
        ops = _ops(ids)
    return ops, depts


def my_open_count(user) -> int:
    ops, _ = _visible(user)
    return sum(1 for o in ops if o.state != "d" and can_edit("extra", "done", user))


@bp.get("/extra")
@module_required("extra")
def extra():
    ops, depts = _visible(current_user)
    code = request.args.get("code", "")
    codes = sorted({o.code_raw for o in ops})
    if code:
        ops = [o for o in ops if o.code_raw == code]
    f = request.args.get("f", "open")
    # по части проекта и коду работы: [сделано, всего] — отметки в строке проекта («ТР 3/5»)
    stats = {}
    for o in ops:
        s = stats.setdefault(o.component.product.project_id, {}).setdefault(o.code_raw, [0, 0])
        s[1] += 1
        s[0] += o.state == "d"
    groups = {}
    for o in sorted(ops, key=lambda o: (o.component.product.project.number, o.component.row_order, o.seq or 0)):
        prev = prev_op(o)
        waits = prev.code_raw if prev is not None and prev.state != "d" and o.state != "d" else ""
        if f == "open" and o.state == "d":
            continue
        drawing, pos = split_code(o.component.code)
        groups.setdefault(o.component.product.project, []).append(
            {"op": o, "comp": o.component, "drawing": drawing, "pos": pos, "waits": waits,
             "name": depts.get(o.code, ([], o.code_raw))[1], "auto": (o.fact_worker or "").startswith(AUTO_C)})
    editable = can_edit("extra", "done")
    return render_template("extra.html", groups=groups, codes=codes, code=code, f=f, editable=editable, stats=stats,
                           my_codes=sorted(c for c, (d, _) in depts.items() if current_user.role in d))


def _who():
    from flask import has_request_context

    u = current_user._get_current_object() if has_request_context() else None
    return u if u is not None and u.is_authenticated else None


def _set(op, done: bool):
    plan = op.qty_plan if op.qty_plan is not None else (op.component.qty or 0)
    if done:
        op.done_at, op.done_by, op.qty_fact, op.fact_worker = now_utc(), _who(), plan or None, ""
    else:
        op.done_at = op.done_by = op.qty_fact = None
        op.fact_worker = ""


@bp.post("/extra/<int:op_id>")
@module_required("extra")
def mark(op_id):
    op = db.get_or_404(ComponentOperation, op_id)
    if not is_extra_op(op) or not may_mark(current_user, op):
        abort(403)
    done = request.form.get("done") == "1"
    _set(op, done)
    db.session.commit()
    flash(f"{op.component.code}: {op.code_raw} — {'выполнено' if done else 'отметка снята'}.", "success")
    return redirect(url_for("ext.extra", code=request.form.get("code") or None, f=request.form.get("f") or None,
                            _anchor=f"x-{op.id}"))


@bp.post("/extra/project/<int:project_id>/all")
@module_required("extra")
def mark_all(project_id):
    """«Отметить всё» по части проекта и коду работы (например вся сварка СК по сборкам части проекта)."""
    p = db.get_or_404(Project, project_id)
    code = request.form.get("code_raw", "")
    depts, brigade = _depts(), _brigade_ids(current_user)
    n = 0
    for op in _ops([p.id]):
        if op.code_raw == code and op.state != "d" and may_mark(current_user, op, depts, brigade):
            _set(op, True)
            n += 1
    db.session.commit()
    flash(f"{p.number}: отмечено выполненными «{code}» — {n}.", "success" if n else "warning")
    return redirect(url_for("ext.extra", code=request.form.get("code") or None, f=request.form.get("f") or None))


# ---------------------------------------------------------------- автоматические отметки

def parent_map(product) -> dict:
    """{id позиции: сборка, в которую она входит}. По «Nr уровня» (Маршрут по компонентам), иначе — по коду:
    «<чертёж сборки> поз.N» и «<чертёж сборки>.N» входят в сборку с самым длинным совпадающим чертежом."""
    comps = sorted(product.components, key=lambda c: c.row_order)
    result = {}
    if any(c.level is not None for c in comps):
        stack = []
        for c in comps:
            if c.level is None:
                continue
            while stack and stack[-1].level >= c.level:
                stack.pop()
            if stack and stack[-1].level == c.level - 1:
                result[c.id] = stack[-1]
            stack.append(c)
        return result
    asms = [c for c in comps if c.is_assembly]
    for c in comps:
        best = None
        for a in asms:
            if a.id != c.id and (c.code.startswith(a.code + " поз") or c.code.startswith(a.code + ".")):
                if best is None or len(a.code) > len(best.code):
                    best = a
        if best is not None:
            result[c.id] = best
    return result


def auto_fitting(assembly_op, done: bool) -> int:
    """Сборка отмечена «Сделано» — у входящих в неё позиций закрывается слесарная (С) и СК позиции без собственной
    СБО; снята — снимается (только то, что закрыто автоматически)."""
    asm = assembly_op.component
    parents = parent_map(asm.product)
    mark = AUTO_C + asm.code
    n = 0
    for c in asm.product.components:
        if parents.get(c.id) is not asm:
            continue
        own_sbo = any(x.code == "СБО" for x in c.ops)
        for o in c.ops:
            # С — всегда; СК входящей позиции без собственной СБО — тоже (сварка при сборке родителя; 02.12.2026)
            if o.code != "С" and not (o.code == "СК" and not own_sbo):
                continue
            if done and o.state != "d":
                _set(o, True)
                o.fact_worker = mark
                n += 1
            elif not done and o.fact_worker == mark:
                _set(o, False)
                n += 1
    return n


AUTO_SBO = "авто: вместе со СБО"
FIT_AFTER_SBO = ("СК", "С")
AUTO_REST = "авто: работы до С сделаны"


def sync_fitting(comp) -> int:
    """Слесарная (С) по факту (решение владельца 24.11.2026): у позиции сделаны все работы, кроме С, — каждая С
    «выполнено» (пометка AUTO_REST); какая-то работа снова не сделана — такие С снимаются. Отметки слесаря и другие
    автоматические отметки С не трогаются. Вызывается само при каждой записи в базу (before_flush)."""
    # 25.11.2026: «остальные» = работы ДО этой С в маршруте (С почти всегда последняя — то же самое; С в середине
    # маршрута не ждёт следующих работ, которые сами ждут её, — иначе тупик). С первой в маршруте — не закрывается сама
    ops = comp.ops_sorted
    n = 0
    for i, f in enumerate(ops):
        if f.code != "С" or i == 0:
            continue
        all_done = all(o.state == "d" for o in ops[:i] if o.code != "С")
        if all_done and f.state != "d":
            plan = f.qty_plan if f.qty_plan is not None else (comp.qty or 0)
            f.done_at, f.done_by, f.qty_fact, f.fact_worker = now_utc(), None, plan or None, AUTO_REST
            n += 1
        elif not all_done and f.fact_worker == AUTO_REST:
            f.done_at = f.done_by = f.qty_fact = None
            f.fact_worker = ""
            n += 1
    return n


AUTO_IGN = "авто: не работа (IT — игнорировать)"
AUTO_PREV = "авто: вместе с предыдущей работой"
AUTO_PACK = "авто: при «Упаковано»"


def ignored_codes(session=None) -> set:
    """Коды, которые IT отметил «Игнорировать» («Операции и отделы»): не работы (номера, попавшие в маршрут при
    загрузке) — закрываются сами (Setting ops.ignore, коды через запятую; 25.11.2026)."""
    from .models import Setting

    s = (session or db.session).get(Setting, "ops.ignore")
    return {c.strip() for c in (s.value if s else "").split(",") if c.strip()}


def _auto(op, done: bool, mark: str, auto_marks=()) -> int:
    """Поставить / снять автоматическую отметку (снимается только своя автоматическая)."""
    if done and op.state != "d":
        plan = op.qty_plan if op.qty_plan is not None else (op.component.qty or 0)
        op.done_at, op.done_by, op.qty_fact, op.fact_worker = now_utc(), None, plan or None, mark
        return 1
    if not done and op.done_at is not None and op.fact_worker in (mark, *auto_marks):
        op.done_at = op.done_by = op.qty_fact = None
        op.fact_worker = ""
        return 1
    return 0


def auto_rules(comp, ignored=None) -> int:
    """Работы, которые закрываются сами (решения владельца 24–25.11.2026), по порядку:
    * «Игнорировать» у IT — всегда выполнено;
    * МРК — вместе с предыдущей работой маршрута;
    * ССК прямо перед СБО — вместе с ней;
    * КОМ — вместе со СБО позиции или при «Упаковано» части проекта;
    * УПК — при «Упаковано» в «Отгрузке»;
    * СК и С после выполненной СБО (где угодно дальше в маршруте сборки, в т. ч. повторные СК / С) — вместе с ней
      (решение владельца 25.11.2026);
    * С — когда сделаны все работы до неё (sync_fitting)."""
    ops = comp.ops_sorted
    ignored = ignored_codes() if ignored is None else ignored
    project = comp.product.project if comp.product is not None else None
    packed = bool(project is not None and project.shipment is not None and project.shipment.packed_at)
    n = 0
    for o in ops:
        if o.code in ignored:
            n += _auto(o, True, AUTO_IGN)
    sbo_done = False  # была ли раньше в маршруте выполненная СБО
    for i, o in enumerate(ops):
        prev = ops[i - 1] if i else None
        nxt = ops[i + 1] if i + 1 < len(ops) else None
        if o.code == "СБО":
            sbo_done = sbo_done or o.state == "d"
        if o.code in FIT_AFTER_SBO and (sbo_done or o.fact_worker == AUTO_SBO):
            n += _auto(o, sbo_done, AUTO_SBO)  # СБО сняли — снимаются закрытые так
            continue
        if o.code == "МРК" and prev is not None:
            n += _auto(o, prev.state == "d", AUTO_PREV, ("авто: вместе с ЛР",))
        elif o.code == "ССК" and nxt is not None and nxt.code == "СБО":
            n += _auto(o, nxt.state == "d", AUTO_SBO)
        elif o.code == "КОМ":
            any_sbo = any(x.code == "СБО" and x.state == "d" for x in ops)
            n += _auto(o, any_sbo or packed, AUTO_PACK if packed and not any_sbo else AUTO_SBO, (AUTO_PACK, AUTO_SBO))
        elif o.code == "УПК":
            n += _auto(o, packed, AUTO_PACK)
    return n + sync_fitting(comp)


def _fitting_before_flush(session, _ctx, _inst):
    from .models import ComponentOperationMark, ProjectShipment

    comps = {}
    for obj in list(session.new) + list(session.dirty) + list(session.deleted):
        if isinstance(obj, ProjectShipment):  # «Упаковано» — УПК, КОМ части проекта
            with session.no_autoflush:
                proj = obj.project or (session.get(Project, obj.project_id) if obj.project_id else None)
            if proj is None:
                continue
            if proj.shipment is None and obj not in session.deleted:
                proj.shipment = obj
            for pr in proj.products:
                for c in pr.components:
                    comps[id(c)] = c
            continue
        op = obj if isinstance(obj, ComponentOperation) else (
            getattr(obj, "op", None) if isinstance(obj, ComponentOperationMark) else None)
        if op is not None and op.component is not None:
            comps[id(op.component)] = op.component
    if comps:
        with session.no_autoflush:
            ign = ignored_codes(session)
            for c in comps.values():
                auto_rules(c, ign)


def install_fitting_rule():
    from sqlalchemy import event
    from sqlalchemy.orm import Session

    if not event.contains(Session, "before_flush", _fitting_before_flush):
        event.listen(Session, "before_flush", _fitting_before_flush)


def sync_all_fitting() -> int:
    """Один проход по всей базе (уже отмеченные работы; после смены «Игнорировать» у IT)."""
    ign = ignored_codes()
    with db.session.no_autoflush:
        return sum(auto_rules(c, ign) for c in Component.query.all())


def close_after_assembly(sbo_op, done: bool) -> int:
    """Сборка (СБО) «Сделано» — все СК и С сборки после неё в маршруте (25.11.2026: и через другие работы, и повторные)
    выполнены вместе с ней; снята — снимаются (только закрытые так автоматически; то же делает auto_rules при записи).
    СК после этого ждёт 100% визуального контроля сварки (если у изделия не «Контроль сварки (VT) не нужен»).
    Возвращает, сколько СК / С закрыто (снято) отметкой этой сборки."""
    ops = sbo_op.component.ops_sorted
    idx = next((k for k, o in enumerate(ops) if o is sbo_op), -1)
    n = 0
    for op in ops[idx + 1:]:
        if op.code not in FIT_AFTER_SBO:
            continue
        if done:
            if op.state != "d":
                _set(op, True)
                op.fact_worker = AUTO_SBO
            if op.fact_worker == AUTO_SBO:
                n += 1
        elif op.fact_worker == AUTO_SBO:
            _set(op, False)
            n += 1
    return n


def close_marking_after_laser(op, done: bool) -> bool:
    """Маркировка (МРК) сразу после лазерной резки делается на лазере — закрывается вместе с ЛР
    (пометка «авто: вместе с ЛР»); остальные МРК отмечает мастер в «Дополнительных операциях»."""
    from .blanks import next_op

    nxt = next_op(op)
    if nxt is None or nxt.code != "МРК":
        return False
    if done and nxt.state != "d":
        _set(nxt, True)
        nxt.fact_worker = "авто: вместе с ЛР"
        return True
    if not done and nxt.fact_worker == "авто: вместе с ЛР":
        _set(nxt, False)
        return True
    return False


def _part_ops(project_id, drawing, material):
    """Работы позиций детали ВК: тот же чертёж; если у детали указан материал — только позиции с этим материалом."""
    from .coop import mat_key

    ops = (ComponentOperation.query.join(Component, Component.id == ComponentOperation.component_id)
           .join(Product, Product.id == Component.product_id)
           .filter(Product.project_id == project_id, Component.code == drawing).all())
    mat = mat_key(material)
    return [o for o in ops if not mat or mat_key(o.component.material) == mat]


def close_coop_ops(part, done: bool, when=None, user=None) -> None:
    """ОТК: ВСЁ количество детали ВК прошло контроль — работы ВК этой позиции (ОТК, ОТК(ВК), ВК, ВК(…)) выполнены
    (по ним идёт цепочка маршрута: следующий участок видит «Можно изготавливать»). Отмена контроля — снимает."""
    for o in _part_ops(part.project_id, part.drawing_no, part.material):
        if not is_coop_code(o.code):
            continue
        if done:
            o.done_at, o.done_by = when or now_utc(), user
        else:
            o.done_at = o.done_by = None


# ---------------------------------------------------------------- склад: покупные (ПК) и поставка заказчика (ПЗ)

def _released_ids(project_ids) -> list:
    """Склад видит покупные (ПК) и поставку заказчика (ПЗ) только после «Чертежи выданы в производство» — технолог
    выдаёт чертежи вместе с ведомостями покупных и крепежа (решение владельца 24.11.2026)."""
    from .blanks import released

    return [p.id for p in Project.query.filter(Project.id.in_(list(project_ids))) if released(p)] if project_ids else []


def _receipt_ops(kind, project_ids):
    project_ids = _released_ids(project_ids)
    if not project_ids:
        return []
    return (ComponentOperation.query.filter(ComponentOperation.code == RECEIPTS[kind]["code"])
            .join(Component, Component.id == ComponentOperation.component_id)
            .join(Product, Product.id == Component.product_id).filter(Product.project_id.in_(project_ids)).all())


def receipt_open_count(kind) -> int:
    return sum(1 for o in _receipt_ops(kind, _active_project_ids()) if o.state != "d")


def _receipt_kind(kind):
    from .menu import can

    if kind not in RECEIPTS:
        abort(404)
    if not can(current_user, kind):
        abort(403)
    return RECEIPTS[kind]


@bp.get("/store/<kind>")
@login_required  # закладку (buy / cust) проверяет _receipt_kind
def receipt(kind):
    """Кладовщик: позиции с ПК / ПЗ по частям проектов в работе — «Получено на склад» по позиции или всё сразу."""
    spec = _receipt_kind(kind)
    f = request.args.get("f", "open")
    groups = {}
    for o in sorted(_receipt_ops(kind, _active_project_ids()),
                    key=lambda o: (o.component.product.project.number, o.component.row_order)):
        if f == "open" and o.state == "d":
            continue
        drawing, pos = split_code(o.component.code)
        groups.setdefault(o.component.product.project, []).append(
            {"op": o, "comp": o.component, "drawing": drawing, "pos": pos})
    return render_template("receipt.html", spec=spec, kind=kind, groups=groups, f=f, editable=can_edit(kind, "done"))


@bp.post("/store/<kind>/<int:op_id>")
@login_required
def receipt_mark(kind, op_id):
    spec = _receipt_kind(kind)
    if not can_edit(kind, "done"):
        abort(403)
    op = db.get_or_404(ComponentOperation, op_id)
    if op.code != spec["code"]:
        abort(400)
    done = request.form.get("done") == "1"
    _set(op, done)
    db.session.commit()
    flash(f"{op.component.code}: {'получено на склад' if done else 'отметка снята'}.", "success")
    return redirect(url_for("ext.receipt", kind=kind, f=request.form.get("f") or None, _anchor=f"r-{op.id}"))


@bp.post("/store/<kind>/project/<int:project_id>")
@login_required
def receipt_all(kind, project_id):
    spec = _receipt_kind(kind)
    if not can_edit(kind, "done"):
        abort(403)
    p = db.get_or_404(Project, project_id)
    n = 0
    for op in _receipt_ops(kind, [p.id]):
        if op.state != "d":
            _set(op, True)
            n += 1
    db.session.commit()
    flash(f"{p.number}: получено на склад — {n} ({spec['what']}).", "success" if n else "warning")
    return redirect(url_for("ext.receipt", kind=kind, f=request.form.get("f") or None, _anchor=f"p-{p.id}"))
