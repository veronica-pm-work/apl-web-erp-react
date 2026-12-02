"""«Производственный контроль и самоконтроль» (24.11.2026). Главное правило — минимум действий:

* Самоконтроль исполнителя = его отметка «выполнено» в ведомости участка / лазере / «Сборке» / «Доп. операциях»
  (кто и когда — из неё). Нажимать ничего дополнительно не нужно.
* По умолчанию (решения владельца 24.11.2026) вторых отметок нет: каждый исполнитель сам отвечает за качество своей
  работы (мехобработка, сборка, сварка — самоконтроль); мастера в бригадах и сварочного контролёра нет; осмотр шва (VT) —
  ВИК у ОТК в журнале QSP; сомневается бригадир — «Вызвать ОТК». Если IT включит у кода работы уровень «мастер» /
  «сварочный контролёр» (pc_rule), задача появится сама, когда работа выполнена: «Мои проверки» → «Подтвердить».
* Отметки контроля не заменяют ОТК и не являются предъявлением в журнал QSP. Испытания (ИГ, ИП, ИС): производство
  отмечает «выполнено» — проверка в журнале QSP предъявляется сама (otk.sync_journal).
* «Обнаружено несоответствие»: категория, описание, «фото есть» (фото в базу не кладём) — письмо получателям категории
  (nc_category, ведёт IT).
* Ошибочная отметка контроля отменяется с причиной; запись остаётся в «Истории».
"""
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user

from .extensions import db
from .menu import module_required
from .models import (PC_LEVELS, ROLE_BLANK, ROLE_LEAD, Component, ComponentOperation, NcCategory, Nonconformity,
                     PcMark, PcRule, Product, Project, Setting)
from .timeutil import now_utc

bp = Blueprint("pc", __name__)

CUT = ("ЛР", "ТЛ", "П", "ПЛА", "ПЛР", "Н", "АК", "АКА")
MECH = ("Т", "ПТ", "Ф", "Р", "ШК", "ШП", "ЭЭ")
BEND = ("В", "КГ", "Г", "ГФ", "ТГ", "ХР")
DEFAULT_RULES = {  # код: (самоконтроль, уровень второй отметки, её подпись, мастер — замена)
    **{c: ("Выполнено + номер плавки", "", "", False) for c in CUT},
    # мехобработка — рабочий сам отвечает за качество и проверяет деталь (решение владельца 24.11.2026)
    **{c: ("Размеры проверены (самоконтроль)", "", "", False) for c in MECH},
    **{c: ("Геометрия проверена", "", "", False) for c in BEND},
    # мастера в бригадах нет (решение владельца 24.11.2026): размеры сборки — самоконтроль бригады; сомневается
    # бригадир — «Вызвать ОТК» (проверка в журнале QSP, по умолчанию габаритный контроль)
    "СБО": ("Размеры проверены (бригада)", "", "", False),
    # сварка не только на сварщике (решение владельца 24.11.2026): сварочный контролёр проверяет выборочно (нет его —
    # инженер по сварке); не обязательно, этап не держит; осмотр шва VT с заключением — ВИК у ОТК в журнале QSP
    "ССК": ("Прихватка выполнена (самоконтроль)", "weld_opt", "Сборка под сварку проверена (выборочно)", False),
    # 24.11.2026 (решение владельца): слесарь нажал СБО → СК выполнена, но считается сделанной только после
    # визуального контроля сварки сварочным контролёром — ВСЕГДА, 100%
    "СК": ("Сварка выполнена (самоконтроль сварщика)", "weld", "Визуальный контроль сварки выполнен (100%)", False),
    "МРК": ("Маркировка / клеймо проверены", "", "", False),
    "КОМ": ("Комплектность проверена", "", "", False), "УПК": ("Комплектность проверена", "", "", False),
    "ИГ": ("Испытание выполнено", "", "", False), "ИП": ("Испытание выполнено", "", "", False),
    "ИС": ("Испытание выполнено", "", "", False),
}
DEFAULT_NC = [  # категория: ключи адресов «Почты уведомлений»
    ("Дефект сварного шва", "NOTIFY_SVAR"),
    ("Отклонение геометрии или конструкции", "NOTIFY_DESIGN"),
    ("Технологическая проблема", "NOTIFY_TECH"),
    ("Ошибка механической обработки", "NOTIFY_MASTER,NOTIFY_TECH"),
    ("Проблема сборки", "NOTIFY_DESIGN,NOTIFY_MASTER"),
    ("Неоднозначное или комплексное несоответствие", "NOTIFY_QC"),
]
LEVEL_NAMES = dict(PC_LEVELS)


def seed_pc_v1() -> None:
    """Один раз: контрольные точки по умолчанию и шесть категорий несоответствий (дальше — IT)."""
    if db.session.get(Setting, "pc_v1") is not None:
        return
    for code, (self_label, level, label, alt) in DEFAULT_RULES.items():
        if db.session.get(PcRule, code) is None:
            db.session.add(PcRule(code=code, self_label=self_label, level=level, label=label, alt_master=alt))
    if not NcCategory.query.count():
        for i, (name, rec) in enumerate(DEFAULT_NC):
            db.session.add(NcCategory(name=name, recipients=rec, sort_order=i))
    db.session.add(Setting(key="pc_v1", value="1"))
    db.session.commit()


def seed_pc_v2() -> None:
    """Один раз: СК — обязательный (100%) визуальный контроль сварки сварочным контролёром."""
    if db.session.get(Setting, "pc_v2") is not None:
        return
    code, (self_label, level, label, alt) = "СК", DEFAULT_RULES["СК"]
    r = db.session.get(PcRule, code) or PcRule(code=code, self_label=self_label)
    r.level, r.label, r.alt_master = level, label, alt
    db.session.add(r)
    db.session.add(Setting(key="pc_v2", value="1"))
    db.session.commit()


def rules() -> dict:
    from .otk import _cached

    return _cached("_apl_pc", lambda: {r.code: r for r in PcRule.query.all()})


def is_master(user) -> bool:
    """Мастер (руководитель заготовительного участка) или руководитель производства; рабочие участков
    («свои закладки», подгруппа) — нет."""
    if user is None:
        return False
    if user.role == ROLE_LEAD or user.dept_role_code == "blank_head":
        return True
    return user.role == ROLE_BLANK and not user.restricted


def is_weld_ctrl(user) -> bool:
    from .otk import has_duty

    return has_duty(user, "weld_ctrl")


def weld_ctrl_ids() -> set:
    """Сварочные контролёры (отметка IT «сварочный контролёр»); нет ни одного — их задачу ведут инженеры по сварке."""
    from .models import UserDuty
    from .otk import _cached

    return _cached("_apl_wctrl", lambda: {d.user_id for d in UserDuty.query.filter_by(duty="weld_ctrl")})


def may_confirm(user, rule) -> bool:
    if user is None or rule is None or rule.level not in ("master", "master_opt", "weld", "weld_opt"):
        return False
    if rule.level in ("weld", "weld_opt"):
        from .models import ROLE_SVAR

        if is_weld_ctrl(user) or (rule.alt_master and is_master(user)):
            return True
        return not weld_ctrl_ids() and user.role == ROLE_SVAR  # контролёра нет — инженер по сварке
    return is_master(user)


def active_mark(op):
    return next((m for m in op.pc_marks if m.cancelled_at is None), None)


def op_status(op) -> str:
    """wait — не выполнена; ctrl — выполнена, ждёт обязательного контроля; done — выполнена (и проверена, если
    контроль обязателен)."""
    if op.state != "d":
        return "wait"
    r = rules().get(op.code)
    if r is not None and r.level in ("master", "weld") and active_mark(op) is None:
        if r.level == "weld" and op.component.product.project.vt_skip is not None:
            return "done"  # «Контроль сварки (VT) не нужен» у изделия (25.11.2026)
        if r.level == "weld" and _vik_passed(op):
            return "done"  # 02.12.2026: ВИК в журнале ОТК пройден — контроль сделан
        return "ctrl"
    return "done"


def _vik_passed(op) -> bool:
    """Проверка «ВИК» по позиции в журнале ОТК (после СК) пройдена."""
    e = op.component.otk_entry
    if e is None:
        return False
    return any(c.code == "ВИК" and c.source == "sk" and c.result is not None and c.result.kind == "pass"
               for c in e.active_checks)


def _projects(project_id=None) -> list:
    """Выданные в производство незавершённые части проектов, которые пользователь видит."""
    from .itp import sees_project
    from .summary import project_stats

    stats = project_stats()
    q = Project.query.order_by(Project.number)
    if project_id:
        q = q.filter(Project.id == project_id)
    return [p for p in q if p.products and p.release is not None and not stats[p.id].completed
            and sees_project(current_user, p)]


def pending(user, projects, optional=False) -> list:
    """Работы для контроля этого пользователя: выполнены, есть контроль его уровня, ещё не подтверждены.
    optional=False — обязательный контроль (держит следующий этап); True — выборочный (master_opt, weld_opt): можно
    проверить, ничего не держит. [(часть проекта, позиция, работа, правило)]."""
    out = []
    rs = rules()
    levels = ("master_opt", "weld_opt") if optional else ("master", "weld")
    codes = [c for c, r in rs.items() if r.level in levels and may_confirm(user, r)]
    if not codes or not projects:
        return out
    ops = (ComponentOperation.query.join(Component, Component.id == ComponentOperation.component_id)
           .join(Product, Product.id == Component.product_id)
           .filter(Product.project_id.in_([p.id for p in projects]), ComponentOperation.code.in_(codes)).all())
    for o in ops:
        if o.state == "d" and active_mark(o) is None:
            proj = o.component.product.project
            if rs[o.code].level in ("weld", "weld_opt") and proj.vt_skip is not None:
                continue  # «Контроль сварки (VT) не нужен» (25.11.2026)
            out.append((proj, o.component, o, rs[o.code]))
    out.sort(key=lambda t: (t[0].number, t[1].row_order or 0, t[1].code))
    return out


def current_stage(comp):
    """Следующий этап позиции: первая работа маршрута, которая не выполнена или ждёт контроля; None — всё готово."""
    for o in comp.ops_sorted:
        if op_status(o) != "done":
            return o
    return None


# ---------------------------------------------------------------- экраны

@bp.get("/pc")
@module_required("pc")
def index():
    tab = request.args.get("t", "mine")
    tab = tab if tab in ("mine", "overview", "history", "nc") else "mine"
    project_id = request.args.get("project", type=int)
    projects = _projects()
    chosen = [p for p in projects if p.id == project_id] if project_id else []
    ctx = dict(tab=tab, projects=projects, project_id=project_id, rules=rules(), levels=LEVEL_NAMES,
               categories=NcCategory.query.filter_by(active=True).order_by(NcCategory.sort_order).all(),
               op_status=op_status, active_mark=active_mark, current_stage=current_stage,
               can_confirm=lambda r: may_confirm(current_user, r))
    mine = pending(current_user, chosen or projects)
    ctx["n_mine"] = len(mine)
    if tab == "mine":
        groups = {}
        for p, c, o, r in mine:
            groups.setdefault(p, []).append((c, o, r))
        ctx["groups"] = list(groups.items())
        sel = {}
        for p, c, o, r in pending(current_user, chosen or projects, optional=True):
            sel.setdefault(p, []).append((c, o, r))
        ctx["selective"] = list(sel.items())
    elif tab == "overview":
        show = chosen or projects[:1]
        ctx["show"] = show
        ctx["summary"] = [(p, _summary(p)) for p in projects]
    elif tab == "history":
        ctx["events"] = _history(chosen or projects)
    else:
        q = Nonconformity.query.order_by(Nonconformity.at.desc())
        if project_id:
            q = q.filter_by(project_id=project_id)
        ctx["ncs"] = q.limit(500).all()
    return render_template("pc.html", **ctx)


def _summary(p) -> dict:
    """{всего работ, выполнено, ждут контроля, несоответствий открыто}."""
    ops = [o for pr in p.products for c in pr.components for o in c.ops]
    st = [op_status(o) for o in ops]
    return {"ops": len(ops), "done": st.count("done"), "ctrl": st.count("ctrl"),
            "nc": Nonconformity.query.filter_by(project_id=p.id, closed_at=None).count()}


def _history(projects) -> list:
    """Все отметки: самоконтроль (выполнено — кто, когда), контроль мастера / сварочного контролёра (и отмены),
    несоответствия. Новые сверху, до 400 строк."""
    from .archive_xlsx import op_done

    ev = []
    ids = [p.id for p in projects]
    if not ids:
        return ev
    ops = (ComponentOperation.query.join(Component, Component.id == ComponentOperation.component_id)
           .join(Product, Product.id == Component.product_id).filter(Product.project_id.in_(ids)).all())
    rs = rules()
    for o in ops:
        if o.state == "d":
            when, who, note = op_done(o)
            if when:
                r = rs.get(o.code)
                ev.append((when, o.component.product.project, o.component, o.code_raw,
                           "самоконтроль: " + (r.self_label if r else "Операция выполнена"), who, note))
        for m in o.pc_marks:
            ev.append((m.at, o.component.product.project, o.component, o.code_raw,
                       f"{LEVEL_NAMES.get(m.level, m.level)}: {m.label}", m.by.display_name if m.by else "",
                       f"отменено: {m.cancelled_reason}" if m.cancelled_at else ""))
    for n in Nonconformity.query.filter(Nonconformity.project_id.in_(ids)):
        ev.append((n.at, n.project, n.component, n.op.code_raw if n.op else "",
                   f"несоответствие: {n.category.name if n.category else ''}", n.by.display_name if n.by else "",
                   n.description + (" · фото есть" if n.photo else "")))
    ev.sort(key=lambda e: e[0], reverse=True)
    return ev[:400]


def _back(project_id=None, tab="mine"):
    nxt = request.form.get("next")
    from .auth import _is_safe_next

    return redirect(nxt if _is_safe_next(nxt) else url_for("pc.index", t=tab, project=project_id))


def _visible_op(op_id):
    from .itp import sees_project

    o = db.get_or_404(ComponentOperation, op_id)
    if not sees_project(current_user, o.component.product.project):
        abort(403)
    return o


def _confirm(o, user) -> bool:
    r = rules().get(o.code)
    if not may_confirm(user, r) or o.state != "d" or active_mark(o) is not None:
        return False
    db.session.add(PcMark(op=o, level="weld" if r.level.startswith("weld") else "master", label=r.label, by=user))
    return True


@bp.post("/pc/op/<int:op_id>/confirm")
@module_required("pc")
def confirm(op_id):
    o = _visible_op(op_id)
    if not may_confirm(current_user, rules().get(o.code)):
        abort(403)
    if _confirm(o, current_user):
        db.session.commit()
        flash(f"{o.component.code} · {o.code_raw}: {rules()[o.code].label}.", "success")
    else:
        flash(f"{o.component.code} · {o.code_raw}: подтверждать нечего (не выполнена или уже проверена).", "warning")
    return _back(o.component.product.project_id)


@bp.post("/pc/confirm-all")
@module_required("pc")
def confirm_all():
    """«Подтвердить всё» — по сборке (component_id) или по части проекта (project_id): все мои ждущие проверки."""
    project_id = request.form.get("project_id", type=int)
    component_id = request.form.get("component_id", type=int)
    projects = _projects(project_id) if project_id else _projects()
    n = 0
    for p, c, o, r in pending(current_user, projects):
        if component_id and c.id != component_id:
            continue
        n += _confirm(o, current_user)
    db.session.commit()
    flash(f"Подтверждено: {n}.", "success" if n else "warning")
    return _back(project_id)


@bp.post("/pc/mark/<int:mark_id>/cancel")
@module_required("pc")
def cancel(mark_id):
    m = db.get_or_404(PcMark, mark_id)
    _visible_op(m.op_id)
    reason = " ".join((request.form.get("reason") or "").split())[:500]
    if m.by_id != current_user.id and not is_master(current_user):
        abort(403)
    if not reason:
        flash("Отмена отметки — только с причиной.", "danger")
        return _back(m.op.component.product.project_id, "history")
    m.cancelled_at, m.cancelled_by, m.cancelled_reason = now_utc(), current_user, reason
    db.session.commit()
    flash(f"Отметка отменена ({reason}); запись осталась в истории.", "success")
    return _back(m.op.component.product.project_id, "history")


@bp.post("/pc/nc")
@module_required("pc")
def nc_create():
    """«Обнаружено несоответствие»: позиция (и работа), категория, описание, «фото есть» — письмо получателям."""
    comp = db.get_or_404(Component, request.form.get("component_id", type=int))
    from .itp import sees_project

    project = comp.product.project
    if not sees_project(current_user, project):
        abort(403)
    cat = db.session.get(NcCategory, request.form.get("category_id", type=int) or 0)
    text = (request.form.get("description") or "").strip()[:2000]
    if cat is None or not text:
        flash("Несоответствие: выберите категорию и опишите, что не так.", "danger")
        return _back(project.id)
    op = db.session.get(ComponentOperation, request.form.get("op_id", type=int) or 0)
    n = Nonconformity(project=project, component=comp, op=op if op is not None and op.component_id == comp.id else None,
                      category=cat, description=text, photo=request.form.get("photo") == "1", by=current_user)
    db.session.add(n)
    db.session.commit()
    sent = notify_nc(n)
    flash(f"{comp.code}: несоответствие записано ({cat.name})"
          + (f" — письмо: {', '.join(sent)}." if sent else " — адреса получателей не заданы («Почта уведомлений»)."),
          "warning")
    return _back(project.id, "nc")


@bp.post("/pc/nc/<int:nc_id>/close")
@module_required("pc")
def nc_close(nc_id):
    n = db.get_or_404(Nonconformity, nc_id)
    n.closed_at, n.closed_by = now_utc(), current_user
    n.closed_note = " ".join((request.form.get("note") or "").split())[:500]
    db.session.commit()
    flash("Несоответствие закрыто.", "success")
    return _back(n.project_id, "nc")


def notify_nc(n) -> list:
    """Письмо получателям категории (адреса — «Почта уведомлений» по ключам категории). Возвращает адреса."""
    from .mailtpl import render
    from .notifications import _link, _send_once, recipient

    keys = [k.strip() for k in (n.category.recipients or "").split(",") if k.strip()]
    to = ", ".join(dict.fromkeys(a for k in keys for a in [recipient(k)] if a))
    if not to:
        return []
    subject, body = render("nc", project=n.project.number, category=n.category.name, code=n.component.code,
                           op=n.op.code_raw if n.op else "—", text=n.description,
                           photo="есть" if n.photo else "нет", who=n.by.display_name if n.by else "",
                           link=_link(n.project))
    m = _send_once(n.project, f"nc:{n.id}", to, subject, body)
    return [to] if m is not None else []
