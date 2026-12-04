"""Раздел «Администрирование» для отдела IT: операции и отделы, отделы, права доступа, пользователи и пароли.

Все маршруты — только для отдела IT (проверка на сервере, module_required). Пароли хранятся только хешем.
"""
import io
import re
import uuid

from flask import Blueprint, abort, flash, make_response, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import or_

from .catalog import PROTECTED_DEPARTMENTS, import_catalog, parse_catalog
from .catalog import departments as all_departments
from .excel_import import ExcelFormatError, norm
from .extensions import db
from .menu import WORK_MODULES, module_required
from .fields import MODES, TEMPLATE_MODULES, custom_fields
from .models import (ROLE_BLANK, ROLE_IT, ROLE_LEAD, ROLE_TECHHEAD, ROLE_WELD, ComponentOperation, CustomField,
                     Department, FieldAccess, ImportDraft, ModuleAccess,
                     Operation, OperationDept, Part, PartIssue, PartOrder, PartSheet, ProductDesigner, Project, ProjectFile, User)

bp = Blueprint("admin", __name__, url_prefix="/admin")

MIN_PASSWORD = 8
LOGIN_RE = re.compile(r"^[A-Za-z0-9_.-]{3,64}$")


# ---------------------------------------------------------------- почта уведомлений

@bp.route("/mail", methods=["GET", "POST"])
@module_required("mail")
def mail():
    """Адреса, на которые уходят письма по шагам цепочки кооперации. Пустое поле — адрес из .env."""
    from flask import current_app

    from .models import Setting
    from .notifications import EMAIL_RE, RECIPIENTS, recipient, split_addresses

    if request.method == "POST":
        errors, values = [], {}
        for key, who, _ in RECIPIENTS:
            addrs = split_addresses(request.form.get(key, ""))
            bad = [a for a in addrs if not EMAIL_RE.match(a) or len(a) > 200]
            if bad:
                errors.append(f"{who}: некорректный адрес — " + ", ".join(bad))
            values[key] = ", ".join(addrs)
            tg = [x for x in re.split(r"[,;\s]+", request.form.get(f"tg.{key}", "")) if x]
            bad_tg = [x for x in tg if not re.match(r"^(-?\d{3,20}|@[A-Za-z0-9_]{4,40})$", x)]
            if bad_tg:
                errors.append(f"{who}: Telegram — нужен числовой chat id (или @канал): " + ", ".join(bad_tg))
            values[f"tg.{key}"] = ", ".join(tg)
        token = (request.form.get("tg_token") or "").strip()
        if token and not re.match(r"^\d{5,15}:[A-Za-z0-9_-]{20,80}$", token):
            errors.append("Telegram: токен бота не похож на токен от @BotFather (вид 123456789:AA…).")
        if errors:
            for e in errors:
                flash(e, "danger")
        else:
            from .notifications import REMINDERS

            for rk, _, _ in REMINDERS:  # сроки повторных писем (0 — не отправлять)
                raw = (request.form.get(f"remind.{rk}") or "").strip()
                if raw.isdigit():
                    s = db.session.get(Setting, f"remind.{rk}") or Setting(key=f"remind.{rk}")
                    s.value = str(min(int(raw), 365))
                    db.session.add(s)
            if token or request.form.get("tg_clear") == "1":  # токен бота — в .env (как пароль почты), сразу в работе
                set_env_value("TELEGRAM_BOT_TOKEN", "" if request.form.get("tg_clear") == "1" else token)
            for key, value in values.items():  # mail.<KEY> — адреса; mail.tg.<KEY> — Telegram того же адресата
                s = db.session.get(Setting, f"mail.{key}")
                if s is None:
                    s = Setting(key=f"mail.{key}")
                    db.session.add(s)
                s.value = value
            db.session.commit()
            flash("Адреса уведомлений сохранены. Новые письма пойдут на них.", "success")
            return redirect(url_for("admin.mail"))
    cfg = current_app.config
    rows = []
    for key, who, when in RECIPIENTS:
        s = db.session.get(Setting, f"mail.{key}")
        own = s.value if s else ""
        t = db.session.get(Setting, f"mail.tg.{key}")
        rows.append({"key": key, "who": who, "when": when, "value": request.form.get(key, own),
                     "env": cfg.get(key, ""), "effective": recipient(key),
                     "tg": request.form.get(f"tg.{key}", t.value if t else "")})
    smtp = {"host": cfg["SMTP_HOST"], "port": cfg["SMTP_PORT"], "user": cfg["SMTP_USER"],
            "ready": bool(cfg["SMTP_USER"] and cfg["SMTP_PASSWORD"])}
    tok = cfg.get("TELEGRAM_BOT_TOKEN", "")
    from .models import UserContact

    tg_users = [(u, db.session.get(UserContact, u.id)) for u in User.query.order_by(User.full_name, User.username)]
    tg_users = [(u, c) for u, c in tg_users if c is not None and (c.telegram or c.email)]
    from .notifications import REMINDERS, remind_days

    return render_template("admin_mail.html", rows=rows, smtp=smtp, tg={"set": bool(tok), "tail": tok[-4:]},
                           contacts=tg_users, reminders=[(k, t, d, remind_days(k)) for k, t, d in REMINDERS])


def env_path() -> str:
    """Файл .env проекта (в тестах — ENV_FILE из настроек)."""
    import os

    from flask import current_app

    return current_app.config.get("ENV_FILE") or os.path.join(os.path.dirname(current_app.root_path), ".env")


def set_env_value(key: str, value: str) -> None:
    """Записать KEY=value в .env (строка заменяется или добавляется в конец) и сразу применить в работающей
    программе. Используется для токена Telegram-бота (IT, «Почта уведомлений»)."""
    import os

    from flask import current_app

    path = env_path()
    lines = []
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    out, found = [], False
    for ln in lines:
        if re.match(rf"^\s*{re.escape(key)}\s*=", ln):
            out.append(f"{key}={value}")
            found = True
        else:
            out.append(ln)
    if not found:
        out.append(f"{key}={value}")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    os.environ[key] = value
    current_app.config[key] = value


# ---------------------------------------------------------------- операции и отделы

@bp.get("/operations")
@module_required("ops")
def operations():
    ops = Operation.query.order_by(Operation.active.desc(), Operation.code_raw).all()
    used = {c for (c,) in db.session.query(ComponentOperation.code).distinct()}
    from .models import role_profiles

    # роли отдела в списке «Кто отмечает» — под своим отделом, коротко: «↳ Руководитель»
    roles = {code: f"↳ {name}" for code, (_, _, name) in role_profiles().items()}
    from .models import PC_LEVELS, QSP_TABS, ROLE_QC, NcCategory, OpConfig, OpReceiver, PcRule

    receivers = {}
    for r in OpReceiver.query.all():
        receivers.setdefault(r.code, []).append(r.user_id)
    review = [o for o in ops if not (o.name_ru or "").strip() or "добавлено в прогоне" in (o.name_ru or "")
              or (o.code_raw or "").isdigit()]
    return render_template("admin_operations.html", ops=ops, depts=all_departments(), used=used, roles=roles,
                           applied=request.args.get("applied", type=int),
                           no_dept=sum(1 for o in ops if o.active and not o.dept_code),
                           unconfirmed=sum(1 for o in ops if o.active and o.dept_code and not o.dept_confirmed),
                           cfg={c.code: c for c in OpConfig.query.all()}, qsp_tabs=QSP_TABS, receivers=receivers,
                           ignored=__import__("app.extra", fromlist=["ignored_codes"]).ignored_codes(),
                           qc_staff=User.query.filter_by(role=ROLE_QC).order_by(User.full_name).all(), review=review,
                           pc_rules={r.code: r for r in PcRule.query.all()}, pc_levels=PC_LEVELS,
                           nc_categories=NcCategory.query.order_by(NcCategory.sort_order, NcCategory.id).all(),
                           notify_keys=[k for k, _, _ in __import__("app.notifications", fromlist=["RECIPIENTS"]).RECIPIENTS])


@bp.post("/operations/nc-categories")
@module_required("ops")
def nc_categories():
    """Категории несоответствий и кому письмо (ключи «Почты уведомлений»); новая — последней строкой."""
    from .models import NcCategory
    from .notifications import RECIPIENTS

    keys = {k for k, _, _ in RECIPIENTS}
    clean = lambda raw: ",".join(k for k in (x.strip() for x in (raw or "").split(",")) if k in keys)  # noqa: E731
    f = request.form
    for cid in f.getlist("nc_ids", type=int):
        k = db.session.get(NcCategory, cid)
        if k is None:
            continue
        k.name = (f.get(f"ncname_{cid}") or k.name).strip()[:120]
        k.recipients = clean(f.get(f"ncrec_{cid}"))
        k.active = f"ncon_{cid}" in f
    name = (f.get("ncname_new") or "").strip()[:120]
    if name:
        db.session.add(NcCategory(name=name, recipients=clean(f.get("ncrec_new")),
                                  sort_order=(NcCategory.query.count() + 1)))
    db.session.commit()
    flash("Категории несоответствий сохранены.", "success")
    return redirect(url_for("admin.operations", _anchor="ncc"))


@bp.post("/operations/config")
@module_required("ops")
def operations_config():
    """«Журнал QSP и кооперация»: вкладка журнала, «ОТК может убрать», «нужен PDF», «Годно закрывает работу»,
    «выполняет подрядчик», приёмщики ОТК — по каждому коду работы (24.11.2026)."""
    from .models import QSP_TABS, ROLE_QC, OpConfig, OpReceiver

    tabs = {k for k, _ in QSP_TABS}
    qc_ids = {u.id for u in User.query.filter_by(role=ROLE_QC)}
    f = request.form
    n = 0
    for code in f.getlist("cfg_codes"):
        c = db.session.get(OpConfig, code) or OpConfig(code=code)
        tab = f.get(f"tab_{code}", "")
        new = (tab if tab in tabs else "", f"rem_{code}" in f, f"pdf_{code}" in f, f"close_{code}" in f,
               f"ext_{code}" in f)
        if (c.qsp_tab or "", c.removable, c.needs_pdf, c.closes_op, c.external) != new:
            c.qsp_tab, c.removable, c.needs_pdf, c.closes_op, c.external = new
            db.session.add(c)
            n += 1
        # производственный контроль: подпись самоконтроля, уровень второй отметки, её подпись
        from .models import PC_LEVELS, PcRule

        if f"pcself_{code}" in f:
            r = db.session.get(PcRule, code) or PcRule(code=code)
            lvl = f.get(f"pclevel_{code}", "")
            new_pc = ((f.get(f"pcself_{code}") or "Операция выполнена").strip()[:80],
                      lvl if lvl in {k for k, _ in PC_LEVELS} else "", (f.get(f"pclabel_{code}") or "").strip()[:80],
                      f"pcalt_{code}" in f)
            if (r.self_label, r.level or "", r.label or "", r.alt_master) != new_pc:
                r.self_label, r.level, r.label, r.alt_master = new_pc
                db.session.add(r)
                n += 1
        want = {int(x) for x in f.getlist(f"recv_{code}") if x.isdigit() and int(x) in qc_ids}
        have = {r.user_id: r for r in OpReceiver.query.filter_by(code=code)}
        for uid in set(have) - want:
            db.session.delete(have[uid])
            n += 1
        for uid in want - set(have):
            db.session.add(OpReceiver(code=code, user_id=uid))
            n += 1
    # «Игнорировать» (25.11.2026): не работы — закрываются сами (extra.auto_rules); снятие — отметки снимаются
    from .extra import AUTO_IGN, ignored_codes, sync_all_fitting
    from .models import ComponentOperation, Setting

    codes = set(f.getlist("cfg_codes"))
    old = ignored_codes()
    new_ign = (old - codes) | {c for c in codes if f"ign_{c}" in f}
    if new_ign != old:
        s = db.session.get(Setting, "ops.ignore") or Setting(key="ops.ignore", value="")
        s.value = ",".join(sorted(new_ign))
        db.session.add(s)
        for o in ComponentOperation.query.filter(ComponentOperation.code.in_(list(old - new_ign)),
                                                 ComponentOperation.fact_worker == AUTO_IGN):
            o.done_at = o.done_by = o.qty_fact = None
            o.fact_worker = ""
        db.session.flush()
        sync_all_fitting()
        n += len(new_ign ^ old)
    db.session.commit()
    flash(f"Настройки журнала QSP и кооперации сохранены (изменений: {n}).", "success")
    return redirect(url_for("admin.operations", _anchor="qsp"))


def _chosen_depts(op_id: int, order: dict) -> list:
    """Отделы, отмеченные галочками в строке операции (только существующие), в порядке списка отделов."""
    return sorted({c for c in request.form.getlist(f"depts_{op_id}") if c in order}, key=order.get)


def _apply(op: Operation, codes: list) -> bool:
    """Сохраняет отделы операции и подтверждает их. True — если что-то изменилось."""
    changed = op.dept_codes != codes or (bool(codes) and not op.dept_confirmed)
    op.set_depts(codes)
    op.dept_confirmed = bool(codes)
    return changed


@bp.post("/operations/save")
@module_required("ops")
def operations_save():
    """«Применить все изменения»: отделы у всех операций со страницы; применённое назначение — подтверждено."""
    order = {d.code: i for i, d in enumerate(all_departments())}
    changed = 0
    for op in Operation.query.all():
        if f"present_{op.id}" in request.form:  # строка была на странице (галочки без отметок не отправляются)
            changed += _apply(op, _chosen_depts(op.id, order))
    db.session.commit()
    flash(f"Отделы операций сохранены (изменено или подтверждено: {changed}).", "success")
    return redirect(url_for("admin.operations"))


@bp.post("/operations/<int:op_id>/dept")
@module_required("ops")
def operation_apply(op_id):
    """Кнопка «Применить» в строке: сохраняет отделы одной операции и подтверждает их."""
    op = db.get_or_404(Operation, op_id)
    depts = all_departments()
    order = {d.code: i for i, d in enumerate(depts)}
    codes = _chosen_depts(op.id, order)
    _apply(op, codes)
    db.session.commit()
    names = [d.name for d in depts if d.code in codes]
    flash(f"{op.code_raw}: " + ("отделы применены — " + ", ".join(names) + "." if len(names) > 1 else
                                f"отдел «{names[0]}» применён." if names else "отдел снят (не назначен)."), "success")
    return redirect(url_for("admin.operations", applied=op.id, _anchor=f"op-{op.id}"))


@bp.post("/operations/import")
@module_required("ops")
def operations_import():
    file = request.files.get("file")
    if not file or not file.filename.lower().endswith(".xlsx"):
        flash("Выберите файл справочника .xlsx («Услуги и работы»).", "danger")
        return redirect(url_for("admin.operations"))
    try:
        st = import_catalog(parse_catalog(io.BytesIO(file.read())))
    except ExcelFormatError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("admin.operations"))
    except Exception:
        flash("Не удалось прочитать файл. Убедитесь, что это корректный .xlsx.", "danger")
        return redirect(url_for("admin.operations"))
    flash(f"Справочник загружен: операций в файле — {st['total']}, новых — {st['added']}, обновлено — {st['updated']}"
          + (f", нет в файле (помечены неактивными) — {st['deactivated']}" if st["deactivated"] else "") + ".", "success")
    return redirect(url_for("admin.operations"))


# ---------------------------------------------------------------- справочник товаров («Кодировка товаров»)

@bp.get("/goods")
@module_required("goods")
def goods():
    """Справочник товаров учётной системы: сколько загружено, поиск по коду и наименованию, загрузка нового файла."""
    from .models import GoodsItem

    q = (request.args.get("q") or "").strip()
    found = []
    if q:
        like = f"%{q}%"
        found = (GoodsItem.query.filter(or_(GoodsItem.code.ilike(like), GoodsItem.name.ilike(like)))
                 .order_by(GoodsItem.code).limit(100).all())
    stats = {"total": GoodsItem.query.filter_by(active=True).count(),
             "off": GoodsItem.query.filter_by(active=False).count(),
             "last": GoodsItem.query.order_by(GoodsItem.updated_at.desc()).first()}
    return render_template("admin_goods.html", q=q, found=found, stats=stats)


@bp.post("/goods/import")
@module_required("goods")
def goods_import():
    from .materials import MaterialError, import_goods, parse_goods

    file = request.files.get("file")
    if not file or not file.filename.lower().endswith(".xlsx"):
        flash("Выберите файл справочника товаров .xlsx («Кодировка товаров»).", "danger")
        return redirect(url_for("admin.goods"))
    try:
        st = import_goods(parse_goods(io.BytesIO(file.read())))
    except MaterialError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("admin.goods"))
    flash(f"Справочник товаров загружен: в файле — {st['total']}, новых — {st['added']}, обновлено — {st['updated']}"
          + (f", нет в файле (помечены неактивными) — {st['deactivated']}" if st["deactivated"] else "") + ".", "success")
    return redirect(url_for("admin.goods"))


@bp.post("/operations/add")
@module_required("ops")
def operation_add():
    raw = request.form.get("code", "").strip()
    name = request.form.get("name_ru", "").strip()
    dept = request.form.get("dept") or None
    code = norm(raw)
    if not code or len(raw) > 60 or not name or len(name) > 200:
        flash("Укажите код (до 60 символов) и название операции.", "danger")
    elif Operation.query.filter_by(code=code).first():
        flash(f"Операция с кодом {raw} уже есть в справочнике.", "danger")
    elif dept and not Department.query.filter_by(code=dept).first():
        flash("Такого отдела нет.", "danger")
    else:
        op = Operation(code=code, code_raw=raw, name_ru=name, group_code="03", source="manual",
                       dept_confirmed=dept is not None)
        op.set_depts([dept] if dept else [])
        db.session.add(op)
        db.session.commit()
        flash(f"Операция {raw} добавлена.", "success")
    return redirect(url_for("admin.operations"))


# ---------------------------------------------------------------- отделы

@bp.get("/departments")
@module_required("depts")
def departments():
    """«Отделы» (как «Права доступа»): слева — отделы (люди, роли, подгруппы, ⚠ если что-то не так; поиск по отделу
    и по человеку), справа — выбранный отдел только для чтения: роли и люди, подгруппы; правка — по кнопкам."""
    from .catalog import org_departments
    from .models import DeptRole, Subgroup

    depts = org_departments()
    titles = {m["id"]: m["t"] for m in WORK_MODULES}
    roles, sgs, people = {}, {}, {d.code: [] for d in depts}
    for r in DeptRole.query.order_by(DeptRole.is_head.desc(), DeptRole.sort_order, DeptRole.name).all():
        roles.setdefault(r.parent_code, []).append(r)
    for sg in Subgroup.query.order_by(Subgroup.sort_order, Subgroup.name).all():
        sgs.setdefault(sg.dept_code, []).append(sg)
    for u in User.query.order_by(User.full_name).all():
        if u.org_dept in people:
            people[u.org_dept].append(u)
    ops = {d.code: OperationDept.query.filter_by(dept_code=d.code).count() for d in all_departments()}
    info = {}
    for d in depts:
        rs, gs, pp = roles.get(d.code, []), sgs.get(d.code, []), people[d.code]
        by_role = {}
        for u in pp:
            by_role.setdefault(u.dept_role_code or "", []).append(u)
        warn, note = [], []
        if any(g.modules for g in gs):
            loose = [u for u in by_role.get("", []) if u.subgroup is None and not u.custom_modules]
            if loose:
                warn.append(f"Без подгруппы: {', '.join(u.full_name or u.username for u in loose)} — видят закладки "
                            "всего отдела. Поставьте в подгруппу в карточке сотрудника.")
        empty_sg = [g.name for g in gs if not g.modules]
        if empty_sg:
            note.append(f"Подгруппы без своих закладок (видят закладки отдела): {', '.join(empty_sg)}.")
        if not any(r.is_head for r in rs) and d.code != ROLE_IT:
            note.append("Роли «Руководитель» нет — её можно добавить кнопкой «＋ Роль».")
        idle = [r.name for r in rs if not by_role.get(r.code)]
        if idle:
            note.append(f"Роли без людей: {', '.join(idle)}.")
        system = d.code in PROTECTED_DEPARTMENTS or d.code in (ROLE_LEAD, ROLE_TECHHEAD, ROLE_WELD, ROLE_BLANK)
        info[d.code] = {"roles": rs, "sgs": gs, "people": pp, "by_role": by_role, "warn": warn, "note": note,
                        "ops": ops.get(d.code, 0) + sum(ops.get(r.code, 0) for r in rs), "system": system,
                        "can_delete": not system and not pp and not gs and not ops.get(d.code)
                        and not any(ops.get(r.code) for r in rs)}
    codes = [d.code for d in depts]
    sel = request.args.get("d") if request.args.get("d") in codes else (codes[0] if codes else None)
    return render_template("admin_departments.html", depts=depts, info=info, sel=sel,
                           dept=next((d for d in depts if d.code == sel), None), titles=titles, ops=ops)


@bp.post("/departments/<int:dept_id>/move")
@module_required("depts")
def department_move(dept_id):
    """Порядок отделов стрелками ↑ / ↓ (вместо чисел): меняется местами с соседним отделом."""
    from .catalog import org_departments

    depts = org_departments()
    i = next((k for k, d in enumerate(depts) if d.id == dept_id), None)
    if i is None:
        abort(404)
    j = i - 1 if request.form.get("dir") == "up" else i + 1
    if 0 <= j < len(depts):
        for k, d in enumerate(depts):  # порядок 10, 20, 30… — чтобы равные номера не мешали
            d.sort_order = (k + 1) * 10
        depts[i].sort_order, depts[j].sort_order = depts[j].sort_order, depts[i].sort_order
        from .models import role_profiles

        for code, (parent, _, _) in role_profiles().items():  # роли — рядом со своим отделом
            row, par = Department.query.filter_by(code=code).first(), Department.query.filter_by(code=parent).first()
            if row and par:
                row.sort_order = par.sort_order
        db.session.commit()
    return redirect(url_for("admin.departments", d=depts[i].code))

def _drop_heads_cache():
    from flask import request as rq

    rq.__dict__.pop("_apl_roles", None)


def _make_role(d, name: str, is_head: bool) -> str:
    """Роль в отделе d: строка department (профиль) + dept_role; закладки и права — копия отдела. Без commit."""
    from .models import DeptRole

    base = f"{d.code}_head" if is_head else f"{d.code}_r"
    code = base[:32]
    if Department.query.filter_by(code=code).first():
        code = f"dept_{uuid.uuid4().hex[:8]}"
    last = db.session.query(db.func.max(DeptRole.sort_order)).filter(DeptRole.parent_code == d.code).scalar() or 0
    db.session.add(Department(code=code, name=f"{d.name} — {name.lower() if is_head else name}", sort_order=d.sort_order))
    db.session.add(DeptRole(code=code, parent_code=d.code, name=name, is_head=is_head, sort_order=last + 10))
    for a in ModuleAccess.query.filter_by(dept_code=d.code).all():
        db.session.add(ModuleAccess(module=a.module, dept_code=code))
    for fa in FieldAccess.query.filter_by(dept_code=d.code).all():
        db.session.add(FieldAccess(module=fa.module, field=fa.field, dept_code=code, mode=fa.mode))
    db.session.flush()
    _drop_heads_cache()
    return code


# роли, профиль которых — прежний отдел с действиями в программе: у таких людей role = код профиля
LEGACY_HEAD_ROLES = (ROLE_LEAD, ROLE_TECHHEAD)


def _apply_org(u) -> str:
    """Отдел, роль в отделе и подгруппа из формы сотрудника. Пустая роль — базовая «Сотрудник»."""
    from .models import Subgroup, UserOrg, UserRole, role_profiles

    dept = request.form.get("role", "")
    code = request.form.get("dept_role", "")
    roles = role_profiles()
    if code not in roles or roles[code][0] != dept or dept == ROLE_IT:
        code = ""
    is_head = bool(code) and roles[code][1]
    if code in LEGACY_HEAD_ROLES:
        u.role, u.dept_role = code, None
    else:
        u.role = dept
        if code:
            if u.dept_role is None:
                u.dept_role = UserRole(user_id=u.id, role_code=code)
            else:
                u.dept_role.role_code = code
        else:
            u.dept_role = None
    org = u.org or UserOrg(user_id=u.id)
    sg = db.session.get(Subgroup, request.form.get("subgroup", type=int) or 0)
    org.subgroup = sg if sg is not None and sg.dept_code == dept and not is_head else None
    org.is_head = False
    u.org = org
    return ""


@bp.post("/departments/<code>/roles/add")
@module_required("depts")
def role_add(code):
    """Добавить роль в отдел (свои закладки и права на колонки — для начала как у сотрудников отдела)."""
    from .models import role_profiles

    d = Department.query.filter_by(code=code).first_or_404()
    roles = role_profiles()
    if code == ROLE_IT or code in roles:
        abort(400)
    name = " ".join(request.form.get("name", "").split())[:60]
    is_head = request.form.get("head") == "1"
    mine = [v for v in roles.values() if v[0] == code]
    if not name:
        flash("Укажите название роли, например «Сотрудник 2» или «Руководитель».", "danger")
    elif name.lower() == "сотрудник" or any(v[2].lower() == name.lower() for v in mine):
        flash(f"Роль «{name}» в отделе «{d.name}» уже есть.", "danger")
    elif is_head and any(v[1] for v in mine):
        flash(f"Руководитель в отделе «{d.name}» уже есть — роль руководителя одна на отдел.", "danger")
    else:
        rcode = _make_role(d, name, is_head)
        db.session.commit()
        flash(f"«{d.name}»: роль «{name}» добавлена — пока с теми же закладками и правами, что у сотрудников. "
              "Настройте их в «Правах доступа» и «Шаблонах модулей», назначьте людей в карточке сотрудника.", "success")
        return redirect(url_for("admin.rights", dept=rcode))
    return redirect(url_for("admin.departments", d=code))


@bp.post("/roles/<code>/save")
@module_required("depts")
def role_save(code):
    from .models import DeptRole

    r = db.get_or_404(DeptRole, code)
    name = " ".join(request.form.get("name", "").split())[:60]
    if not name:
        flash("Укажите название роли.", "danger")
    else:
        r.name = name
        d, parent = Department.query.filter_by(code=code).first(), Department.query.filter_by(code=r.parent_code).first()
        if d and parent:
            d.name = f"{parent.name} — {name.lower() if r.is_head else name}"
        db.session.commit()
        flash(f"Роль «{name}» сохранена.", "success")
    return redirect(url_for("admin.departments", d=r.parent_code))


@bp.post("/roles/<code>/delete")
@module_required("depts")
def role_delete(code):
    """Удалить роль: только без людей и без операций; прежние роли-отделы с действиями в программе — нельзя."""
    from .models import DeptRole, UserRole

    r = db.get_or_404(DeptRole, code)
    users = User.query.filter_by(role=code).count() + UserRole.query.filter_by(role_code=code).count()
    ops = OperationDept.query.filter_by(dept_code=code).count()
    if code in LEGACY_HEAD_ROLES or code in PROTECTED_DEPARTMENTS:
        flash("Эту роль удалить нельзя: на неё завязаны действия в программе. Её можно переименовать.", "danger")
    elif users or ops:
        flash(f"Роль «{r.name}» нельзя удалить: людей — {users}, операций — {ops}.", "danger")
    else:
        parent = r.parent_code
        ModuleAccess.query.filter_by(dept_code=code).delete()
        FieldAccess.query.filter_by(dept_code=code).delete()
        Department.query.filter_by(code=code).delete()
        db.session.delete(r)
        db.session.commit()
        _drop_heads_cache()
        flash(f"Роль «{r.name}» удалена.", "success")
        return redirect(url_for("admin.departments", d=parent))
    return redirect(url_for("admin.departments", d=r.parent_code))

@bp.post("/departments/<code>/subgroups/add")
@module_required("depts")
def subgroup_add(code):
    from .models import Subgroup, head_parents

    d = Department.query.filter_by(code=code).first_or_404()
    if code in head_parents():
        abort(400)  # подгруппы — у отдела, не у профиля начальника
    name = request.form.get("name", "").strip()
    if not name or len(name) > 100:
        flash("Укажите название подгруппы (до 100 символов).", "danger")
    elif Subgroup.query.filter_by(dept_code=code).filter(db.func.lower(Subgroup.name) == name.lower()).first():
        flash(f"В отделе «{d.name}» уже есть подгруппа «{name}».", "danger")
    else:
        last = db.session.query(db.func.max(Subgroup.sort_order)).filter(Subgroup.dept_code == code).scalar() or 0
        sg = Subgroup(dept_code=code, name=name, sort_order=last + 10)
        db.session.add(sg)
        db.session.commit()
        flash(f"«{d.name}»: подгруппа «{name}» добавлена. Отметьте её закладки в «Правах доступа» и добавьте людей "
              "в карточке сотрудника.", "success")
    return redirect(url_for("admin.departments", d=code))


@bp.post("/subgroups/<int:sg_id>/save")
@module_required("depts")
def subgroup_save(sg_id):
    from .models import Subgroup

    sg = db.get_or_404(Subgroup, sg_id)
    name = request.form.get("name", "").strip()
    if not name or len(name) > 100:
        flash("Укажите название подгруппы (до 100 символов).", "danger")
    else:
        sg.name = name
        try:
            sg.sort_order = int(request.form.get("sort_order", sg.sort_order))
        except ValueError:
            pass
        db.session.commit()
        flash(f"Подгруппа «{name}» сохранена.", "success")
    return redirect(url_for("admin.departments", d=sg.dept_code))


@bp.post("/subgroups/<int:sg_id>/delete")
@module_required("depts")
def subgroup_delete(sg_id):
    from .models import Subgroup

    sg = db.get_or_404(Subgroup, sg_id)
    if sg.members:
        flash(f"Подгруппу «{sg.name}» нельзя удалить: в ней сотрудников — {len(sg.members)}. Сначала переведите их.",
              "danger")
    else:
        code = sg.dept_code
        db.session.delete(sg)
        db.session.commit()
        flash(f"Подгруппа «{sg.name}» удалена.", "success")
        return redirect(url_for("admin.departments", d=code))
    return redirect(url_for("admin.departments", d=sg.dept_code))



@bp.post("/departments/add")
@module_required("depts")
def department_add():
    name = request.form.get("name", "").strip()
    if not name or len(name) > 100:
        flash("Укажите название отдела (до 100 символов).", "danger")
    elif Department.query.filter(db.func.lower(Department.name) == name.lower()).first():
        flash(f"Отдел «{name}» уже есть.", "danger")
    else:
        last = db.session.query(db.func.max(Department.sort_order)).scalar() or 0
        code = f"dept_{uuid.uuid4().hex[:8]}"
        db.session.add(Department(code=code, name=name, sort_order=last + 10))
        db.session.commit()
        flash(f"Отдел «{name}» добавлен. Назначьте ему закладки («Права доступа»), роли и подгруппы.", "success")
        return redirect(url_for("admin.departments", d=code))
    return redirect(url_for("admin.departments"))


@bp.post("/departments/<int:dept_id>/save")
@module_required("depts")
def department_save(dept_id):
    d = db.get_or_404(Department, dept_id)
    name = request.form.get("name", "").strip()
    try:
        order = int(request.form.get("sort_order", d.sort_order))
    except ValueError:
        order = d.sort_order
    if not name or len(name) > 100:
        flash("Укажите название отдела (до 100 символов).", "danger")
    else:
        d.name, d.sort_order = name, order
        db.session.commit()
        flash(f"Отдел «{name}» сохранён.", "success")
    return redirect(url_for("admin.departments", d=d.code))


@bp.post("/departments/<int:dept_id>/delete")
@module_required("depts")
def department_delete(dept_id):
    """Удалить отдел вместе с его ролями — только пустой (нет людей, операций, подгрупп)."""
    from .models import DeptRole, Subgroup, UserRole, role_profiles

    d = db.get_or_404(Department, dept_id)
    if d.code in role_profiles():
        return role_delete(d.code)  # строка-профиль роли удаляется как роль
    rcodes = [r.code for r in DeptRole.query.filter_by(parent_code=d.code).all()]
    users = User.query.filter(User.role.in_([d.code] + rcodes)).count()
    users += UserRole.query.filter(UserRole.role_code.in_(rcodes)).count() if rcodes else 0
    ops = OperationDept.query.filter(OperationDept.dept_code.in_([d.code] + rcodes)).count()
    sgs = Subgroup.query.filter_by(dept_code=d.code).count()
    if d.code in PROTECTED_DEPARTMENTS or d.code in (ROLE_LEAD, ROLE_TECHHEAD, ROLE_WELD, ROLE_BLANK):
        flash(f"«{d.name}» нельзя удалить: на него завязаны действия в программе. Его можно переименовать.", "danger")
    elif users or ops or sgs:
        flash(f"«{d.name}» нельзя удалить: сотрудников — {users}, операций — {ops}, подгрупп — {sgs}. "
              "Сначала переназначьте их.", "danger")
    else:
        for c in [d.code] + rcodes:
            ModuleAccess.query.filter_by(dept_code=c).delete()
            FieldAccess.query.filter_by(dept_code=c).delete()
        if rcodes:
            Department.query.filter(Department.code.in_(rcodes)).delete(synchronize_session=False)
            DeptRole.query.filter_by(parent_code=d.code).delete()
        db.session.delete(d)
        db.session.commit()
        _drop_heads_cache()
        flash(f"«{d.name}» удалён" + (f" (вместе с ролями: {len(rcodes)})." if rcodes else "."), "success")
    return redirect(url_for("admin.departments"))

# ---------------------------------------------------------------- права доступа

def _module_groups():
    """Модули по разделам меню (в порядке первого появления раздела); «скрытые» разрешения — отдельной группой."""
    groups = {}
    for m in WORK_MODULES:
        groups.setdefault("Дополнительные разрешения" if m.get("hidden") else m["sec"], []).append(m)
    extra = groups.pop("Дополнительные разрешения", None)
    return list(groups.items()) + ([("Дополнительные разрешения", extra)] if extra else [])


@bp.get("/rights")
@module_required("rights")
def rights():
    """«Права доступа»: по умолчанию — по отделу (слева отделы, справа модули отдела карточками по разделам меню и
    предпросмотр его меню); view=table — таблица всех отделов."""
    from .models import Subgroup, User, head_parents, role_profiles

    depts = [d for d in all_departments() if d.code != ROLE_IT]  # IT видит администрирование всегда, как в каркасе
    granted = {(a.module, a.dept_code) for a in ModuleAccess.query.all()}
    groups = _module_groups()
    if request.args.get("view") == "table":
        return render_template("admin_rights.html", view="table", pm_own=_pm_own(), bom_vis=_bom_vis(), dkb_vis=_dkb_vis(), done_months=_done_months(), oadd_days=__import__("app.order_add", fromlist=["days"]).days(), order_ui=_order_ui(), depts=depts, groups=groups, granted=granted,
                               heads=head_parents())
    codes = {d.code for d in depts}
    sgs = {}
    sg_all = {}
    for sg in Subgroup.query.order_by(Subgroup.sort_order, Subgroup.name).all():
        sgs.setdefault(sg.dept_code, []).append(sg)
        sg_all[sg.id] = sg
    sg = sg_all.get(request.args.get("sg", type=int))
    dept = None if sg else (request.args.get("dept") if request.args.get("dept") in codes
                            else (depts[0].code if depts else None))
    copy = request.args.get("copy") if request.args.get("copy") in codes else None
    # кто на что «смотрит»: отдел / профиль начальника (access_code) или подгруппа со своими закладками
    people = {d.code: [] for d in depts}
    sg_people = {i: [] for i in sg_all}
    for u in User.query.order_by(User.full_name).all():
        if u.subgroup is not None and u.subgroup.id in sg_people:
            sg_people[u.subgroup.id].append(u)
            if u.subgroup_modules is not None or u.custom_modules:
                continue
        if u.access_code in people:
            people[u.access_code].append(u)
    if sg:
        saved = {m.module for m in sg.modules}
        mine = {m for m, d in granted if d == copy} if copy else saved
        unit = {"name": f"{sg.name}", "sub": f"подгруппа отдела «{next((d.name for d in depts if d.code == sg.dept_code), '')}»",
                "save": url_for("admin.rights_save_sg", sg_id=sg.id), "here": url_for("admin.rights", sg=sg.id),
                "people": sg_people[sg.id]}
    else:
        saved = {m for m, d in granted if d == dept}
        mine = {m for m, d in granted if d == (copy or dept)}
        dobj = next((d for d in depts if d.code == dept), None)
        unit = {"name": dobj.name, "sub": f"роль «{role_profiles()[dept][2]}»" if dept in role_profiles() else "роль «Сотрудник» (сам отдел)",
                "save": url_for("admin.rights_save_dept", dept=dept), "here": url_for("admin.rights", dept=dept),
                "people": people.get(dept, [])} if dobj else None
    n_mods = {d.code: sum(1 for _, x in granted if x == d.code) for d in depts}
    return render_template("admin_rights.html", view="dept", pm_own=_pm_own(), bom_vis=_bom_vis(), dkb_vis=_dkb_vis(), done_months=_done_months(), oadd_days=__import__("app.order_add", fromlist=["days"]).days(), order_ui=_order_ui(), depts=depts, groups=groups, dept=dept, sg=sg,
                           unit=unit, mine=mine, saved=saved, copy=copy, people=people, n_mods=n_mods,
                           sgs=sgs, sg_people=sg_people, heads=head_parents())


@bp.post("/rights/sg/<int:sg_id>")
@module_required("rights")
def rights_save_sg(sg_id):
    """Закладки подгруппы: у её сотрудников они заменяют закладки отдела (пусто — действуют закладки отдела)."""
    from .models import Subgroup, SubgroupModule

    sg = db.get_or_404(Subgroup, sg_id)
    valid = {m["id"] for m in WORK_MODULES}
    wanted = {m for m in request.form.getlist("mod") if m in valid}
    for m in list(sg.modules):
        if m.module not in wanted:
            sg.modules.remove(m)
    db.session.flush()
    have = {m.module for m in sg.modules}
    for m in sorted(wanted - have):
        sg.modules.append(SubgroupModule(module=m))
    db.session.commit()
    flash(f"Подгруппа «{sg.name}»: закладки сохранены ({len(wanted)})."
          + ("" if wanted else " Пусто — её сотрудники видят закладки отдела."), "success")
    return redirect(url_for("admin.rights", sg=sg.id))


@bp.post("/rights/<dept>")
@module_required("rights")
def rights_save_dept(dept):
    """Сохранить закладки одного отдела (остальные отделы не трогаются)."""
    if dept == ROLE_IT or not Department.query.filter_by(code=dept).first():
        abort(404)
    valid = {m["id"] for m in WORK_MODULES}
    wanted = {m for m in request.form.getlist("mod") if m in valid}
    ModuleAccess.query.filter_by(dept_code=dept).delete()
    for m in sorted(wanted):
        db.session.add(ModuleAccess(module=m, dept_code=dept))
    db.session.commit()
    name = Department.query.filter_by(code=dept).first().name
    flash(f"«{name}»: закладки сохранены ({len(wanted)}). Меню сотрудников обновится при следующем открытии страницы.",
          "success")
    return redirect(url_for("admin.rights", dept=dept))


@bp.post("/rights")
@module_required("rights")
def rights_save():
    valid_modules = {m["id"] for m in WORK_MODULES}
    valid_depts = {d.code for d in Department.query.all() if d.code != ROLE_IT}
    wanted = set()
    for value in request.form.getlist("acc"):
        module, _, dept = value.partition(":")
        if module in valid_modules and dept in valid_depts:
            wanted.add((module, dept))
    ModuleAccess.query.filter(ModuleAccess.dept_code != ROLE_IT).delete()
    for module, dept in sorted(wanted):
        db.session.add(ModuleAccess(module=module, dept_code=dept))
    db.session.commit()
    flash(f"Права доступа сохранены (галочек: {len(wanted)}). Меню сотрудников обновится при следующем открытии страницы.",
          "success")
    return redirect(url_for("admin.rights"))


# ---------------------------------------------------------------- шаблоны модулей (права на колонки)

def _module_fields(module):
    """[(ключ, название, CustomField|None)] — встроенные колонки модуля и колонки IT."""
    spec = TEMPLATE_MODULES[module]
    fields = [(key, label, None) for key, label in spec["builtin"]]
    fields += [(f.key, f.label, f) for f in custom_fields(module, visible_only=False)]
    return fields


@bp.get("/templates")
@module_required("tpl")
def templates():
    module = request.args.get("module", next(iter(TEMPLATE_MODULES)))
    if module not in TEMPLATE_MODULES:
        abort(404)
    depts = [d for d in all_departments() if d.code != ROLE_IT]
    modes = {(a.field, a.dept_code): a.mode for a in FieldAccess.query.filter_by(module=module)}
    with_access = {a.dept_code for a in ModuleAccess.query.filter_by(module=module)}
    if TEMPLATE_MODULES[module].get("blocks"):  # блоки страницы проекта — не закладка меню: действуют для всех отделов
        with_access = {d.code for d in depts}
    access_all = {}
    for a in ModuleAccess.query.all():
        access_all.setdefault(a.module, set()).add(a.dept_code)
    mod_stats = {k: (len(_module_fields(k)), len(depts) if m.get("blocks") else len(access_all.get(k, set()) - {ROLE_IT}))
                 for k, m in TEMPLATE_MODULES.items()}
    return render_template("admin_templates.html", modules=TEMPLATE_MODULES, module=module, mod_stats=mod_stats,
                           spec=TEMPLATE_MODULES[module], fields=_module_fields(module), depts=depts, modes=modes,
                           with_access=with_access, mode_names=MODES, types=CustomField.TYPES)


@bp.post("/templates/<module>")
@module_required("tpl")
def templates_save(module):
    if module not in TEMPLATE_MODULES:
        abort(404)
    depts = {d.code for d in Department.query.all() if d.code != ROLE_IT}
    readonly = TEMPLATE_MODULES[module].get("readonly", set())
    FieldAccess.query.filter_by(module=module).delete()
    n = 0
    for key, _, _ in _module_fields(module):
        for dept in depts:
            mode = request.form.get(f"m_{key}_{dept}", "")
            if mode == "edit" and key in readonly:  # колонку «только просмотр» изменять нельзя никому
                mode = "view"
            if mode in ("view", "edit"):
                db.session.add(FieldAccess(module=module, field=key, dept_code=dept, mode=mode))
                n += 1
    db.session.commit()
    flash(f"Шаблон модуля «{TEMPLATE_MODULES[module]['t']}» сохранён (прав на колонки: {n}).", "success")
    return redirect(url_for("admin.templates", module=module))


@bp.post("/templates/<module>/add")
@module_required("tpl")
def template_field_add(module):
    if module not in TEMPLATE_MODULES or TEMPLATE_MODULES[module].get("blocks"):
        abort(404)
    label = request.form.get("label", "").strip()
    ftype = request.form.get("ftype", "text")
    if not label or len(label) > 80 or ftype not in CustomField.TYPES:
        flash("Укажите название колонки (до 80 символов) и тип.", "danger")
        return redirect(url_for("admin.templates", module=module))
    last = db.session.query(db.func.max(CustomField.sort_order)).filter(CustomField.module == module).scalar() or 0
    f = CustomField(module=module, label=label, ftype=ftype, sort_order=last + 10)
    db.session.add(f)
    db.session.flush()
    # по умолчанию колонку ВИДЯТ отделы, у которых есть доступ к модулю; кто изменяет — назначает IT
    for a in ModuleAccess.query.filter_by(module=module):
        db.session.add(FieldAccess(module=module, field=f.key, dept_code=a.dept_code, mode="view"))
    db.session.commit()
    flash(f"Колонка «{label}» добавлена в модуль «{TEMPLATE_MODULES[module]['t']}». "
          "Отметьте, какие отделы её изменяют.", "success")
    return redirect(url_for("admin.templates", module=module, _anchor=f"f-{f.key}"))


@bp.post("/templates/field/<int:field_id>/save")
@module_required("tpl")
def template_field_save(field_id):
    f = db.get_or_404(CustomField, field_id)
    label = request.form.get("label", "").strip()
    try:
        f.sort_order = int(request.form.get("sort_order", f.sort_order))
    except ValueError:
        pass
    if label and len(label) <= 80:
        f.label = label
    db.session.commit()
    flash(f"Колонка «{f.label}» сохранена.", "success")
    return redirect(url_for("admin.templates", module=f.module))


@bp.post("/templates/field/<int:field_id>/delete")
@module_required("tpl")
def template_field_delete(field_id):
    f = db.get_or_404(CustomField, field_id)
    module, label, n = f.module, f.label, len(f.values)
    FieldAccess.query.filter_by(module=module, field=f.key).delete()
    db.session.delete(f)  # значения удаляются вместе с колонкой
    db.session.commit()
    flash(f"Колонка «{label}» удалена (значений удалено: {n}).", "success")
    return redirect(url_for("admin.templates", module=module))


# ---------------------------------------------------------------- пользователи и пароли

def _it_left_after(user, new_role=None, deleting=False) -> int:
    """Сколько сотрудников IT останется после изменения (последнего IT убрать нельзя — некому будет администрировать)."""
    others = User.query.filter(User.role == ROLE_IT, User.id != user.id).count()
    stays = (not deleting) and (new_role or user.role) == ROLE_IT
    return others + (1 if stays else 0)


def _check(username, full_name, role, password, user=None, need_password=False):
    errors = []
    if not LOGIN_RE.match(username or ""):
        errors.append("Логин: 3–64 символа, латинские буквы, цифры, точка, дефис, подчёркивание.")
    elif User.query.filter(User.username == username, User.id != (user.id if user else 0)).first():
        errors.append(f"Логин «{username}» уже занят.")
    if len(full_name) > 128:
        errors.append("ФИО: не длиннее 128 символов.")
    if len(request.form.get("position", "").strip()) > 128:
        errors.append("Должность: не длиннее 128 символов.")
    from .models import head_parents

    if not Department.query.filter_by(code=role).first() or role in head_parents():
        errors.append("Выберите отдел.")
    if (password or need_password) and len(password) < MIN_PASSWORD:
        errors.append(f"Пароль: не короче {MIN_PASSWORD} символов.")
    if user is not None and _it_left_after(user, new_role=role) == 0:
        errors.append("Нельзя перевести последнего сотрудника IT в другой отдел.")
    return errors


@bp.get("/users")
@module_required("users")
def users():
    return _users_page()


def _users_page(shown=None):
    """shown = (логин, пароль) — показать только что заданный пароль ОДИН раз, прямо в ответе.
    Пароль не сохраняется ни в базе (там только хеш), ни в cookie сессии."""
    from .catalog import org_departments

    names = {d.code: d.name for d in all_departments()}
    all_users = sorted(User.query.all(), key=lambda u: (u.org_dept, not u.is_head, u.role_name, u.full_name or u.username))
    titles = {m["id"]: m["t"] for m in WORK_MODULES}
    own = {u.id: [titles.get(m.module, m.module) for m in u.own_modules] for u in all_users}
    resp = make_response(render_template("admin_users.html", users=all_users, depts=org_departments(), names=names,
                                         shown=shown, min_password=MIN_PASSWORD, own=own, sgs=_subgroups(),
                                         roles=_dept_roles()))
    resp.headers["Cache-Control"] = "no-store"  # страницу с паролем браузер не сохраняет
    return resp


@bp.post("/users")
@module_required("users")
def user_create():
    f = request.form
    username, full_name, role, password = (f.get("username", "").strip(), f.get("full_name", "").strip(),
                                           f.get("role", ""), f.get("password", ""))
    errors = _check(username, full_name, role, password, need_password=True)
    if errors:
        for e in errors:
            flash(e, "danger")
        return redirect(url_for("admin.users"))
    u = User(username=username, full_name=full_name, role=role)
    u.set_password(password)
    db.session.add(u)
    db.session.flush()
    _save_profile(u)
    note = _apply_org(u)
    db.session.commit()
    flash(f"Пользователь «{username}» создан. {note}".strip(), "success")
    return _users_page(shown=(username, password))


@bp.route("/users/<int:user_id>", methods=["GET", "POST"])
@module_required("users")
def user_edit(user_id):
    u = db.get_or_404(User, user_id)
    if request.method == "POST":
        f = request.form
        username, full_name, role, password = (f.get("username", "").strip(), f.get("full_name", "").strip(),
                                               f.get("role", ""), f.get("password", ""))
        errors = _check(username, full_name, role, password, user=u)
        if not errors:
            u.username, u.full_name = username, full_name
            if password:
                u.set_password(password)
            _save_profile(u, modules=True)
            _save_contact(u)
            _save_duties(u)
            _save_hidden(u)
            note = _apply_org(u)
            db.session.commit()
            flash(f"Пользователь «{username}» сохранён" + (", пароль изменён." if password else ".") + (" " + note if note else ""),
                  "success")
            if password:
                return _users_page(shown=(username, password))
            return redirect(url_for("admin.users"))
        for e in errors:
            flash(e, "danger")
    from .catalog import org_departments

    dept_modules = {a.dept_code: [] for a in ModuleAccess.query}
    for a in ModuleAccess.query:
        dept_modules[a.dept_code].append(a.module)
    base = u.subgroup_modules if u.subgroup_modules is not None else set(dept_modules.get(u.access_code, []))
    return render_template("admin_user_edit.html", u=u, depts=org_departments(), min_password=MIN_PASSWORD,
                           modules=WORK_MODULES, own={m.module for m in u.own_modules}, sgs=_subgroups(), roles=_dept_roles(),
                           dept_modules={m["id"] for m in WORK_MODULES if m["id"] in base},
                           contact=db.session.get(__import__("app.models", fromlist=["UserContact"]).UserContact, u.id),
                           duties={d.duty for d in u.duties}, qc_kinds=_qc_kinds(),
                           hidden=__import__("app.menu", fromlist=["user_hidden"]).user_hidden(u),
                           readonly=__import__("app.menu", fromlist=["user_readonly"]).user_readonly(u))


def set_hidden(u, modules: set, prefix: str = "mod.off.") -> None:
    """Скрыть пользователю лично ровно эти модули (Setting mod.off.<модуль> — id через запятую); prefix «mod.ro.» —
    «только смотреть» в этих модулях."""
    from .models import Setting

    for m in WORK_MODULES:
        key = f"{prefix}{m['id']}"
        s = db.session.get(Setting, key)
        ids = {int(x) for x in (s.value if s else "").split(",") if x.strip().isdigit()}
        want = (ids | {u.id}) if m["id"] in modules else (ids - {u.id})
        if want != ids:
            if s is None:
                s = Setting(key=key, value="")
                db.session.add(s)
            s.value = ",".join(str(i) for i in sorted(want))


def _save_hidden(u):
    if "hidden_present" not in request.form:
        return
    ids = {m["id"] for m in WORK_MODULES}
    set_hidden(u, set(request.form.getlist("hidden")) & ids)
    set_hidden(u, set(request.form.getlist("readonly")) & ids, "mod.ro.")


def _qc_kinds() -> list:
    """[(код, название)] видов контроля журнала QSP — направления специалистов ОТК."""
    from .otk import code_names, qsp_codes

    names = code_names()
    return [(c, names.get(c, c)) for c in sorted(qsp_codes())]


def _save_duties(u):
    """Обязанности из карточки пользователя: «plan», «weld_ctrl», «qc:<код>» (последние — только сотрудникам ОТК)."""
    from .models import ROLE_QC, UserDuty

    if "duties_present" not in request.form:
        return
    allowed = {"plan", "weld_ctrl", "super", "heat_insp"} \
        | ({f"qc:{c}" for c, _ in _qc_kinds()} if u.role == ROLE_QC else set())
    wanted = set(request.form.getlist("duties")) & allowed
    dropped = []
    for d in list(u.duties):
        if d.duty not in wanted and (d.duty in allowed or d.duty.startswith("qc:")):
            if d.duty.startswith("qc:"):
                dropped.append(d.duty[3:])
            u.duties.remove(d)
    have = {d.duty for d in u.duties}
    for d in wanted - have:
        u.duties.append(UserDuty(duty=d))
    if dropped:  # отпуск / замена: открытые проверки этих видов, назначенные ему, — переходят по направлению
        from .models import OtkCheck

        n = 0
        for c in OtkCheck.query.filter(OtkCheck.assignee_id == u.id, OtkCheck.code.in_(dropped),
                                       OtkCheck.removed_at.is_(None)).all():
            if c.result is None:
                c.assignee = None
                n += 1
        db.session.flush()
        if n:
            from .otk import auto_assign

            for c in OtkCheck.query.filter(OtkCheck.assignee_id.is_(None), OtkCheck.code.in_(dropped)).all():
                auto_assign(c)
            flash(f"Открытые проверки ({n}) переданы по направлению: {', '.join(dropped)}.", "info")


def _save_contact(u):
    """Личный e-mail и Telegram (chat id) сотрудника — для писем лично (ITP) и заданий логисту."""
    from .models import UserContact

    if "contact_email" not in request.form and "contact_tg" not in request.form:
        return
    c = db.session.get(UserContact, u.id) or UserContact(user_id=u.id)
    c.email = request.form.get("contact_email", c.email or "").strip()[:200]
    c.telegram = request.form.get("contact_tg", c.telegram or "").strip()[:100]
    db.session.add(c)


def _dept_roles() -> dict:
    """{код отдела: [роль, …]} (руководитель первым) для выбора «Роль в отделе»."""
    from .models import DeptRole

    out = {}
    for r in DeptRole.query.order_by(DeptRole.is_head.desc(), DeptRole.sort_order, DeptRole.name).all():
        out.setdefault(r.parent_code, []).append(r)
    return out


def _subgroups() -> dict:
    """{код отдела: [подгруппа, …]} для выбора в форме сотрудника."""
    from .models import Subgroup

    out = {}
    for sg in Subgroup.query.order_by(Subgroup.sort_order, Subgroup.name).all():
        out.setdefault(sg.dept_code, []).append(sg)
    return out


def _save_profile(u, modules=False):
    """Должность и закладки: custom=0 — как у отдела / роли / подгруппы; 2 — «Индивидуальные» (то же + отмеченные);
    1 — «свои — только отмеченные» (ни одного — ничего не видит)."""
    from .models import UserExtra, UserModule, UserProfile

    prof = u.profile or UserProfile(user_id=u.id)
    prof.position = request.form.get("position", "").strip()[:128]
    if modules:
        mode = request.form.get("custom", "0")
        prof.custom_modules = mode == "1"
        if mode == "2" and u.extra is None:
            u.extra = UserExtra(user_id=u.id)
        elif mode != "2":
            u.extra = None
        wanted = set(request.form.getlist("modules")) & {m["id"] for m in WORK_MODULES} if mode in ("1", "2") else set()
        for m in list(u.own_modules):
            if m.module not in wanted:
                u.own_modules.remove(m)
        have = {m.module for m in u.own_modules}
        for mid in wanted - have:
            u.own_modules.append(UserModule(module=mid))
    u.profile = prof


@bp.post("/users/<int:user_id>/delete")
@module_required("users")
def user_delete(user_id):
    u = db.get_or_404(User, user_id)
    refs = (Part.query.filter(or_(Part.received_by_id == u.id, Part.inspected_by_id == u.id)).count()
            + Project.query.filter_by(created_by_id=u.id).count()
            + ProjectFile.query.filter_by(uploaded_by_id=u.id).count()
            + ComponentOperation.query.filter_by(done_by_id=u.id).count()
            + ProductDesigner.query.filter(or_(ProductDesigner.user_id == u.id,
                                               ProductDesigner.set_by_id == u.id)).count()
            + PartOrder.query.filter_by(ordered_by_id=u.id).count()
            + PartSheet.query.filter_by(sent_by_id=u.id).count()
            + PartIssue.query.filter_by(issued_by_id=u.id).count())
    if u.id == current_user.id:
        flash("Нельзя удалить самого себя.", "danger")
    elif _it_left_after(u, deleting=True) == 0:
        flash("Нельзя удалить последнего сотрудника IT.", "danger")
    elif refs:
        flash(f"Пользователя «{u.username}» нельзя удалить: за ним есть записи в журнале работ ({refs}). "
              "Чтобы закрыть ему доступ, смените пароль.", "danger")
    else:
        ImportDraft.query.filter_by(user_id=u.id).delete()
        db.session.delete(u)
        db.session.commit()
        flash(f"Пользователь «{u.username}» удалён.", "success")
    return redirect(url_for("admin.users"))


# ---------------------------------------------------------------- закрытие проектов (IT)

@bp.get("/projects")
@module_required("pclose")
def projects_close():
    """Части проектов: ход работ; IT может закрыть проект целиком (все работы выполнены — уходит в архив),
    например если часть отметок велась на бумаге."""
    from .summary import project_stats

    stats = project_stats()
    projects = Project.query.order_by(Project.number).all()
    from .models import Itp

    orders = []  # заказы в работе: чего не хватает до архива (сам уходит, когда все изделия отгружены)
    for i in Itp.query.filter(Itp.closed_at.is_(None)).order_by(Itp.number).all():
        miss = []
        for p in i.projects:
            st = stats.get(p.id)
            if p.release is None:
                miss.append(f"{p.number}: чертежи не выданы в производство")
            if st is not None and not st.work_done:
                miss.append(f"{p.number}: работы {st.work[0]} из {st.work[1]}")
            if p.shipment is None or not p.shipment.shipped_on:
                miss.append(f"{p.number}: не отмечено «Отгружено»")
        if not i.projects:
            miss.append("нет изделий")
        else:
            from .itp import order_pending

            why = order_pending(i)
            if why and not any(m.endswith("«Отгружено»") for m in miss):
                miss.append(f"{i.number}: {why}")
            elif why and why.startswith(("не указано", "загружено")):
                miss.append(f"{i.number}: {why}")
        orders.append({"itp": i, "miss": miss, "ready": bool(i.projects) and not order_pending(i) and all(
            stats.get(p.id) is not None and stats[p.id].completed for p in i.projects)})
    from . import autoarch

    aa = {"actions": autoarch.actions(), "rules": autoarch.global_rules(), "rows": autoarch.overview(),
          "due": autoarch.due_now_counts(), "journal": autoarch.journal(), "title": autoarch.title,
          "warn_days": autoarch.WARN_DAYS}
    aa["any_on"] = any(on for on, _ in aa["rules"].values())
    return render_template("admin_projects.html", rows=[(p, stats[p.id]) for p in projects], orders=orders, aa=aa)


# ---------------------------------------------------------------- автоархивирование (IT, 25.11.2026, app/autoarch.py)

@bp.post("/autoarch/rules")
@module_required("pclose")
def autoarch_rules():
    from . import autoarch

    autoarch.save_global(request.form, current_user)
    flash("Общие правила автоархивирования сохранены. Включённое правило сначала предупреждает, закрывает — "
          f"не раньше чем через {autoarch.WARN_DAYS} дн.", "success")
    return redirect(url_for("admin.projects_close", _anchor="aa"))


@bp.post("/autoarch/project/<int:project_id>")
@module_required("pclose")
def autoarch_project(project_id):
    from . import autoarch

    p = db.get_or_404(Project, project_id)
    autoarch.save_project(p, request.form, current_user)
    flash(f"{p.number}: правила автоархивирования сохранены.", "success")
    return redirect(url_for("admin.projects_close", _anchor=f"aa-{p.id}"))


@bp.post("/autoarch/project/<int:project_id>/close/<key>")
@module_required("pclose")
def autoarch_close_now(project_id, key):
    """IT: закрыть действие у проекта сейчас, не дожидаясь срока."""
    from . import autoarch

    p = db.get_or_404(Project, project_id)
    row = next((r for r in autoarch.overview() if r["p"].id == p.id), None)
    it = next((x for x in (row["items"] if row else []) if x["key"] == key), None)
    if it is None:
        flash(f"{p.number}: закрывать нечего.", "info")
    else:
        autoarch.close(p, it)
        from .itp import auto_close_orders

        auto_close_orders()
        flash(f"{p.number}: «{it['t']}» закрыто (пометка «авто»).", "success")
    return redirect(url_for("admin.projects_close", _anchor=f"aa-{p.id}"))


@bp.post("/autoarch/undo/<int:ac_id>")
@module_required("pclose")
def autoarch_undo(ac_id):
    from . import autoarch
    from .models import AutoClosed

    ac = db.get_or_404(AutoClosed, ac_id)
    num, t = ac.project.number, autoarch.title(ac.key)
    autoarch.undo(ac, current_user)
    flash(f"{num}: «{t}» возвращено в работу; для этого проекта по действию поставлено «Нет».", "success")
    return redirect(url_for("admin.projects_close", _anchor="aa-log"))


@bp.post("/orders/<int:itp_id>/close")
@module_required("pclose")
def order_close(itp_id):
    """IT: заказ в архив принудительно (где-то забыли отметить отгрузку) / undo=1 — вернуть в работу."""
    from .models import Itp
    from .timeutil import now_utc

    i = db.get_or_404(Itp, itp_id)
    i.closed_at = None if request.form.get("undo") else now_utc()
    db.session.commit()
    flash(f"Заказ {i.number}: {'возвращён в работу' if i.closed_at is None else 'в архиве (принудительно)'}.", "success")
    return redirect(url_for("admin.projects_close", _anchor=f"o-{i.id}"))


@bp.post("/projects/<int:project_id>/close")
@module_required("pclose")
def project_close(project_id):
    from .models import ProjectClosed

    p = db.get_or_404(Project, project_id)
    if request.form.get("undo") == "1":
        if p.closed:
            db.session.delete(p.closed)
            db.session.commit()
            flash(f"{p.number}: возвращён в работу.", "success")
    elif p.closed is None:
        p.closed = ProjectClosed(closed_by=current_user, note=request.form.get("note", "").strip()[:300])
        db.session.commit()
        flash(f"{p.number}: закрыт — все работы считаются выполненными, проект в «Архиве проектов».", "success")
    return redirect(url_for("admin.projects_close", _anchor=f"p-{p.id}"))


# ---------------------------------------------------------------- документация (IT)

DOCS = [  # файл, название, о чём — по порядку чтения
    ("11_manual.md", "Руководство: кто что делает", "Простыми словами: роли, обязанности, цепочка проекта, кто что видит"),
    ("00_system_overview.md", "00. Общая информация", "Назначение, модули, технологии, что сделано и что в планах, идеи"),
    ("06_user_workflows.md", "06. Взаимодействие пользователей", "Процессы по шагам: кто начинает, кто продолжает"),
    ("04_users_roles_permissions.md", "04. Роли и права", "Отделы, закладки по умолчанию, права на колонки, личные закладки"),
    ("05_business_logic.md", "05. Бизнес-логика", "Правила работы каждого модуля"),
    ("07_use_cases.md", "07. Сценарии", "Сценарии использования с ошибками и результатом"),
    ("10_glossary.md", "10. Глоссарий", "Термины"),
    ("DESIGN.md", "Стиль интерфейса", "Цвета, карточки, правила оформления страниц — для всех новых модулей"),
    ("01_architecture.md", "01. Архитектура", "Для разработчика: устройство программы"),
    ("02_database_schema.md", "02. База данных", "Для разработчика: таблицы и связи"),
    ("03_data_dictionary.md", "03. Словарь данных", "Для разработчика: все поля"),
    ("08_api_documentation.md", "08. Адреса программы (API)", "Для разработчика: все страницы и действия"),
    ("09_integrations.md", "09. Интеграции", "Почта, файлы выгрузок"),
    ("CHANGELOG.md", "Журнал изменений", "Что и когда менялось в программе"),
    ("DOCUMENTATION_AUDIT.md", "Аудит", "Найденные пробелы и риски"),
]


def _docs_dir():
    from pathlib import Path

    from flask import current_app

    return Path(current_app.root_path).parent / "docs"


@bp.get("/docs")
@module_required("docs")
def docs():
    from datetime import datetime

    folder = _docs_dir()
    items = []
    for name, title, about in DOCS:
        f = folder / name
        if f.exists():
            items.append({"name": name, "title": title, "about": about,
                          "updated": datetime.fromtimestamp(f.stat().st_mtime).strftime("%d.%m.%Y %H:%M")})
    return render_template("admin_docs.html", docs=items, title=None)


@bp.get("/docs/<name>")
@module_required("docs")
def doc(name):
    from flask import Response

    from .mdview import render

    titles = {n: t for n, t, _ in DOCS}
    if name not in titles:  # только файлы из списка — никаких путей
        abort(404)
    f = _docs_dir() / name
    if not f.exists():
        abort(404)
    text = f.read_text(encoding="utf-8")
    if request.args.get("raw") == "1":
        return Response(text, mimetype="text/markdown; charset=utf-8",
                        headers={"Content-Disposition": f"attachment; filename={name}"})
    return render_template("admin_docs.html", title=titles[name], name=name, body=render(text))


# ---------------------------------------------------------------- резервные копии и надёжность (IT, 22.11.2026)

@bp.get("/backup")
@module_required("backup")
def backup():
    from . import backup as bk

    st, files = bk.status(), bk.listing()
    from .timeutil import now_utc

    from .heat_pdf import folder

    return render_template("admin_backup.html", st=st, files=files, keep=current_app_config("BACKUP_KEEP"),
                           now_utc=now_utc(), heat_dir=folder())


@bp.post("/heat-dir")
@module_required("backup")
def heat_dir():
    """IT: папка с PDF-отчётами лазерного раскроя (та же настройка, что у мастера в «Лазерной резке», 25.11.2026)."""
    import os

    from .heat_pdf import set_folder

    path = request.form.get("path", "").strip().strip('"')
    if path and not os.path.isdir(path):
        flash(f"Папка «{path}» не найдена на сервере.", "danger")
    else:
        set_folder(path)
        flash("Папка с PDF раскроя сохранена." if path else "Папка с PDF раскроя убрана.", "success")
    return redirect(url_for("admin.backup", _anchor="heat-dir"))


def current_app_config(key):
    from flask import current_app

    return current_app.config.get(key)


@bp.post("/backup/run")
@module_required("backup")
def backup_run():
    from . import backup as bk

    try:
        names = bk.make_backup(with_files=request.form.get("files") == "1")
        flash("Копия сделана: " + ", ".join(names) + ". Скачайте её и сохраните на другой диск.", "success")
    except Exception as exc:  # noqa: BLE001
        flash(f"Копию сделать не удалось: {exc}", "danger")
    return redirect(url_for("admin.backup"))


@bp.get("/backup/file/<name>")
@module_required("backup")
def backup_file(name):
    import os

    from flask import send_file

    from . import backup as bk

    if not bk.NAME_RE.match(name) or not os.path.exists(os.path.join(bk.backup_dir(), name)):
        abort(404)
    return send_file(os.path.join(bk.backup_dir(), name), as_attachment=True, download_name=name)


@bp.post("/backup/file/<name>/delete")
@module_required("backup")
def backup_delete(name):
    import os

    from . import backup as bk

    path = os.path.join(bk.backup_dir(), name)
    if not bk.NAME_RE.match(name) or not os.path.exists(path):
        abort(404)
    os.remove(path)
    flash(f"Копия {name} удалена.", "success")
    return redirect(url_for("admin.backup"))


@bp.post("/backup/wal")
@module_required("backup")
def backup_wal():
    from . import backup as bk

    try:
        mode = bk.enable_wal()
        flash(f"Режим журнала базы: {mode.upper()}." + (" Чтение и запись теперь могут идти одновременно."
                                                          if mode.lower() == "wal" else ""), "success")
    except Exception as exc:  # noqa: BLE001
        flash(f"Не удалось включить WAL: {exc}", "danger")
    return redirect(url_for("admin.backup"))


# ---------------------------------------------------------------- рассылка: какие письма, кому, шаблоны (IT, 22.11.2026)

def _mail_stats():
    """{id шаблона: {"sent", "error", "last"}} по журналу писем."""
    from .mailtpl import letter_of
    from .models import Notification

    out = {}
    for n in Notification.query.all():
        lid = letter_of(n.kind)
        if lid is None:
            continue
        s = out.setdefault(lid, {"sent": 0, "error": 0, "last": None})
        s["sent" if n.status == "sent" else "error"] += 1
        if s["last"] is None or n.created_at > s["last"]:
            s["last"] = n.created_at
    return out


def _recipients_info():
    from .notifications import RECIPIENTS, recipient

    return {key: {"label": label, "addr": recipient(key)} for key, label, _ in RECIPIENTS}


@bp.get("/mailing")
@module_required("mailing")
def mailing():
    """«Рассылка»: все письма программы — модуль, когда, кому (адрес), шаблон изменён ли, сколько отправлено."""
    from .mailtpl import LETTERS, is_custom

    return render_template("admin_mailing.html", letters=LETTERS, stats=_mail_stats(), rcpt=_recipients_info(),
                           custom={lid: is_custom(lid) for lid in LETTERS}, lid=None)


@bp.route("/mailing/<lid>", methods=["GET", "POST"])
@module_required("mailing")
def mailing_letter(lid):
    """Шаблон письма: тема и текст с подстановками {имя}; предпросмотр на примере; последние отправленные."""
    from .mailtpl import LETTERS, fill, get, is_custom, reset, sample, save
    from .models import Notification
    from .mailtpl import letter_of

    if lid not in LETTERS:
        abort(404)
    if request.method == "POST":
        if request.form.get("reset") == "1":
            reset(lid)
            flash("Шаблон возвращён к стандартному.", "success")
        else:
            subject = " ".join((request.form.get("subject") or "").split())[:300]
            body = (request.form.get("body") or "").replace("\r\n", "\n").strip()
            if not subject or not body:
                flash("Тема и текст письма не могут быть пустыми.", "danger")
                return redirect(url_for("admin.mailing_letter", lid=lid))
            save(lid, subject, body[:8000])
            flash("Шаблон сохранён — следующие письма уйдут с новым текстом.", "success")
        return redirect(url_for("admin.mailing_letter", lid=lid))
    L = LETTERS[lid]
    subject, body = get(lid, "subject"), get(lid, "body")
    ex = sample(lid)
    recent = sorted((n for n in Notification.query.all() if letter_of(n.kind) == lid),
                    key=lambda n: n.created_at, reverse=True)[:10]
    return render_template("admin_mailing.html", letters=LETTERS, stats=_mail_stats(), rcpt=_recipients_info(),
                           custom={k: is_custom(k) for k in LETTERS}, lid=lid, L=L, subject=subject, body=body,
                           prev_subject=fill(subject, ex), prev_body=fill(body, ex), recent=recent,
                           is_default=not is_custom(lid))



@bp.post("/rights/visibility")
@module_required("rights")
def rights_visibility():
    """Переключатель видимости (24.11.2026): руководитель проекта видит только свои и ничьи заказы / изделия."""
    from .models import Setting

    s = db.session.get(Setting, "vis.pm_own") or Setting(key="vis.pm_own", value="1")
    s.value = "1" if request.form.get("on") else "0"
    db.session.add(s)
    db.session.commit()
    flash("Руководитель проекта видит " + ("только свои и ничьи заказы." if s.value == "1" else "все заказы."), "success")
    return redirect(url_for("admin.rights"))


@bp.post("/rights/bom")
@module_required("rights")
def rights_bom():
    """«BOM — кто видит все BOM» (24.11.2026): отделы и пользователи, которым видны все BOM без цепочки
    (кроме BOM в чужом архиве). Модуль BOM в меню — галочками прав отдела / «своими закладками»."""
    from .models import Setting, User

    codes = {d.code for d in all_departments()}
    depts = [c for c in request.form.getlist("dept") if c in codes]
    ids = {u.id for u in User.query.all()}
    users = [str(i) for i in request.form.getlist("user", type=int) if i in ids]
    for key, val in (("bom.see_all.depts", ",".join(depts)), ("bom.see_all.users", ",".join(users))):
        s = db.session.get(Setting, key) or Setting(key=key, value="")
        s.value = val
        db.session.add(s)
    db.session.commit()
    flash(f"BOM: все BOM видят отделов — {len(depts)}, пользователей — {len(users)}. Не забудьте модуль BOM в меню "
          "(права отдела или «свои закладки» пользователя).", "success")
    return redirect(url_for("admin.rights"))


@bp.post("/rights/done-months")
@module_required("rights")
def rights_done_months():
    """Сколько месяцев показывать выполненное: выполненные задачи (все виды) и «Отгрузка → отгружено» (24.11.2026);
    старше — остаётся в базе, в приложении не показывается."""
    from .models import Setting

    n = request.form.get("months", type=int)
    if not n or not 1 <= n <= 60:
        flash("Укажите число месяцев от 1 до 60.", "warning")
        return redirect(url_for("admin.rights"))
    s = db.session.get(Setting, "vis.done_months") or Setting(key="vis.done_months", value="")
    s.value = str(n)
    db.session.add(s)
    db.session.commit()
    flash(f"Выполненное показывается {n} мес.; старше — только в базе.", "success")
    return redirect(url_for("admin.rights"))


@bp.post("/rights/dkb")
@module_required("rights")
def rights_dkb():
    """«Канбан отдела — кому включён» (24.11.2026): роли / отделы (module_access) и выключатель у каждого человека
    (Setting mod.off.dkb). Галочка роли снята — канбан пропадает у всей роли; человек выключен — только у него."""
    from .models import Setting, User, role_profiles

    codes = {d.code for d in all_departments()} | set(role_profiles())
    want = {c for c in request.form.getlist("role") if c in codes}
    have = {a.dept_code: a for a in ModuleAccess.query.filter_by(module="dkb").all()}
    for c in want - set(have):
        db.session.add(ModuleAccess(module="dkb", dept_code=c))
    for c in set(have) - want:
        db.session.delete(have[c])
    ids = {u.id for u in User.query.all()}
    shown = {i for i in request.form.getlist("shown", type=int) if i in ids}
    on = {i for i in request.form.getlist("on", type=int) if i in ids}
    s = db.session.get(Setting, "mod.off.dkb") or Setting(key="mod.off.dkb", value="")
    s.value = ",".join(str(i) for i in sorted(shown - on))
    db.session.add(s)
    db.session.commit()
    flash(f"«Канбан отдела»: ролей — {len(want)}, выключен лично — {len(shown - on)}.", "success")
    return redirect(url_for("admin.rights", _anchor="dkb"))


@bp.post("/rights/order-add-days")
@module_required("rights")
def rights_oadd_days():
    """«Добавить в заказ» (25.11.2026): через сколько дней напомнить одобряющему и разрешить одобрить главному технологу."""
    from .models import Setting

    n = request.form.get("days", type=int)
    if n is None or not 0 <= n <= 60:
        flash("Укажите число дней от 0 до 60.", "warning")
        return redirect(url_for("admin.rights"))
    s = db.session.get(Setting, "order_add.days") or Setting(key="order_add.days", value="")
    s.value = str(n)
    db.session.add(s)
    db.session.commit()
    flash("«Добавить в заказ»: руководитель технологического отдела может решать сразу." if n == 0 else
          f"«Добавить в заказ»: через {n} дн. — напоминание и право решать у руководителя технологического отдела.",
          "success")
    return redirect(url_for("admin.rights"))


def _done_months() -> int:
    from .workspace import done_months

    return done_months()


def _dkb_vis() -> dict:
    from .menu import can, user_off
    from .models import User, role_profiles

    off = user_off("dkb")
    granted = {a.dept_code for a in ModuleAccess.query.filter_by(module="dkb").all()}
    units = [(d.code, d.name) for d in all_departments() if d.code != ROLE_IT]
    units += [(code, f"{name} ({next((d.name for d in all_departments() if d.code == parent), parent)})")
              for code, (parent, _, name) in role_profiles().items()]
    users = [u for u in User.query.order_by(User.full_name, User.username).all() if u.id in off or can(u, "dkb")]
    return {"granted": granted, "units": units, "users": users, "off": off}


def _bom_vis() -> dict:
    from .bom import see_all_grants
    from .models import User

    depts, users = see_all_grants()
    return {"depts": depts, "users": users,
            "all_users": User.query.order_by(User.full_name, User.username).all()}


def _pm_own() -> bool:
    from .itp import pm_own_only

    return pm_own_only()



@bp.post("/rights/order-ui")
@module_required("rights")
def rights_order_ui():
    """Карточка заказа (24.11.2026): какие вкладки и редкие действия показывать (снятая галочка — скрыто у всех)."""
    from .itp import ORDER_UI
    from .models import Setting

    on = set(request.form.getlist("show"))
    s = db.session.get(Setting, "order.ui.off") or Setting(key="order.ui.off", value="")
    s.value = ",".join(k for k, _ in ORDER_UI if k not in on)
    db.session.add(s)
    db.session.commit()
    flash("Карточка заказа: сохранено.", "success")
    return redirect(url_for("admin.rights"))


def _order_ui():
    from .itp import ORDER_UI, order_ui_off

    return ORDER_UI, order_ui_off()
