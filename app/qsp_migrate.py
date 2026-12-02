"""Один раз при запуске (24.11.2026): начальные настройки кодов работ и перенос журнала QSP 08.02.F4 в новую
структуру «предъявление → проверки по видам контроля». Ничего не удаляется.

* seed_op_config_v1 — op_config по умолчанию (дальше меняет IT в «Операциях и отделах»): журнал QSP — ВИК
  («Визуальный и измерительный»), ДСЦ / МПД / УЗК / ГАМ («Неразрушающий»; МПД, УЗК, ГАМ ОТК может убрать «не
  выполняем»), ИГ / ИП / ИС («Испытания», работу закрывает производство), ОТК («Размеры и прочие», габаритный контроль,
  «Годно» только с PDF); выполняет подрядчик — ОК, ГЦ, ХЦ, ТО, Д. Код «ОТК — Габаритный контроль» (отдел ОТК)
  заводится, если его нет; «ИC» (латинская C) → «ИС» в справочнике и маршрутах (коды работ уже совпадают).
* migrate_qsp_v1 — у каждой строки журнала проверки по видам из маршрута; строка без вида (галочка РП) — проверка
  «Вид не указан» (вид выбирает ОТК); заключение строки и прежние проверки (otk_attempt) — в каждую проверку.
* migration_report — что получится (для показа на копии базы до применения на рабочей).
"""
from .excel_import import norm
from .extensions import db
from .models import (ROLE_QC, OpConfig, Operation, OtkCheck, OtkCheckAttempt, OtkEntry, Setting)

QSP_DEFAULTS = {  # код: (вкладка, можно убрать, нужен PDF, «Годно» закрывает работу)
    "ВИК": ("vik", False, False, True),
    "ДСЦ": ("ndt", False, False, True), "МПД": ("ndt", True, False, True), "УЗК": ("ndt", True, False, True),
    "ГАМ": ("ndt", True, False, True),
    # испытания: с 25.11.2026 работу закрывает «Принято» ОТК (решение владельца); предъявляются сами, когда
    # предыдущая работа маршрута выполнена
    "ИГ": ("test", False, False, True), "ИП": ("test", False, False, True), "ИС": ("test", False, False, True),
    "ОТК": ("dim", False, True, True),
}
TEST_CODES = ("ИГ", "ИП", "ИС")


def seed_tests_close_v1() -> None:
    """Один раз (25.11.2026): испытания ИГ, ИП, ИС закрываются «Принято» ОТК в журнале QSP."""
    if db.session.get(Setting, "tests_close_v1") is not None:
        return
    for code in TEST_CODES:
        c = db.session.get(OpConfig, code)
        if c is not None:
            c.closes_op = True
    db.session.add(Setting(key="tests_close_v1", value="1"))
    db.session.commit()
EXTERNAL_DEFAULTS = ("ОК", "ГЦ", "ХЦ", "ТО", "Д")
DIM_NAME = "Габаритный контроль"


def seed_op_config_v1() -> None:
    if db.session.get(Setting, "op_config_v1") is not None:
        return
    for code, (tab, rem, pdf, closes) in QSP_DEFAULTS.items():
        c = db.session.get(OpConfig, code) or OpConfig(code=code)
        c.qsp_tab, c.removable, c.needs_pdf, c.closes_op = tab, rem, pdf, closes
        db.session.add(c)
    for code in EXTERNAL_DEFAULTS:
        c = db.session.get(OpConfig, code) or OpConfig(code=code, qsp_tab="")
        c.external = True
        db.session.add(c)
    otk = Operation.query.filter_by(code=norm("ОТК")).first()
    if otk is None:
        otk = Operation(code=norm("ОТК"), code_raw="ОТК", name_ru=DIM_NAME, dept_confirmed=True, source="manual")
        db.session.add(otk)
        db.session.flush()
        otk.set_depts([ROLE_QC])
    elif not otk.name_ru:
        otk.name_ru = DIM_NAME
    from .models import ComponentOperation

    for o in Operation.query.all():  # «ИC» с латинской C -> кириллица (code уже нормализован)
        if o.code == norm("ИС") and o.code_raw != "ИС":
            o.code_raw = "ИС"
    ComponentOperation.query.filter(ComponentOperation.code == norm("ИС"), ComponentOperation.code_raw != "ИС") \
        .update({"code_raw": "ИС"}, synchronize_session=False)
    db.session.add(Setting(key="op_config_v1", value="1"))
    db.session.commit()


def seed_plan_duty_v1() -> None:
    """Один раз: отметка «может ставить плановые даты» (user_duty «plan») — всем, у чьего отдела / роли было право
    «Плановая дата проверки ОТК» (шаблон otkj.plan «Изменяет»), чтобы никто не потерял возможность; дальше — IT."""
    if db.session.get(Setting, "plan_duty_v1") is not None:
        return
    from .models import FieldAccess, User, UserDuty

    depts = {fa.dept_code for fa in FieldAccess.query.filter_by(module="otkj", field="plan", mode="edit")}
    for u in User.query.all():
        # не рабочим участков и не логисту («свои закладки» / закладки подгруппы — журнала у них нет)
        if u.custom_modules or u.subgroup_modules is not None:
            continue
        if u.access_code in depts and not any(d.duty == "plan" for d in u.duties):
            db.session.add(UserDuty(user_id=u.id, duty="plan"))
    db.session.add(Setting(key="plan_duty_v1", value="1"))
    db.session.commit()


def _plan(e) -> list:
    """[(код, источник)] проверок, которые получит строка журнала при переносе."""
    codes = {c for c, cfg in QSP_DEFAULTS.items()}
    cfg = {c.code for c in OpConfig.query.filter(OpConfig.qsp_tab != "")} or codes
    route = sorted({o.code for o in e.component.ops} & cfg)
    if route:
        return [(c, "route") for c in route]
    return [("", "none")] if e.has_data or e.source == "pm" else []


def _old_qc_codes() -> set:
    """Коды, которые и раньше были работами ОТК (отдел qc в «Операциях и отделах») — к ним относилось прежнее
    заключение строки журнала. Новые для журнала виды (например, испытания ИГ) заключение не получают."""
    from .models import OperationDept

    return {o.code for o in Operation.query.join(OperationDept, OperationDept.operation_id == Operation.id)
            .filter(OperationDept.dept_code == ROLE_QC)}


ARCHIVE_NOTE = "проект завершён (архив) — проверка закрыта автоматически при переносе журнала"


def archive_pass(chk, when=None) -> None:
    """Проверка в завершённой части проекта (архив) — «Проверка пройдена» с пометкой, чтобы проект остался завершённым
    (решение владельца 24.11.2026)."""
    from .timeutil import now_utc

    when = when or now_utc()
    e = chk.entry
    if not chk.presented_at:  # кто предъявил — из предъявления позиции (если было)
        chk.presented_at = (e.presented_at if e is not None and e.presented_at else None) or when
        chk.presented_by = e.presented_by if e is not None else None
    chk.attempts.append(OtkCheckAttempt(n=1, verdict=OtkEntry.PASS, act_no="архив", note=ARCHIVE_NOTE, qc_at=when,
                                        presented_at=chk.presented_at, presented_by=chk.presented_by))


def completed_project_ids() -> set:
    from .summary import project_stats

    return {pid for pid, st in project_stats().items() if st.completed}


def completed_on(project):
    """Когда часть проекта завершена: «закрыт» (кнопкой) или «Отгружено»; неизвестно — None."""
    from datetime import datetime, time

    if project.closed is not None:
        return project.closed.closed_at
    sh = project.shipment
    if sh is not None and sh.shipped_on:
        return datetime.combine(sh.shipped_on, time())
    return None


def archive_visible_ids() -> set:
    """Завершённые части проектов, которые ещё показываются во вкладках «Архив»: N месяцев после завершения проекта
    (срок — IT, «Сколько месяцев показывать выполненное»; потом — только в базе). Решение владельца 24.11.2026."""
    from .models import Project
    from .workspace import done_since

    edge = done_since()
    out = set()
    for pid in completed_project_ids():
        p = db.session.get(Project, pid)
        when = completed_on(p) if p is not None else None
        if when is None or when >= edge:
            out.add(pid)
    return out


def migrate_entry(e, old_codes=None, done_ids=None) -> list:
    """Проверки строки журнала из прежнего заключения (ничего не теряется): заключение и прежние попытки — в проверки
    тех видов, которые и раньше проверял ОТК, и в проверку «Вид не указан». Новый для журнала вид — «ждёт»; в
    завершённой части проекта (архив) — сразу «Проверка пройдена» с пометкой."""
    old_codes = _old_qc_codes() if old_codes is None else old_codes
    done_ids = completed_project_ids() if done_ids is None else done_ids
    made = []
    for code, source in _plan(e):
        if code and code not in old_codes:  # новый для журнала вид
            chk = OtkCheck(code=code, source=source, requested_by=e.added_by, requested_at=e.added_at)
            e.checks.append(chk)
            if e.component.product.project_id in done_ids:
                archive_pass(chk, e.qc_at)
            continue
        chk = OtkCheck(code=code, source=source, requested_by=e.added_by, requested_at=e.added_at,
                       presented_by=e.presented_by, presented_at=e.presented_at)
        for a in e.attempts:  # прежние проверки (до повторного предъявления) — история каждой проверки
            chk.attempts.append(OtkCheckAttempt(n=a.n, verdict=a.verdict or "Не пройдена", act_no=a.act_no or "",
                                                note=a.verdict_note or "", qc_by=a.qc_by, qc_at=a.qc_at or e.added_at,
                                                presented_by=a.presented_by, presented_at=a.presented_at, closed=True))
        if e.qc_at and e.verdict:
            chk.attempts.append(OtkCheckAttempt(n=len(e.attempts) + 1, verdict=e.verdict,
                                                act_no=e.act.act_no if e.act else "", note=e.verdict_note or "",
                                                qc_by=e.qc_by, qc_at=e.qc_at, presented_by=e.presented_by,
                                                presented_at=e.presented_at))
        e.checks.append(chk)
        made.append(chk)
    return made


def migrate_qsp_v1() -> None:
    if db.session.get(Setting, "qsp_checks_v1") is not None:
        return
    from .otk import sync_entry

    old = _old_qc_codes()
    done_ids = completed_project_ids()
    for e in OtkEntry.query.all():
        if not e.checks:
            migrate_entry(e, old, done_ids)
    db.session.flush()
    for e in OtkEntry.query.all():
        sync_entry(e)  # итог предъявления — из проверок (новый вид без заключения: «Ожидает завершения контроля»)
    db.session.add(Setting(key="qsp_checks_v1", value="1"))
    db.session.commit()


def migration_report() -> list:
    """Строки отчёта «до → после» по каждой строке журнала (для копии базы; ничего не записывает)."""
    out = []
    old = _old_qc_codes()
    for e in OtkEntry.query.all():
        c = e.component
        plan = [(k, s + ("" if not k or k in old else ", новый вид — ждёт")) for k, s in _plan(e)]
        out.append({
            "project": c.product.project.number, "code": c.code, "nr": c.nr, "source": e.source,
            "verdict": e.verdict or "—", "act": e.act.act_no if e.act else "", "qc_at": e.qc_at,
            "attempts": len(e.attempts), "checks": [(k or "Вид не указан", s) for k, s in plan],
            "existing_checks": len(e.checks)})
    return out
