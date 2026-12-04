"""«Журнал предъявления» ОТК (форма QSP 08.02.F4). Перестроен 24.11.2026 (решения владельца):

* Журнал один. Строка otk_entry — ПРЕДЪЯВЛЕНИЕ позиции (детали / сборки); внутри — ПРОВЕРКИ по видам контроля
  (otk_check), у каждой свои исполнитель, заключение, протокол, ФИО, дата и история повторов (otk_check_attempt).
* Какой код работы идёт в журнал и в какую вкладку — галочки IT в «Операциях и отделах» (op_config.qsp_tab):
  «Визуальный и измерительный» (ВИК), «Неразрушающий» (ДСЦ, МПД, УЗК, ГАМ), «Испытания» (ИГ, ИП, ИС), «Размеры и
  прочие» (ОТК — габаритный контроль: «Годно» только с PDF размеров). В коде виды не зашиты.
* Проверки по маршруту создаются сами (источник «по маршруту», «Ждёт предъявления»). «Предъявить в ОТК» — все или
  часть проверок; вида нет в маршруте — выбор вида обязателен (источник «по запросу»); дублей нет.
* Общий статус — сам: «Дата не назначена» → «Ждёт предъявления» → «Ожидает завершения контроля» → «Проверка
  пройдена» (все проверки) | «Несоответствие» (хотя бы одна). При несоответствии повторно проверяется только
  непройденная проверка; решения конструктора и технолога — как раньше. Итог (verdict, qc_at, act) пишется в
  otk_entry сам (sync_entry) — на нём держатся «Сводная», плановые даты, аналитика.
* Специалисты ОТК: IT отмечает направления в карточке пользователя (user_duty «qc:<код>»). Вкладка «Мои проверки» —
  свои виды (и назначенные лично); вид без специалиста видят все сотрудники ОТК («Не назначен исполнитель»);
  обзор — все сотрудники ОТК. Переназначение — любой сотрудник ОТК.
* Исправления: ошибочное заключение отменяется с причиной (запись остаётся); УЗК / МПД / ГАМ (op_config.removable)
  ОТК может убрать «не выполняем» с причиной; ошибочный запрос отменяет запросивший с причиной.
* Плановая дата: руководители конструкторского и технологического отделов — по любым изделиям; остальные — с
  отметкой IT «может ставить плановые даты» (user_duty «plan») и только по изделиям / заказам, где они в команде.
"""
import os
import uuid

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user
from sqlalchemy.orm import joinedload, selectinload

from .extensions import db
from .fields import can_edit, can_view, custom_fields, field_required, values_for
from .menu import module_required
from .models import (QSP_TABS, ROLE_LEAD, ROLE_QC, ROLE_TECHHEAD, Component, ComponentOperation, OpConfig, Operation, OtkAct,
                     OtkCheck, OtkCheckAttempt, OtkEntry, Product, Project, QcFile, QcFileLink, User, UserDuty)
from .timeutil import now_utc

bp = Blueprint("otk", __name__)

COLUMNS = ("plan", "presented", "qty", "verdict", "designer", "tech")
TAB_NAMES = dict(QSP_TABS)
SOURCE_LABELS = {"sk": "после СК", "route": "по маршруту", "request": "по запросу", "none": "вид не указан"}


# ---------------------------------------------------------------- справочники (кэш на запрос)

def _cached(key, load):
    """Кэш на один HTTP-запрос (как role_profiles); вне запроса — без кэша."""
    from flask import has_request_context

    if not has_request_context():
        return load()
    store = request.__dict__
    if key not in store:
        store[key] = load()
    return store[key]


def qsp_codes() -> dict:
    """{код работы: OpConfig} — коды, которые IT включил в журнал (op_config.qsp_tab)."""
    return _cached("_apl_qsp", lambda: {c.code: c for c in OpConfig.query.filter(OpConfig.qsp_tab != "").all()})


def code_names() -> dict:
    return _cached("_apl_opnames", lambda: {o.code: (o.name or o.code_raw) for o in Operation.query.all()})


def otk_codes() -> dict:
    """{код: название} работ журнала (для совместимости: закрытие работ ОТК, виды контроля позиции)."""
    names = code_names()
    return {c: names.get(c, c) for c in qsp_codes()}


def qc_closing_codes() -> set:
    """Коды журнала, которые выполняет сам ОТК: «Годно» закрывает работу маршрута (испытания — нет, их отмечает
    производство). Такие работы не показываются в «Доп. операциях»."""
    return {c for c, cfg in qsp_codes().items() if cfg.closes_op}


def skills(user) -> set:
    """Направления специалиста ОТК (коды видов контроля), которые отметил IT."""
    return {d.duty[3:] for d in user.duties if d.duty.startswith("qc:")} if user else set()


def has_duty(user, duty) -> bool:
    return user is not None and any(d.duty == duty for d in user.duties)


def specialists_by_code() -> dict:
    """{код: [пользователи ОТК с этим направлением]}."""
    def load():
        out = {}
        for d in UserDuty.query.filter(UserDuty.duty.like("qc:%")).all():
            out.setdefault(d.duty[3:], []).append(d.user)
        return out

    return _cached("_apl_specs", load)


def is_qc(user) -> bool:
    return user is not None and user.role == ROLE_QC


def may_judge(user, chk) -> bool:
    """Ставить заключение: назначенный специалист; не назначен — специалисты этого вида; специалистов нет — любой
    сотрудник ОТК. Плюс право IT «Заключение ОТК» (шаблон otkj)."""
    if not can_edit("otkj", "verdict"):
        return False
    if chk.assignee_id:
        return chk.assignee_id == user.id
    specs = specialists_by_code().get(chk.code, [])
    return user.id in {u.id for u in specs} if specs else is_qc(user)


def unassigned(chk) -> bool:
    return not chk.assignee_id and not specialists_by_code().get(chk.code)


def auto_assign(chk) -> bool:
    """Исполнитель сам (решение владельца 24.11.2026): у вида контроля один специалист (направление в карточке IT) —
    он и назначается; несколько — проверяет любой из них (назначение не ставится). Ручное назначение не трогается."""
    if chk.assignee_id or not chk.code or chk.removed_at is not None or chk.result is not None:
        return False
    specs = specialists_by_code().get(chk.code, [])
    if len(specs) == 1:
        chk.assignee = specs[0]
        return True
    return False


def specialist_names(chk) -> str:
    return ", ".join(u.display_name for u in specialists_by_code().get(chk.code, []))


def team_ids(project) -> set:
    """Команда изделия и заказа, которая уже есть в системе: технологи, конструкторы, команда части проекта (РП,
    сварщик, технолог), команда заказа (ITP), бригада, загрузивший маршрутку."""
    from .itp import project_designer_ids, project_tech_ids
    from .models import Assignment

    ids = project_tech_ids(project) | project_designer_ids(project)
    ids |= {m.user_id for m in project.members}
    i = project.itp_link.itp if project.itp_link is not None else None
    if i is not None:
        ids |= {m.user_id for m in i.members}
    ids |= {a.user_id for a in Assignment.query.filter_by(project_id=project.id)}
    return ids


def can_plan(user, project) -> bool:
    """Плановая дата проверки: руководители конструкторского и технологического отделов — по любым изделиям;
    остальные — с отметкой IT «может ставить плановые даты» и только где они в команде изделия / заказа."""
    if user is None:
        return False
    if user.role == ROLE_TECHHEAD or user.dept_role_code in ("design_head", "techhead"):
        return True
    if not has_duty(user, "plan"):
        return False
    # мастер и руководитель производства — команда всех выданных в производство изделий (решение владельца 24.11.2026)
    if (user.role == ROLE_LEAD or user.dept_role_code == "blank_head") and project.release is not None:
        return True
    return user.id in team_ids(project)


# ---------------------------------------------------------------- состав журнала и итог предъявления

def _route_codes_by_component(codes) -> dict:
    out = {}
    if codes:
        for cid, code in (db.session.query(ComponentOperation.component_id, ComponentOperation.code)
                          .filter(ComponentOperation.code.in_(list(codes)))):
            out.setdefault(cid, set()).add(code)
    return out


def sync_journal() -> None:
    """Проверки по маршруту — сами: у позиции с работой журнала есть предъявление и по проверке на вид (без дублей).
    Вид пропал из маршрута и по проверке ничего не отмечено — проверка убирается; пустое предъявление — тоже."""
    codes = set(qsp_codes())
    need = _route_codes_by_component(codes)
    # проверки и попытки — одной выборкой (раньше по запросу на каждое предъявление: сверка шла на каждый заход в проект)
    entries = {e.component_id: e for e in OtkEntry.query.options(
        selectinload(OtkEntry.checks).selectinload(OtkCheck.attempts)).all()}
    changed = False
    done_ids = None  # завершённые части проектов (архив) — считаются, только если появилась новая проверка
    for cid, cset in need.items():
        e = entries.get(cid)
        have = {c.code for c in e.checks} if e is not None else set()
        new = sorted(cset - have)
        archived = False
        if new:
            if done_ids is None:
                from .qsp_migrate import completed_project_ids

                done_ids = completed_project_ids()
            comp = db.session.get(Component, cid)
            archived = comp is not None and comp.product.project_id in done_ids
        if e is None:
            e = OtkEntry(component_id=cid, source="auto")
            db.session.add(e)
            entries[cid] = e
            changed = True
        for code in new:
            chk = OtkCheck(code=code, source="route")
            e.checks.append(chk)
            if archived:  # IT добавил вид в журнал, а проект уже в архиве — проверка закрыта, проект остаётся в архиве
                from .qsp_migrate import archive_pass

                archive_pass(chk)
            else:
                sk = comp.product.project.otk_skip if comp is not None else None
                if sk is not None:  # «Приёмка ОТК не нужна» у изделия (25.11.2026) — новая проверка закрыта сама
                    from .otk_skip import skip_pass

                    skip_pass(chk, sk)
                    db.session.flush()
                    close_otk_ops(e)
            changed = True
        for c in e.checks:  # был запрос, а теперь вид есть в маршруте — проверка «по маршруту»
            if c.code in cset and c.source != "route" and c.removed_at is None:
                c.source = "route"
                changed = True
        if e.source != "auto":
            e.source = "auto"
            changed = True
    for cid, e in entries.items():
        cset = need.get(cid, set())
        if not e.checks and not cset and e.source != "auto":  # галочка без вида (как при переносе) — «Вид не указан»
            e.checks.append(OtkCheck(code="", source="none", requested_by=e.added_by))
            changed = True
            continue
        gone = [c for c in e.checks if c.source == "route" and c.code not in cset
                and not (c.presented_at or c.attempts or c.removed_at)]
        left = [c for c in e.checks if c not in gone]
        if e.source == "auto" and not cset:
            e.source = "pm"
            changed = True
        if not left and not (e.presented_at or e.qc_at or e.designer_at or e.tech_at or e.plan_date
                             or e.qty is not None):
            db.session.delete(e)  # проверки удаляются вместе с ним (каскад)
            changed = True
            continue
        for c in gone:
            db.session.delete(c)
            changed = True
    changed = _sync_sk_vik(entries) or changed
    # исполнитель по направлению — сам (открытые проверки без назначения)
    for e in entries.values():
        if e in db.session.deleted:
            continue
        for c in e.checks:
            changed = auto_assign(c) or changed
    # испытания (ИГ, ИП, ИС; 25.11.2026): предъявлены ОТК сами, когда выполнена ПРЕДЫДУЩАЯ работа маршрута (кто и
    # когда — из её отметки; испытание первое — сразу); «Принято» ОТК закрывает работу испытания (closes_op).
    # Работа без закрытия журналом (closes_op выключен у IT) — по-старому: предъявлена, когда выполнена
    from .archive_xlsx import op_done
    from .blanks import prev_op
    from .qsp_migrate import TEST_CODES

    cfgs = qsp_codes()
    auto_codes = {c for c, cfg in cfgs.items() if not cfg.closes_op} | {c for c in TEST_CODES if c in cfgs}
    if auto_codes:
        for e in entries.values():
            if e in db.session.deleted:
                continue
            for c in e.checks:
                if c.code in auto_codes and c.removed_at is None and not c.presented_at and c.result is None:
                    ops = [o for o in e.component.ops if o.code == c.code]
                    if not ops:
                        continue
                    if cfgs[c.code].closes_op:  # ждёт ОТК: готово к испытанию — предыдущая работа выполнена
                        src = prev_op(ops[0])
                        ready = src is None or src.state == "d"
                    else:
                        src = next((o for o in ops if o.state == "d"), None)
                        ready = src is not None
                    if ready:
                        when, _, _ = op_done(src) if src is not None else (None, None, None)
                        marks = [m for m in src.marks if m.done_by is not None] if src is not None else []
                        c.presented_at = when or now_utc()
                        c.presented_by = (src.done_by if src is not None else None) or (marks[-1].done_by if marks else None)
                        changed = True
    if changed:
        db.session.flush()
        db.session.expire_all()
        for e in OtkEntry.query.all():
            sync_entry(e)
        db.session.commit()


def _sync_sk_vik(entries: dict) -> bool:
    """02.12.2026 (решение владельца): СК, которую закрыл слесарь, сама попадает в журнал ОТК проверкой «ВИК»
    (источник «после СК»); пока ОТК не поставил заключение, СК «ждёт контроля». СК снова открыта и по проверке
    ничего не отмечено — проверка убирается. Не делается, если ВИК не включён в журнал (op_config.qsp_tab), у
    изделия «Контроль сварки (VT) не нужен» или у позиции ВИК уже есть в маршруте."""
    from .archive_xlsx import op_done
    from .pc import rules

    if "ВИК" not in qsp_codes():
        return False
    rule = rules().get("СК")
    if rule is None or rule.level != "weld":
        return False
    changed = False
    ops = (ComponentOperation.query.filter(ComponentOperation.code == "СК")
           .options(joinedload(ComponentOperation.component).joinedload(Component.product).joinedload(Product.project)).all())
    by_comp = {}
    for o in ops:
        by_comp.setdefault(o.component_id, []).append(o)
    for cid, cops in by_comp.items():
        e = entries.get(cid)
        vik = [c for c in e.checks if c.code == "ВИК" and c.removed_at is None] if e is not None else []
        sk = [c for c in vik if c.source == "sk"]
        done = [o for o in cops if o.state == "d"]
        comp = cops[0].component
        if not done or comp.product.project.vt_skip is not None:
            for c in sk:  # СК снова открыта (или VT не нужен) и заключения нет — проверка убирается
                if not (c.result or c.attempts):
                    db.session.delete(c)
                    changed = True
            continue
        if vik:
            continue  # ВИК уже есть (по маршруту или по запросу)
        if e is None:
            e = OtkEntry(component_id=cid, source="pm")
            db.session.add(e)
            entries[cid] = e
        when, _, _ = op_done(done[0])
        marks = [m for m in done[0].marks if m.done_by is not None]
        e.checks.append(OtkCheck(code="ВИК", source="sk", presented_at=when or now_utc(),
                                 presented_by=done[0].done_by or (marks[-1].done_by if marks else None)))
        changed = True
    return changed


_RANK = {OtkEntry.PASS: 0, "Принято": 0, OtkEntry.REWORK: 1, "Не принято": 1}


def sync_entry(e: OtkEntry) -> None:
    """Итог предъявления из проверок: предъявлено (первая предъявленная), заключение — когда проверены ВСЕ
    действующие проверки (худшее: «Не пройдена» > «Доработка» > «Пройдена»), № протоколов через «; »."""
    act = e.active_checks
    pres = [c for c in act if c.presented_at]
    first = min(pres, key=lambda c: c.presented_at) if pres else None
    e.presented_at = first.presented_at if first else None
    e.presented_by = first.presented_by if first else None
    results = [c.result for c in act]
    if act and all(r is not None for r in results):
        last = max(results, key=lambda r: r.qc_at)
        worst = max(results, key=lambda r: _RANK.get(r.verdict, 2))
        e.verdict = worst.verdict
        e.qc_at, e.qc_by = last.qc_at, last.qc_by
        acts = [r.act_no for r in results if r.act_no]
        e.act = e.act or OtkAct()
        e.act.act_no = "; ".join(dict.fromkeys(acts))[:80]
        e.verdict_note = "; ".join(r.note for r in results if r.note)[:500]
    else:
        e.verdict, e.verdict_note, e.qc_at, e.qc_by = "", "", None, None
        if e.act is not None:
            db.session.delete(e.act)
            e.act = None


def close_otk_ops(e: OtkEntry) -> int:
    """«Годно» по проверке, которую выполняет ОТК (op_config.closes_op) — эта работа маршрута позиции выполнена
    (кто и когда — из заключения). С 25.11.2026 так же закрываются испытания (ИГ, ИП, ИС)."""
    n = 0
    closing = qc_closing_codes()
    for c in e.active_checks:
        r = c.result
        if r is None or r.kind != "pass" or c.code not in closing:
            continue
        for o in e.component.ops:
            if o.code == c.code and o.state != "d":
                plan = o.qty_plan if o.qty_plan is not None else (e.component.qty or 0)
                o.done_at, o.done_by, o.qty_fact, o.fact_worker = r.qc_at, r.qc_by, plan or None, ""
                n += 1
    return n


def _reopen_op(chk) -> None:
    """Заключение по проверке отменено — работа маршрута, закрытая этой проверкой, снова не выполнена."""
    if chk.code not in qc_closing_codes():
        return
    for o in chk.entry.component.ops:
        if o.code == chk.code and o.done_at is not None and not o.marks:
            o.done_at = o.done_by = None
            o.qty_fact = None


def entry_controls(e: OtkEntry, codes: dict = None) -> list:
    """Виды контроля предъявления (названия)."""
    names = code_names()
    return [names.get(c.code, c.code) if c.code else "вид не указан" for c in e.active_checks]


def check_label(chk) -> str:
    return code_names().get(chk.code, chk.code) if chk.code else "Вид не указан"


# ---------------------------------------------------------------- экраны

def awaiting_count() -> int:
    """Цифра у пункта меню «Журнал предъявления» (04.12.2026): предъявлено, заключения ОТК ещё нет — только по
    действующим изделиям, которые пользователь видит (раньше считались и архив, и чужие изделия: 238 при пустом журнале)."""
    from .itp import sees_project
    from .qsp_migrate import completed_project_ids

    done = completed_project_ids()
    seen, n = {}, 0
    q = OtkEntry.query.filter(OtkEntry.presented_at.isnot(None), OtkEntry.qc_at.is_(None))
    for e in q.all():
        project = e.component.product.project
        if done is not None and project.id in done:
            continue
        if seen.setdefault(project.id, sees_project(current_user, project)):
            n += 1
    return n


def _visible_entries(project_id=None, archive=None) -> list:
    """Строки журнала по изделиям, которые пользователь видит. archive: None — все; False — только действующие части
    проектов; True — только завершённые (архив). Решение владельца 24.11.2026: по умолчанию — действующие."""
    from .itp import sees_project

    q = (OtkEntry.query.join(Component, Component.id == OtkEntry.component_id)
         .join(Product, Product.id == Component.product_id).join(Project, Project.id == Product.project_id))
    if project_id:
        q = q.filter(Project.id == project_id)
    done = shown = None
    if archive is not None:
        from .qsp_migrate import archive_visible_ids, completed_project_ids

        # архив — N месяцев после завершения проекта (IT), старше — только в базе
        done, shown = completed_project_ids(), archive_visible_ids()
    seen = {}
    entries = [e for e in q.all() if seen.setdefault(
        e.component.product.project_id, sees_project(current_user, e.component.product.project))
        and (done is None or (e.component.product.project_id in done) == archive)
        and (not archive or e.component.product.project_id in shown)]
    entries.sort(key=lambda e: (e.component.product.project.number, e.component.product.id,
                                not e.component.nr.isdigit(), int(e.component.nr) if e.component.nr.isdigit() else 0,
                                e.component.code))
    return entries


def _group(rows, entry_of=lambda x: x):
    """[(заказ, [(часть проекта, [строки])])]."""
    groups = []
    for x in rows:
        project = entry_of(x).component.product.project
        order = project.number.split("/")[0]
        if not groups or groups[-1][0] != order:
            groups.append((order, []))
        parts = groups[-1][1]
        if not parts or parts[-1][0].id != project.id:
            parts.append((project, []))
        parts[-1][1].append(x)
    return groups


ENTRY_FILTERS = {"work": "В работе", "nodate": "Дата не назначена", "wait": "Ждут предъявления",
                 "check": "Ожидает завершения контроля", "nc": "Несоответствие", "done": "Проверка пройдена",
                 "all": "Все"}
CHECK_FILTERS = {"open": "Ждут заключения", "wait": "Ещё не предъявлены", "fail": "Несоответствие",
                 "pass": "Пройдены", "all": "Все"}


@bp.get("/otk/journal")
@module_required("otkj")
def journal():
    sync_journal()
    project_id = request.args.get("project", type=int)
    arch = request.args.get("arch") == "1"  # завершённые части проектов (архив) — отдельно
    entries = _visible_entries(project_id, archive=arch)
    edit = {k: can_edit("otkj", k) for k in COLUMNS}
    view = {k: can_view("otkj", k) for k in COLUMNS}
    qc_mode = is_qc(current_user) and request.args.get("view") != "entries"
    common = dict(project_id=project_id, arch=arch, edit=edit, view=view, verdicts=OtkEntry.VERDICTS, tabs=QSP_TABS,
                  names=code_names(), source_labels=SOURCE_LABELS, check_label=check_label, unassigned=unassigned,
                  specialist_names=specialist_names,
                  may_judge=lambda c: may_judge(current_user, c), itp_items=_itp_items(), qsp=qsp_codes(),
                  status_labels=OtkEntry.STATUS_LABELS, can_plan=lambda p: can_plan(current_user, p),
                  qc_mode=qc_mode, is_qc=is_qc(current_user))
    if qc_mode:  # сотрудник ОТК: проверки по видам контроля
        tab = request.args.get("t", "mine")
        tab = tab if tab in ("mine", "all", *TAB_NAMES) else "mine"
        f = request.args.get("f", "open")
        f = f if f in CHECK_FILTERS else "open"
        my = skills(current_user)
        checks = [c for e in entries for c in e.checks]

        def in_tab(c):
            if tab == "mine":
                return c.assignee_id == current_user.id or (not c.assignee_id and c.code in my) or unassigned(c)
            if tab == "all":
                return True
            cfg = qsp_codes().get(c.code)
            return (cfg.qsp_tab if cfg else "dim") == tab

        def in_filter(c):
            s = c.status
            return {"open": s in ("check", "nokind"), "wait": s == "wait", "fail": s == "fail", "pass": s == "pass",
                    "all": True}[f]

        tabbed = [c for c in checks if in_tab(c)]
        counts = {k: sum(1 for c in tabbed if in_filter_key(c, k)) for k in CHECK_FILTERS}
        tab_counts = {t: sum(1 for c in checks if c.status in ("check", "nokind") and (
            (qsp_codes().get(c.code).qsp_tab if qsp_codes().get(c.code) else "dim") == t)) for t in TAB_NAMES}
        tab_counts["mine"] = sum(1 for c in checks if c.status in ("check", "nokind") and (
            c.assignee_id == current_user.id or (not c.assignee_id and c.code in my) or unassigned(c)))
        rows = [c for c in tabbed if in_filter(c)]
        staff = User.query.filter_by(role=ROLE_QC).order_by(User.full_name).all()
        dim_codes = [c for c, cfg in qsp_codes().items() if cfg.needs_pdf]
        components = []
        if dim_codes:  # ОТК — габаритный контроль по любой сборке / детали изделия
            from .itp import sees_project

            for p in Project.query.order_by(Project.number):
                if p.products and p.release is not None and sees_project(current_user, p):
                    for pr in p.products:
                        components += [(p, c) for c in pr.components_sorted if c.ops]
        return render_template("otk_journal.html", groups=_group(rows, lambda c: c.entry), rows=rows, tab=tab, f=f,
                               filters=CHECK_FILTERS, counts=counts, tab_counts=tab_counts, staff=staff,
                               dim_codes=dim_codes, dim_components=components, **common)
    f = request.args.get("f", "work")
    f = f if f in ENTRY_FILTERS else "work"
    counts = {k: sum(1 for e in entries if e.status == k) for k in ("nodate", "wait", "check", "nc", "done")}
    rows = [e for e in entries if f == "all" or (f == "work" and e.status not in ("done", "removed"))
            or e.status == f]
    cfields = custom_fields("otkj")
    candidates = []
    if edit["presented"] or can_edit("otkj", "include"):
        from .itp import sees_project
        from .summary import project_stats

        stats = project_stats()
        for p in Project.query.order_by(Project.number):
            if p.products and not stats[p.id].completed and sees_project(current_user, p):
                for pr in p.products:
                    candidates += [(p, c) for c in pr.components_sorted if c.ops and c.otk_entry is None
                                   and not ({o.code for o in c.ops} <= {"ПК", "ПЗ"})]
    return render_template("otk_journal.html", groups=_group(rows), rows=rows, f=f, filters=ENTRY_FILTERS,
                           counts=counts, candidates=candidates, cfields=cfields,
                           cvals=values_for(cfields, [e.id for e in rows]), **common)


def in_filter_key(c, k) -> bool:
    s = c.status
    return {"open": s in ("check", "nokind"), "wait": s == "wait", "fail": s == "fail", "pass": s == "pass",
            "all": True}[k]


def _back(e=None):
    nxt = request.form.get("next")
    from .auth import _is_safe_next

    if _is_safe_next(nxt):
        if e is not None and "#" not in nxt and nxt.startswith("/otk/journal"):
            nxt += f"#j-{e.id}"
        return redirect(nxt)
    return redirect(url_for("otk.journal", _anchor=f"j-{e.id}" if e else None))


def _component(component_id):
    """Позиция изделия, которое пользователь видит (itp.sees_project), иначе 403."""
    from .itp import sees_project

    comp = db.get_or_404(Component, component_id)
    if not sees_project(current_user, comp.product.project):
        abort(403)
    return comp


def _entry(entry_id):
    e = db.get_or_404(OtkEntry, entry_id)
    _component(e.component_id)
    return e


def _check(check_id):
    c = db.get_or_404(OtkCheck, check_id)
    _component(c.entry.component_id)
    return c


def _text(name, limit=500) -> str:
    return " ".join((request.form.get(name) or "").split())[:limit]


def _kinds_from_form() -> list:
    """Выбранные виды контроля (коды журнала) из формы, без неизвестных."""
    codes = qsp_codes()
    return [k for k in dict.fromkeys(request.form.getlist("kinds")) if k in codes]


def _request_checks(e, kinds, comment="") -> list:
    """Проверки «по запросу» для видов, которых у предъявления ещё нет (дублей нет: есть — используется она)."""
    out = []
    for k in kinds:
        cur = next((c for c in e.checks if c.code == k and c.removed_at is None), None)
        if cur is None:
            cur = OtkCheck(code=k, source="request", requested_by=current_user, comment=comment)
            e.checks.append(cur)
            auto_assign(cur)
        out.append(cur)
    return out


# ---------------------------------------------------------------- состав: запрос вида, галочка, сроки

@bp.post("/components/<int:component_id>/otk")
@field_required("otkj", "include")
def include(component_id):
    """Галочка в таблице изделия «в журнал / Предъявить в ОТК»: позиция с видами из маршрута — в журнале сама;
    без вида в маршруте — обязателен выбор вида (kinds; проверки «по запросу»). Снять галочку — отменить запросы:
    без отметок — убираются, с отметками — только с причиной (запись остаётся)."""
    comp = _component(component_id)
    on = request.form.get("on") == "1"
    e = comp.otk_entry
    if on:
        kinds = _kinds_from_form()
        if e is None:
            e = OtkEntry(source="pm", added_by=current_user)
            comp.otk_entry = e
        if not kinds and not e.active_checks:
            if e.id is None:
                comp.otk_entry = None
            flash(f"{comp.code}: вида контроля нет в маршруте — выберите вид (габаритный контроль, ВИК, ДСЦ, УЗК, "
                  "МПД, ГАМ, испытания).", "warning")
            db.session.rollback()
            return _redirect_component(comp)
        _request_checks(e, kinds, _text("comment"))
        db.session.flush()
        sync_entry(e)
        flash(f"{comp.code}: в журнале предъявления ОТК"
              + (f" — запрошено: {', '.join(code_names().get(k, k) for k in kinds)}." if kinds else "."), "success")
    elif e is not None:
        if e.source == "auto":
            flash(f"{comp.code}: в маршруте есть работа ОТК — позиция в журнале обязательна.", "warning")
        else:
            reason = _text("reason")
            reqs = [c for c in e.active_checks if c.source in ("request", "none")]
            if any(c.presented_at or c.attempts for c in reqs) or e.has_data:
                if not reason:
                    flash(f"{comp.code}: по позиции уже есть отметки — отменить запрос можно только с причиной "
                          "(в журнале: «отменить запрос»).", "danger")
                    return _redirect_component(comp)
                for c in reqs:
                    c.removed_at, c.removed_by, c.removed_reason = now_utc(), current_user, reason
                sync_entry(e)
                flash(f"{comp.code}: запрос в ОТК отменён (причина: {reason}); запись осталась в истории.", "success")
            else:
                db.session.delete(e)
                flash(f"{comp.code}: убрано из журнала предъявления ОТК.", "success")
    db.session.commit()
    return _redirect_component(comp)


def _redirect_component(comp):
    nxt = request.form.get("next")
    from .auth import _is_safe_next

    return redirect(nxt if _is_safe_next(nxt) else url_for("main.project", project_id=comp.product.project_id))


@bp.post("/otk/add")
def add():
    """«＋ Добавить на проверку ОТК» из журнала / страницы проекта: позиция и (если вида нет в маршруте) вид контроля."""
    if not (can_edit("otkj", "include") or can_edit("otkj", "presented")):
        abort(403)
    comp = _component(request.form.get("component_id", type=int))
    kinds = _kinds_from_form()
    e = comp.otk_entry
    if e is None:
        e = OtkEntry(source="pm", added_by=current_user)
        comp.otk_entry = e
    if not kinds and not e.active_checks:
        db.session.rollback()
        flash(f"{comp.code}: выберите вид контроля — в маршруте его нет.", "warning")
        return _back()
    checks = _request_checks(e, kinds, _text("comment"))
    db.session.flush()
    # «Вызвать ОТК» (производственный контроль: бригадир сомневается) — запрошенные проверки сразу предъявлены
    called = request.form.get("present") == "1" and can_edit("otkj", "presented")
    if called:
        present_checks(e, checks or e.active_checks, current_user)
    sync_entry(e)
    db.session.commit()
    flash(f"{comp.code}: " + ("ОТК вызван — проверка предъявлена в журнале QSP." if called
                              else "добавлено в журнал предъявления ОТК."), "success")
    if called:
        mail_presented(e)
    return _back(e)


@bp.post("/otk/<int:entry_id>/plan")
def plan(entry_id):
    e = _entry(entry_id)
    if not can_plan(current_user, e.component.product.project):
        abort(403)
    raw = (request.form.get("plan_date") or "").strip()
    if raw:
        from datetime import date

        try:
            raw = date.fromisoformat(raw).isoformat()
        except ValueError:
            flash("Некорректная дата.", "danger")
            return _back(e)
    e.plan_date = raw
    db.session.commit()
    flash(f"{e.component.code}: плановая дата проверки ОТК — {e.plan_text or 'не задана'}.", "success")
    return _back(e)


@bp.post("/otk/<int:entry_id>/qty")
@field_required("otkj", "qty")
def qty(entry_id):
    e = _entry(entry_id)
    raw = (request.form.get("qty") or "").replace(",", ".").strip()
    try:
        value = float(raw) if raw else None
        if value is not None and value < 0:
            raise ValueError
    except ValueError:
        flash("Количество — число не меньше 0.", "danger")
        return _back(e)
    e.qty = value
    db.session.commit()
    return _back(e)


# ---------------------------------------------------------------- предъявление

def _archive_attempt(e) -> None:
    """Решения конструктора и технолога прежнего несоответствия — в историю предъявления (otk_attempt)."""
    from .models import OtkAttempt

    e.attempts.append(OtkAttempt(
        n=len(e.attempts) + 1, presented_by=e.presented_by, presented_at=e.presented_at, verdict=e.verdict,
        verdict_note=e.verdict_note, act_no=e.act.act_no if e.act else "", qc_by=e.qc_by, qc_at=e.qc_at,
        designer_decision=e.designer_decision, designer_by=e.designer_by, designer_at=e.designer_at,
        tech_decision=e.tech_decision, tech_by=e.tech_by, tech_at=e.tech_at))
    e.designer_decision = e.tech_decision = ""
    e.designer_at = e.designer_by = e.tech_at = e.tech_by = None


def present_checks(e, checks, user) -> int:
    """Предъявить проверки (ещё не предъявленные и без заключения); вернуть, сколько предъявлено."""
    n, now = 0, now_utc()
    for c in checks:
        if c.removed_at is None and not c.presented_at and c.result is None:
            c.presented_at, c.presented_by = now, user
            n += 1
    return n


@bp.post("/otk/<int:entry_id>/present")
@field_required("otkj", "presented")
def present(entry_id):
    """«Предъявить в ОТК»: все проверки предъявления или отмеченные (check_ids); новые виды (kinds) — «по запросу».
    again=1 — после доработки: повторно предъявляются только непройденные проверки (прежний результат — в истории).
    undo=1 — отменить предъявление проверок, по которым ещё нет заключения."""
    e = _entry(entry_id)
    if request.form.get("undo") == "1":
        open_ = [c for c in e.active_checks if c.presented_at and c.result is None]
        if not open_:
            flash("ОТК уже дал заключение — отменить предъявление нельзя.", "danger")
        else:
            for c in open_:
                c.presented_at = c.presented_by = None
            sync_entry(e)
            db.session.commit()
            flash(f"{e.component.code}: предъявление отменено.", "success")
        return _back(e)
    raw = (request.form.get("qty") or "").replace(",", ".").strip()
    if raw and can_edit("otkj", "qty"):
        try:
            e.qty = float(raw)
        except ValueError:
            flash("Количество — число.", "danger")
            return _back(e)
    if request.form.get("again") == "1":
        failed = [c for c in e.active_checks if c.kind == "fail"]
        if not failed:
            flash(f"{e.component.code}: непройденных проверок нет.", "warning")
            return _back(e)
        _archive_attempt(e)
        now = now_utc()
        for c in failed:
            c.result.closed = True  # прежняя проверка — в истории; новая — номер n + 1
            c.presented_at, c.presented_by = now, current_user
        db.session.flush()
        sync_entry(e)
        db.session.commit()
        flash(f"{e.component.code}: предъявлено повторно — " + ", ".join(check_label(c) for c in failed) + ".",
              "success")
        mail_presented(e)
        return _back(e)
    kinds = _kinds_from_form()
    if kinds:
        _request_checks(e, kinds, _text("comment"))
        db.session.flush()
    ids = set(request.form.getlist("check_ids", type=int))
    targets = [c for c in e.active_checks if not ids or c.id in ids or c.code in kinds]
    if not e.active_checks:
        flash(f"{e.component.code}: выберите вид контроля — в маршруте его нет.", "warning")
        return _back(e)
    n = present_checks(e, targets, current_user)
    if not n:
        flash(f"{e.component.code}: уже предъявлено.", "warning")
        return _back(e)
    sync_entry(e)
    db.session.commit()
    flash(f"{e.component.code}: предъявлено ОТК ({n}).", "success")
    mail_presented(e)
    return _back(e)


def mail_presented(e) -> None:
    """Письмо ОТК «предъявлено — можно проводить контроль» и сообщение на экране, если не ушло."""
    from . import notifications

    for n in notifications.notify_otk_presented(e):
        if n.status == "sent":
            flash(f"ОТК получил письмо ({n.to_addr}).", "info")
        else:
            flash(f"Предъявление записано, но письмо ОТК не ушло ({n.to_addr or 'адрес не задан'}): {n.error}. "
                  "ОТК видит позицию в «Журнале предъявления»; адрес — IT в «Почте уведомлений».", "warning")


def present_by_assembly(component, user, done: bool) -> bool:
    """Слесарь отметил сборку «Сделано» — если сборка в журнале, её проверки предъявлены ОТК (ФИО, дата, время).
    Снял отметку — предъявление снимается, пока ОТК не дал заключение. Возвращает True, если журнал изменился."""
    e = component.otk_entry
    if e is None:
        return False
    if done:
        changed = present_checks(e, e.active_checks, user) > 0
    else:
        changed = False
        for c in e.active_checks:
            if c.presented_at and c.result is None and c.presented_by_id == user.id:
                c.presented_at = c.presented_by = None
                changed = True
    if changed:
        sync_entry(e)
    return changed


# ---------------------------------------------------------------- заключение ОТК по проверке

def _files_for(chk, n=None) -> list:
    n = chk.round if n is None else n
    return [lk.file for lk in chk.file_links if lk.n == n]


def _judge(chk, verdict, act, note, user) -> str:
    """Записать заключение по проверке. Пустая строка — успех, иначе текст ошибки."""
    if chk.removed_at:
        return "проверка снята"
    if not chk.code:
        return "сначала выберите вид контроля"
    if not chk.presented_at:
        return "ещё не предъявлено — заключение ставится после предъявления"
    if chk.result is not None:
        return "заключение уже записано — исправить можно только отменой с причиной"
    if verdict not in OtkEntry.VERDICTS:
        return "выберите заключение"
    if not act:  # без № протокола запись журнала для аудита (ISO 3834 / EN 1090) не годится — решение владельца
        return "впишите № протокола"
    cfg = qsp_codes().get(chk.code)
    if verdict == OtkEntry.PASS and cfg is not None and cfg.needs_pdf and not _files_for(chk):
        return "«Годно» по габаритному контролю — только с PDF размеров (прикрепите файл)"
    chk.attempts.append(OtkCheckAttempt(n=chk.round, verdict=verdict, act_no=act, note=note, qc_by=user,
                                        qc_at=now_utc(), presented_by=chk.presented_by,
                                        presented_at=chk.presented_at))
    return ""


def _after_judge(e) -> int:
    db.session.flush()
    closed = close_otk_ops(e)
    sync_entry(e)
    db.session.commit()
    return closed


@bp.post("/otk/check/<int:check_id>/verdict")
def check_verdict(check_id):
    chk = _check(check_id)
    if not may_judge(current_user, chk):
        abort(403)
    if not chk.code:  # перенесено без вида — ОТК выбирает вид при открытии (автоматически не подставляется)
        code = request.form.get("code", "")
        if code not in qsp_codes():
            flash("Выберите вид контроля.", "danger")
            return _back(chk.entry)
        chk.code = code
    if request.files.get("file") and request.files["file"].filename:
        err = _save_files(chk.entry.component.product.project, [chk], request.files.getlist("file"))
        if err:
            flash(err, "danger")
            return _back(chk.entry)
        db.session.flush()
    err = _judge(chk, request.form.get("verdict", ""), _text("act", 80), _text("note"), current_user)
    if err:
        db.session.rollback()
        flash(f"{chk.entry.component.code} · {check_label(chk)}: {err}.", "danger")
        return _back(chk.entry)
    closed = _after_judge(chk.entry)
    e = chk.entry
    flash(f"Записано: {e.component.code} · {check_label(chk)} — {chk.result.verdict}."
          + (f" Работа маршрута выполнена ({closed})." if closed else "")
          + f" Общий статус: {e.status_label}.", "success")
    return _back(e)


@bp.post("/otk/<int:entry_id>/verdict")
@field_required("otkj", "verdict")
def verdict(entry_id):
    """Одно заключение на всё предъявление (как раньше): записывается во все предъявленные проверки без заключения,
    по которым пользователь может ставить заключение (габаритный контроль без PDF — пропускается с сообщением)."""
    e = _entry(entry_id)
    if not any(c.presented_at for c in e.active_checks):
        flash("Позиция ещё не предъявлена — заключение ставится после предъявления.", "danger")
        return _back(e)
    open_ = [c for c in e.active_checks if c.presented_at and c.result is None]
    if not open_:
        flash(f"{e.component.code}: заключение ОТК уже записано — изменить его нельзя.", "danger")
        return _back(e)
    value = request.form.get("verdict", "")
    if value not in OtkEntry.VERDICTS:
        flash("Выберите заключение: " + " / ".join(OtkEntry.VERDICTS) + ".", "danger")
        return _back(e)
    act = _text("act", 80)
    if not act:
        flash(f"{e.component.code}: впишите № протокола — без него заключение не записывается.", "danger")
        return _back(e)
    done, skipped = [], []
    for c in open_:
        if not may_judge(current_user, c):
            continue
        err = _judge(c, value, act, _text("note"), current_user)
        (skipped.append(f"{check_label(c)} ({err})") if err else done.append(c))
    if not done:
        db.session.rollback()
        flash(f"{e.component.code}: ничего не записано" + (": " + "; ".join(skipped) if skipped else "") + ".",
              "danger")
        return _back(e)
    closed = _after_judge(e)
    if closed:
        flash(f"{e.component.code}: работы ОТК в маршруте позиции выполнены ({closed}).", "info")
    if skipped:
        flash(f"{e.component.code}: не записано — " + "; ".join(skipped) + ".", "warning")
    left = sum(1 for c in OtkCheck.query.filter(OtkCheck.presented_at.isnot(None), OtkCheck.removed_at.is_(None))
               if c.result is None)
    flash(f"Записано: {e.component.code} — {value}."
          + (" Конструктор и технолог получат позицию на решение." if e.needs_decisions else "")
          + (f" Осталось проверить: {left}." if left else " Всё предъявленное проверено 👍"), "success")
    return _back(e)


@bp.post("/otk/check/<int:check_id>/cancel")
def check_cancel(check_id):
    """Ошибочное заключение отменяется с обязательной причиной; исходная запись остаётся в истории."""
    chk = _check(check_id)
    if not is_qc(current_user) or not can_edit("otkj", "verdict"):
        abort(403)
    r = chk.result
    reason = _text("reason")
    if r is None:
        flash("Заключения по этой проверке нет.", "warning")
        return _back(chk.entry)
    if not reason:
        flash("Отмена заключения — только с причиной.", "danger")
        return _back(chk.entry)
    r.cancelled_at, r.cancelled_by, r.cancelled_reason = now_utc(), current_user, reason
    db.session.flush()
    _reopen_op(chk)
    sync_entry(chk.entry)
    db.session.commit()
    flash(f"{chk.entry.component.code} · {check_label(chk)}: заключение отменено (причина: {reason}).", "success")
    return _back(chk.entry)


@bp.post("/otk/check/<int:check_id>/assign")
def check_assign(check_id):
    """Переназначить проверку другому специалисту ОТК (пусто — снять назначение)."""
    chk = _check(check_id)
    if not is_qc(current_user):
        abort(403)
    uid = request.form.get("user_id", type=int)
    u = db.session.get(User, uid) if uid else None
    if uid and (u is None or u.role != ROLE_QC):
        abort(400)
    chk.assignee = u
    db.session.commit()
    flash(f"{chk.entry.component.code} · {check_label(chk)}: "
          + (f"исполнитель — {u.display_name}." if u else "назначение снято."), "success")
    return _back(chk.entry)


@bp.post("/otk/check/<int:check_id>/remove")
def check_remove(check_id):
    """Снять проверку с причиной (запись остаётся): ОТК — вид, который IT разрешил убирать («не выполняем»: УЗК, МПД,
    ГАМ); запросивший / с правом «в журнал» — ошибочный запрос."""
    chk = _check(check_id)
    reason = _text("reason")
    cfg = qsp_codes().get(chk.code)
    qc_ok = is_qc(current_user) and cfg is not None and cfg.removable and chk.result is None
    req_ok = chk.source in ("request", "none") and (chk.requested_by_id == current_user.id
                                                    or can_edit("otkj", "include")) and chk.result is None
    if not (qc_ok or req_ok):
        abort(403)
    if not reason:
        flash("Снять проверку можно только с причиной.", "danger")
        return _back(chk.entry)
    chk.removed_at, chk.removed_by, chk.removed_reason = now_utc(), current_user, reason
    db.session.flush()
    sync_entry(chk.entry)
    db.session.commit()
    flash(f"{chk.entry.component.code} · {check_label(chk)}: проверка снята (причина: {reason}).", "success")
    return _back(chk.entry)


@bp.post("/otk/dim/request")
def dim_request():
    """ОТК: габаритный контроль по любой сборке / детали изделия (выбор не ограничен) — проверка «по запросу»,
    сразу предъявлена (ОТК проводит её сам)."""
    if not is_qc(current_user) or not can_edit("otkj", "verdict"):
        abort(403)
    code = request.form.get("code", "")
    cfg = qsp_codes().get(code)
    if cfg is None or not cfg.needs_pdf:
        abort(400)
    ids = request.form.getlist("component_ids", type=int)
    if not ids:
        flash("Выберите сборку или деталь.", "warning")
        return _back()
    made = []
    for cid in ids:
        comp = _component(cid)
        e = comp.otk_entry or OtkEntry(source="pm", added_by=current_user)
        comp.otk_entry = e
        chk = _request_checks(e, [code], _text("comment"))[0]
        present_checks(e, [chk], current_user)
        made.append(comp.code)
    db.session.flush()
    for cid in ids:
        sync_entry(db.session.get(Component, cid).otk_entry)
    db.session.commit()
    flash("Габаритный контроль: " + ", ".join(made) + " — в «Моих проверках».", "success")
    return redirect(url_for("otk.journal", t="mine"))


# ---------------------------------------------------------------- PDF габаритного контроля

def qc_dir() -> str:
    d = os.path.join(current_app.instance_path, "uploads", "qc")
    os.makedirs(d, exist_ok=True)
    return d


def _save_files(project, checks, files, kind="otk", part_checks=()) -> str:
    """Сохранить PDF (только PDF: расширение и сигнатура %PDF) и привязать к проверкам (номер текущей попытки).
    Пустая строка — успех, иначе текст ошибки."""
    files = [f for f in files if f and f.filename]
    if not files:
        return "выберите PDF-файл"
    rev = _text("revision", 40)
    for f in files:
        head = f.stream.read(5)
        f.stream.seek(0)
        if not f.filename.lower().endswith(".pdf") or head != b"%PDF-":
            return f"«{f.filename}»: принимается только PDF"
    for f in files:
        stored = uuid.uuid4().hex + ".pdf"
        f.save(os.path.join(qc_dir(), stored))
        qf = QcFile(project=project, kind=kind, original_name=os.path.basename(f.filename)[:255], stored_name=stored,
                    revision=rev, uploaded_by=current_user)
        db.session.add(qf)
        for c in checks:
            db.session.add(QcFileLink(file=qf, check=c, n=c.round))
        for pc in part_checks:
            db.session.add(QcFileLink(file=qf, part_check=pc))
    return ""


@bp.post("/otk/files")
def upload_files():
    """ОТК: PDF с нанесёнными размерами — к одной или нескольким проверкам (позициям / сборкам) текущей попытки."""
    if not is_qc(current_user) or not can_edit("otkj", "verdict"):
        abort(403)
    checks = [_check(i) for i in request.form.getlist("check_ids", type=int)]
    if not checks:
        flash("Отметьте, к каким проверкам привязать файл.", "warning")
        return _back()
    projects = {c.entry.component.product.project_id for c in checks}
    if len(projects) != 1:
        flash("Один файл — к проверкам одной части проекта.", "warning")
        return _back()
    err = _save_files(checks[0].entry.component.product.project, checks, request.files.getlist("file"))
    if err:
        db.session.rollback()
        flash(err, "danger")
        return _back(checks[0].entry)
    db.session.commit()
    flash(f"PDF привязан к проверкам: {len(checks)}.", "success")
    return _back(checks[0].entry)


@bp.get("/otk/files/<int:file_id>")
def file_open(file_id):
    """Открыть PDF контроля — всем, у кого журнал (мастер видит результат и PDF, но не меняет) или приёмка ВК."""
    from .menu import can

    qf = db.get_or_404(QcFile, file_id)
    if not (can(current_user, "otkj") or can(current_user, "qc") or can(current_user, "qcres")):
        abort(403)
    path = os.path.join(qc_dir(), qf.stored_name)
    if not os.path.exists(path):
        abort(404)
    return send_file(path, mimetype="application/pdf", download_name=qf.original_name)


# ---------------------------------------------------------------- решения конструктора и технолога

def _decision(entry_id, who):
    e = _entry(entry_id)
    if not e.needs_decisions:
        flash("Решения конструктора и технолога нужны только при заключении ОТК «Нуждается в доработке» "
              "или «Не пройдена».", "danger")
        return _back(e)
    text = _text("decision")
    if not text:
        flash("Впишите решение.", "danger")
        return _back(e)
    setattr(e, f"{who}_decision", text)
    setattr(e, f"{who}_at", now_utc())
    setattr(e, f"{who}_by", current_user)
    db.session.commit()
    flash(f"{e.component.code}: решение {'конструктора' if who == 'designer' else 'технолога'} записано.", "success")
    return _back(e)


@bp.post("/otk/<int:entry_id>/designer")
@field_required("otkj", "designer")
def designer_decision(entry_id):
    return _decision(entry_id, "designer")


@bp.post("/otk/<int:entry_id>/tech")
@field_required("otkj", "tech")
def tech_decision(entry_id):
    return _decision(entry_id, "tech")


def abort_unless(cond):
    if not cond:
        abort(403)


# ---------------------------------------------------------------- выгрузка

@bp.get("/otk/journal/export")
@module_required("otkj")
def export():
    """Журнал предъявления (QSP 08.02.F4) в Excel — строка на проверку (вид контроля), с историей повторов."""
    import io
    import re

    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    from .timeutil import fmt

    sync_journal()
    project_id = request.args.get("project", type=int)
    rows = _visible_entries(project_id)
    wb = Workbook()
    ws = wb.active
    ws.title = "QSP 08.02.F4"
    ws.append(["QSP 08.02.F4 ЖУРНАЛ ПРЕДЪЯВЛЕНИЯ ОТК"])
    ws.append([])
    head = ["№", "Н/з", "Позиция", "Чертёж", "Наименование", "Кол-во", "Вид контроля", "Источник", "План. дата проверки",
            "Предъявил", "Дата", "Заключение ОТК", "№ протокола", "Комментарий ОТК", "Контролёр ОТК", "Дата",
            "Общий статус", "Решение конструктора", "Конструктор", "Дата", "Решение технолога", "Технолог", "Дата",
            "Прежние проверки", "Файлы (PDF)"]
    ws.append(head)
    for c in ws[3]:
        c.font, c.fill = Font(bold=True), PatternFill("solid", fgColor="E9ECEF")
    name = lambda u: u.display_name if u else ""  # noqa: E731
    when = lambda t: fmt(t).split(" ")[0] if t else ""  # noqa: E731
    i = 0
    for e in rows:
        comp = e.component
        for chk in e.checks or [None]:
            i += 1
            r = chk.result if chk is not None else None
            hist = [a for a in (chk.attempts if chk else []) if a is not r]
            ws.append([i, comp.product.project.number, comp.nr, comp.code, comp.name or "", e.qty_shown,
                       check_label(chk) if chk else "", SOURCE_LABELS.get(chk.source, "") if chk else "",
                       e.plan_text, name(chk.presented_by if chk else e.presented_by),
                       when(chk.presented_at if chk else e.presented_at),
                       ("снята: " + chk.removed_reason) if chk is not None and chk.removed_at else (r.verdict if r else ""),
                       r.act_no if r else "", r.note if r else "", name(r.qc_by) if r else "", when(r.qc_at) if r else "",
                       e.status_label, e.designer_decision, name(e.designer_by), when(e.designer_at),
                       e.tech_decision, name(e.tech_by), when(e.tech_at),
                       "; ".join(f"№{a.n}: {a.verdict}" + (f", протокол {a.act_no}" if a.act_no else "")
                                 + f" ({when(a.qc_at)})" + (f" — отменено: {a.cancelled_reason}" if a.cancelled_at else "")
                                 for a in hist),
                       "; ".join(f"{lk.file.original_name} (рев. {lk.file.revision or '—'}, №{lk.n})"
                                 for lk in (chk.file_links if chk else []))])
    for col, w in zip("ABCDEFGHIJKLMNOPQRSTUVWXY", (5, 10, 8, 26, 24, 7, 22, 12, 12, 20, 11, 22, 14, 26, 20, 11, 22, 26,
                                                    20, 11, 26, 20, 11, 30, 30)):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = "A4"
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    number = db.session.get(Project, project_id).number if project_id else "все"
    return send_file(buf, as_attachment=True,
                     download_name="Журнал предъявления ОТК " + re.sub(r"[^\w.-]+", "-", number) + ".xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


def _itp_items() -> list:
    """Пункты ITP заказов (точки контроля, NCR) — блок «Пункты ITP» в журнале предъявления (23.11.2026)."""
    from .menu import can

    if not can(current_user, "itp"):
        return []
    from .itp import qc_items

    return qc_items(current_user)
