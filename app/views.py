"""Страницы и действия: проекты, детали, приёмка, контроль, импорт Excel."""
import io
import json
import logging
import os
import re
import uuid
from datetime import timedelta

from flask import Blueprint, abort, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy.exc import IntegrityError

from . import notifications
from .auth import _is_safe_next, roles_required
from .excel_import import ExcelFormatError
from .heat_insp import may_sign as heat_may_sign
from .heats import heat_rows, heat_status
from .pdf_import import parse_traceability_pdf
from .production_import import parse_production
from .production_store import (compare, discard_pending, find_product, remove_project_files, save_pending,
                               store_production, stored_path)
from .extensions import db
from .export_xlsx import build_workbook
from .fields import (CARD_COLUMNS, CARD_NUMBERS, CARD_READONLY, TEMPLATE_MODULES, can_edit, can_view, custom_fields,
                     drop_values, field_required, normalize, values_for)
from .menu import can, can_export, module_required, visible_modules
from .summary import Stats, grouped, project_stats
from .models import (ROLE_IT, ROLE_MARKETING, ROLE_TECHHEAD, ROLE_DESIGN, ROLE_PM, ROLE_QC, ROLE_STORE, ROLE_TECH, ROLE_WELD, Assignment, Component,
                     ComponentOperation, CustomField, CustomValue, OtkEntry, Department, ImportDraft, Notification, Operation, Part, PartOrder,
                     PartSheet,
                     Product,
                     ProductDesigner,
                     Project, ProjectFile, User)
from .timeutil import input_value, now_utc, parse_input, to_local

log = logging.getLogger(__name__)
bp = Blueprint("main", __name__)

DRAFT_TTL = timedelta(days=1)


def _report(results) -> None:
    """Показывает пользователю итог отправки писем (успех/ошибка)."""
    for n in results:
        if n.status == "sent":
            flash(f"Уведомление отправлено: {n.kind_label} ({n.to_addr}).", "info")
        else:
            flash(f"Отметка сохранена, детали переданы на следующий шаг и видны в его разделе. Не отправлено только "
                  f"письмо «{n.kind_label}» ({n.to_addr or 'адрес не задан'}): {n.error}. Письмо можно повторить "
                  "на странице проекта (журнал уведомлений); адреса задаёт IT в «Почте уведомлений».", "warning")


def _parse_when(raw: str | None):
    """Время отметки: из формы (местное) -> UTC. Не позже, чем «сейчас + 5 минут»."""
    when = parse_input(raw)
    if when is None:
        flash("Некорректные дата и время.", "danger")
        return None
    if when > now_utc() + timedelta(minutes=5):
        flash("Время отметки не может быть в будущем.", "danger")
        return None
    return when


# ---------------------------------------------------------------- проекты

@bp.get("/home")
@login_required
def home():
    """Куда попадать после входа: у кого есть «Заказы в работе» — туда (их титульная), остальные — на «/»."""
    if can(current_user, "ws"):  # «Рабочее пространство» — главная группа (руководитель проекта, 22.11.2026)
        return redirect(url_for("ws.home"))
    if can(current_user, "orders"):
        return redirect(url_for("prod.orders"))
    return redirect(url_for("main.index"))


@bp.get("/")
@login_required
def index():
    """Стартовая страница APL Production (по каркасу): меню по роли + сводная из БД."""
    mods = visible_modules(current_user)
    from .menu import ROLE_LAYOUT

    off = {i[1:] for _, ids in ROLE_LAYOUT.get(current_user.role, []) for i in ids if i.startswith("-")}
    mods = [m for m in mods if m["id"] not in off] or mods  # скрытое в меню отдела — не стартовая страница
    if not any(m["id"] == "sum" for m in mods):
        if mods:  # своя первая закладка, как в каркасе (кладовщик -> «Приёмка», ОТК -> «Входной контроль»);
            # «Дополнительные операции» — второстепенная закладка, на неё — только если других нет
            # у кого есть «Заказы в работе» (руководитель производства, маркетинг) — это их титульная страница
            # IT начинает с администрирования (рабочие модули у него — дополнительные, например «Нормы и загрузка»)
            first = (next((m for m in mods if m.get("admin")), None) if current_user.role == ROLE_IT else None) \
                or (next((m for m in mods if m["id"] == "itp"), None) if current_user.role == ROLE_MARKETING else None) \
                or next((m for m in mods if m["id"] == "orders"), None) \
                or next((m for m in mods if m["id"] not in ("extra", "itp", "prg", "bom", "dkb", "drill")), mods[0])
            # «Заказы», Progress report, BOM — тоже второстепенные для стартовой страницы (ОТК, сварщики, мастер…)
            return redirect(url_for(first["endpoint"], **first.get("args", {})))
        return render_template("index.html", orders=[], stats=None, no_modules=True)

    # «Сводная» как в каркасе: заказ (26120) раскрывается до частей (26120/03.1). Только части проектов в работе;
    # завершённые — в «Архиве проектов» (отдельная закладка, кому её дал IT)
    stats = project_stats()
    projects = [p for p in Project.query.order_by(Project.number).all() if not stats[p.id].completed]
    if current_user.role in (ROLE_TECH, ROLE_TECHHEAD):  # технолог видит в «Сводной» только свои проекты
        # (проекты, где неизвестно, кто загрузил, — старые данные — видят все технологи)
        projects = [p for p in projects if p.launched_by is None or p.launched_by_user(current_user)]
    from .itp import pm_sees

    projects = [p for p in projects if pm_sees(current_user, p)]  # РП — свои и ничьи
    return _summary_page(projects, stats, archive=False)


def _ws_block(p, module, fn):
    """Блок «Рабочего пространства» в карточке проекта (документы, риски) — только у кого есть модуль, иначе None."""
    if not can(current_user, module):
        return None
    from . import workspace

    return getattr(workspace, fn)(p)


def project_card(p, st) -> dict:
    """Данные карточки части проекта (общий вид: «Сводная», «Загрузка проекта»)."""
    from datetime import date

    from .blanks import blank_progress
    from .production import _otk_progress, _station_breakdown, assembly_progress

    asm = assembly_progress(p)
    deadline = p.work_order.deadline if p.work_order else None
    f = p.files[0] if p.files else None
    return {"project": p, "products": p.products, "pr": p.products[0] if p.products else None, "st": st,
            "launched": p.launch is not None, "brigade": [a.user for a in p.assignments], "deadline": deadline,
            "overdue": bool(deadline and deadline < date.today() and asm[0] < asm[1]),
            "blank": blank_progress(p), "stations": _station_breakdown(p), "asm": asm,
            "coop": [p.inspected_count, len(p.parts)], "otk": _otk_progress(p), "work": st.work,
            "vk_wait": bool(p.parts) and p.inspected_count < len(p.parts),
            # чертежи всех позиций и деталей ВК — поиск детали по номеру во всех заказах
            "drawings": " ".join(sorted({c.code.lower() for pr in p.products for c in pr.components}
                                        | {x.drawing_no.lower() for x in p.parts})),
            "uploaded_at": f.uploaded_at if f else p.created_at, "uploaded_by": f.uploaded_by if f else p.created_by}


def _summary_page(projects, stats, archive):
    total = Stats()
    for p in projects:
        total.add(stats[p.id])
    done_count = sum(1 for s in stats.values() if s.completed and not s.bom_archived)
    orders = {}
    for p in projects:
        orders.setdefault(p.number.split("/")[0], []).append(project_card(p, stats[p.id]))
    return render_template("index.html", groups=list(orders.items()), total=total, archive=archive,
                           done_count=done_count, parts_count=len(projects), no_modules=False,
                           q=request.args.get("q", ""), can_archive=can(current_user, "parch"),
                           is_tech=current_user.role == ROLE_TECH)


@bp.get("/start")
@module_required("proj")
def start_order():
    """«Загрузка проекта TRL» (главный технолог, запускает редко): на одной странице три сворачиваемых шага —
    загрузить проект в работу, сводная по проектам в работе, детали ВК по частям проектов."""
    stats = project_stats()
    projects = [p for p in Project.query.order_by(Project.number).all()
                if not stats[p.id].completed and (p.launched_by is None or p.launched_by_user(current_user))]  # свои
    cards = [project_card(p, stats[p.id]) for p in projects]
    vk = []
    for p in projects:
        if p.parts:
            st = {}
            for x in p.parts:
                st[x.stage] = st.get(x.stage, 0) + 1
            vk.append((p, st))
    return render_template("start_order.html", cards=cards, vk=vk,
                           can_load=current_user.role in (ROLE_TECH, ROLE_TECHHEAD),
                           show_sum=can(current_user, "sum"), show_vk=can(current_user, "coop"))


@bp.get("/archive")
@module_required("parch")
def project_archive():
    """«Архив проектов»: завершённые части проектов (все работы выполнены, кооперация проверена).
    Поиск по номеру, изделию, заказчику — чтобы найти похожий проект и посмотреть, как он шёл."""
    from .blanks import blank_progress
    from .production import _otk_progress, assembly_progress

    stats = project_stats()
    from .itp import pm_sees

    done = [p for p in Project.query.order_by(Project.number.desc()).all() if stats[p.id].completed
            and not stats[p.id].bom_archived  # предварительный BOM в архиве — не выполненный проект
            and pm_sees(current_user, p)]  # РП — свои и ничьи
    years = {}
    for p in done:  # папка = год, когда технолог загрузил проект
        years.setdefault(p.created_at.year, []).append(p)
    year = request.args.get("year", type=int)
    if year not in years:
        year = max(years) if years else None
    q = request.args.get("q", "").strip().lower()
    projects = years.get(year, [])
    if q:
        projects = [p for p in projects if q in p.number.lower()
                    or any(q in f"{pr.name} {pr.code} {pr.partner}".lower() for pr in p.products)]
    cards = []
    for p in projects:
        last = max((o.done_at for pr in p.products for c in pr.components for o in c.ops if o.done_at), default=None)
        cards.append({"project": p, "products": p.products, "brigade": [a.user for a in p.assignments],
                      "deadline": p.work_order.deadline if p.work_order else None,
                      "finished": p.closed.closed_at if p.closed else last, "closed_by_it": p.closed is not None,
                      "closed_note": p.closed.note if p.closed else "",
                      "shipped": p.shipment.shipped_on if p.shipment and p.shipment.shipped_on else None,
                      "itp": p.itp_link.itp if p.itp_link else None,
                      "blank": blank_progress(p), "asm": assembly_progress(p),
                      "coop": [p.inspected_count, len(p.parts)], "otk": _otk_progress(p)})
    from .itp import visible

    seen_itps = {i.id for i in visible(current_user)} if can(current_user, "itp") else set()
    return render_template("archive.html", cards=cards, years=sorted(years.items(), reverse=True), year=year,
                           q=request.args.get("q", ""), total=len(done), can_ws=can(current_user, "ws"),
                           can_prg=can(current_user, "prg"), seen_itps=seen_itps,
                           can_delete=can_delete_archived(current_user))


MASTER_CLOSED = "закрыто мастером"


def can_master_close(user) -> bool:
    """Закрыть отмеченные позиции (все их невыполненные работы) — мастер, руководитель производства, суперпользователь
    (25.11.2026, решение владельца: работы, которые не учли, — без захода под другим пользователем)."""
    from .pc import is_master

    return bool(user.is_super or is_master(user))


@bp.post("/projects/<int:project_id>/close-ops")
@login_required
def close_ops(project_id):
    """«Закрыть отмеченные»: у отмеченных позиций все невыполненные работы — выполнены (пометка «закрыто мастером: кто»);
    undo=1 — снять закрытое так."""
    from .timeutil import now_utc

    p = db.get_or_404(Project, project_id)
    if not can_master_close(current_user):
        abort(403)
    ids = {int(x) for x in request.form.getlist("cid") if x.isdigit()}
    back = url_for("main.project", project_id=p.id)
    comps = [c for pr in p.products for c in pr.components if c.id in ids]
    if not comps:
        flash("Отметьте позиции галочками.", "warning")
        return redirect(back)
    undo = request.form.get("undo") == "1"
    mark = f"{MASTER_CLOSED}: {current_user.display_name}"[:120]
    n = 0
    for c in comps:
        for o in c.ops:
            if undo:
                if o.done_at is not None and (o.fact_worker or "").startswith(MASTER_CLOSED):
                    o.done_at = o.done_by = o.qty_fact = None
                    o.fact_worker = ""
                    n += 1
            elif o.state != "d":
                plan = o.qty_plan if o.qty_plan is not None else (c.qty or 0)
                o.done_at, o.done_by, o.qty_fact, o.fact_worker = now_utc(), current_user, plan or None, mark
                n += 1
    db.session.commit()
    flash(f"{p.number}: " + (f"снято закрытое мастером — работ: {n}." if undo else
                             f"закрыто работ: {n} (позиций: {len(comps)}) — пометка «{MASTER_CLOSED}»."), "success")
    return redirect(back)


def can_delete_archived(user) -> bool:
    """Удалить из базы проект «в архиве» (25.11.2026, решение владельца) — суперпользователь и IT."""
    return bool(user.is_super or user.role == ROLE_IT)


@bp.post("/archive/<int:project_id>/delete")
@login_required
def archive_delete(project_id):
    """«Удалить из базы» архивный проект (отгружен / закрыт): нужно ввести номер проекта; восстановить нельзя (только из
    резервной копии)."""
    p = db.get_or_404(Project, project_id)
    if not can_delete_archived(current_user):
        abort(403)
    st = project_stats().get(p.id)
    if st is None or not st.completed:
        flash(f"{p.number}: удалить можно только проект в архиве (отгружен или закрыт).", "danger")
        return redirect(url_for("main.project_archive"))
    if (request.form.get("confirm") or "").strip() != p.number:
        flash(f"{p.number}: не удалено — номер проекта для подтверждения введён неверно.", "warning")
        return redirect(url_for("main.project_archive"))
    number = p.number
    delete_project_data(p)
    db.session.commit()
    flash(f"Проект {number} удалён из базы (восстановить можно только из резервной копии).", "success")
    return redirect(url_for("main.project_archive"))


@bp.get("/overview")
@module_required("pview")
def production_overview():
    """«Производство: обзор» (координатор производства / HR): загрузка участков и бригад, что запущено, где не хватает
    людей; ниже — карточки заказов в работе (только просмотр)."""
    from datetime import date

    from .blanks import OVERVIEW, blank_progress, launched_ids, station_totals
    from .models import ROLE_WELD
    from .production import _otk_progress, assembly_progress

    stats = project_stats()
    launched = launched_ids()
    active = [p for p in Project.query.order_by(Project.number).all() if p.products and not stats[p.id].completed]
    today = date.today()
    cards = []
    for p in active:
        asm = assembly_progress(p)
        deadline = p.work_order.deadline if p.work_order else None
        cards.append({"project": p, "products": p.products, "launched": p.id in launched,
                      "brigade": [a.user for a in p.assignments], "deadline": deadline,
                      "overdue": bool(deadline and deadline < today and asm[0] < asm[1]),
                      "blank": blank_progress(p), "asm": asm, "coop": [p.inspected_count, len(p.parts)],
                      "otk": _otk_progress(p)})
    live = [c for c in cards if c["launched"]]
    # загрузка участков: несделанные работы в запущенных частях проектов, из них «можно изготавливать» сейчас
    ids = [c["project"].id for c in live]
    stations = []
    for sid, title, codes in OVERVIEW:
        tot = station_totals(codes, ids) if ids else {}
        open_ = sum(s["total"] - s["done"] for s in tot.values())
        if tot:
            stations.append({"t": title, "open": open_, "ready": sum(s["ready"] for s in tot.values()),
                             "parts": sum(1 for s in tot.values() if s["done"] < s["total"])})
    # загрузка бригад: слесарь -> заказы в работе и несделанные сборки в них
    fitters = {u.id: {"user": u, "orders": 0, "open": 0} for u in User.query.filter_by(role=ROLE_WELD)}
    for c in cards:
        for u in c["brigade"]:
            if u.id in fitters:
                fitters[u.id]["orders"] += 1
                fitters[u.id]["open"] += c["asm"][1] - c["asm"][0]
    tiles = {"live": len(live), "waiting": len(cards) - len(live),
             "no_brigade": sum(1 for c in cards if not c["brigade"]), "overdue": sum(1 for c in cards if c["overdue"]),
             "blank_left": sum(c["blank"][1] - c["blank"][0] for c in live),
             "asm_left": sum(c["asm"][1] - c["asm"][0] for c in live)}
    # у кого есть «Заказы в работе», тому список карточек в обзоре не повторяем — только сводка и загрузка
    return render_template("overview.html", cards=cards, tiles=tiles, stations=stations,
                           show_cards=not can(current_user, "orders"),
                           fitters=sorted(fitters.values(), key=lambda f: (-f["open"], f["user"].display_name)),
                           max_station=max([s["open"] for s in stations] + [1]),
                           max_fitter=max([f["open"] for f in fitters.values()] + [1]))


def _check_operation_codes(project) -> None:
    """После загрузки: работы маршрута, которых нет в справочнике или без отдела — технологу сообщение, IT — письмо."""
    from .excel_import import QC_NORM

    catalog = {o.code: o for o in Operation.query.all()}
    unknown, no_dept = set(), set()
    for pr in project.products:
        for c in pr.components:
            for o in c.ops:
                if o.code in QC_NORM:
                    continue
                op = catalog.get(o.code)
                if op is None:
                    unknown.add(o.code_raw)
                elif not op.dept_codes:
                    no_dept.add(o.code_raw)
    if unknown or no_dept:
        flash("В маршрутах есть работы без отдела в справочнике: " + ", ".join(sorted(unknown | no_dept))
              + ". Пока их отмечает мастер («Дополнительные операции»); IT получил письмо и при необходимости назначит "
              "другой отдел в «Операциях и отделах» (или замените код на существующий).", "warning")
        _report(notifications.notify_unknown_ops(project, sorted(unknown), sorted(no_dept)))


# роли команды, которые назначают к проекту (из сотрудников отдела): ключ -> (название, отдел, право IT pcard.*)
TEAM_ROLES = {"pm": ("Руководитель проекта", ROLE_PM, "team_pm"), "svar": ("Инженер по сварке", "svar", "team_svar")}


def _team(project) -> list:
    """Команда части проекта: [{role, people: [{name, mid}], key, choices}] — mid: id назначения (можно снять),
    key/choices — роль назначается к проекту (choices — сотрудники отдела, ещё не назначенные)."""
    from .models import ROLE_BLANK, ROLE_LEAD

    pr = project.products[0] if project.products else None
    names = lambda xs: [{"name": n, "mid": None} for n in xs if n]  # noqa: E731
    # мастер = начальник «Заготовительного участка» (или, по-старому, сотрудник отдела без своего набора закладок)
    masters = [u.display_name for u in User.query.filter_by(role=ROLE_BLANK) if u.is_head or not u.restricted]
    leads = [u.display_name for u in User.query.filter_by(role=ROLE_LEAD)]
    team = [
        {"role": "Технолог", "people": names([pr.technologist_name] if pr else [])},
        {"role": "Конструктор", "people": names([pr.designer_name] if pr else [])},
        {"role": "Бригада", "people": names(a.user.display_name for a in project.assignments)},
        {"role": "Мастер заготовительного участка", "people": names(masters)},
        {"role": "Руководитель производства", "people": names(leads)},
    ]
    for key, (title, dept, right) in TEAM_ROLES.items():
        mine = [m for m in project.members if m.role_key == key]
        taken = {m.user_id for m in mine}
        can = can_edit("pcard", right)
        # руководитель проекта назначает себя сам (право IT pcard.team_self_pm), пока его нет в этой роли
        me = key == "pm" and current_user.role == dept and can_edit("pcard", "team_self_pm")
        team.append({"role": title, "key": key, "can": can, "self": me, "self_free": me and current_user.id not in taken,
                     "act": can or me,
                     "people": [{"name": m.user.display_name, "mid": m.id, "uid": m.user_id} for m in mine],
                     "choices": [u for u in User.query.filter_by(role=dept).order_by(User.full_name, User.username)
                                 if u.id not in taken] if can else []})
    return team


@bp.post("/projects/<int:project_id>/team")
@login_required
def project_team(project_id):
    """Назначить в команду проекта (руководитель проекта, инженер по сварке) или снять. Право на каждую роль — IT:
    «Шаблоны модулей → Страница проекта — блоки → Команда проекта — назначать …» («Изменяет»)."""
    from .models import ProjectMember

    p = db.get_or_404(Project, project_id)
    back = request.form.get("next")
    back = back if _is_safe_next(back) else url_for("main.project", project_id=p.id)
    drop = request.form.get("remove", type=int)
    if drop:
        m = db.get_or_404(ProjectMember, drop)
        own = m.role_key == "pm" and m.user_id == current_user.id and can_edit("pcard", "team_self_pm")
        if m.role_key not in TEAM_ROLES or not (own or can_edit("pcard", TEAM_ROLES[m.role_key][2])):
            abort(403)
        if m.project_id == p.id:
            name = m.user.display_name
            db.session.delete(m)
            db.session.commit()
            flash(f"{p.number}: {name} снят(а) из команды проекта.", "success")
        return redirect(back)
    key, uid = request.form.get("role_key", ""), request.form.get("user_id", type=int)
    if request.form.get("self") == "1":  # «＋ Назначить себя» — руководитель проекта (право IT pcard.team_self_pm)
        if key != "pm" or current_user.role != TEAM_ROLES["pm"][1] or not can_edit("pcard", "team_self_pm"):
            abort(403)
        uid = current_user.id
    elif key in TEAM_ROLES and not can_edit("pcard", TEAM_ROLES[key][2]):
        abort(403)
    if key not in TEAM_ROLES or not uid:
        flash("Выберите сотрудника.", "warning")
        return redirect(back)
    u = db.get_or_404(User, uid)
    if u.role != TEAM_ROLES[key][1]:
        abort(400)  # назначают только сотрудника соответствующего отдела
    if not ProjectMember.query.filter_by(project_id=p.id, role_key=key, user_id=u.id).first():
        db.session.add(ProjectMember(project=p, role_key=key, user=u, assigned_by=current_user))
        db.session.commit()
        flash(f"{p.number}: {TEAM_ROLES[key][0].lower()} — {u.display_name}.", "success")
    return redirect(back)


# Карточку проекта видят только те, у кого есть закладка, из которой на неё ведут ссылки (решение владельца:
# доступ регулирует IT; рабочему участка с одной ведомостью карточка не нужна)
CARD_MODULES = ("sum", "parch", "proj", "coop", "sup", "acc", "qc", "iss", "otkj", "launch", "orders", "pview",
                "plaunch", "heats")


@bp.get("/launched")
@module_required("plaunch")
def launched_projects():
    """«Проекты в производстве» (руководитель проекта): запущенные незавершённые части проектов коротко — изделие,
    заказчик, срок, ход (заготовка, сборки, проверка ОТК) — и свёрнутая «Команда» у каждой (назначить себя)."""
    from .itp import pm_sees

    stats = project_stats()
    items = []
    for p in Project.query.order_by(Project.number).all():
        if p.launch is not None and not stats[p.id].completed and pm_sees(current_user, p):  # РП — свои и ничьи
            r = project_card(p, stats[p.id])
            r["team"] = _team(p)
            r["mine"] = any(m.user_id == current_user.id for m in p.members)
            items.append(r)
    from .production import waiting_rows

    return render_template("launched.html", items=items, waiting=waiting_rows(current_user, "launch"))


# ---------------------------------------------------------------- кооперация: экраны по каркасу

def _part_state(part) -> str:
    """sheet — ведомость не отправлена, order — ждёт заказа, recv — ждёт приёмки, qc — ждёт контроля, done."""
    return part.stage


_FILTERS = {  # ключ -> (подпись, условие по детали и её главному шагу). Партии (24.11.2026): деталь может быть
    # сразу на нескольких шагах — часть ждёт контроля, остальное ещё не пришло
    "work": ("В работе", lambda p, s: s != "done"),
    "sheet": ("Ведомость не отправлена", lambda p, s: s == "sheet"),
    "ord": ("Ждут заказа", lambda p, s: bool(p.sheet) and (not p.order or p.qty_reorder_need > 0)),
    "ordd": ("Заказано", lambda p, s: bool(p.order)),
    "send": ("Ждут отправки на ВК", lambda p, s: bool(p.order) and p.dispatch is None),
    "recv": ("Ждут приёмки", lambda p, s: p.qty_to_receive > 0 and p.dispatch is not None),
    "rcvd": ("Принято", lambda p, s: p.qty_received > 0),
    "qc": ("Ждут контроля", lambda p, s: p.qty_wait_qc > 0),
    "done": ("Готово", lambda p, s: s == "done"),
    "all": ("Все", lambda p, s: True),
    "mine": ("Мои приёмки", lambda p, s: p.qty_wait_qc > 0),  # + приёмщик — я или не назначен (_coop_screen)
    "arch": ("Архив", lambda p, s: True),  # детали завершённых заказов (_coop_screen; срок показа — IT)
    # снабжение: заказано, ждёт прихода — без ожидаемой даты / дата прошла
    "nodate": ("Без даты прихода", lambda p, s: p.qty_to_receive > 0 and not p.expected),
    "late": ("Приход просрочен", lambda p, s: p.qty_to_receive > 0 and bool(p.expected)
             and p.expected < to_local(now_utc()).date().isoformat()),
}
_COUNT_FILTER = {"sheet": "sheet", "order": "ord", "send": "send", "recv": "recv", "qc": "qc", "done": "done"}  # шаг цепочки -> фильтр


def _part_filter(f, part, st) -> bool:
    return _FILTERS[f][1](part, st)
_SCREENS = {  # экран -> (заголовок, описание, фильтры, фильтр по умолчанию)
    "coop": ("Перечень деталей ВК", "Детали внешней кооперации по частям проектов: отправьте ведомость "
             "в снабжение — дальше заказ, приёмка и входной контроль идут сами.",
             ("work", "sheet", "ord", "send", "recv", "qc", "done", "all", "arch"), "work"),
    "sup": ("Заказ деталей ВК", "Отметьте «Заказано» по детали или сразу по всей части проекта — заказанные детали увидит склад.",
            ("ord", "send", "nodate", "late", "ordd", "all", "arch"), "ord"),
    "acc": ("Приёмка ВК по количеству", "Количественная приёмка деталей внешней кооперации, заказанных снабжением и отправленных мастером на ВК: "
            "сколько пришло (можно частями). Принятые уходят на контроль качества ОТК.",
            ("recv", "rcvd", "all", "arch"), "recv"),
    "qc": ("Контроль качества ВК", "Входной контроль качества деталей внешней кооперации после приёмки на складе "
           "(можно частями; брак — акт ОТК). Все проверки — в «Результатах контроля ВК». Детали своего производства — "
           "в «Журнале предъявления».",
           ("mine", "qc", "recv", "done", "all", "arch"), "mine"),
}


def _part_done_at(part):
    """Когда деталь ВК стала «готово»: отдана в бригаду, иначе прошла входной контроль."""
    return (part.issue.issued_at if part.issue is not None else None) or part.inspected_at


def _coop_screen(screen):
    title, descr, keys, default = _SCREENS[screen]
    f = request.args.get("f", default)
    if f not in keys:
        f = default
    project_id = request.args.get("project", type=int)
    q = Part.query.join(Project)
    if project_id:
        q = q.filter(Part.project_id == project_id)
    parts = [(x, _part_state(x)) for x in q.order_by(Project.number, Part.id).all()]
    if screen in ("sup", "acc", "qc"):  # снабжение, склад, ОТК — только изделия, выданные в производство (24.11.2026)
        parts = [(x, s) for x, s in parts if x.project.release is not None]
    from .workspace import done_since

    # детали завершённых заказов (архив) — только во вкладке «Архив»: N месяцев после завершения проекта (решение
    # владельца 24.11.2026; срок — IT); в действующих — «Готово» за N месяцев по дате детали, старше — только в базе
    from .qsp_migrate import archive_visible_ids, completed_project_ids

    closed, shown = completed_project_ids(), archive_visible_ids()
    edge = done_since()
    parts = [(x, s) for x, s in parts if x.project_id in closed or s != "done" or (_part_done_at(x) or edge) >= edge]
    def _scope(items):
        if screen == "sup":  # снабжение видит только то, по чему технолог отправил ведомость
            items = [(x, s) for x, s in items if s != "sheet"]
        if screen == "coop" and current_user.role in (ROLE_TECH, ROLE_TECHHEAD):
            # технолог видит детали ВК только своих проектов (как в «Сводной»; неизвестно, кто загрузил, — видят все)
            items = [(x, s) for x, s in items if x.project.launched_by is None or x.project.launched_by_user(current_user)]
        return items

    arch_parts = _scope([(x, s) for x, s in parts if x.project_id in closed and x.project_id in shown])
    active = _scope([(x, s) for x, s in parts if x.project_id not in closed])
    parts = arch_parts if f == "arch" else active
    n_arch = len(arch_parts)
    # этапы (Ведомость → … → Готово) — только детали в работе; архивные — в кнопке «Архив (N)» (25.11.2026)
    counts = {k: sum(1 for x, s in active if _part_filter(fk, x, s)) for k, fk in _COUNT_FILTER.items()}
    from .coop import part_receivers

    receivers = {x.id: part_receivers(x) for x, _ in parts} if screen == "qc" else {}
    rows = [(x, s) for x, s in parts if _part_filter(f, x, s)
            and (f != "mine" or not receivers.get(x.id) or current_user.id in receivers[x.id])]
    n_mine = sum(1 for x, s in parts if _part_filter("mine", x, s)
                 and (not receivers.get(x.id) or current_user.id in receivers[x.id])) if screen == "qc" else 0
    from .models import QcFile

    coop_files = {}
    if screen in ("qc", "coop"):
        for qf in QcFile.query.filter_by(kind="coop").all():
            coop_files.setdefault(qf.project_id, []).append(qf)
    n_nodate = sum(1 for x, s in parts if _part_filter("nodate", x, s))
    n_late = sum(1 for x, s in parts if _part_filter("late", x, s))
    # группы по частям проекта для кнопок «на всю часть»: технолог — «Ведомость отправлена», снабжение — «Заказано всё»
    groups = {}
    for x, s in parts:
        if s == "sheet" or (s == "order" and not x.order):
            groups.setdefault((s, x.project_id), [x.project, 0])[1] += 1
    sheet_groups = [(pr, n) for (s, _), (pr, n) in groups.items() if s == "sheet"]
    order_groups = [(pr, n) for (s, _), (pr, n) in groups.items() if s == "order"]
    cfields = custom_fields(screen)  # колонки, которые IT добавил в этот модуль (видимые отделу)
    return render_template(
        "coop.html", screen=screen, title=title, descr=descr, f=f, project_id=project_id,
        can_vk=screen == "coop" and can_attach_vk(None),
        filters={k: _FILTERS[k][0] for k in keys}, counts=counts, rows=rows,
        projects=Project.query.order_by(Project.number).all(),
        can_sheet=can_edit("coop", "sheet"), can_order=can_edit("sup", "ordered"),
        show_ordered=can_view("sup", "ordered"),
        can_receive=can_edit("acc", "received"), can_inspect=can_edit("qc", "inspected"),
        show_received=can_view("acc", "received"), show_inspected=can_view("qc", "inspected"),
        sheet_groups=sheet_groups, order_groups=order_groups,
        cfields=cfields, cvals=values_for(cfields, [x.id for x, _ in rows]), cmodule=screen,
        now_value=input_value(), n_nodate=n_nodate, n_late=n_late, today=to_local(now_utc()).date().isoformat(),
        is_tech=current_user.role in (ROLE_TECH, ROLE_TECHHEAD),
        receivers=receivers, n_mine=n_mine, coop_files=coop_files, checklist=_checklist(), n_arch=n_arch,
    )


def _checklist():
    from .models import PartCheckInfo

    return PartCheckInfo.CHECKLIST


@bp.get("/sup")
@module_required("sup")
def sup():
    return _coop_screen("sup")


@bp.get("/coop")
@module_required("coop")
def coop():
    return _coop_screen("coop")


@bp.get("/acc")
@module_required("acc")
def acc():
    return _coop_screen("acc")


@bp.get("/qc")
@module_required("qc")
def qc():
    return _coop_screen("qc")


@bp.post("/field/<int:field_id>/<int:entity_id>")
@login_required
def custom_value_save(field_id, entity_id):
    """Сохраняет значение колонки, которую добавил IT. Проверки: модуль доступен отделу, право «Изменяет»
    на эту колонку, строка существует; в «Сборке» слесарь правит только свои заказы."""
    f = db.get_or_404(CustomField, field_id)
    spec = TEMPLATE_MODULES.get(f.module)
    if spec is None or not can(current_user, f.module) or not can_edit(f.module, f.key):
        abort(403)
    entity = db.session.get(spec["entity"], entity_id) or abort(404)
    if f.module == "asm" and current_user.role == ROLE_WELD:
        project = entity.component.product.project
        if not Assignment.query.filter_by(project_id=project.id, user_id=current_user.id).first():
            abort(403)
    value, error = normalize(f, request.form.get("value"))
    if error:
        flash(error, "danger")
    else:
        cv = CustomValue.query.filter_by(field_id=f.id, entity_id=entity_id).first()
        if cv is None:
            cv = CustomValue(field_id=f.id, entity_id=entity_id)
            db.session.add(cv)
        cv.value, cv.updated_by = value, current_user
        db.session.commit()
    nxt = request.form.get("next")
    return redirect(nxt if _is_safe_next(nxt) else url_for("main.index"))


def _back(project):
    """После действия — назад на экран, откуда пришли (только внутренний адрес), иначе на проект."""
    nxt = request.form.get("next")
    return redirect(nxt if _is_safe_next(nxt) else url_for("main.project", project_id=project.id))


@bp.get("/projects")
@module_required("proj")
def projects():
    return _projects_page()


def _projects_page():
    """«Загрузка проектов»: форма загрузки Excel, ниже — незавершённые проекты (завершённые — по ссылке)."""
    stats = project_stats()
    show_done = request.args.get("done") == "1"
    items = [p for p in Project.query.order_by(Project.created_at.desc()).all()
             if stats[p.id].completed == show_done and not stats[p.id].bom_archived]
    mine = None
    if current_user.role in (ROLE_TECH, ROLE_TECHHEAD):  # технолог — только свои загрузки (как «Сводная», «Детали ВК»)
        mine = lambda p: p.launched_by is None or p.launched_by_user(current_user)  # noqa: E731
        items = [p for p in items if mine(p)]
    done_count = sum(1 for p in Project.query.all() if stats[p.id].completed and not stats[p.id].bom_archived
                     and (mine is None or mine(p)))
    return render_template("projects.html", cards=[project_card(p, stats[p.id]) for p in items], show_done=show_done,
                           done_count=done_count)


@bp.get("/go")
@login_required
def goto():
    """Полоса «Проект / Открыть» вверху страницы: выбранная часть проекта — её страница; «Все незавершённые» —
    «Сводная по проектам». Выгрузка в Excel — кнопкой на странице проекта."""
    project_id = request.args.get("project", type=int)
    if project_id and db.session.get(Project, project_id):
        return redirect(url_for("main.project", project_id=project_id))
    return redirect(url_for("main.index"))


@bp.get("/export")
@login_required
def export():
    """Выгрузка из базы в Excel. Одна часть проекта — в оформлении «Контроля производства»: завершённая —
    «Архив проекта», в работе — «Рабочий проект (не закончен)» (app/archive_xlsx.py). Без проекта — все
    незавершённые прежним многолистовым файлом."""
    from .archive_xlsx import archive_filename, build_archive

    project_id = request.args.get("project", type=int)
    if project_id:
        p = db.get_or_404(Project, project_id)
        completed = project_stats()[p.id].completed
        # архивный проект может выгрузить и тот, у кого есть «Архив проектов» (без «Сводной»)
        if not (can_export(current_user) or (completed and can(current_user, "parch"))):
            abort(403)
        return send_file(io.BytesIO(build_archive(p, completed)), as_attachment=True,
                         download_name=archive_filename(p, completed),
                         mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    if not can_export(current_user):
        abort(403)
    stats = project_stats()
    items = [p for p in Project.query.order_by(Project.number).all() if not stats[p.id].completed]
    name = f"APL_незавершённые_{now_utc():%Y-%m-%d}.xlsx"
    return send_file(io.BytesIO(build_workbook(items)), as_attachment=True, download_name=name,
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@bp.post("/projects/new")
@roles_required(ROLE_TECH, ROLE_TECHHEAD)
def project_new():
    number = request.form.get("number", "").strip()
    if not number or len(number) > 50:
        flash("Укажите номер проекта (до 50 символов).", "danger")
        return redirect(url_for("main.projects"))
    project = Project(number=number, created_by=current_user)
    db.session.add(project)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash(f"Проект №{number} уже существует.", "danger")
        return redirect(url_for("main.projects"))
    flash(f"Проект №{number} создан. Добавьте детали или загрузите Excel.", "success")
    return redirect(url_for("main.project", project_id=project.id))


@bp.post("/components/<int:component_id>/comment")
@module_required("sum")
def component_comment(component_id):
    """Комментарий к позиции изделия. Право — «Изменяет» колонку comments шаблона sum."""
    from .models import Component, ComponentComment

    if not can_edit("sum", "comments"):
        abort(403)
    c = db.get_or_404(Component, component_id)
    text = " ".join(request.form.get("text", "").split())[:1000]
    if text:
        db.session.add(ComponentComment(component=c, user=current_user, text=text))
        db.session.commit()
        flash(f"{c.code}: комментарий добавлен.", "success")
    nxt = request.form.get("next")
    return redirect(nxt if _is_safe_next(nxt) else url_for("main.project", project_id=c.product.project_id))


def _back_link(p, own=False):
    """«Откуда пришёл» — строка над проектом: основная закладка этого человека (решение владельца 22.11.2026:
    у главного технолога не «Сводная», а «Заказы в работе» / «Загрузка проекта TRL»)."""
    from .models import ROLE_TECHHEAD

    if current_user.role == ROLE_TECHHEAD:
        return ("Загрузка проекта TRL", url_for("main.start_order")) if own else ("Изделия в работе", url_for("prod.orders"))
    for module, label, endpoint in (("sum", "Сводная по изделиям", "main.index"), ("orders", "Изделия в работе", "prod.orders"),
                                    ("plaunch", "Изделия в производстве", "main.launched_projects"),
                                    ("launch", "Запуск в производство", "blk.launch"), ("pview", "Производство: обзор",
                                                                                         "main.production_overview"),
                                    ("coop", "Перечень деталей ВК", "main.coop"), ("otkj", "Журнал предъявления", "otk.journal"),
                                    ("parch", "Архив проектов", "main.project_archive")):
        if can(current_user, module):
            return label, url_for(endpoint)
    return "Назад", url_for("main.home")


def _mat_summary(p):
    """Итоги материалов части проекта — тем, кому они видны (materials.VIEW_ROLES)."""
    from .materials import can_view_materials, project_summary

    return project_summary(p) if can_view_materials(current_user) else None


def _itp_note(p):
    """Требования ITP заказа изделия — блок на странице изделия (рядом с «Требования NDT»)."""
    if p.itp_link is None:
        return None
    from .itp import counts, itp_data_for, not_needed

    i = p.itp_link.itp
    if not_needed(i):
        return {"itp": i, "off": True}
    c = counts(itp_data_for(p))
    return {"itp": i, "off": False, "c": c} if c["total"] else {"itp": i, "off": False, "c": None}


def can_relink(project=None) -> bool:
    """Исправить № заказа / дробь и привязку изделия к заказу: маркетинг, руководитель проекта, главный технолог."""
    from .models import ROLE_MARKETING, ROLE_PM

    return current_user.role in (ROLE_MARKETING, ROLE_PM, ROLE_TECHHEAD)


@bp.post("/projects/<int:project_id>/order-no")
@login_required
def project_order(project_id):
    """№ заказа + дробь изделия (и в запущенном изделии): номер изделия меняется, изделие привязывается к заказу с этим
    номером (или к шаблону заказа). Привязка — «вручную»."""
    from .itp import itp_for_upload, link_project
    from .models import Itp
    from .order import compose_number

    p = db.get_or_404(Project, project_id)
    if not can_relink(p):
        abort(403)
    order_no = " ".join((request.form.get("order_no") or "").split())
    frac = " ".join((request.form.get("frac") or "").split()).strip("/-. ")
    if not re.match(r"^[0-9A-Za-zА-Яа-я]{3,20}$", order_no) or len(frac) > 20:
        flash("Укажите № заказа (например 26120) и дробь (например 01).", "danger")
        return redirect(url_for("main.project", project_id=p.id))
    number = compose_number(order_no, frac)
    if number != p.number:
        if Project.query.filter_by(number=number).first():
            flash(f"Изделие {number} уже есть — выберите другую дробь.", "danger")
            return redirect(url_for("main.project", project_id=p.id))
        old, p.number = p.number, number
        from .models import ProjectRename
        from .workspace import rename_project_refs

        db.session.add(ProjectRename(old_number=old, project_id=p.id, by_id=current_user.id))
        n_refs = rename_project_refs(old, number)  # реестры «Документы», «Расчёты» — ссылки на новый номер
        flash(f"Номер изделия: {old} → {number}." + (f" Обновлены ссылки в реестрах: {n_refs}." if n_refs else "")
              + " Маршрутка со старым номером дозагрузится в это изделие.", "success")
    old_itp = p.itp_link.itp if p.itp_link else None
    found = Itp.query.filter_by(number=order_no).first()
    itp, how = (found, "chosen") if found is not None else itp_for_upload(order_no, "none", current_user)
    if old_itp is None or old_itp.id != itp.id:
        link_project(p, itp, current_user, "manual")
        db.session.flush()
        if old_itp is not None and old_itp.empty is not None and not old_itp.links:
            db.session.delete(old_itp)  # пустой шаблон заказа без изделий больше не нужен
        flash(f"{p.number}: привязано к заказу {itp.number}" + (" (создан шаблон заказа)." if how == "created" else "."),
              "success")
    db.session.commit()
    return redirect(url_for("main.project", project_id=p.id))


def _ndt_note(p):
    """Главное из карты NDT (загрузил конструктор / инженер по сварке) — для страницы проекта, как комментарий."""
    import json

    from .timeutil import fmt

    if not p.ndt_files:
        return None
    nf = p.ndt_files[0]
    meta = json.loads(nf.meta or "{}")
    items = [(k, meta[k]) for k in ("Коэфф. сварного шва", "Стандарты", "Уровень качества (WQL)") if meta.get(k)]
    if not items:
        return None
    return {"rows": items, "by": nf.uploaded_by.display_name if nf.uploaded_by else "",
            "at": fmt(nf.uploaded_at).split(" ")[0]}


@bp.get("/projects/<int:project_id>")
@login_required
def project(project_id):
    if not any(can(current_user, m) for m in CARD_MODULES):
        abort(403)
    from sqlalchemy.orm import selectinload

    # одной выборкой: изделия → позиции → работы (плавки, отметки) и журнал предъявления; раньше страница на 350 позиций
    # делала ~1700 запросов (на каждую позицию свои) и открывалась секундами (05.12.2026)
    p = (Project.query.options(selectinload(Project.products).selectinload(Product.components).options(
        selectinload(Component.ops).options(selectinload(ComponentOperation.record), selectinload(ComponentOperation.marks)),
        selectinload(Component.otk_entry).selectinload(OtkEntry.checks))).filter_by(id=project_id).first())
    if p is None:
        abort(404)
    role = current_user.role
    # Таблица изделия (вид «Маршрут по компонентам») — тем, кто видит «Сводную по проектам»;
    # колонки и право их менять — по «Шаблону модуля» sum (IT → «Шаблоны модулей»)
    # главный технолог: свой проект — вид технолога (вкладки, состав); чужой (из «Заказов в работе») — краткий вид,
    # как у руководителя производства, с «Проверкой ОТК»
    own = p.launched_by_user(current_user)
    # таблица состава: у кого «Сводная», и у кого IT разрешил менять её колонки (мастер: серийные номера,
    # сертификаты, примечание — даже без «Сводной» в меню)
    show_production = (can(current_user, "sum") or any(can_edit("sum", k) for k, _ in CARD_COLUMNS)) \
        and (role != ROLE_TECHHEAD or own)
    cols = [(k, label, can_edit("sum", k)) for k, label in CARD_COLUMNS if can_view("sum", k)] if show_production else []
    cfields = custom_fields("sum") if show_production else []
    comp_ids = [c.id for pr in p.products for c in pr.components]
    show_otk = show_production and can_view("otkj", "include")
    from .otk import can_plan as otk_can_plan
    from .otk import qsp_codes, sync_journal

    sync_journal()  # колонка «ОТК» и блок «Проверка ОТК» показывают актуальный состав журнала предъявления
    otk_entries = sorted((c.otk_entry for pr in p.products for c in pr.components if c.otk_entry),
                         key=lambda e: (not e.component.nr.isdigit(), int(e.component.nr) if e.component.nr.isdigit() else 0))
    from .blanks import blank_progress
    from .production import assembly_progress

    st = project_stats()[p.id]
    progress = [  # «Ход проекта» в шапке: [название, [сделано, всего], что считается]
        ("Заготовка", blank_progress(p), "деталей прошли заготовительный участок"),
        ("Сборка", assembly_progress(p), "сборок (СБО) готово"),
        ("Все работы", st.work, "работ маршрута выполнено"),
        ("Детали ВК", [p.inspected_count, len(p.parts)], "деталей кооперации прошли входной контроль"),
    ]
    from .production import _otk_progress, order_notes

    progress.append(("Проверка ОТК", _otk_progress(p), "позиций журнала предъявления: проверка пройдена"))
    return render_template(
        "project.html",
        can_master_close=can_master_close(current_user),
        project=p, stats=st, progress=progress, back=_back_link(p, own), can_comment=can_edit("sum", "comments"), can_parch=can(current_user, "parch"),
        ndt_note=_ndt_note(p), itp_note=_itp_note(p), can_relink=can_relink(p), mat=_mat_summary(p),
        # «Документы проекта» (модуль «Документы» рабочего пространства) и отчёт заказчику (Excel) — у кого есть модули
        proj_docs=_ws_block(p, "wsdocs", "project_documents"), proj_risks=_ws_block(p, "wsrisk", "project_risks"),
        light=_ws_block(p, "ws", "project_light"), ship_pack=_ws_block(p, "wsdocs", "ship_pack"),
        can_report=can(current_user, "ws"), can_xls=can_export(current_user),
        brief_vk=can_view("pcard", "b_vk"),  # блоки страницы проекта — права IT («Шаблоны модулей → Страница проекта»)
        show_comments=can_view("sum", "comments"), otk_entries=otk_entries, can_plan=otk_can_plan(current_user, p),
        qsp_kinds=list(qsp_codes()),
        can_include=can_edit("otkj", "include"),
        otk_candidates=[c for pr in p.products for c in pr.components_sorted if c.otk_entry is None and c.ops]
        if can_edit("otkj", "include") else [],
        notes=order_notes(p) if can(current_user, "orders") else [],
        team=_team(p),
        can_sheet=can_edit("coop", "sheet") and (role != ROLE_TECHHEAD or own),  # главный технолог — в своих проектах
        can_order=can_edit("sup", "ordered"),
        can_receive=can_edit("acc", "received"),
        can_inspect=can_edit("qc", "inspected"),
        can_issue=can_edit("iss", "issued"), show_issued=can_view("iss", "issued"),
        # технолог, у которого есть «Загрузка проекта» (у руководителя техотдела со «своими закладками» её может не быть —
        # тогда краткий вид, без вкладок технолога)
        is_tech=(role == ROLE_TECH or (role == ROLE_TECHHEAD and own)) and can(current_user, "proj"),
        show_production=show_production, cols=cols, can_edit_card=any(e for _, _, e in cols),
        cfields=cfields, cvals=values_for(cfields, comp_ids),
        show_otk=show_otk, can_otk=show_otk and can_edit("otkj", "include"),
        catalog={o.code: o for o in Operation.query.all()},          # название и отдел работы из справочника
        dept_names={d.code: d.name for d in Department.query.all()},
        now_value=input_value(),
        designers=designers() if role in (ROLE_TECH, ROLE_TECHHEAD) else [],  # главный технолог — в своих проектах
        release_blockers=len(release_blockers(p)),
        heats=heat_status(p), can_heats=_can_heats(p),
        heat_list=heat_rows(p) if _can_heats(p) else [],
        can_certs=can(current_user, "heats") and heat_may_sign(current_user),
    )


@bp.get("/projects/<int:project_id>/heats-certs.xlsx")
@login_required
def heats_certs_xlsx(project_id):
    """Плавки и сертификаты части проекта в Excel — в любой момент (даже если плавки внесены не у всех)."""
    from openpyxl import Workbook

    p = db.get_or_404(Project, project_id)
    if not any(can(current_user, m) for m in CARD_MODULES) or not _can_heats(p):
        abort(403)
    wb = Workbook()
    ws = wb.active
    ws.title = "Плавки и сертификаты"
    ws.append(["Изделие", "Nr ком.", "Позиция", "Наименование", "Материал", "Работа", "Номер плавки", "№ сертификата", "Сертификат 3.1 (файл)"])
    for r in heat_rows(p, ocr=True, budget=40):
        ws.append([r["product"], r["nr"], r["code"], r["name"], r["material"], r["work"], r["heat"], ", ".join(r["cert_nos"]),
                   r["cert_names"] or ("нет сертификата" if r["heat"] else "")])
    for col, w in zip("ABCDEFGHI", (14, 9, 18, 18, 38, 12, 20, 22, 46)):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    return send_file(io.BytesIO(buf.getvalue()), as_attachment=True,
                     download_name=f"{p.number.replace('/', '.')} Плавки и сертификаты.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


def _can_heats(project) -> bool:
    """Выгрузить маршрутку с плавками: у кого есть выгрузка Excel, технолог, руководитель проекта, закладка «Плавки»
    (инспектор качества)."""
    return can_export(current_user) or current_user.role in (ROLE_TECH, ROLE_TECHHEAD, ROLE_PM) \
        or can(current_user, "heats")


@bp.get("/projects/<int:project_id>/route-heats")
@login_required
def route_heats(project_id):
    """«Выгрузить маршрутку с плавками» — в любой момент (с 03.12.2026; раньше — только когда плавки заполнены у всех)."""
    from .archive_xlsx import build_route_heats

    p = db.get_or_404(Project, project_id)
    if not any(can(current_user, m) for m in CARD_MODULES) or not _can_heats(p):
        abort(403)
    # 03.12.2026 (владелец): выгрузка доступна всегда; где плавка ещё не внесена — колонка пустая
    return send_file(io.BytesIO(build_route_heats(p)), as_attachment=True,
                     download_name=f"{p.number.replace('/', '.')} Маршрутка с плавками.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


def designers() -> list:
    """Работники конструкторского отдела — для выбора конструктора изделия; в конце — руководитель технологического
    отдела (25.11.2026, решение владельца: чертежи без проработки конструктора — «конструктор» он сам)."""
    return (User.query.filter_by(role=ROLE_DESIGN).order_by(User.full_name, User.username).all()
            + User.query.filter_by(role=ROLE_TECHHEAD).order_by(User.full_name, User.username).all())


def set_designer(product, raw_id) -> bool:
    """Назначает конструктора изделию. Пустое значение — снять выбор. False — если работник не из конструкторов."""
    raw_id = (raw_id or "").strip()
    if not raw_id:
        product.designer_link = None
        return True
    user = db.session.get(User, int(raw_id)) if raw_id.isdigit() else None
    if user is None or user.role not in (ROLE_DESIGN, ROLE_TECHHEAD):
        return False
    if product.designer_link is None:
        product.designer_link = ProductDesigner(user=user, set_by=current_user)
    else:
        product.designer_link.user, product.designer_link.set_by = user, current_user
    return True


@bp.post("/products/<int:product_id>/designer")
@roles_required(ROLE_TECH, ROLE_TECHHEAD)
def product_designer(product_id):
    product = db.get_or_404(Product, product_id)
    if not set_designer(product, request.form.get("designer_id")):
        flash("Выберите работника конструкторского отдела.", "danger")
    else:
        db.session.commit()
        name = product.designer.display_name if product.designer else "не выбран"
        flash(f"Изделие «{product.name or product.code}»: конструктор — {name}.", "success")
    return redirect(url_for("main.project", project_id=product.project_id, _anchor=f"pr-{product.id}"))


@bp.post("/products/<int:product_id>/components")
@login_required
def components_save(product_id):
    """«Режим правки» таблицы изделия: сохраняются только колонки, на которые у отдела право «Изменяет».
    Поля формы: c-<id позиции>-<колонка>; отправляются только изменённые ячейки. Доступ — у кого «Сводная» или право
    «Изменяет» хоть на одну колонку таблицы (мастер — без «Сводной» в меню)."""
    if not (can(current_user, "sum") or any(can_edit("sum", k) for k, _ in CARD_COLUMNS)):
        abort(403)
    pr = db.get_or_404(Product, product_id)
    comps = {c.id: c for c in pr.components}
    changed, denied, errors = 0, set(), []
    from .production_store import edit_ops

    kept_warn, ops_new = [], False
    for name, raw in request.form.items():
        if not name.startswith("c-"):
            continue
        _, cid, key = name.split("-", 2)
        comp = comps.get(int(cid)) if cid.isdigit() else None
        if comp is not None and key == "ops":  # работы позиции — правит технолог (23.11.2026)
            if current_user.role not in (ROLE_TECH, ROLE_TECHHEAD):
                abort(403)
            res = edit_ops(comp, raw, current_user.display_name)
            changed += res["changed"]
            ops_new = ops_new or bool(res["added"])
            if res["kept_done"]:
                kept_warn.append(f"{comp.code}: {', '.join(res['kept_done'])}")
            continue
        if comp is None or key in CARD_READONLY or key not in dict(CARD_COLUMNS):
            abort(400)
        if not can_edit("sum", key):
            denied.add(dict(CARD_COLUMNS)[key])
            continue
        raw = raw.strip()
        if key in CARD_NUMBERS:
            try:
                value = float(raw.replace(",", ".").replace(" ", "")) if raw else None
            except ValueError:
                errors.append(f"{comp.code}: «{dict(CARD_COLUMNS)[key]}» — нужно число")
                continue
        else:
            value = raw[:300]
        if getattr(comp, key) != value:
            setattr(comp, key, value)
            changed += 1
    if denied:
        db.session.rollback()
        abort(403)
    db.session.commit()
    if ops_new:
        _check_operation_codes(pr.project)  # новые коды работ — проверка справочника, как при загрузке
    if kept_warn:
        flash("Выполненные / отмеченные работы не удалены (их отметки сохранены): " + "; ".join(kept_warn), "warning")
    for e in errors:
        flash(e, "danger")
    flash(f"Таблица изделия «{pr.name or pr.code}»: сохранено изменений — {changed}.", "success")
    return redirect(url_for("main.project", project_id=pr.project_id, _anchor=f"pr-{pr.id}"))


def release_blockers(project) -> list:
    """Почему нельзя «Чертежи выданы в производство»: у BOM — позиции без единой работы (их назначает технолог)."""
    if project.bom is None:
        return []
    return [c for pr in project.products for c in pr.components if not c.ops]


def release_problems(project) -> list:
    """Что ещё мешает «Чертежи выданы в производство» (25.11.2026): изделие ждёт «Добавить в заказ» или отклонено;
    BOM без «Сделано»; у шаблона заказа («заказа нет») не заполнены обязательные поля."""
    from .order_add import blocked, missing_order_fields

    out = []
    b = blocked(project)
    if b:
        out.append(b)
    if project.bom is not None and project.bom_done is None:
        out.append("по BOM не нажато «Сделано» (технолог проставляет работы и нажимает «Сделано»)")
    itp = project.itp_link.itp if project.itp_link is not None else None
    miss = missing_order_fields(itp)
    if miss:
        out.append(f"у заказа {itp.number} не заполнено: " + ", ".join(miss) + " (руководитель ТО или маркетинг)")
    return out


def can_release(project) -> bool:
    """Запускает технолог / главный технолог; у BOM — и назначенный технолог."""
    if current_user.role in (ROLE_TECH, ROLE_TECHHEAD) or current_user.is_super:
        return True
    return False


@bp.post("/projects/<int:project_id>/release")
@login_required
def project_release(project_id):
    """Технолог: «Чертежи выданы в производство» — часть проекта видят мастер и руководитель производства, письма по ITP.
    «Снять с производства» (undo=1) — пока мастер не нажал «Отправить в производство» (решение владельца 23.11.2026)."""
    from .models import ProjectRelease

    p = db.get_or_404(Project, project_id)
    if not can_release(p):
        abort(403)
    nxt = request.form.get("next")
    back = nxt if _is_safe_next(nxt) else url_for("main.project", project_id=p.id)
    if request.form.get("undo") == "1":
        if p.launch is not None:
            flash(f"{p.number}: мастер уже отправил в производство — снять нельзя (сначала мастер отменяет запуск).",
                  "warning")
        elif p.release is not None:
            db.session.delete(p.release)
            db.session.commit()
            flash(f"{p.number}: снято с производства — мастер и руководитель производства больше не видят проект.",
                  "success")
        return redirect(back)
    if p.release is not None:
        flash(f"{p.number}: чертежи уже выданы в производство — повторно нажимать не нужно.", "warning")
        return redirect(back)
    if p.bom is not None and p.itp_link is None:
        flash(f"{p.number}: сначала привяжите BOM к заказу (кнопка «Привязать к заказу» на странице BOM).", "danger")
        return redirect(back)
    missing = release_blockers(p)
    if missing:
        flash(f"{p.number}: у {len(missing)} позиций нет ни одной работы — сначала проставьте работы.", "danger")
        return redirect(back)
    problems = release_problems(p)
    if problems:
        flash(f"{p.number}: в производство выдать нельзя — " + "; ".join(problems) + ".", "danger")
        return redirect(back)
    p.release = ProjectRelease(by=current_user)
    # детали ВК (решение владельца 24.11.2026): ведомость уходит в снабжение вместе с выдачей в производство —
    # до этого снабжение, склад, ОТК и мастер деталей ВК не видят
    new_sheet = [x for x in p.parts if not x.sheet]
    for part in new_sheet:
        part.sheet = PartSheet(sent_by=current_user)
    db.session.commit()
    if new_sheet:
        flash(f"Ведомость деталей ВК ({len(new_sheet)} дет.) отправлена в снабжение.", "info")
        _report(notifications.notify_sheet_sent(p, new_sheet))
    msg = f"{p.number}: чертежи выданы в производство — мастер и руководитель производства видят проект."
    if p.itp_link is not None:
        from .itp import notify_route_loaded

        mails = notify_route_loaded(p, current_user)
        bad = [m for m in mails if m.status != "sent"]
        msg += " Письма о новом проекте отправлены." if mails and not bad else ""
        for m in bad:
            flash(f"Письмо «{m.subject}» не отправлено ({m.to_addr or 'адрес не задан'}).", "warning")
    flash(msg, "success")
    return redirect(back)


@bp.post("/projects/<int:project_id>/delete")
@roles_required(ROLE_TECH)
def project_delete(project_id):
    p = db.get_or_404(Project, project_id)
    number = p.number
    delete_project_data(p)
    db.session.commit()
    flash(f"Проект №{number} удалён.", "success")
    return redirect(url_for("main.projects"))


def delete_project_data(p) -> None:
    """Удалить часть проекта со всем (файлы, значения колонок IT, каскад в базе); коммит — у вызывающего.
    Используют: «Удалить проект» (технолог), «Удалить» BOM (загрузивший / руководитель проекта, 25.11.2026)."""
    remove_project_files(p)  # исходные Excel из instance/uploads
    from .ndt import remove_ndt_files

    remove_ndt_files(p)  # файлы NDT
    from .wps import remove_wps_files

    remove_wps_files(p)  # журналы WPS
    from .materials import remove_material_files

    remove_material_files(p)  # файлы «Итогов по материалам»
    for vf in list(p.vk_files):  # PDF к ведомости ВК (25.11.2026); строки удалит каскад
        path = os.path.join(_vk_dir(), vf.stored_name)
        if os.path.exists(path):
            os.remove(path)
    # значения колонок IT у строк этого проекта (проект, его детали кооперации, его операции)
    drop_values("orders", [p.id])
    drop_values("launch", [p.id])
    for module in ("acc", "qc", "coop", "sup", "iss"):
        drop_values(module, [x.id for x in p.parts])
    drop_values("sum", [c.id for pr in p.products for c in pr.components])
    drop_values("otkj", [c.otk_entry.id for pr in p.products for c in pr.components if c.otk_entry])
    op_ids = [o.id for pr in p.products for c in pr.components for o in c.ops]
    from .models import STATION_LIST

    for module in ("asm", "laser", "extra", *(sid for sid, _ in STATION_LIST)):  # строки — операции позиций
        drop_values(module, op_ids)
    db.session.delete(p)  # детали, изделия, позиции, операции и журнал писем удаляются каскадом


# ---------------------------------------------------------------- исходные файлы проекта

PRODUCTION_VIEW_ROLES = (ROLE_TECH, ROLE_PM)


def secure_name(name: str) -> str:
    """Имя для показа и скачивания: без пути и служебных символов (кириллица сохраняется)."""
    base = os.path.basename((name or "").replace("\\", "/"))
    return re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", base).strip(" .") or "file.xlsx"


@bp.get("/files/<int:file_id>/<any(open, download):how>")
@roles_required(*PRODUCTION_VIEW_ROLES)
def project_file(file_id, how):
    pf = db.get_or_404(ProjectFile, file_id)
    path = stored_path(pf)
    if not os.path.exists(path):
        abort(404)
    is_pdf = pf.stored_name.lower().endswith(".pdf")
    return send_file(path, as_attachment=how == "download", download_name=pf.original_name,
                     mimetype="application/pdf" if is_pdf else
                     "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ---------------------------------------------------------------- детали (технолог)

@bp.post("/projects/<int:project_id>/parts/add")
@roles_required(ROLE_TECH, ROLE_TECHHEAD)
def part_add(project_id):
    from .coop import mat_key
    from .models import PartExclude

    p = db.get_or_404(Project, project_id)
    drawing = request.form.get("drawing_no", "").strip()
    material = mat_key(request.form.get("material", ""))[:200]
    try:
        qty = float(request.form.get("qty_plan", "").replace(",", "."))
    except ValueError:
        qty = -1
    if not drawing or len(drawing) > 100 or qty <= 0:
        flash("Укажите номер чертежа и количество больше нуля.", "danger")
        return redirect(url_for("main.project", project_id=p.id))
    part = Part(project=p, drawing_no=drawing, material=material, qty_plan=qty)
    db.session.add(part)
    PartExclude.query.filter_by(project_id=p.id, drawing_no=drawing, material=material).delete()  # снова в списке
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash(f"Деталь {part.label} уже есть в проекте.", "danger")
        return redirect(url_for("main.project", project_id=p.id))
    flash(f"Деталь {part.label} добавлена.", "success")
    _report(notifications.notify_parts_added(p, [part]))
    _report(notifications.evaluate(p))
    return redirect(url_for("main.project", project_id=p.id))


@bp.post("/parts/<int:part_id>/delete")
@roles_required(ROLE_TECH, ROLE_TECHHEAD)
def part_delete(part_id):
    """Технолог убирает деталь из списка ВК («проверять не надо», решение владельца 24.11.2026). Запоминается
    (part_exclude): повторная загрузка маршрутки её не вернёт; кнопка «Вернуть» — на странице проекта. Нельзя, если
    снабжение уже заказало деталь или склад что-то принял."""
    from .coop import exclude_part

    part = db.get_or_404(Part, part_id)
    p = part.project
    label = part.label
    if part.order is not None or part.receipts:
        flash(f"Деталь {label} уже заказана снабжением — убрать её из списка ВК нельзя.", "danger")
        return _back(p)
    exclude_part(part, current_user)
    db.session.commit()
    flash(f"Деталь {label} убрана из списка ВК (проверять не надо). Повторная загрузка маршрутки её не вернёт; "
          "вернуть — кнопкой «Вернуть» в списке убранных.", "success")
    db.session.refresh(p)
    _report(notifications.evaluate(p))  # оставшиеся детали могли замкнуть этап
    return _back(p)


@bp.post("/parts/excluded/<int:exclude_id>/restore")
@roles_required(ROLE_TECH, ROLE_TECHHEAD)
def part_restore(exclude_id):
    """«Вернуть» убранную технологом деталь в список ВК (если ведомость уже ушла — вместе с ней в снабжение)."""
    from .coop import restore_part
    from .models import PartExclude

    x = db.get_or_404(PartExclude, exclude_id)
    p = x.project
    part = restore_part(x)
    sent = []
    if p.release is not None:  # чертежи уже выданы — ведомость по детали уходит сразу
        part.sheet = PartSheet(sent_by=current_user)
        sent = [part]
    db.session.commit()
    flash(f"Деталь {part.label} снова в списке ВК.", "success")
    if sent:
        _report(notifications.notify_parts_added(p, sent))
        _report(notifications.notify_sheet_sent(p, sent))
    return _back(p)


# ---------------------------------------------------------------- PDF к ведомости деталей ВК (технолог, 25.11.2026)

VK_FILE_MODULES = ("coop", "sup", "acc", "qc", "qcres", "iss")  # кто видит цепочку ВК — тот открывает её файлы


def can_attach_vk(project) -> bool:
    """Прикрепить / убрать PDF ведомости ВК: технолог (право «Ведомость» модуля coop) или главный технолог."""
    return current_user.role in (ROLE_TECH, ROLE_TECHHEAD) or can_edit("coop", "sheet")


def _vk_dir() -> str:
    from .production_store import uploads_dir

    return uploads_dir("vk")


@bp.post("/projects/<int:project_id>/vk-files")
@login_required
def vk_file_add(project_id):
    """Технолог прикрепляет PDF ко всей ведомости ВК части проекта (part_id пусто) или к одной детали."""
    from .models import VkFile

    p = db.get_or_404(Project, project_id)
    if not can_attach_vk(p):
        abort(403)
    part_id = request.form.get("part_id", type=int)
    part = db.session.get(Part, part_id) if part_id else None
    if part_id and (part is None or part.project_id != p.id):
        abort(404)
    files = [f for f in request.files.getlist("file") if f and f.filename]
    if not files:
        flash("Выберите PDF-файл.", "warning")
        return _back(p)
    for f in files:
        head = f.stream.read(5)
        f.stream.seek(0)
        if not f.filename.lower().endswith(".pdf") or head != b"%PDF-":
            flash(f"«{f.filename}»: принимается только PDF.", "danger")
            return _back(p)
    for f in files:
        stored = uuid.uuid4().hex + ".pdf"
        f.save(os.path.join(_vk_dir(), stored))
        db.session.add(VkFile(project=p, part=part, original_name=secure_name(f.filename)[:255], stored_name=stored,
                              uploaded_by=current_user._get_current_object()))
    db.session.commit()
    flash(f"{p.number}: PDF прикреплён {'к детали ' + part.label if part else 'к ведомости ВК'} ({len(files)}) — "
          "его видят снабжение, склад и ОТК.", "success")
    return _back(p)


@bp.get("/vk-files/<int:file_id>")
@login_required
def vk_file_open(file_id):
    from .models import VkFile

    vf = db.get_or_404(VkFile, file_id)
    if not (can_attach_vk(vf.project) or any(can(current_user, m) for m in VK_FILE_MODULES)
            or current_user.role in (ROLE_PM, ROLE_IT)):
        abort(403)
    path = os.path.join(_vk_dir(), vf.stored_name)
    if not os.path.exists(path):
        abort(404)
    return send_file(path, mimetype="application/pdf", download_name=vf.original_name)


@bp.post("/vk-files/<int:file_id>/delete")
@login_required
def vk_file_delete(file_id):
    from .models import VkFile

    vf = db.get_or_404(VkFile, file_id)
    p = vf.project
    if not can_attach_vk(p):
        abort(403)
    path = os.path.join(_vk_dir(), vf.stored_name)
    db.session.delete(vf)
    db.session.commit()
    if os.path.exists(path):
        os.remove(path)
    flash(f"{p.number}: файл «{vf.original_name}» убран.", "success")
    return _back(p)


# ---------------------------------------------------------------- заказ (снабженец)

def _parse_date(raw):
    """Ожидаемая дата прихода из <input type=date>: '' или гггг-мм-дд; None — ошибка (сообщение показано)."""
    raw = (raw or "").strip()
    if not raw:
        return ""
    try:
        from datetime import date

        return date.fromisoformat(raw).isoformat()
    except ValueError:
        flash("Некорректная ожидаемая дата.", "danger")
        return None


@bp.post("/projects/<int:project_id>/sheet")
@field_required("coop", "sheet")
def sheet(project_id):
    """Технолог: «Ведомость отправлена в снабжение» — сразу на все детали части проекта, по которым её ещё нет."""
    from .models import ROLE_TECHHEAD

    p = db.get_or_404(Project, project_id)
    if current_user.role == ROLE_TECHHEAD and not p.launched_by_user(current_user):
        abort(403)  # главный технолог — только в своих проектах
    if p.release is None:  # решение владельца 24.11.2026: ведомость — вместе с «Чертежи выданы в производство»
        flash(f"Проект №{p.number}: ведомость деталей ВК уходит в снабжение сама, когда вы нажмёте «Чертежи выданы в "
              "производство».", "warning")
        return _back(p)
    done = [x for x in p.parts if not x.sheet]
    if not done:
        flash(f"По проекту №{p.number} ведомость уже отправлена.", "warning")
        return _back(p)
    for part in done:
        part.sheet = PartSheet(sent_by=current_user)
    db.session.commit()
    flash(f"Проект №{p.number}: ведомость отправлена в снабжение ({len(done)} дет.).", "success")
    _report(notifications.notify_sheet_sent(p, done))
    return _back(p)


@bp.post("/projects/<int:project_id>/order")
@field_required("sup", "ordered")
def order(project_id):
    """Снабжение: «Заказано» по отмеченным деталям или (all=1) по всей части проекта."""
    p = db.get_or_404(Project, project_id)
    if p.release is None:  # детали ВК — только после «Чертежи выданы в производство» (24.11.2026)
        flash(f"Проект №{p.number}: ещё не выдан в производство — детали ВК пока не в работе.", "warning")
        return _back(p)
    whole = request.form.get("all") == "1"
    ids = {x.id for x in p.parts} if whole else set(request.form.getlist("part_ids", type=int))
    if not ids:
        flash("Отметьте хотя бы одну деталь.", "warning")
        return _back(p)
    when = _parse_when(request.form.get("at"))
    expected = _parse_date(request.form.get("expected"))
    if when is None or expected is None:
        return _back(p)
    done, no_sheet = [], []  # дата прихода необязательна — снабжение может её не знать (решение владельца 24.11.2026)
    for x in p.parts:
        if x.id not in ids or x.order:
            continue
        if not x.sheet:  # правило проверяется на сервере: сначала ведомость от технолога
            if not whole:
                no_sheet.append(x.drawing_no)
            continue
        x.order = PartOrder(ordered_at=when, ordered_by=current_user, expected=expected)
        done.append(x)
    db.session.commit()
    if no_sheet:
        flash("Технолог ещё не отправил ведомость, заказать нельзя: " + ", ".join(no_sheet), "danger")
    if done:
        left = len(p.parts) - p.ordered_count
        flash(f"Заказано деталей: {len(done)} — мастер получил письмо: отправить детали на ВК."
              + (f" Ещё не заказано по проекту: {left}." if left else " Все детали проекта заказаны."), "success")
        _report(notifications.evaluate(p))
    elif whole:
        flash("Нет деталей, ожидающих заказа.", "warning")
    return _back(p)


@bp.post("/parts/<int:part_id>/expected")
@field_required("sup", "ordered")
def part_expected(part_id):
    """Снабжение: ожидаемая дата прихода заказанной детали ВК (пусто — снять). Сохраняется сразу при выборе даты."""
    part = db.get_or_404(Part, part_id)
    exp = _parse_date(request.form.get("expected"))
    if exp is None:
        return _back(part.project)
    if part.order is None:
        flash(f"{part.label}: деталь ещё не заказана.", "warning")
    else:
        reorders = [c.reorder for c in part.checks if c.reorder is not None]
        (reorders[-1] if reorders else part.order).expected = exp  # дата последнего заказа (повторного — после брака)
        db.session.commit()
        flash(f"{part.label}: ожидаемая дата прихода — {part.expected_text or 'снята'}.", "success")
    return _back(part.project)


@bp.post("/parts/<int:part_id>/reorder")
@field_required("sup", "ordered")
def part_reorder(part_id):
    """Снабжение: «Заказано повторно» — замена брака ОТК (с датой прихода). Пока не нажато, склад замену не принимает.
    Кладовщику — письмо."""
    from .coop import add_reorders

    part = db.get_or_404(Part, part_id)
    p = part.project
    expected = _parse_date(request.form.get("expected"))
    if expected is None:  # дата прихода замены необязательна
        return _back(p)
    if not part.fails_to_reorder:
        flash(f"{part.label}: брака, ожидающего повторного заказа, нет.", "warning")
        return _back(p)
    qty = part.qty_reorder_need
    reorders = add_reorders(part, now_utc(), current_user, expected)
    db.session.commit()
    flash(f"{part.label}: замена заказана ({qty:g} шт), склад получил письмо.", "success")
    _report(notifications.notify_reorder(p, reorders))
    return _back(p)


@bp.post("/parts/<int:part_id>/unorder")
@field_required("sup", "ordered")
def unorder(part_id):
    part = db.get_or_404(Part, part_id)
    if part.receipts or part.received_at:
        flash("Деталь уже принята складом — отменить заказ нельзя.", "danger")
    elif part.dispatch is not None:
        flash("Мастер уже отправил деталь на ВК — сначала он снимает отметку «Отправлено на ВК».", "danger")
    else:
        part.order = None
        db.session.commit()
        flash(f"Отметка «Заказано» снята: {part.drawing_no}.", "success")
    return redirect(url_for("main.project", project_id=part.project_id))


# ---------------------------------------------------------------- приёмка (кладовщик)

@bp.post("/projects/<int:project_id>/receive")
@field_required("acc", "received")
def receive(project_id):
    """Склад: «Принято» по отмеченным деталям. Количество — поле qty_<id> (пусто — всё, что осталось принять);
    можно частями: каждая приёмка — своя дата, ОТК получает письмо (в т.ч. «принята только часть»)."""
    from .coop import add_receipt, parse_qty

    p = db.get_or_404(Project, project_id)
    if p.release is None:  # детали ВК — только после «Чертежи выданы в производство» (24.11.2026)
        flash(f"Проект №{p.number}: ещё не выдан в производство — детали ВК пока не в работе.", "warning")
        return _back(p)

    ids = set(request.form.getlist("part_ids", type=int))
    if not ids:
        flash("Отметьте хотя бы одну деталь.", "warning")
        return _back(p)
    # дата приёмки обязательна (решение владельца 24.11.2026 — по ней видно партии): без поля — момент нажатия кнопки
    raw_at = request.form.get("at")
    when = _parse_when(raw_at) if raw_at else now_utc()
    if when is None:
        return _back(p)
    done, not_ordered, not_sent, bad, nothing = [], [], [], [], []
    for x in p.parts:
        if x.id not in ids:
            continue
        if not x.order:  # правило проверяется на сервере: сначала заказ снабжения
            not_ordered.append(x.label)
            continue
        if x.dispatch is None:  # и «Отправлено на ВК» от мастера (02.12.2026)
            not_sent.append(x.label)
            continue
        left = x.qty_to_receive
        if left <= 0:
            nothing.append(x.label)
            continue
        qty = parse_qty(request.form.get(f"qty_{x.id}"), left, left)
        if qty is None:
            bad.append(f"{x.label} (можно 1…{left:g})")
            continue
        done.append(add_receipt(x, qty, when, current_user))
    db.session.commit()
    if not_ordered:
        flash("Снабжение ещё не отметило «Заказано», принять нельзя: " + ", ".join(not_ordered), "danger")
    if not_sent:
        flash("Мастер ещё не отметил «Отправлено на ВК», принять нельзя: " + ", ".join(not_sent), "danger")
    if bad:
        flash("Неверное количество: " + ", ".join(bad), "danger")
    if nothing:
        flash("Принимать нечего (всё принято или брак ещё не заказан повторно): " + ", ".join(nothing), "warning")
    if done:
        part_n = sum(1 for r in done if r.part.received_at is None)
        flash("Принято: " + ", ".join(f"{r.part.label} — {r.qty:g} шт" for r in done)
              + (f". Принята только часть по {part_n} дет." if part_n else "") + " ОТК получил письмо.", "success")
        _report(notifications.notify_received(p, done))
        _report(notifications.evaluate(p))
    return _back(p)


@bp.post("/parts/<int:part_id>/unreceive")
@field_required("acc", "received")
def unreceive(part_id):
    """Отменить ПОСЛЕДНЮЮ приёмку детали (если эти штуки ещё не проверены ОТК)."""
    from .coop import sync_part

    part = db.get_or_404(Part, part_id)
    last = part.receipts[-1] if part.receipts else None
    if last is None:
        flash(f"{part.label}: приёмок нет.", "warning")
    elif part.qty_received - last.qty < part.qty_passed + part.qty_failed - 1e-9:
        flash("Эти детали уже прошли входной контроль — отменить приёмку нельзя.", "danger")
    else:
        db.session.delete(last)
        db.session.flush()
        db.session.expire(part, ["receipts"])
        sync_part(part)
        db.session.commit()
        flash(f"Приёмка отменена: {part.label} — {last.qty:g} шт.", "success")
    return _back(part.project)


# ---------------------------------------------------------------- входной контроль (ОТК)

@bp.post("/projects/<int:project_id>/inspect")
@field_required("qc", "inspected")
def inspect(project_id):
    """ОТК: «Контроль пройден» по отмеченным деталям — на всё, что сейчас на складе ждёт контроля. Мастеру — письмо."""
    from .coop import add_check
    from .models import PartCheck

    p = db.get_or_404(Project, project_id)
    if p.release is None:  # детали ВК — только после «Чертежи выданы в производство» (24.11.2026)
        flash(f"Проект №{p.number}: ещё не выдан в производство — детали ВК пока не в работе.", "warning")
        return _back(p)
    ids = set(request.form.getlist("part_ids", type=int))
    if not ids:
        flash("Отметьте хотя бы одну деталь.", "warning")
        return _back(p)
    when = _parse_when(request.form.get("at"))
    if when is None:
        return _back(p)
    if request.form.get("no_protocol") != "1":  # 24.11.2026: протокол подрядчика обязателен — массово только явно
        flash("Массовая отметка — только «Принято без протокола» (галочка). Протокол подрядчика (PDF) прикрепляется "
              "у детали в «Контроле качества ВК».", "warning")
        return _back(p)
    from .models import PartCheckInfo

    done, not_received, too_early = [], [], []
    for part in p.parts:
        if part.id not in ids or part.inspected_at:
            continue
        if part.qty_wait_qc <= 0:  # правило проверяется на сервере: сначала приёмка
            not_received.append(part.label)
        elif part.receipts and when + timedelta(minutes=1) < part.receipts[-1].received_at:
            too_early.append(part.label)
        else:
            chk = add_check(part, PartCheck.PASS, part.qty_wait_qc, "", when, current_user)
            chk.info = PartCheckInfo(no_protocol=True)
            done.append(chk)
    db.session.commit()
    if not_received:
        flash("Не принято кладовщиком, контроль невозможен: " + ", ".join(not_received), "danger")
    if too_early:
        flash("Время контроля раньше времени приёмки: " + ", ".join(too_early), "danger")
    if done:
        flash("Контроль пройден: " + ", ".join(f"{c.part.label} — {c.qty:g} шт" for c in done)
              + ". Мастер получил письмо.", "success")
        _report(notifications.notify_passed(p, done))
    elif not (not_received or too_early):
        flash("Выбранные детали уже проверены — ничего нового не отмечено.", "warning")
    return _back(p)


@bp.post("/parts/<int:part_id>/check")
@field_required("qc", "inspected")
def part_check(part_id):
    """Входной контроль детали ВК одной строкой: количество, «Пройден» / «Не пройден» + текст → «Подтвердить».
    Можно частями (у каждой проверки своя дата). «Пройден» — мастеру письмо; «Не пройден» — обязателен акт ОТК,
    эти штуки — брак (к поставщику), снабженцу письмо: заказать замену. Запись не меняется (видна в истории)."""
    from .coop import add_check, parse_qty
    from .models import PartCheck

    part = db.get_or_404(Part, part_id)
    p = part.project
    verdict = request.form.get("verdict", "")
    note = (request.form.get("note") or "").strip()[:2000]
    if verdict not in (PartCheck.PASS, PartCheck.FAIL):
        flash(f"{part.label}: выберите результат контроля — «Пройден» или «Не пройден».", "warning")
        return _back(p)
    wait = part.qty_wait_qc
    if wait <= 0:
        flash(f"{part.label}: на складе нет деталей, ожидающих контроля.", "warning")
        return _back(p)
    qty = parse_qty(request.form.get("qty"), wait, wait)
    if qty is None:
        flash(f"{part.label}: неверное количество — можно от 1 до {wait:g}.", "danger")
        return _back(p)
    if verdict == PartCheck.FAIL and not note:
        flash(f"{part.label}: «Не пройден» — обязательно впишите акт ОТК.", "danger")
        return _back(p)
    # 24.11.2026: приёмка с кооперации — протокол подрядчика (PDF) обязателен, иначе явная пометка «без протокола»;
    # выборочная проверка — только с причиной; что проверено — галочки
    from .models import PartCheckInfo

    from .models import QcFile, QcFileLink

    files = [x for x in request.files.getlist("file") if x and x.filename]
    # уже загруженный протокол этой части проекта — один файл к нескольким деталям
    existing = [f_ for f_ in (db.session.get(QcFile, i) for i in request.form.getlist("file_ids", type=int))
                if f_ is not None and f_.project_id == p.id and f_.kind == "coop"]
    no_protocol = request.form.get("no_protocol") == "1"
    sample = request.form.get("sample") == "1"
    sample_reason = " ".join((request.form.get("sample_reason") or "").split())[:500]
    sample_qty = parse_qty(request.form.get("sample_qty"), 0, qty) if sample else None
    if verdict == PartCheck.PASS and not files and not existing and not no_protocol:
        flash(f"{part.label}: прикрепите протокол подрядчика (PDF) или отметьте «Принято без протокола».", "danger")
        return _back(p)
    if sample and (not sample_reason or sample_qty is None):
        flash(f"{part.label}: выборочная проверка — укажите, сколько штук осмотрено, и причину.", "danger")
        return _back(p)
    check = add_check(part, verdict, qty, note, now_utc(), current_user)
    keys = {k for k, _ in PartCheckInfo.CHECKLIST}
    check.info = PartCheckInfo(checklist=",".join(k for k in request.form.getlist("checklist") if k in keys),
                               no_protocol=no_protocol and not files and not existing, sample_qty=sample_qty,
                               sample_reason=sample_reason if sample else "")
    if files:
        from .otk import _save_files

        err = _save_files(p, [], files, kind="coop", part_checks=[check])
        if err:
            db.session.rollback()
            flash(f"{part.label}: {err}.", "danger")
            return _back(p)
    for f_ in existing:
        db.session.add(QcFileLink(file=f_, part_check=check))
    db.session.commit()
    if verdict == PartCheck.PASS:
        left = part.qty_plan - part.qty_passed
        flash(f"{part.label}: контроль пройден — {qty:g} шт"
              + (f" (ещё не проверено {left:g})" if left > 0 else " — всё количество") + ". Мастер получил письмо.",
              "success")
        _report(notifications.notify_passed(p, [check]))
    else:
        flash(f"{part.label}: контроль не пройден — брак {qty:g} шт. Снабжению письмо: вернуть поставщику и "
              "заказать замену.", "warning")
        _report(notifications.notify_qc_reject(part, check))
    return _back(p)


@bp.post("/parts/<int:part_id>/uninspect")
@field_required("qc", "inspected")
def uninspect(part_id):
    """Отменить ПОСЛЕДНЮЮ проверку «Пройден» (если эти штуки ещё не отданы в бригаду)."""
    from .coop import sync_part
    from .models import PartCheck

    part = db.get_or_404(Part, part_id)
    passes = [c for c in part.checks if c.verdict == PartCheck.PASS]
    last = passes[-1] if passes else None
    if last is None:
        flash(f"{part.label}: проверок «Пройден» нет.", "warning")
    elif part.qty_passed - last.qty_n < part.qty_issued - 1e-9:
        flash("Эти детали уже отданы в бригаду — отменить контроль нельзя.", "danger")
    else:
        qty = last.qty_n
        db.session.delete(last)
        db.session.flush()
        db.session.expire(part, ["checks"])
        sync_part(part)
        db.session.commit()
        flash(f"Проверка отменена: {part.label} — {qty:g} шт.", "success")
    return _back(part.project)


# ---------------------------------------------------------------- результаты контроля ВК (ОТК, оформление результатов)

_RES_FILTERS = {"all": "Все", "pass": "Пройден", "fail": "Брак", "pending": "Без проверки ОТК"}


def _qc_result_rows():
    """Все проверки ОТК деталей ВК (part_check) по выданным в производство частям проектов, новые сверху;
    фильтры ?f=all|pass|fail, ?project=<id>."""
    from .models import PartCheck

    f = request.args.get("f", "all")
    f = f if f in _RES_FILTERS and f != "pending" else "all"
    project_id = request.args.get("project", type=int)
    q = PartCheck.query.join(Part, Part.id == PartCheck.part_id).join(Project, Project.id == Part.project_id)
    if project_id:
        q = q.filter(Part.project_id == project_id)
    if f != "all":
        q = q.filter(PartCheck.verdict == f)
    # действующие части проектов — по умолчанию, завершённые (архив) — отдельно (решение владельца 24.11.2026);
    # строки — по изделиям (часть проекта), внутри — новые сверху
    from .qsp_migrate import completed_project_ids

    from .qsp_migrate import archive_visible_ids

    done, arch = completed_project_ids(), request.args.get("arch") == "1"
    shown = archive_visible_ids() if arch else set()  # архив — N месяцев после завершения проекта (IT)
    rows = [c for c in q.order_by(PartCheck.checked_at.desc(), PartCheck.id.desc()).all()
            if c.part.project.release is not None and (c.part.project_id in done) == arch
            and (not arch or c.part.project_id in shown)]
    rows.sort(key=lambda c: c.part.project.number)  # устойчивая сортировка: внутри изделия порядок сохраняется
    return rows, f, project_id


@bp.get("/qc/results")
@module_required("qcres")
def qc_results():
    """«Результаты контроля ВК» — реестр всех проверок ОТК деталей внешней кооперации (оформление результатов
    входного контроля, решение владельца 24.11.2026): дата, деталь, количество, результат, протокол / акт, контролёр;
    по браку — заказана ли замена. Только просмотр и выгрузка в Excel; проверки ставятся в «Контроле качества ВК»."""
    if request.args.get("f") == "pending":
        return _qc_pending()
    rows, f, project_id = _qc_result_rows()
    pids = {c.part.project_id for c in rows}
    return render_template("qc_results.html", rows=rows, f=f, filters=_RES_FILTERS, project_id=project_id,
                           projects=[p for p in Project.query.order_by(Project.number).all()
                                     if p.id in pids or p.id == project_id],
                           n_pass=sum(1 for c in rows if c.verdict == "pass"), arch=request.args.get("arch") == "1",
                           n_fail=sum(1 for c in rows if c.verdict == "fail"), n_pending=len(_pending_parts()))


def _pending_parts(project_id=None) -> list:
    """«Детали ВК без проверки ОТК»: принятые складом штуки, по которым ещё нет заключения ОТК — [(деталь, ждёт штук,
    дата первой непроверенной приёмки, дней ожидания)], дольше ждущие — сверху."""
    out = []
    today = now_utc()
    q = Part.query.join(Project)
    if project_id:
        q = q.filter(Part.project_id == project_id)
    for x in q.all():
        wait = x.qty_wait_qc
        if wait <= 0 or x.project.release is None:
            continue
        # первая приёмка, штуки которой ещё не покрыты проверками (по порядку партий)
        checked = x.qty_passed + x.qty_failed
        acc, since = 0.0, None
        for r in x.receipts:
            acc += r.qty
            if acc > checked + 1e-9:
                since = r.received_at
                break
        since = since or (x.receipts[-1].received_at if x.receipts else None)
        out.append((x, wait, since, (today - since).days if since else 0))
    return sorted(out, key=lambda t: -t[3])


def _qc_pending():
    project_id = request.args.get("project", type=int)
    rows = _pending_parts(project_id)
    return render_template("qc_results.html", pending=rows, f="pending", filters=_RES_FILTERS, project_id=project_id,
                           projects=Project.query.order_by(Project.number).all(), rows=[], n_pass=0, n_fail=0,
                           n_pending=len(rows), arch=False)


@bp.get("/qc/results/export")
@module_required("qcres")
def qc_results_export():
    """Реестр результатов контроля ВК в Excel (с теми же фильтрами, что на странице)."""
    import io

    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    from .timeutil import fmt

    rows, f, project_id = _qc_result_rows()
    wb = Workbook()
    ws = wb.active
    ws.title = "Результаты контроля ВК"
    ws.append(["Результаты входного контроля деталей внешней кооперации (ВК)"])
    ws.append([])
    if request.args.get("f") == "pending":  # отчёт «Детали ВК без проверки ОТК»
        ws.title = "Без проверки ОТК"
        ws.append(["Часть проекта", "Чертёж", "Материал", "Ждёт проверки, шт", "Принято (первая непроверенная партия)",
                   "Дней ожидания"])
        for c in ws[3]:
            c.font, c.fill = Font(bold=True), PatternFill("solid", fgColor="E9ECEF")
        for x, wait, since, days in _pending_parts(project_id):
            ws.append([x.project.number, x.drawing_no, x.material or "", wait, fmt(since) if since else "", days])
        rows = []
    else:
        ws.append(["Дата и время", "Часть проекта", "Чертёж", "Материал", "Кол-во", "Результат", "№ протокола / акт ОТК",
                   "Контролёр ОТК", "Замена брака", "Выборочно (осмотрено, причина)", "Протокол подрядчика (PDF)",
                   "Проверено"])
        for c in ws[3]:
            c.font, c.fill = Font(bold=True), PatternFill("solid", fgColor="E9ECEF")
    names = dict(__import__("app.models", fromlist=["PartCheckInfo"]).PartCheckInfo.CHECKLIST)
    for c in rows:
        p = c.part
        repl = ""
        if c.verdict == "fail":
            repl = (f"заказана {fmt(c.reorder.ordered_at).split(' ')[0]}"
                    + (f", ожидается {c.reorder.expected_text}" if c.reorder.expected_text else "")) \
                if c.reorder is not None else "не заказана"
        info = c.info
        ws.append([fmt(c.checked_at), p.project.number, p.drawing_no, p.material or "", c.qty_n,
                   c.status_label, c.note or "", c.checked_by.display_name if c.checked_by else "", repl,
                   f"{info.sample_qty:g} шт — {info.sample_reason}" if info is not None and info.sample_qty else "",
                   "; ".join(lk.file.original_name for lk in c.file_links),
                   ", ".join(names.get(k, k) for k in (info.checklist.split(",") if info and info.checklist else []))])
    for col, w in zip("ABCDEFGHIJKL", (17, 14, 26, 20, 8, 22, 40, 22, 30, 30, 30, 30)):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = "A4"
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    number = db.session.get(Project, project_id).number if project_id else "все"
    return send_file(buf, as_attachment=True,
                     download_name="Результаты контроля ВК " + re.sub(r"[^\w.-]+", "-", number) + ".xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ---------------------------------------------------------------- выдача в бригаду (мастер заготовительного участка)

_ISS_FILTERS = {"wait": "Ждут выдачи", "given": "Отданы в бригаду", "arch": "Архив"}  # 04.12.2026: «Все» → «Архив» (завершённые проекты)


@bp.get("/iss")
@module_required("iss")
def iss():
    """Детали с кооперации, прошедшие входной контроль ОТК: мастер отдаёт их в бригаду."""
    f = request.args.get("f", "wait")
    if f == "all":  # прежняя ссылка «Все» — теперь «Архив»
        f = "arch"
    if f not in _ISS_FILTERS:
        f = "wait"
    project_id = request.args.get("project", type=int)
    q = Part.query.join(Project)
    if project_id:
        q = q.filter(Part.project_id == project_id)
    from .workspace import done_since

    edge = done_since()  # отданные в бригаду — за N месяцев (IT), старше — только в базе
    # детали, у которых хоть часть прошла контроль ОТК (выдача частями, 24.11.2026)
    parts = [x for x in q.order_by(Project.number, Part.id).all() if x.project.release is not None  # только выданные
             and x.qty_passed > 0 and (not x.issue or (x.issue.issued_at or edge) >= edge)]
    # 04.12.2026: «Ждут выдачи» и «Отданы в бригаду» — только действующие проекты; завершённые — во вкладке «Архив»
    stats = project_stats()
    done_ids = {pid for pid, s in stats.items() if s.completed}
    arch = [x for x in parts if x.project_id in done_ids]
    parts = [x for x in parts if x.project_id not in done_ids]
    counts = {"wait": sum(1 for x in parts if x.qty_to_issue > 0), "given": sum(1 for x in parts if x.qty_issued > 0),
              "arch": len(arch)}
    rows = (arch if f == "arch" else
            [x for x in parts if (f == "wait" and x.qty_to_issue > 0) or (f == "given" and x.qty_issued > 0)])
    groups = {}
    for x in parts:
        if x.qty_to_issue > 0:
            groups.setdefault(x.project_id, [x.project, 0])[1] += 1
    cfields = custom_fields("iss")
    # 02.12.2026: заказаны снабжением, мастер ещё не отправил на ВК — первый шаг мастера в цепочке
    to_send = [x for x in q.order_by(Project.number, Part.id).all()
               if x.project.release is not None and x.order and x.dispatch is None and x.project_id not in done_ids]
    send_groups = {}
    for x in to_send:
        send_groups.setdefault(x.project_id, [x.project, []])[1].append(x)
    return render_template(
        "issue.html", f=f, send_groups=list(send_groups.values()), n_send=len(to_send), filters=_ISS_FILTERS, project_id=project_id, counts=counts, rows=rows,
        groups=list(groups.values()), projects=Project.query.order_by(Project.number).all(),
        can_issue=can_edit("iss", "issued"), cfields=cfields, cvals=values_for(cfields, [x.id for x in rows]),
        now_value=input_value(),
    )


@bp.post("/projects/<int:project_id>/issue")
@field_required("iss", "issued")
def issue(project_id):
    """«Отданы в бригаду» по отмеченным деталям или (all=1) по всем проверенным деталям части проекта.
    Количество — поле qty_<id> (пусто — всё, что прошло контроль и ещё не отдано); можно частями."""
    from .coop import add_issue, parse_qty

    p = db.get_or_404(Project, project_id)
    if p.release is None:  # детали ВК — только после «Чертежи выданы в производство» (24.11.2026)
        flash(f"Проект №{p.number}: ещё не выдан в производство — детали ВК пока не в работе.", "warning")
        return _back(p)
    whole = request.form.get("all") == "1"
    ids = {x.id for x in p.parts} if whole else set(request.form.getlist("part_ids", type=int))
    if not ids:
        flash("Отметьте хотя бы одну деталь.", "warning")
        return _back(p)
    when = _parse_when(request.form.get("at"))
    if when is None:
        return _back(p)
    done, not_checked, too_early, bad = [], [], [], []
    for x in p.parts:
        if x.id not in ids:
            continue
        left = x.qty_to_issue
        if left <= 0:  # правило проверяется на сервере: только то, что прошло входной контроль
            if not whole and not x.issue:
                not_checked.append(x.label)
            continue
        passes = [c.checked_at for c in x.checks if c.verdict == "pass"]
        if passes and when + timedelta(minutes=1) < min(passes):  # время в форме — с точностью до минуты
            too_early.append(x.label)
            continue
        qty = left if whole else parse_qty(request.form.get(f"qty_{x.id}"), left, left)
        if qty is None:
            bad.append(f"{x.label} (можно 1…{left:g})")
            continue
        done.append(add_issue(x, qty, when, current_user))
    db.session.commit()
    if not_checked:
        flash("Не прошли входной контроль ОТК, отдать нельзя: " + ", ".join(not_checked), "danger")
    if too_early:
        flash("Время выдачи раньше времени контроля: " + ", ".join(too_early), "danger")
    if bad:
        flash("Неверное количество: " + ", ".join(bad), "danger")
    if done:
        flash("Отдано в бригаду: " + ", ".join(f"{x.part.label} — {x.qty:g} шт" for x in done) + ".", "success")
    elif whole and not too_early:
        flash("Нет проверенных деталей, ожидающих выдачи.", "warning")
    return _back(p)


@bp.post("/projects/<int:project_id>/dispatch")
@field_required("iss", "issued")
def dispatch(project_id):
    """Мастер: «Отправлено на ВК» по отмеченным деталям или (all=1) по всем заказанным деталям части проекта
    (02.12.2026). Только заказанные снабжением; после этого склад может принимать, кладовщику — письмо."""
    from .models import PartDispatch

    p = db.get_or_404(Project, project_id)
    if p.release is None:
        flash(f"Проект №{p.number}: ещё не выдан в производство — детали ВК пока не в работе.", "warning")
        return _back(p)
    whole = request.form.get("all") == "1"
    ids = {x.id for x in p.parts} if whole else set(request.form.getlist("part_ids", type=int))
    if not ids:
        flash("Отметьте хотя бы одну деталь.", "warning")
        return _back(p)
    done, not_ordered = [], []
    for x in p.parts:
        if x.id not in ids or x.dispatch is not None:
            continue
        if not x.order:  # правило проверяется на сервере: сначала заказ снабжения
            if not whole:
                not_ordered.append(x.label)
            continue
        x.dispatch = PartDispatch(sent_by=current_user)
        done.append(x)
    db.session.commit()
    if not_ordered:
        flash("Снабжение ещё не отметило «Заказано», отправлять рано: " + ", ".join(not_ordered), "danger")
    if done:
        flash("Отправлено на ВК: " + ", ".join(x.label for x in done) + ". Кладовщик получил письмо.", "success")
        _report(notifications.notify_dispatched(p, done))
    elif whole and not not_ordered:
        flash("Нет заказанных деталей, ожидающих отправки.", "warning")
    return _back(p)


@bp.post("/parts/<int:part_id>/undispatch")
@field_required("iss", "issued")
def undispatch(part_id):
    """Мастер: снять «Отправлено на ВК» (пока склад деталь не принимал)."""
    part = db.get_or_404(Part, part_id)
    if part.receipts or part.received_at:
        flash("Деталь уже принята складом — отметку снять нельзя.", "danger")
    else:
        part.dispatch = None
        db.session.commit()
        flash(f"Отметка «Отправлено на ВК» снята: {part.label}.", "success")
    return _back(part.project)


@bp.post("/parts/<int:part_id>/unissue")
@field_required("iss", "issued")
def unissue(part_id):
    """Отменить ПОСЛЕДНЮЮ выдачу детали в бригаду."""
    from .coop import sync_part

    part = db.get_or_404(Part, part_id)
    last = part.issue_lots[-1] if part.issue_lots else None
    if last is None:
        part.issue = None
    else:
        db.session.delete(last)
        db.session.flush()
        db.session.expire(part, ["issue_lots"])
        sync_part(part)
    db.session.commit()
    flash(f"Выдача в бригаду отменена: {part.label}" + (f" — {last.qty:g} шт." if last else "."), "success")
    return _back(part.project)


# ---------------------------------------------------------------- письма

@bp.post("/notifications/<int:notification_id>/retry")
@roles_required(ROLE_TECH, ROLE_TECHHEAD)
def notification_retry(notification_id):
    n = db.get_or_404(Notification, notification_id)
    _report([notifications.retry(n)])
    return redirect(url_for("main.project", project_id=n.project_id))


# ---------------------------------------------------------------- импорт Excel (технолог)

@bp.route("/import", methods=["GET", "POST"])
@roles_required(ROLE_TECH, ROLE_TECHHEAD)
def import_upload():
    if request.method == "GET":
        return _projects_page()

    file = request.files.get("file")
    if not file or not file.filename:
        flash("Выберите файл .xlsx или .pdf.", "danger")
        return _projects_page()
    is_pdf = file.filename.lower().endswith(".pdf")
    if not (is_pdf or file.filename.lower().endswith(".xlsx")):
        flash("Поддерживаются форматы .xlsx (выгрузки учётной системы) и .pdf («Traceability List»).", "danger")
        return _projects_page()

    raw = file.read()
    if is_pdf and not raw.startswith(b"%PDF"):
        flash("Файл с расширением .pdf не является PDF.", "danger")
        return _projects_page()
    try:
        result = parse_traceability_pdf(raw) if is_pdf else parse_production(io.BytesIO(raw))
    except ExcelFormatError as exc:
        flash(str(exc), "danger")
        return _projects_page()
    except Exception:  # битый файл, не xlsx/pdf и т.п.
        log.exception("Не удалось прочитать файл проекта")
        flash("Не удалось прочитать файл. Убедитесь, что это корректный .xlsx или .pdf.", "danger")
        return _projects_page()

    # Номер проекта — из шапки файла («Проект: 26108/01» в Excel, «Order №» в PDF), вручную не вводится
    number = result.project_hint
    if not number or len(number) > 50:
        flash("В шапке файла не найден номер проекта (в Excel — строка «Проект: 26108/01», "
              "в PDF — «Order №»).", "danger")
        return _projects_page()
    if not result.components:
        flash(f"Проект №{number}: в файле не найдено ни одной позиции.", "warning")
        return _projects_page()

    # чистим устаревшие черновики (и их отложенные файлы) и сохраняем новый
    for old in ImportDraft.query.filter(ImportDraft.created_at < now_utc() - DRAFT_TTL).all():
        discard_pending(old.token)
        db.session.delete(old)
    payload = result.to_dict()
    payload["filename"] = secure_name(file.filename)
    draft = ImportDraft(token=uuid.uuid4().hex, user_id=current_user.id, project_number=number,
                        payload=json.dumps(payload, ensure_ascii=False))
    save_pending(draft.token, raw)  # исходный файл сохранится в проекте только после подтверждения
    db.session.add(draft)
    db.session.commit()
    return redirect(url_for("main.import_preview", token=draft.token))


def _get_draft(token):
    draft = db.session.get(ImportDraft, token)
    if draft is None or draft.user_id != current_user.id:
        flash("Предпросмотр устарел. Загрузите файл заново.", "warning")
        return None
    return draft


@bp.get("/import/<token>")
@roles_required(ROLE_TECH, ROLE_TECHHEAD)
def import_preview(token):
    draft = _get_draft(token)
    if draft is None:
        return redirect(url_for("main.import_upload"))
    data = json.loads(draft.payload)
    existing = Project.query.filter_by(number=draft.project_number).first()
    renamed = None
    if existing is None:  # изделие переименовали (исправили заказ / дробь) — маршрутка со старым номером идёт в него
        from .workspace import find_renamed

        renamed = existing = find_renamed(draft.project_number)
    stats = None
    if existing and existing.parts and data.get("parts"):  # приёмка с кооперации: детали ВК уже есть
        from .coop import excluded_keys, mat_key

        have = {(p.drawing_no, mat_key(p.material)): p for p in existing.parts}
        skip = excluded_keys(existing)
        incoming = {(p["drawing"], mat_key(p.get("material"))) for p in data["parts"]} - skip
        legacy = {d for d, m in have if not m}  # старые детали без материала — сопоставляются по чертежу
        new = {k for k in incoming if k not in have and k[0] not in legacy}
        gone = [p for k, p in have.items() if k not in incoming and not (not k[1] and any(d == k[0] for d, _ in incoming))]
        stats = {
            "project": existing,
            "new": len(new),
            "same": len(incoming) - len(new),
            "removed": sum(1 for p in gone if not (p.receipts or p.order)),
            "removed_received": sum(1 for p in gone if p.receipts or p.order),  # «заменить» их не удаляет
            "excluded": len({(p["drawing"], mat_key(p.get("material"))) for p in data["parts"]} & skip),
        }
    product = find_product(existing, data.get("header", {}))
    prod_stats = compare(product, data) if product else None
    if existing and existing.products and product is None and data.get("components"):
        # то же изделие из другого источника (Excel учётной системы / PDF Traceability List) имеет другой код и
        # другие коды позиций — позиции задвоятся
        flash(f"В части проекта {existing.number} уже есть изделие «"
              + ", ".join(pr.code for pr in existing.products) + f"», а в файле — «{data['header'].get('Код', '')}». "
              "Если это то же изделие из другого источника (Excel / PDF), позиции и работы задвоятся — загружайте "
              "одну часть проекта из одного источника.", "warning")
    designer_list = designers()
    current_designer = product.designer if product else None
    # ITP (23.11.2026): маршрутка привязывается к ITP; ITP подбирается по номеру (26120/01 → 26120)
    from .itp import itp_of_number, open_itps, visible

    from .order import split_number

    itps = sorted(open_itps(), key=lambda i: i.number)  # список для выбора — все открытые заказы (номер не секрет)
    linked = existing.itp_link.itp if existing is not None and existing.itp_link is not None else None
    guess = itp_of_number(draft.project_number)
    itp_pick = linked or guess  # заказ находится по номеру заказа (и тот, которого технолог не видит)
    order_no, frac = split_number(renamed.number if renamed is not None else draft.project_number)
    # конструктор, назначенный в ITP руководителем КО, технологом не меняется (решение владельца 23.11.2026)
    designer_locked = itp_pick is not None and itp_pick.member("design") is not None
    if designer_locked:
        current_designer = itp_pick.member("design").user
    if current_designer is None and data.get("fmt") == "trace" and data.get("technologist"):
        # в PDF конструктор указан («Designer») — если он есть в конструкторском отделе, выбираем его сразу
        wanted = " ".join(data["technologist"].split()).casefold()
        current_designer = next((u for u in designer_list if " ".join((u.full_name or "").split()).casefold()
                                 == wanted), None)
    return render_template("import_preview.html", draft=draft, data=data, stats=stats, prod_stats=prod_stats,
                           project_exists=existing is not None, designers=designer_list,
                           current_designer=current_designer, itps=itps, itp_pick=itp_pick, order_no=order_no, renamed=renamed,
                           frac=frac, itp_required=linked is None, designer_locked=designer_locked,
                           bom_clash=existing is not None and existing.bom is not None)


@bp.post("/import/<token>/confirm")
@roles_required(ROLE_TECH, ROLE_TECHHEAD)
def import_confirm(token):
    draft = _get_draft(token)
    if draft is None:
        return redirect(url_for("main.import_upload"))
    data = json.loads(draft.payload)
    mode = request.form.get("mode", "add")
    if mode not in ("add", "replace"):
        abort(400)
    raw_designer = (request.form.get("designer_id") or "").strip()
    chosen_designer = User.query.filter(User.id == (int(raw_designer) if raw_designer.isdigit() else -1),
                                        User.role.in_((ROLE_DESIGN, ROLE_TECHHEAD))).first() if raw_designer else None
    if raw_designer and chosen_designer is None:
        flash("Выберите работника конструкторского отдела (или руководителя технологического отдела).", "danger")
        return redirect(url_for("main.import_preview", token=token))
    # руководитель ТО «конструктором» (25.11.2026) — чертежи без проработки конструктора
    no_design = chosen_designer is not None and chosen_designer.role == ROLE_TECHHEAD

    # № изделия = № заказа + дробь (решение владельца 23.11.2026): технолог проверяет поля, привязка — по № заказа
    from .itp import itp_for_upload, link_project
    from .models import Itp
    from .order import compose_number, split_number

    number = draft.project_number
    order_no = None
    if data.get("components") and ("order_no" in request.form or "order_sel" in request.form):
        sel = (request.form.get("order_sel") or "").strip()
        if sel and sel != "__new":
            if Itp.query.filter_by(number=sel).first() is None:
                abort(400)
            order_no = sel  # из списка заказов — без опечаток
        else:  # «Заказа нет в списке» — вручную (исключительный путь)
            order_no = " ".join((request.form.get("order_no") or "").split())
        frac = " ".join((request.form.get("frac") or "").split()).strip("/-. ")
        if not re.match(r"^[0-9A-Za-zА-Яа-я]{3,20}$", order_no or "") or len(frac) > 20:
            flash("Укажите № заказа (например 26120) и дробь (например 01).", "danger")
            return redirect(url_for("main.import_preview", token=token))
        number = compose_number(order_no, frac)
    project = Project.query.filter_by(number=number).first()
    if project is None:  # старый номер переименованного изделия — дозагрузка в него
        from .workspace import find_renamed

        project = find_renamed(number)
    bom_replaced = False
    if project is not None and project.bom is not None:
        # 25.11.2026 (владелец): маршрутка главнее BOM — заменяет его (пока изделие не выдано в производство)
        if project.release is not None:
            flash(f"Изделие {number} (BOM) уже выдано в производство — заменить маршруткой нельзя.", "danger")
            return redirect(url_for("main.import_preview", token=token))
        for pr in list(project.products):
            db.session.delete(pr)
        for rel in ("bom", "bom_done", "bom_shown", "bom_archive"):
            obj = getattr(project, rel)
            if obj is not None:
                db.session.delete(obj)
        db.session.flush()
        db.session.expire(project)
        mode, bom_replaced = "replace", True
    itp_choice, itp_how = None, ""
    if data.get("components") and (project is None or project.itp_link is None):
        order_no = order_no or split_number(number)[0]
        found = Itp.query.filter_by(number=order_no).first()
        if found is not None:
            itp_choice, itp_how = found, "chosen"
        else:  # заказа нет — шаблон заказа (исключительный путь через технологический отдел)
            itp_choice, itp_how = itp_for_upload(order_no, "none", current_user)
    # «в обход» (25.11.2026): заказ не передавали в ТО или создан шаблон заказа — до любых изменений заказа
    bypass = itp_choice is not None and (itp_how == "created" or not itp_choice.handed_to)
    # у заказа есть руководитель проекта — заказ не меняется до его решения (25.11.2026)
    defer = bypass and itp_choice.member("pm") is not None
    created = project is None
    if created:
        project = Project(number=number, created_by=current_user)
        db.session.add(project)
        db.session.flush()

    # 1) производство: изделие, позиции, операции, исходный файл
    st = None
    if data.get("components"):
        st = store_production(project, data, current_user, draft.token, data.get("filename") or "file.xlsx")
        itp_for = itp_choice or (project.itp_link.itp if project.itp_link is not None else None)
        itp_designer = itp_for.member("design") if itp_for is not None else None
        if itp_designer is not None:  # конструктор из ITP — технолог его не меняет
            from .models import ProductDesigner

            if st["product"].designer_link is None:
                st["product"].designer_link = ProductDesigner(user=itp_designer.user, set_by=current_user)
            else:
                st["product"].designer_link.user = itp_designer.user
        elif "designer_id" in request.form:  # работник проверен выше, до записи
            set_designer(st["product"], request.form.get("designer_id"))
            if no_design and not defer and itp_for is not None and itp_for.handed_to in ("", None, "design") \
                    and itp_for.member("design") is None:
                itp_for.handed_to = "tech"  # без проработки конструктора (руководитель ТО — «конструктор»)
            if itp_for is not None and st["product"].designer is not None and itp_for.handed_to == "tech" \
                    and not no_design:
                # чертежи шли сразу в ТО: конструктора добавляет технолог — он же становится конструктором ITP
                from .models import ItpMember

                db.session.add(ItpMember(itp=itp_for, role_key="design", user=st["product"].designer,
                                         assigned_by=current_user))

    # 2) приёмка с кооперации: детали с работой ВК (чертёж + материал). Если их в файле нет — список не трогаем.
    # Детали, которые технолог убрал из списка ВК (part_exclude), не добавляются. «Заменить» не удаляет детали,
    # которые уже заказаны или приняты (решение владельца 24.11.2026).
    from .coop import excluded_keys, mat_key, sync_part

    added, removed, kept = [], 0, []
    skip = excluded_keys(project)
    incoming = {}
    for p_ in data.get("parts", []):
        key = (p_["drawing"][:100], mat_key(p_.get("material"))[:200])
        if key not in skip:
            incoming[key] = incoming.get(key, 0.0) + (p_["qty"] or 0.0)
    if incoming:
        existing = {(p.drawing_no, mat_key(p.material)): p for p in project.parts}
        for key, qty in incoming.items():
            part = existing.get(key)
            if part is None and key[1] and (key[0], "") in existing \
                    and sum(1 for d, _ in incoming if d == key[0]) == 1:
                part = existing.pop((key[0], ""))  # старая деталь без материала — тот же чертёж, материал из файла
                part.material = key[1]
                existing[key] = part
            if part is not None:
                if mode == "replace":
                    part.qty_plan = qty  # партии приёмки / контроля сохраняются
                    sync_part(part)
            else:
                part = Part(project=project, drawing_no=key[0], material=key[1], qty_plan=qty)
                db.session.add(part)
                added.append(part)
        if mode == "replace":
            for key, part in existing.items():
                if key not in incoming:
                    if part.receipts or part.order is not None:
                        kept.append(part.label)
                    else:
                        db.session.delete(part)
                        removed += 1
    st_done = project_stats().get(project.id) if added and not created else None
    if st_done is not None and st_done.completed:
        # часть проекта уже завершена (архив): новые детали ВК — сразу закрыты, проект остаётся в архиве (24.11.2026)
        from .coop import auto_complete

        db.session.flush()
        for part in added:
            auto_complete(part, current_user)
        flash(f"Часть проекта уже в архиве — новые детали ВК ({len(added)}) закрыты автоматически.", "info")
        added = []  # писем по ним не нужно
    # «в обход» — изделие ждёт «Добавить в заказ» (bypass вычислен выше). У заказа есть руководитель проекта — заказ не
    # меняется до его решения; нет — заказ уходит в ТО сразу, руководитель ТО может стать руководителем проекта (25.11.2026)
    linked_now = link_project(project, itp_choice, current_user, "template" if itp_how == "created" else "upload",
                              defer_tech=defer) if itp_choice is not None else False
    if bypass and linked_now and (project.order_add is None or project.order_add.decision == "reject"):
        from .order_add import request_add

        request_add(project, "route", current_user)
    db.session.delete(draft)
    db.session.commit()
    from .chain import safe_sync

    safe_sync()  # заказ мог уйти в ТО / у технолога появилась маршрутка — задачи цепочки (25.11.2026)
    discard_pending(token)
    db.session.refresh(project)
    _check_operation_codes(project)

    msg = f"Проект №{project.number} {'создан' if created else 'обновлён'}."
    if bom_replaced:
        msg += " BOM этого изделия заменён маршруткой."
    if no_design:
        msg += " Конструктор — руководитель технологического отдела: чертежи без проработки конструктора."
    if project.order_add is not None and project.order_add.pending:
        msg += (" Заказ не передавали в технологический отдел — изделие ждёт «Добавить в заказ» (руководитель проекта, "
                "нет его — маркетинг).")
    if linked_now:
        msg += {"found": f" Заказ {itp_choice.number} уже был в базе — маршрутка привязана к нему.",
                "created": f" Заказа не было — создан шаблон заказа {itp_choice.number} (руководитель технологического "
                           "отдела вносит что знает, маркетинг — остальное).", }.get(itp_how,
                                                                                     f" Привязан к заказу {itp_choice.number}.")
    if project.release is None:
        msg += " Мастер и руководитель производства увидят проект после кнопки «Чертежи выданы в производство» на странице проекта."
    if st:
        msg += (f" Изделие «{st['product'].name or st['product'].code}» {'загружено' if st['created'] else 'обновлено'}: "
                f"новых позиций — {st['added']}, обновлено — {st['updated']}, новых операций — {st['ops_added']}.")
        if st.get("changed"):
            msg += (f" Изменений по сравнению с прежней загрузкой: {st['changed']} — подсвечены розовым в таблице "
                    "изделия (фильтр «Изменённые»).")
        if st["missing"]:
            msg += f" В базе остались позиции, которых нет в этом файле: {st['missing']} (не удалялись)."
    if incoming:
        msg += f" Детали ВК: добавлено — {len(added)}"
        msg += f", удалено — {removed}." if mode == "replace" and not created else "."
        if kept:
            msg += (" Нет в новом файле, но уже заказаны / приняты — оставлены: " + ", ".join(kept) + ".")
    else:
        msg += " Деталей с работами ВК нет — в приёмку с кооперации ничего не добавлено."
    flash(msg, "success")
    _report(notifications.notify_parts_added(project, added))
    _report(notifications.evaluate(project))
    return redirect(url_for("main.project", project_id=project.id))
