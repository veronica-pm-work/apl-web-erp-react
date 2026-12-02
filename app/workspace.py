"""«Рабочее пространство» (22.11.2026) — главная группа руководителя проекта.

* «Главная» (`/ws`): календарь месяца с данными из базы (плановые даты вех, отгрузка по файлу, оценка производства,
  плановые проверки ОТК) и своими задачами; «Сегодня и ближайшее»; канбан GTD (Входящие → Следующие → В работе →
  Ожидание → Готово); список дел по срокам. Экспорт календаря в .ics (Google Календарь → «Импорт»).
* Напоминания по задачам: письмо на личный e-mail в день срока и один раз, если срок прошёл (`task_reminders`,
  раз в час вместе с остальными напоминаниями). Telegram — позже (UserContact.telegram).
* Реестры (свои таблицы, выгрузка в Excel): «Контакты», «Документы» (ссылки и файлы), «Расчёты» (план / факт стоимости
  и часов).
Данные — личные (owner_id = текущий пользователь). Права: модули `ws`, `wscont`, `wsdocs`, `wscalc`
(по умолчанию — руководитель проекта). Стиль — docs/DESIGN.md.
"""
import calendar as _cal
import io
import os
import uuid
from datetime import date, datetime, timedelta

from flask import (Blueprint, Response, abort, current_app, flash, redirect, render_template, request, send_file,
                   url_for)
from flask_login import current_user, login_required
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from .extensions import db
from .menu import module_required
from .models import (TASK_REPEATS, TASK_STATUSES, OtkEntry, Project, ProjectPlan, UserContact, WsCalc, WsContact, WsDocument,
                     WsTask)
from .timeutil import now_utc, to_local

bp = Blueprint("ws", __name__)

MONTHS = ["", "Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август", "Сентябрь", "Октябрь",
          "Ноябрь", "Декабрь"]
WEEKDAYS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
STATUS_KEYS = [k for k, _ in TASK_STATUSES]


def _today() -> date:
    return to_local(now_utc()).date()


def _date(raw):
    try:
        return date.fromisoformat((raw or "").strip()) if (raw or "").strip() else None
    except ValueError:
        return None


def _parse_file_date(s):
    for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d.%m.%y"):
        try:
            return datetime.strptime((s or "").strip(), fmt).date()
        except ValueError:
            continue
    return None


def tasks_required(view):
    """Задачи и календарь: «Главная» (модуль ws) или «Канбан отдела» (dkb)."""
    from functools import wraps

    from .menu import can

    @wraps(view)
    def wrapped(*a, **kw):
        if not current_user.is_authenticated:
            return current_app.login_manager.unauthorized()
        if not (can(current_user, "ws") or can(current_user, "dkb")):
            abort(403)
        return view(*a, **kw)
    return wrapped


def home_ep() -> str:
    """Куда возвращаться после действий с задачами: «Главная» или «Канбан отдела»."""
    from .menu import can

    return "ws.home" if can(current_user, "ws") else "ws.dept"


def _mine(model, oid):
    obj = db.session.get(model, oid)
    if obj is None or obj.owner_id != current_user.id:
        abort(404)
    return obj


# ---------------------------------------------------------------- события календаря

# виды событий календаря: (ключ, название, по умолчанию, откуда) — пользователь включает и выключает их сам
# («Главная → ⚙ Что показывать в календаре»), настройка — Setting `ws.cal.<user_id>`
CAL_KINDS = [
    ("task", "Мои задачи", True, "задачи со сроком из канбана и списка дел"),
    ("plan", "Плановые даты этапов", True, "«Плановые даты»: запуск, заготовка, детали ВК, сборка, ОТК, отгрузка"),
    ("fact", "Выполненные этапы", False, "дата, когда этап выполнен по отметкам в программе"),
    ("ship", "Отгрузка по файлу заказа", True, "срок отгрузки из файла изделия"),
    ("deadline", "Срок изготовления (бригада)", True, "«Изделия в работе»: срок, который поставил руководитель производства"),
    ("lead", "Оценка производства", True, "к какой дате производство видит готовность"),
    ("otk", "Плановые проверки ОТК", True, "журнал предъявления: плановая дата проверки"),
    ("coop", "Ожидаемый приход деталей ВК", True, "снабжение: ожидаемая дата прихода заказанных деталей"),
    ("itp", "Заказы: поставка по договору, ITP", True,
     "из карточек своих заказов: поставка по договору, даты пунктов ITP (точки H / W покупателя) и согласования ITP"),
    ("risk", "Сроки мер по рискам", True, "риски, где вы ответственный"),
    ("dept", "Задачи отдела", True, "что ждёт ваш отдел: назначить конструктора / технолога / инженера по сварке, "
                                   "выдать чертежи, заказать детали ВК, запустить в производство, назначить бригаду"),
]
CAL_DEFAULT = {k for k, _, on, _ in CAL_KINDS if on}


def cal_settings(uid=None) -> dict:
    """{"kinds": set(видов), "scope": "all" | "mine"} — что показывать в календаре пользователя."""
    from .models import Setting

    s = db.session.get(Setting, f"ws.cal.{uid or current_user.id}")
    kinds, scope = set(CAL_DEFAULT), "all"
    if s and s.value:
        parts = dict(x.split("=", 1) for x in s.value.split(";") if "=" in x)
        kinds = {k for k in parts.get("kinds", "").split(",") if k}
        scope = parts.get("scope", "all")
        # виды, появившиеся после сохранения настроек (например «ITP», 23.11.2026), включены по умолчанию
        known = set(parts["known"].split(",")) if "known" in parts else {k for k, *_ in CAL_KINDS if k != "itp"}
        kinds |= {k for k in CAL_DEFAULT if k not in known}
    return {"kinds": kinds, "scope": scope}


def events(start: date, end: date, settings=None) -> list:
    """События периода по настройке пользователя: свои задачи и риски + данные проектов в работе (все или «мои» —
    где он руководитель проекта). kind: task | plan | fact | ship | deadline | lead | otk | coop | risk."""
    from .models import PartOrder, WsRisk
    from .planning import rows as plan_rows

    cfg = settings or cal_settings()
    on = cfg["kinds"]
    out = []
    today = _today()
    if "task" in on:
        from .qsp_migrate import completed_project_ids

        import re

        from .models import Itp

        closed = completed_project_ids()  # 25.11.2026: задача по изделию / заказу в архиве — серым («можно забыть»)
        closed_orders = {i.number for i in Itp.query.filter(Itp.closed_at.isnot(None))}

        def _arch(t):
            if t.project_id in closed:
                return True  # авто-задачи из карточки заказа — номер заказа в названии («Заказ 26098: …», «ITP 26098: …»)
            return any(n in closed_orders for n in re.findall(r"(?:Заказ|ITP)\s+(\d+)", t.title or ""))

        for t in WsTask.query.filter(WsTask.owner_id == current_user.id, WsTask.due.isnot(None),
                                     WsTask.due >= start, WsTask.due <= end):
            if t.status == "done" and not done_recent(t):
                continue  # выполнена больше 2 месяцев назад — только в базе
            out.append({"d": t.due, "kind": "task", "title": t.title, "done": t.status == "done",
                        "late": t.status != "done" and t.due < today, "task": t,
                        "arch": _arch(t), "sub": t.project.number if t.project else ""})
    from .itp import pm_sees

    rows = [r for r in plan_rows() if pm_sees(current_user, r["p"])]  # РП — свои и ничьи
    if cfg["scope"] == "mine":
        rows = [r for r in rows if any(m.user_id == current_user.id and m.role_key == "pm" for m in r["p"].members)]
    ids = {r["p"].id for r in rows}
    for r in rows:
        p = r["p"]
        for c in r["cells"]:
            pl = c["plan"]
            if "plan" in on and pl and start <= pl.plan_date <= end:
                out.append({"d": pl.plan_date, "kind": "plan", "title": f"{p.number} · {c['label']}",
                            "done": bool(c["fact"]), "late": c["late"], "project": p})
            f = c["fact"]
            if "fact" in on and isinstance(f, date) and start <= f <= end:
                out.append({"d": f, "kind": "fact", "title": f"{p.number} · {c['label']} — выполнено", "done": True,
                            "late": False, "project": p})
        sf = _parse_file_date(r["pr"].ship_date)
        if "ship" in on and sf and start <= sf <= end:
            out.append({"d": sf, "kind": "ship", "title": f"{p.number} · отгрузка по файлу", "done": False,
                        "late": False, "project": p})
        if "lead" in on and r["lead"] and start <= r["lead"].plan_date <= end:
            out.append({"d": r["lead"].plan_date, "kind": "lead", "title": f"{p.number} · оценка производства",
                        "done": False, "late": False, "project": p})
        wo = p.work_order
        if "deadline" in on and wo and wo.deadline and start <= wo.deadline <= end:
            out.append({"d": wo.deadline, "kind": "deadline", "title": f"{p.number} · срок изготовления",
                        "done": False, "late": wo.deadline < today, "project": p})
    if "otk" in on:
        otk = {}
        for e in OtkEntry.query.filter(OtkEntry.plan_date != ""):
            d = _date(e.plan_date)
            if d and start <= d <= end and not e.qc_at:
                p = e.component.product.project
                if p.id in ids:
                    otk.setdefault((d, p.id), [p, 0])[1] += 1
        for (d, _), (p, n) in otk.items():
            out.append({"d": d, "kind": "otk", "title": f"{p.number} · проверка ОТК ({n})", "done": False,
                        "late": d < today, "project": p})
    if "coop" in on:
        coop = {}
        from .models import Part

        for part in Part.query.join(PartOrder, PartOrder.part_id == Part.id).filter(PartOrder.expected != ""):
            d = _date(part.order.expected)
            if d and start <= d <= end and not part.received_at and part.project_id in ids:
                coop.setdefault((d, part.project_id), [part.project, 0])[1] += 1
        for (d, _), (p, n) in coop.items():
            out.append({"d": d, "kind": "coop", "title": f"{p.number} · приход деталей ВК ({n})", "done": False,
                        "late": d < today, "project": p})
    if "itp" in on:  # ITP (23.11.2026): даты пунктов контроля и согласования — ITP, которые видит пользователь
        from .itp import all_data, visible
        from .models import Itp

        for i, data in ((i, d) for i in visible(current_user, Itp.query.filter(Itp.closed_at.is_(None)).all())
                        for _p, d in all_data(i)):
            for si, s in enumerate(data["sections"], 1):
                for ii, it in enumerate(s["items"], 1):
                    d = _date(it.get("date") or "")
                    if not d or not (start <= d <= end) or not (it.get("act") or "").strip():
                        continue
                    point = " · H покупателя" if "H" in (it.get("pur") or "") else (
                        " · W покупателя" if "W" in (it.get("pur") or "") else "")
                    st = it.get("st") or "Открыто"
                    out.append({"d": d, "kind": "itp", "title": f"ITP {i.number} · {si}.{ii} {it['act'][:60]}{point}",
                                "done": st in ("Принято", "Н/П"), "late": d < today and st not in ("Принято", "Н/П"),
                                "sub": st})
            if i.order is not None and i.order.contract_date and start <= i.order.contract_date <= end:
                out.append({"d": i.order.contract_date, "kind": "itp", "title": f"Заказ {i.number} · поставка по договору",
                            "done": False, "late": i.order.contract_date < today, "sub": i.customer or ""})
            for key, label in (("pur", "утверждение покупателем"), ("sup", "принят поставщиком"),
                               ("tp", "утверждение 3-й стороной"), ("cl", "рассмотрение заказчиком")):
                d = _date((data["appr"].get(key) or {}).get("d") or "")
                if d and start <= d <= end:
                    out.append({"d": d, "kind": "itp", "title": f"ITP {i.number} · {label}", "done": False,
                                "late": False, "sub": ""})
    if "dept" in on:
        out += [e for e in dept_events() if start <= e["d"] <= end or e["late"]]
    if "risk" in on:
        for rk in WsRisk.query.filter(WsRisk.owner_user_id == current_user.id, WsRisk.status != "closed",
                                      WsRisk.due.isnot(None), WsRisk.due >= start, WsRisk.due <= end):
            if risk_done(rk):
                continue
            out.append({"d": rk.due, "kind": "risk", "title": f"Риск: {rk.title}", "done": False,
                        "late": rk.due < today, "project": rk.project, "sub": rk.level[1]})
    order = {k: i for i, (k, *_ ) in enumerate(CAL_KINDS)}
    out.sort(key=lambda e: (e["d"], order.get(e["kind"], 99), e["title"]))
    return out


def _dkind(user) -> str:
    """Какой отдел ведёт пользователь в «Канбане отдела»: design | tech | svar | supply | master | lead | ''."""
    from .models import ROLE_BLANK, ROLE_DESIGN, ROLE_LEAD, ROLE_SUPPLY, ROLE_SVAR, ROLE_TECHHEAD

    code = user.dept_role_code
    if user.role == ROLE_TECHHEAD:
        return "tech"
    if user.role == ROLE_LEAD:
        return "lead"
    if user.role == ROLE_SUPPLY:
        return "supply"
    if user.role == ROLE_DESIGN and user.is_head:
        return "design"
    if user.role == ROLE_SVAR and (code == "svar_head" or user.is_head):
        return "svar"
    if user.role == ROLE_BLANK and user.is_head:
        return "master"
    return ""


def dept_events(user=None) -> list:
    """События «что ждёт отдел» (24.11.2026) — для календаря и счётчика «Канбана отдела». Дата — с какого дня ждёт;
    late — ждёт дольше 1 дня."""
    from .models import Itp, Part

    user = user or current_user
    kind = _dkind(user)
    if not kind:
        return []
    today = _today()
    out = []

    from .summary import project_stats

    st = project_stats()  # изделие отгружено / закрыто / BOM в архиве — напоминаний нет (24.11.2026)

    def add(d, title, p=None, sub=""):
        if p is not None and st[p.id].completed:
            return
        d = to_local(d).date() if isinstance(d, datetime) else (d or today)
        out.append({"d": d, "kind": "dept", "title": title, "done": False, "late": (today - d).days > 1,
                    "project": p, "sub": sub})

    orders = Itp.query.filter(Itp.closed_at.is_(None)).all()
    from .itp import not_needed, project_svar

    if kind == "design":
        for i in orders:
            if i.handed_to == "design" and i.member("design") is None:
                add(i.handed_at, f"Заказ {i.number}: назначить конструктора")
    elif kind == "tech":
        for i in orders:
            if i.tech_open and i.member("tech") is None and not i.projects:
                add(i.design_done_at or i.handed_at, f"Заказ {i.number}: назначить технолога")
        for p in Project.query.all():
            if p.products and p.release is None and (p.bom is None or p.itp_link is not None):
                add(p.created_at, f"{p.number}: чертежи не выданы в производство", p)
    elif kind == "svar":
        for i in orders:
            if i.tech_open and i.wps_skip is None and not not_needed(i):
                for p in i.projects:
                    if project_svar(p) is None:
                        add(p.created_at, f"{p.number}: нужен инженер по сварке", p)
                    elif p.wps_ready is None and p.release is not None:
                        add(p.release.at if hasattr(p.release, "at") else p.created_at,
                            f"{p.number}: журнал WPS не готов", p)
    elif kind == "supply":
        waiting = {}
        for part in Part.query.all():
            if part.stage == "order":
                waiting.setdefault(part.project_id, [part.project, 0])[1] += 1
        for p, n in waiting.values():
            add(today, f"{p.number}: заказать детали ВК ({n})", p)
    elif kind == "master":
        for p in Project.query.all():
            if p.release is not None and p.launch is None and p.products:
                add(getattr(p.release, "at", None) or p.created_at, f"{p.number}: запустить в производство", p)
    elif kind == "lead":
        for p in Project.query.all():
            if p.launch is not None and not p.assignments and p.products:
                add(p.launch.launched_at, f"{p.number}: назначить бригаду", p)
    return out


def dept_counter() -> int:
    """Счётчик пункта «Канбан отдела»: события отдела, которые ждут дольше дня, + просроченные / сегодняшние задачи."""
    today = _today()
    n = sum(1 for e in dept_events() if e["late"])
    n += WsTask.query.filter(WsTask.owner_id == current_user.id, WsTask.status != "done", WsTask.due.isnot(None),
                             WsTask.due <= today).count()
    return n


DONE_MONTHS_DEFAULT = 4  # решение владельца 24.11.2026: выполненное видно 4 месяца (IT меняет), дальше — только в базе


def done_months() -> int:
    """Сколько месяцев показывать выполненное (задачи, «отгружено»): Setting `vis.done_months`, задаёт IT."""
    from .models import Setting

    s = db.session.get(Setting, "vis.done_months")
    try:
        return max(1, min(60, int(s.value))) if s and s.value else DONE_MONTHS_DEFAULT
    except ValueError:
        return DONE_MONTHS_DEFAULT


def done_since():
    """Граница: выполненное раньше этой даты (UTC) в приложении не показывается."""
    return now_utc() - timedelta(days=30 * done_months())


def done_recent(t) -> bool:
    """Выполненная задача ещё видна в приложении (выполнена не раньше done_months() месяцев назад)."""
    return t.done_at is None or t.done_at >= done_since()


def my_delegations(user) -> list:
    """«Поручения моим людям»: задачи, которые пользователь передал, — кому, срок, сделано или нет."""
    from .models import WsTaskDelegate

    from .qsp_migrate import completed_project_ids

    closed = completed_project_ids()  # 25.11.2026: выполненное поручение по заказу в архиве — не показывать совсем
    rows = WsTaskDelegate.query.filter_by(by_id=user.id).order_by(WsTaskDelegate.at.desc()).limit(60).all()
    out = [{"t": d.task, "who": db.session.get(UserModel, d.task.owner_id), "at": d.at} for d in rows
           if d.task and (d.task.status != "done" or (done_recent(d.task) and d.task.project_id not in closed))]
    out.sort(key=lambda x: (x["t"].status == "done", x["t"].due or date.max))
    return out


@bp.route("/ws/calendar-settings", methods=["GET", "POST"])
@tasks_required
def calendar_settings():
    """Что показывать в календаре (как «Права доступа» у IT — переключатели): виды событий из базы и проекты."""
    from .models import Setting

    if request.method == "POST":
        kinds = [k for k, *_ in CAL_KINDS if request.form.get(f"k_{k}")]
        scope = "mine" if request.form.get("scope") == "mine" else "all"
        key = f"ws.cal.{current_user.id}"
        s = db.session.get(Setting, key) or Setting(key=key, value="")
        s.value = f"kinds={','.join(kinds)};scope={scope};known={','.join(k for k, *_ in CAL_KINDS)}"
        db.session.add(s)
        db.session.commit()
        flash("Настройки календаря сохранены.", "success")
        return redirect(url_for(home_ep(), v="cal"))
    return render_template("ws_cal_settings.html", kinds=CAL_KINDS, cfg=cal_settings())

def month_grid(year: int, month: int, evs: list):
    by = {}
    for e in evs:
        by.setdefault(e["d"], []).append(e)
    weeks = []
    for wk in _cal.Calendar(firstweekday=0).monthdatescalendar(year, month):
        weeks.append([{"d": d, "in": d.month == month, "ev": by.get(d, [])} for d in wk])
    return weeks


# ---------------------------------------------------------------- главная

@bp.get("/ws")
@tasks_required
def home():
    from .menu import can

    if not can(current_user, "ws"):
        return redirect(url_for("ws.dept", **request.args))
    return _home(dept=False)


@bp.get("/dept")
@module_required("dkb")
def dept():
    """«Канбан отдела» (24.11.2026): задачи, календарь с событиями своего отдела, «Поручения моим людям»."""
    return _home(dept=True)


def _home(dept=False):
    from .chain import safe_sync

    safe_sync()  # задачи цепочки заказа (25.11.2026)
    today = _today()
    view = request.args.get("v", "cal")
    try:
        y, m = (int(x) for x in request.args.get("m", f"{today.year}-{today.month}").split("-"))
        date(y, m, 1)
    except ValueError:
        y, m = today.year, today.month
    first = date(y, m, 1)
    grid_start = first - timedelta(days=first.weekday())
    grid_end = grid_start + timedelta(days=41)
    evs = events(min(grid_start, today), max(grid_end, today + timedelta(days=14)))
    weeks = month_grid(y, m, [e for e in evs if grid_start <= e["d"] <= grid_end])
    agenda = [e for e in evs if today - timedelta(days=30) <= e["d"] <= today + timedelta(days=14)
              and not e["done"] and (e["d"] >= today or e["late"])]
    tasks = WsTask.query.filter_by(owner_id=current_user.id).order_by(WsTask.sort, WsTask.due.is_(None), WsTask.due,
                                                                     WsTask.id).all()
    open_t = [t for t in tasks if t.status != "done"]
    counts = {"late": sum(1 for t in open_t if t.due and t.due < today),
              "today": sum(1 for t in open_t if t.due == today),
              "week": sum(1 for t in open_t if t.due and today < t.due <= today + timedelta(days=7)),
              "inbox": sum(1 for t in open_t if t.status == "inbox")}
    groups = [("late", "Просрочено", [t for t in open_t if t.due and t.due < today]),
              ("today", "Сегодня", [t for t in open_t if t.due == today]),
              ("week", "Ближайшие 7 дней", [t for t in open_t if t.due and today < t.due <= today + timedelta(days=7)]),
              ("later", "Позже", [t for t in open_t if t.due and t.due > today + timedelta(days=7)]),
              ("nodate", "Без срока", [t for t in open_t if not t.due]),
              ("done", "Архив — выполненные", sorted([t for t in tasks if t.status == "done" and done_recent(t)],
                                                      key=lambda t: t.done_at or t.created_at, reverse=True))]
    # матрица Эйзенхауэра: срочно = срок не позже чем через 2 дня (или прошёл), важно = «важная»
    soon = today + timedelta(days=2)
    urgent = lambda t: bool(t.due and t.due <= soon)  # noqa: E731
    eis = [("do", "Срочно и важно", "сделать сейчас", [t for t in open_t if t.priority and urgent(t)]),
           ("plan", "Важно, не срочно", "запланировать", [t for t in open_t if t.priority and not urgent(t)]),
           ("delegate", "Срочно, не важно", "делегировать", [t for t in open_t if not t.priority and urgent(t)]),
           ("later", "Не срочно, не важно", "отложить или убрать", [t for t in open_t if not t.priority and not urgent(t)])]
    prev_m = (first - timedelta(days=1)).replace(day=1)
    next_m = (first + timedelta(days=32)).replace(day=1)
    uc = db.session.get(UserContact, current_user.id)
    projects = Project.query.order_by(Project.number).all()
    return render_template("ws_home.html", view=view, today=today, y=y, m=m, month_name=MONTHS[m], weeks=weeks,
                           weekdays=WEEKDAYS, prev_m=f"{prev_m.year}-{prev_m.month}",
                           next_m=f"{next_m.year}-{next_m.month}", agenda=agenda, tasks=tasks,
                           columns=[(k, t, [x for x in tasks if x.status == k and (k != "done" or done_recent(x))])
                                    for k, t in TASK_STATUSES],  # «Готово» — выполненные за 2 месяца
                           groups=groups, eis=eis, counts=counts, statuses=TASK_STATUSES, email=uc.email if uc else "",
                           projects=projects, new_due=request.args.get("due", ""), cal_kinds=CAL_KINDS,
                           delegates=delegates(current_user),
                           repeats=TASK_REPEATS, dept=dept, home_ep=home_ep(),
                           dlg=my_delegations(current_user),
                           lights=None if dept else _home_lights(),
                           cal_on=cal_settings()["kinds"])


def _back(default_view="cal"):
    v = request.form.get("v") or default_view
    m = request.form.get("m") or None
    return redirect(url_for(home_ep(), v=v, m=m, _anchor=request.form.get("a") or None))


def _fill_task(t):
    t.title = " ".join((request.form.get("title") or "").split())[:300] or t.title
    t.notes = (request.form.get("notes") or "").strip()[:4000]
    st = request.form.get("status")
    if st in STATUS_KEYS:
        _set_status(t, st)
    t.priority = 1 if request.form.get("priority") else 0
    new_due = _date(request.form.get("due"))
    if new_due != t.due:
        t.due, t.mail_due_at, t.mail_late_at, t.mail_error = new_due, None, None, ""
    pid = request.form.get("project_id", type=int)
    t.project_id = pid if pid and db.session.get(Project, pid) else None
    t.remind = bool(request.form.get("remind")) if "remind_set" in request.form else t.remind
    if "repeat" in request.form:
        _set_repeat(t, request.form.get("repeat") or "")


def _set_repeat(t, rule):
    from .models import TASK_REPEATS, WsTaskRepeat

    if rule not in dict(TASK_REPEATS):
        return
    if not t.id:
        db.session.add(t)
        db.session.flush()
    if not rule:
        if t.repeat is not None:
            db.session.delete(t.repeat)
    elif t.repeat is None:
        db.session.add(WsTaskRepeat(task_id=t.id, rule=rule))
    else:
        t.repeat.rule = rule


from .models import User as UserModel  # noqa: E402


def _set_status(t, st):
    if st == t.status:
        return
    t.status = st
    t.done_at = now_utc() if st == "done" else None
    dl = t.delegated_from if t.id else None
    if st == "done" and dl is not None and dl.from_task is not None and dl.from_task.status != "done":
        src = dl.from_task  # поручение выполнено — у поручившего задача закрыта, видно кто и когда
        src.status, src.done_at = "done", now_utc()
        who = db.session.get(UserModel, t.owner_id)
        src.notes = (f"Выполнено: {who.display_name if who else ''}, {to_local(now_utc()):%d.%m.%Y %H:%M}"
                     + (f"\n{src.notes}" if src.notes else ""))[:4000]
    if st == "done" and t.id and t.repeat is not None:
        nt = repeat_next(t)  # повторяющаяся — следующая задача с новым сроком
        if nt is not None:
            flash(f"Следующая «{nt.title}» — на {nt.due:%d.%m.%Y}.", "success")


@bp.post("/ws/task")
@tasks_required
def task_add():
    title = " ".join((request.form.get("title") or "").split())[:300]
    if not title:
        flash("Введите название задачи.", "danger")
        return _back()
    t = WsTask(owner_id=current_user.id, title=title, status="inbox", remind=True)
    _fill_task(t)
    if request.form.get("status") not in STATUS_KEYS:
        t.status = "inbox"
    db.session.add(t)
    db.session.commit()
    flash(f"Задача «{t.title}» добавлена" + (f", срок {t.due.strftime('%d.%m.%Y')}." if t.due else "."), "success")
    return _back()


@bp.post("/ws/task/<int:tid>")
@tasks_required
def task_save(tid):
    t = _mine(WsTask, tid)
    if request.form.get("delete"):
        db.session.delete(t)
        db.session.commit()
        flash("Задача удалена.", "success")
        return _back()
    _fill_task(t)
    db.session.commit()
    flash("Задача сохранена.", "success")
    return _back()


def delegates(user) -> list:
    """Кому можно передать задачу (решение владельца 24.11.2026). Руководитель проекта и маркетинг — любому сотруднику.
    Руководители отделов, снабжение, мастер, руководитель производства («Канбан отдела») — всем, КРОМЕ маркетинга,
    руководителей проектов и руководителей отделов; исключение — руководителю производства и руководителю сварочного
    отдела передавать можно. IT и себе — никогда. У кого нет «Рабочего пространства» — в меню «Мои задачи»."""
    from .models import ROLE_IT, ROLE_LEAD, ROLE_MARKETING, ROLE_PM, User

    def ok(u):
        if u.id == user.id or not u.is_active or u.role == ROLE_IT:
            return False
        if user.role in (ROLE_PM, ROLE_MARKETING):
            return True
        if u.role == ROLE_LEAD or u.dept_role_code == "svar_head":
            return True
        return u.role not in (ROLE_MARKETING, ROLE_PM) and not u.is_head

    return [u for u in User.query.order_by(User.full_name, User.username).all() if ok(u)]


def _mail_delegated(task, user) -> None:
    """Письмо исполнителю о переданной задаче (личный e-mail из карточки пользователя). Без адреса — не отправляется;
    ошибка — в задачу (mail_error)."""
    from .mailtpl import render
    from .notifications import _send_smtp

    uc = db.session.get(UserContact, user.id)
    if not uc or not (uc.email or "").strip():
        flash(f"У {user.display_name} нет личного e-mail — письмо не отправлено, задача видна в «Мои задачи».", "info")
        return
    base = current_app.config.get("BASE_URL") or request.host_url.rstrip("/")
    subject, body = render("task_delegated", title=task.title, who=current_user.display_name,
                           due=task.due.strftime("%d.%m.%Y") if task.due else "—",
                           project=task.project.number if task.project else "—", notes=task.notes or "—",
                           link=f"{base}/tasks")
    try:
        _send_smtp(uc.email.strip(), subject, body)
        task.mail_error = ""
    except Exception as exc:  # noqa: BLE001 — передача задачи не должна падать из-за почты
        task.mail_error = str(exc)[:500]
    db.session.commit()


@bp.get("/tasks")
@login_required
def my_tasks():
    """«Мои задачи» — поручения от других (делегированные задачи): у любого сотрудника, даже без «Рабочего
    пространства». «Выполнено» — у поручившего задача закрывается сама."""
    from .chain import safe_sync

    safe_sync()  # задачи цепочки заказа — по состоянию заказов (25.11.2026)
    rows = WsTask.query.filter_by(owner_id=current_user.id).all()
    mine = [t for t in rows if t.delegated_from is not None]
    open_t = sorted([t for t in mine if t.status != "done"], key=lambda t: (t.due or date.max, t.id))
    done_t = sorted([t for t in mine if t.status == "done" and done_recent(t)],  # выполненные — 2 месяца
                    key=lambda t: t.done_at or t.created_at, reverse=True)
    return render_template("ws_my_tasks.html", open_t=open_t, done_t=done_t, today=_today())


@bp.post("/tasks/<int:tid>/done")
@login_required
def my_task_done(tid):
    t = WsTask.query.filter_by(id=tid, owner_id=current_user.id).first_or_404()
    if not (request.form.get("undo") and t.status == "done"):
        from .chain import check_done  # цепочка заказа (25.11.2026): «Готово» с условием

        ok, msg = check_done(t, current_user)
        if not ok:
            flash(msg, "warning")
            return redirect(url_for("ws.my_tasks"))
        if msg:
            flash(msg, "info")
    _set_status(t, "wait" if request.form.get("undo") and t.status == "done" else "done")
    if t.status != "done" and t.delegated_from is not None and t.delegated_from.from_task is not None:
        src = t.delegated_from.from_task
        if src.status == "done":
            src.status, src.done_at = "wait", None
        t.status = "inbox"
    db.session.commit()
    from .chain import safe_sync

    safe_sync()  # «Готово» по цепочке заказа — следующий шаг (25.11.2026)
    flash(f"«{t.title}»: " + ("выполнено — поручивший увидит это у себя." if t.status == "done" else "снова в работе."),
          "success")
    return redirect(url_for("ws.my_tasks"))


def my_tasks_open(user) -> int:
    """Число открытых поручений пользователя (счётчик пункта меню «Мои задачи»)."""
    from .models import WsTaskDelegate

    return WsTask.query.join(WsTaskDelegate, WsTaskDelegate.task_id == WsTask.id).filter(
        WsTask.owner_id == user.id, WsTask.status != "done").count()


@bp.post("/ws/task/<int:tid>/delegate")
@tasks_required
def task_delegate(tid):
    """«Передать» (делегировать): копия задачи — исполнителю во «Входящие» (срок, проект, заметки); у себя задача
    переходит в «Ожидание» и закроется сама, когда исполнитель отметит «Готово»."""
    from .models import User, WsTaskDelegate

    t = _mine(WsTask, tid)
    u = db.session.get(User, request.form.get("user_id", type=int) or -1)
    if u is None or u not in delegates(current_user):
        flash("Выберите сотрудника.", "warning")
        return _back(request.form.get("v") or "matrix")
    nt = WsTask(owner_id=u.id, title=t.title, status="inbox", priority=t.priority, due=t.due, project_id=t.project_id,
                remind=True, notes=(f"Поручил(а): {current_user.display_name}" + (f"\n{t.notes}" if t.notes else ""))[:4000])
    db.session.add(nt)
    db.session.flush()
    db.session.add(WsTaskDelegate(task_id=nt.id, from_task_id=t.id, by_id=current_user.id))
    t.status = "wait"
    t.notes = (f"Передано: {u.display_name}, {to_local(now_utc()):%d.%m.%Y}" + (f"\n{t.notes}" if t.notes else ""))[:4000]
    db.session.commit()
    _mail_delegated(nt, u)
    flash(f"«{t.title}» передано: {u.display_name}. У вас — в «Ожидании», закроется, когда исполнитель отметит «Готово».",
          "success")
    return _back(request.form.get("v") or "matrix")


@bp.post("/ws/task/<int:tid>/status")
@tasks_required
def task_status(tid):
    """Перенос карточки (канбан: перетаскивание или кнопки; список дел: галочка «готово»)."""
    t = _mine(WsTask, tid)
    st = request.form.get("status")
    if st not in STATUS_KEYS:
        abort(400)
    if st == "done" and t.status != "done":
        from .chain import check_done  # цепочка заказа (25.11.2026): «Готово» с условием

        ok, msg = check_done(t, current_user)
        if not ok:
            if request.headers.get("X-Requested-With") == "fetch":
                return {"ok": False, "error": msg}, 409
            flash(msg, "warning")
            return _back(request.form.get("v") or "kanban")
        if msg:
            flash(msg, "info")
    _set_status(t, st)
    db.session.commit()
    if st == "done":
        from .chain import safe_sync

        safe_sync()  # «Готово» по цепочке заказа — следующий шаг (25.11.2026)
    if request.headers.get("X-Requested-With") == "fetch":
        return {"ok": True, "status": t.status}
    return _back(request.form.get("v") or "kanban")


@bp.post("/ws/email")
@tasks_required
def save_email():
    uc = db.session.get(UserContact, current_user.id) or UserContact(user_id=current_user.id)
    uc.email = (request.form.get("email") or "").strip()[:200]
    db.session.add(uc)
    db.session.commit()
    flash("Адрес для напоминаний сохранён." if uc.email else "Адрес для напоминаний убран.", "success")
    return _back("todo")


# ---------------------------------------------------------------- экспорт календаря (.ics)

def parse_ics(text: str, start=None) -> list:
    """События из файла iCalendar: [{uid, d (дата начала), title, notes}]. Повторяющиеся события — только первая
    дата; события раньше start пропускаются; свои выгруженные события APL (UID …@apl-production) — тоже."""
    lines = []
    for raw in text.replace("\r\n", "\n").split("\n"):
        if raw[:1] in (" ", "\t") and lines:  # перенос длинной строки (RFC 5545)
            lines[-1] += raw[1:]
        else:
            lines.append(raw.rstrip("\r"))

    def unesc(s):
        return s.replace("\\n", "\n").replace("\\N", "\n").replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\")

    out, ev = [], None
    for ln in lines:
        if ln == "BEGIN:VEVENT":
            ev = {}
        elif ln == "END:VEVENT" and ev is not None:
            if ev.get("d") and ev.get("title") and not ev.get("uid", "").endswith("@apl-production") \
                    and (start is None or ev["d"] >= start):
                ev.setdefault("uid", f"{ev['d']:%Y%m%d}-{ev['title']}"[:300])
                out.append(ev)
            ev = None
        elif ev is not None and ":" in ln:
            name, val = ln.split(":", 1)
            key = name.split(";", 1)[0].upper()
            if key == "DTSTART":
                try:
                    ev["d"] = datetime.strptime(val.strip()[:8], "%Y%m%d").date()
                except ValueError:
                    pass
            elif key == "SUMMARY":
                ev["title"] = " ".join(unesc(val).split())[:300]
            elif key == "DESCRIPTION":
                ev["notes"] = unesc(val).strip()[:4000]
            elif key == "UID":
                ev["uid"] = val.strip()[:300]
    return out


@bp.post("/ws/calendar-import")
@tasks_required
def calendar_import():
    """«⬆ Из Google Календаря»: файл .ics (Google Календарь → Настройки → Импорт и экспорт → Экспорт; или .ics
    одного календаря) → задачи со сроком в «Рабочем пространстве» (статус «Входящие»). События за последние 30 дней
    и будущие; повторная загрузка того же файла дублей не создаёт."""
    from .models import WsTask, WsTaskImport

    f = request.files.get("file")
    raw = f.read(5 * 1024 * 1024 + 1) if f else b""
    if not raw or len(raw) > 5 * 1024 * 1024:
        flash("Выберите файл календаря .ics (до 5 МБ).", "danger")
        return redirect(url_for(home_ep()))
    if raw[:2] == b"PK":  # Google отдаёт zip с .ics внутри
        import io
        import zipfile

        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                raw = b"\n".join(z.read(n)[:5 * 1024 * 1024] for n in z.namelist() if n.lower().endswith(".ics"))
        except zipfile.BadZipFile:
            raw = b""
    text = raw.decode("utf-8", errors="replace")
    if "BEGIN:VCALENDAR" not in text:
        flash("Это не файл календаря (.ics).", "danger")
        return redirect(url_for(home_ep()))
    have = {x.uid for x in WsTaskImport.query.filter_by(owner_id=current_user.id)}
    n = 0
    for ev in parse_ics(text, _today() - timedelta(days=30)):
        if ev["uid"] in have:
            continue
        t = WsTask(owner_id=current_user.id, title=ev["title"], notes=ev.get("notes", ""), due=ev["d"], status="inbox")
        db.session.add(t)
        db.session.flush()
        db.session.add(WsTaskImport(task_id=t.id, owner_id=current_user.id, uid=ev["uid"]))
        have.add(ev["uid"])
        n += 1
    db.session.commit()
    flash(f"Из календаря загружено задач: {n}." if n else "Новых событий в файле нет (уже загружены или прошли).",
          "success" if n else "info")
    return redirect(url_for(home_ep()))

def _ics_escape(s: str) -> str:
    return (s or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


@bp.get("/ws/calendar.ics")
@tasks_required
def calendar_ics():
    """Файл календаря iCalendar: задачи со сроком и данные проектов (−30 … +365 дней). Google Календарь:
    «Настройки → Импорт и экспорт → Импорт» (или Outlook / телефон — открыть файл)."""
    today = _today()
    base = current_app.config.get("BASE_URL") or request.host_url.rstrip("/")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//APL Production//Workspace//RU", "CALSCALE:GREGORIAN",
             "X-WR-CALNAME:APL Production"]
    stamp = now_utc().strftime("%Y%m%dT%H%M%SZ")
    kinds = {"task": "Задача", "risk": "Срок мер по риску", "plan": "Веха (план)", "ship": "Отгрузка по файлу", "lead": "Оценка производства",
             "otk": "Проверка ОТК (план)"}
    for i, e in enumerate(events(today - timedelta(days=30), today + timedelta(days=365))):
        uid = f"{e['kind']}-{e['task'].id if e['kind'] == 'task' else (e['project'].id if e.get('project') else i)}" \
              f"-{e['d']:%Y%m%d}-{i}@apl-production"
        link = f"{base}/projects/{e['project'].id}" if e.get("project") else f"{base}/ws"
        desc = kinds[e["kind"]] + ("" if not e.get("task") or not e["task"].notes else f": {e['task'].notes}")
        lines += ["BEGIN:VEVENT", f"UID:{uid}", f"DTSTAMP:{stamp}", f"DTSTART;VALUE=DATE:{e['d']:%Y%m%d}",
                  f"DTEND;VALUE=DATE:{e['d'] + timedelta(days=1):%Y%m%d}",
                  f"SUMMARY:{_ics_escape(('✓ ' if e['done'] else '') + e['title'])}",
                  f"DESCRIPTION:{_ics_escape(desc + chr(10) + link)}", f"URL:{link}", "END:VEVENT"]
    lines.append("END:VCALENDAR")
    body = "\r\n".join(lines) + "\r\n"
    return Response(body, mimetype="text/calendar; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename=apl-calendar-{today:%Y%m%d}.ics"})


# ---------------------------------------------------------------- напоминания по задачам

def task_reminders(now=None) -> int:
    """Письмо владельцу задачи (личный e-mail из «Рабочего пространства»): в день срока и один раз, если срок прошёл.
    Без адреса письма нет. Отправка — тем же SMTP, что остальные письма; ошибка пишется в задачу (mail_error)."""
    from .mailtpl import render
    from .notifications import _send_smtp

    now = now or now_utc()
    today = to_local(now).date()
    base = current_app.config.get("BASE_URL") or ""
    n = 0
    q = WsTask.query.filter(WsTask.status != "done", WsTask.remind.is_(True), WsTask.due.isnot(None),
                            WsTask.due <= today)
    for t in q:
        uc = db.session.get(UserContact, t.owner_id)
        if not uc or not uc.email:
            continue
        kind = "late" if t.due < today else "due"
        if (kind == "due" and t.mail_due_at) or (kind == "late" and t.mail_late_at):
            continue
        lid = "task_late" if kind == "late" else "task_due"
        subject, body = render(lid, title=t.title, due=t.due.strftime("%d.%m.%Y"),
                               project=t.project.number if t.project else "—", notes=t.notes or "—",
                               days=(today - t.due).days, link=f"{base}/ws?v=todo")
        if kind == "late":
            t.mail_late_at = now
        else:
            t.mail_due_at = now
        try:
            _send_smtp(uc.email, subject, body)
            t.mail_error = ""
            n += 1
        except Exception as exc:  # noqa: BLE001 — напоминание не должно ломать страницы
            t.mail_error = str(exc)[:500]
    db.session.commit()
    return n


# ---------------------------------------------------------------- реестры: контакты, документы, расчёты

# поле: (ключ, подпись, тип, в таблице?)  тип: text | long | email | tel | url | date | num | proj
REGISTERS = {
    "contacts": {
        "module": "wscont", "model": WsContact, "title": "Контакты", "one": "контакт",
        "sub": "своя база контактов: заказчики, поставщики, партнёры",
        "fields": [("name", "Имя", "text", True), ("company", "Компания", "text", True), ("role", "Роль", "text", True),
                   ("email", "E-mail", "email", True), ("phone", "Телефон", "tel", True),
                   ("lang", "Язык общения", "text", True), ("projects", "Проекты", "proj", True),
                   ("linkedin", "LinkedIn", "url", False), ("site", "Сайт компании", "url", False),
                   ("notes", "Заметки", "long", False)],
        "suggest": {"lang": ["русский", "английский", "эстонский", "финский", "шведский", "немецкий"]},
    },
    "documents": {
        "module": "wsdocs", "model": WsDocument, "title": "Документы", "one": "документ",
        "sub": "документы проектов: ссылки, Google Drive, файлы",
        # общие (решение владельца 22.11.2026): документы проекта видят все, у кого модуль «Документы»; меняет —
        # тот, кто добавил; проект обязателен (выбор из списка), документы — и в карточке проекта
        "shared": True, "need_project": True,
        "fields": [("name", "Название", "text", True), ("doc_type", "Тип документа", "text", True),
                   ("category", "Категория", "text", True), ("number", "Номер документа", "text", True),
                   ("projects", "Проекты", "projsel", True), ("received", "Дата получения", "date", True),
                   ("status", "Статус", "text", True), ("lang", "Язык", "text", False),
                   ("link", "Ссылка", "url", False), ("gdrive", "Google Drive", "url", False),
                   ("description", "Описание", "long", False)],
        "suggest": {"doc_type": ["Чертёж", "Спецификация", "Договор", "Заказ", "Сертификат материала 3.1",
                                 "Протокол ОТК", "Протокол NDT", "Упаковочный лист", "CMR / накладная",
                                 "Декларация соответствия", "Счёт", "Письмо", "WPS", "Отчёт"],
                    "category": ["Техническая", "Коммерческая", "Качество", "Отгрузка"],
                    "status": ["Получен", "На согласовании", "Согласован", "Отправлен", "Архив"],
                    "lang": ["русский", "английский", "эстонский", "финский"]},
        "files": True,
    },
    "calcs": {
        "module": "wscalc", "model": WsCalc, "title": "Расчёты", "one": "расчёт",
        "sub": "стоимость и время по изделиям: план и факт",
        "fields": [("name", "Название", "text", True), ("calc_type", "Тип расчёта", "text", True),
                   ("client", "Клиент", "text", True), ("product", "Изделие", "text", True),
                   ("material", "Материал", "text", False), ("plan_cost", "Плановая стоимость, €", "num", True),
                   ("fact_cost", "Фактическая стоимость, €", "num", True), ("plan_hours", "Плановое время, ч", "num", True),
                   ("fact_hours", "Фактическое время, ч", "num", True), ("projects", "Проекты", "proj", True),
                   ("on_date", "Дата", "date", True), ("status", "Статус", "text", True),
                   ("excel_link", "Ссылка на файл Excel", "url", False), ("gdrive", "Google Drive", "url", False),
                   ("notes", "Заметки", "long", False)],
        "suggest": {"calc_type": ["Предварительный", "Коммерческое предложение", "Окончательный", "Перерасчёт"],
                    "status": ["Черновик", "Отправлен клиенту", "Согласован", "Закрыт"]},
        "totals": ["plan_cost", "fact_cost", "plan_hours", "fact_hours"],
    },
}


def _reg(key):
    r = REGISTERS.get(key)
    if r is None:
        abort(404)
    from .menu import can

    if not can(current_user, r["module"]):
        abort(403)
    return r


def _val(obj, f):
    v = getattr(obj, f[0])
    if f[2] == "date":
        return v.strftime("%d.%m.%Y") if v else ""
    if f[2] == "num":
        return "" if v is None else (f"{v:,.2f}".replace(",", " ").replace(".", ",").rstrip("0").rstrip(","))
    return v or ""


@bp.get("/ws/r/<key>")
@login_required
def reg_list(key):
    r = _reg(key)
    M = r["model"]
    from .models import User

    if key == "calcs" and auto_calcs(current_user):
        flash("Добавлены черновики расчётов по проектам, где вы руководитель проекта.", "success")
    q = (request.args.get("q") or "").strip().lower()
    pnum = (request.args.get("project") or "").strip()
    base = M.query if r.get("shared") else M.query.filter_by(owner_id=current_user.id)
    items = base.order_by(M.id.desc()).all()
    # архив реестра (решение владельца 24.11.2026): запись, у которой все изделия в архиве (отгружены / закрыты),
    # — во вкладке «Архив»; в основном списке только то, что относится к работе
    from .summary import project_stats

    stats = project_stats()
    pid_by_num = {p.number: p.id for p in Project.query.with_entities(Project.number, Project.id)}

    def _archived(o):
        nums = proj_list(getattr(o, "projects", "") or "")
        ids = [pid_by_num.get(n) for n in nums]
        return bool(nums) and all(i is not None and stats[i].completed for i in ids)

    arch = request.args.get("arch") == "1"
    n_arch = sum(1 for o in items if _archived(o))
    items = [o for o in items if _archived(o) == arch]
    proj_counts = {}
    for o in items:
        for n in proj_list(o.projects):
            proj_counts[n] = proj_counts.get(n, 0) + 1
    if pnum:
        items = [o for o in items if pnum in proj_list(o.projects)]
    if q:
        items = [o for o in items if q in " ".join(str(_val(o, f)) for f in r["fields"]).lower()]
    if request.args.get("xlsx"):
        return _xlsx(r, items)
    totals = {k: sum(getattr(o, k) or 0 for o in items) for k in r.get("totals", [])}
    edit_id = request.args.get("edit", type=int)
    edit = _mine(M, edit_id) if edit_id else None
    owners = {u.id: u for u in User.query.filter(User.id.in_({o.owner_id for o in items}))} if r.get("shared") else {}
    extra = {o.id: norm_hours(proj_list(o.projects)) for o in items} if key == "calcs" else None
    return render_template("ws_register.html", r=r, key=key, items=items, q=q, val=_val, totals=totals,
                           edit=edit, new=request.args.get("new") == "1" or edit is not None, pnum=pnum, extra=extra,
                           proj_counts=sorted(proj_counts.items()), owners=owners, proj_list=proj_list,
                           arch=arch, n_arch=n_arch,
                           projects=Project.query.order_by(Project.number.desc()).all())


def proj_list(raw) -> list:
    """«26098/01, 26100/01» → ["26098/01", "26100/01"]."""
    return [x.strip() for x in (raw or "").replace(";", ",").split(",") if x.strip()]


def project_documents(project) -> list:
    """Документы, привязанные к части проекта (для карточки проекта)."""
    return [d for d in WsDocument.query.order_by(WsDocument.received.desc(), WsDocument.id.desc())
            if project.number in proj_list(d.projects)]


@bp.post("/ws/r/<key>")
@bp.post("/ws/r/<key>/<int:oid>")
@login_required
def reg_save(key, oid=None):
    r = _reg(key)
    M = r["model"]
    obj = _mine(M, oid) if oid else M(owner_id=current_user.id)
    if oid and request.form.get("delete"):
        if getattr(obj, "stored_name", ""):
            _remove_file(obj.stored_name)
        db.session.delete(obj)
        db.session.commit()
        flash(f"Удалено: {obj.name}.", "success")
        return redirect(url_for("ws.reg_list", key=key))
    for k, _, t, _ in r["fields"]:
        raw = (request.form.get(k) or "").strip()
        if t == "projsel":  # проекты — выбор из списка (галочки)
            nums = {p.number for p in Project.query}
            setattr(obj, k, ", ".join(sorted(x for x in request.form.getlist(k) if x in nums)))
            continue
        if t == "date":
            setattr(obj, k, _date(raw))
        elif t == "num":
            try:
                setattr(obj, k, float(raw.replace(" ", "").replace(",", ".")) if raw else None)
            except ValueError:
                flash(f"«{raw}» — не число.", "danger")
        else:
            setattr(obj, k, raw[:4000] if t == "long" else raw[:500])
    if not obj.name:
        flash("Заполните поле «" + r["fields"][0][1] + "».", "danger")
        return redirect(url_for("ws.reg_list", key=key, new=1))
    if r.get("need_project") and not obj.projects:
        db.session.rollback()
        flash("Выберите проект — документ должен быть привязан хотя бы к одной части проекта.", "danger")
        return redirect(url_for("ws.reg_list", key=key, edit=oid) if oid else url_for("ws.reg_list", key=key, new=1))
    if r.get("files"):
        f = request.files.get("file")
        if f and f.filename:
            if obj.stored_name:
                _remove_file(obj.stored_name)
            obj.stored_name, obj.orig_name = _store_file(f), f.filename[:300]
        elif request.form.get("drop_file") and obj.stored_name:
            _remove_file(obj.stored_name)
            obj.stored_name, obj.orig_name = "", ""
    db.session.add(obj)
    db.session.commit()
    flash(f"Сохранено: {obj.name}.", "success")
    return redirect(url_for("ws.reg_list", key=key, _anchor=f"r-{obj.id}"))


def _files_dir():
    # папка загрузок из настроек (как у остальных модулей; в тестах — временная), подпапка ws
    base = current_app.config.get("UPLOAD_FOLDER") or os.path.join(current_app.instance_path, "uploads")
    d = os.path.join(base, "ws")
    os.makedirs(d, exist_ok=True)
    return d


def _store_file(f) -> str:
    ext = os.path.splitext(f.filename)[1].lower()[:10]
    name = uuid.uuid4().hex + ext
    f.save(os.path.join(_files_dir(), name))
    return name


def _remove_file(name):
    try:
        os.remove(os.path.join(_files_dir(), os.path.basename(name)))
    except OSError:
        pass


@bp.get("/ws/r/documents/<int:oid>/file")
@login_required
def doc_file(oid):
    _reg("documents")
    d = db.get_or_404(WsDocument, oid)  # документы общие — скачать может любой, у кого модуль «Документы»
    if not d.stored_name:
        abort(404)
    return send_file(os.path.join(_files_dir(), os.path.basename(d.stored_name)), as_attachment=True,
                     download_name=d.orig_name or d.stored_name)


def _xlsx(r, items):
    wb = Workbook()
    ws = wb.active
    ws.title = r["title"][:31]
    head = [f[1] for f in r["fields"]] + (["Файл"] if r.get("files") else [])
    ws.append(head)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1F5FA8")
    for o in items:
        row = []
        for f in r["fields"]:
            v = getattr(o, f[0])
            row.append(v if f[2] in ("num", "date") else (v or ""))
        if r.get("files"):
            row.append(o.orig_name or "")
        ws.append(row)
    for i, f in enumerate(r["fields"], start=1):
        if f[2] == "date":
            for c in ws.iter_cols(min_col=i, max_col=i, min_row=2):
                for cell in c:
                    cell.number_format = "DD.MM.YYYY"
    for i, h in enumerate(head, start=1):
        width = max([len(str(h))] + [len(str(ws.cell(row=j, column=i).value or "")) for j in range(2, ws.max_row + 1)])
        ws.column_dimensions[get_column_letter(i)].width = min(max(width + 2, 10), 50)
    ws.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name=f"{r['title']} {_today():%Y-%m-%d}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ---------------------------------------------------------------- «Риски» (Risk Register)

def risk_done(r) -> bool:
    """Риск закрытого заказа или изделия в архиве (отгружено / закрыто) — больше не «открытый» (24.11.2026)."""
    o = r.order
    if o is not None and o.closed_at is not None:
        return True
    p = r.project
    if p is None:
        return False
    return bool(p.closed is not None or (p.shipment is not None and p.shipment.shipped_on) or p.bom_archive is not None)


def risk_archive_hidden(r, edge) -> bool:
    """Риск заказа / изделия в архиве, ушедших в архив раньше edge (IT, «Сколько месяцев показывать выполненное»), —
    больше не показывается нигде, только в базе (решение владельца 25.11.2026, как у остального архива)."""
    if not risk_done(r):
        return False
    from .qsp_migrate import completed_on

    when = []
    o = r.order
    if o is not None and o.closed_at is not None:
        when.append(o.closed_at)
    if r.project is not None:
        d = completed_on(r.project)
        if d is not None:
            when.append(d)
    return bool(when) and max(when) < edge


def risk_crit_counts() -> dict:
    """{project_id: число открытых критических рисков} — счётчик в «Рисках» и на диаграмме Ганта."""
    from .models import WsRisk

    out = {}
    for r in WsRisk.query.filter(WsRisk.status != "closed", WsRisk.project_id.isnot(None)):
        if r.level[0] == "crit" and not risk_done(r):
            out[r.project_id] = out.get(r.project_id, 0) + 1
    return out


@bp.get("/ws/risks")
@module_required("wsrisk")
def risks():
    from .models import RISK_CATEGORIES, RISK_LEVELS, RISK_STATUSES, User, WsRisk
    from .planning import MILESTONES

    try:
        auto_risks()  # автоматические риски по данным базы — пересчёт при открытии реестра
    except Exception:  # noqa: BLE001 — реестр должен открываться и при ошибке правила
        db.session.rollback()
        current_app.logger.exception("Автоматические риски: ошибка")
    view = request.args.get("v", "board")  # 25.11.2026: по умолчанию — «Доска по статусу» (решение владельца)
    f = request.args.get("f", "open")
    pid = request.args.get("project", type=int)
    from .itp import pm_own_only, pm_sees
    from .models import ROLE_PM

    from .itp import archived_template

    def _bom_arch(r):  # риски предварительного BOM в архиве (изделие или его шаблон заказа) — не показываем
        if r.project is not None and r.project.bom_archive is not None:
            return True
        o = r.order
        return o is not None and archived_template(o)

    edge = done_since()
    allr = [r for r in WsRisk.query.all() if not _bom_arch(r) and not risk_archive_hidden(r, edge)]
    if current_user.role == ROLE_PM and pm_own_only():  # РП — риски своих и ничьих заказов / изделий
        def _risk_ok(r):
            if r.project is not None:
                return pm_sees(current_user, r.project)
            o = r.order
            m = o.member("pm") if o is not None else None
            return m is None or m.user_id == current_user.id or r.owner_user_id == current_user.id
        allr = [r for r in allr if _risk_ok(r)]
    def live(r):  # открыт и заказ / изделие ещё в работе (закрытый заказ, изделие в архиве — риск во «закрыто»)
        return r.is_open and not risk_done(r)

    allr.sort(key=lambda r: (not live(r), -r.score, r.due or date.max, r.id))
    shown = [r for r in allr if (f == "open" and live(r)) or (f == "crit" and live(r) and r.level[0] == "crit")
             or (f == "mine" and live(r) and r.owner_user_id == current_user.id) or (f == "closed" and not live(r))
             or f == "all"]
    if pid:
        shown = [r for r in shown if r.project_id == pid]
    oid = request.args.get("order", type=int)
    if oid:
        shown = [r for r in shown if r.order is not None and r.order.id == oid]
    if request.args.get("xlsx"):
        return _risk_xlsx(shown)
    open_r = [r for r in allr if live(r)]
    counts = {"open": len(open_r), "crit": sum(1 for r in open_r if r.level[0] == "crit"),
              "mine": sum(1 for r in open_r if r.owner_user_id == current_user.id),
              "closed": len(allr) - len(open_r)}
    by_project = {}
    for r in open_r:
        if r.project:
            b = by_project.setdefault(r.project_id, {"p": r.project, "n": 0, "crit": 0})
            b["n"] += 1
            b["crit"] += r.level[0] == "crit"
    matrix = {(pr, im): [] for pr in range(1, 6) for im in range(1, 6)}
    for r in shown:
        if live(r):
            matrix[(r.probability, r.impact)].append(r)
    # 25.11.2026: реестр по заказам — «Общая картина» (строка на заказ) и свёрнутые блоки заказов
    rgroups = {}
    for r in shown:
        o = r.order
        key = f"o{o.id}" if o is not None else (f"p{r.project_id}" if r.project else "none")
        g = rgroups.setdefault(key, {"key": key, "order": o, "project": r.project if o is None else None,
                                     "risks": [], "open": 0, "crit": 0, "high": 0, "max": 0, "due": None,
                                     "assess": 0})
        g["risks"].append(r)
        if live(r):
            g["open"] += 1
            g["crit"] += r.level[0] == "crit"
            g["high"] += r.level[0] == "high"
            g["assess"] += r.status == "assess"
            g["max"] = max(g["max"], r.score)
            if r.due and (g["due"] is None or r.due < g["due"]):
                g["due"] = r.due
    risk_groups = sorted(rgroups.values(), key=lambda g: (-g["crit"], -g["high"], -g["max"], g["key"] == "none",
                                                          (g["order"].number if g["order"] else "")))
    edit_id = request.args.get("edit", type=int)
    edit = db.session.get(WsRisk, edit_id) if edit_id else None
    return render_template("ws_risks.html", view=view, f=f, pid=pid, risks=shown, counts=counts, risk_groups=risk_groups,
                           by_project=sorted(by_project.values(), key=lambda b: (-b["crit"], -b["n"], b["p"].number)),
                           matrix=matrix, levels=RISK_LEVELS, statuses=RISK_STATUSES, categories=RISK_CATEGORIES,
                           milestones=MILESTONES, projects=Project.query.order_by(Project.number).all(),
                           orders=_risk_orders(), oid=request.args.get("order", type=int),
                           users=User.query.order_by(User.full_name).all(), edit=edit,
                           new=request.args.get("new") == "1" or edit is not None, today=_today())


@bp.post("/ws/risks")
@bp.post("/ws/risks/<int:rid>")
@module_required("wsrisk")
def risk_save(rid=None):
    from .models import RISK_STATUSES, WsRisk

    r = db.get_or_404(WsRisk, rid) if rid else WsRisk(created_by_id=current_user.id)
    if rid and request.form.get("delete"):
        db.session.delete(r)
        db.session.commit()
        flash("Риск удалён.", "success")
        return redirect(url_for("ws.risks"))
    if "status_only" in request.form:
        st = request.form.get("status")
        if st in dict(RISK_STATUSES):
            r.status = st
            db.session.commit()
        return redirect(url_for("ws.risks", v=request.form.get("v") or "board", f=request.form.get("f") or None))
    r.title = " ".join((request.form.get("title") or "").split())[:300]
    if not r.title:
        flash("Введите название риска.", "danger")
        return redirect(url_for("ws.risks", new=1))
    pid = request.form.get("project_id", type=int)
    r.project_id = pid if pid and db.session.get(Project, pid) else None
    from .models import Itp, WsRiskOrder

    oid_ = request.form.get("itp_id", type=int)
    order = db.session.get(Itp, oid_) if oid_ else None
    if order is None and r.project is not None and r.project.itp_link is not None:
        order = r.project.itp_link.itp  # изделие выбрано — заказ по изделию
    if order is None:
        r.order_ref = None
    elif r.order_ref is None:
        db.session.add(r)
        db.session.flush()
        r.order_ref = WsRiskOrder(risk_id=r.id, itp_id=order.id)
    else:
        r.order_ref.itp_id = order.id
    r.stage = (request.form.get("stage") or "")[:16]
    r.category = (request.form.get("category") or "")[:60]
    r.probability = min(max(request.form.get("probability", 3, type=int), 1), 5)
    r.impact = min(max(request.form.get("impact", 3, type=int), 1), 5)
    r.mitigation = (request.form.get("mitigation") or "").strip()[:4000]
    r.response = (request.form.get("response") or "").strip()[:4000]
    oid = request.form.get("owner_user_id", type=int)
    r.owner_user_id = oid or None
    r.due = _date(request.form.get("due"))
    st = request.form.get("status")
    r.status = st if st in dict(RISK_STATUSES) else (r.status or "found")
    db.session.add(r)
    db.session.commit()
    flash(f"Риск сохранён: {r.title} — оценка {r.score}, {r.level[1].lower()}.", "success")
    return redirect(url_for("ws.risks", _anchor=f"rk-{r.id}"))


def _risk_orders() -> list:
    from .itp import open_itps, visible

    return sorted(visible(current_user, open_itps()), key=lambda i: i.number)


def _risk_xlsx(items):
    from .planning import MILESTONES

    stages = dict(MILESTONES)
    wb = Workbook()
    ws = wb.active
    ws.title = "Риски"
    head = ["Название", "Проект", "Этап", "Категория", "Вероятность", "Влияние", "Оценка", "Уровень",
            "Меры по снижению", "План реагирования", "Ответственный", "Срок мер", "Статус", "Дата выявления"]
    ws.append(head)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1F5FA8")
    for r in items:
        ws.append([r.title, r.project.number if r.project else "", stages.get(r.stage, ""), r.category,
                   r.probability, r.impact, r.score, r.level[1], r.mitigation, r.response,
                   r.owner.display_name if r.owner else "", r.due, r.status_label, to_local(r.created_at).date()])
    for col in ("L", "N"):
        for cell in ws[col][1:]:
            cell.number_format = "DD.MM.YYYY"
    for i, h in enumerate(head, start=1):
        ws.column_dimensions[get_column_letter(i)].width = 14 if i not in (1, 9, 10) else 40
    ws.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name=f"Риски {_today():%Y-%m-%d}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ---------------------------------------------------------------- отчёт заказчику (Excel) — формирует РП, отправляет сам

REPORT_T = {
    "ru": {"title": "Статус проекта", "date": "Дата отчёта", "project": "Проект №", "product": "Изделие",
           "client": "Заказчик", "order": "Заказ заказчика", "ship": "Отгрузка по заказу", "pm": "Руководитель проекта",
           "progress": "Готовность по этапам", "stage": "Этап", "done": "Выполнено", "total": "Всего",
           "pct": "Готовность", "miles": "Ключевые этапы", "plan": "План", "fact": "Факт", "dev": "Отклонение, дн.",
           "status": "Статус", "fc": "Прогноз", "works": "Выполнено работ", "rate": "Темп, работ в день",
           "fc_date": "Прогноз окончания работ", "plan_ship": "Плановая отгрузка", "verdict": "Вывод",
           "comment": "Комментарий", "comment_hint": "Комментарий руководителя проекта:",
           "st_done": "выполнено", "st_late": "просрочено", "st_wait": "в плане", "st_na": "—",
           "v_ok": "успеваем к плановой отгрузке", "v_late": "по текущему темпу позже плановой отгрузки на {n} дн.",
           "v_none": "темп пока не определён", "v_all": "все работы выполнены", "of": "из",
           "stages": {"Заготовка": "Заготовка", "Детали ВК": "Детали кооперации (входной контроль)",
                      "Сборка": "Сборка", "Проверка ОТК": "Проверка ОТК", "Все работы": "Все работы"}},
    "en": {"title": "Project status report", "date": "Report date", "project": "Project No.", "product": "Product",
           "client": "Customer", "order": "Customer order", "ship": "Delivery per order", "pm": "Project manager",
           "progress": "Progress by stage", "stage": "Stage", "done": "Done", "total": "Total", "pct": "Progress",
           "miles": "Milestones", "plan": "Planned", "fact": "Actual", "dev": "Deviation, days", "status": "Status",
           "fc": "Forecast", "works": "Operations completed", "rate": "Pace, operations per day",
           "fc_date": "Forecast completion", "plan_ship": "Planned shipment", "verdict": "Conclusion",
           "comment": "Comments", "comment_hint": "Project manager's comments:",
           "st_done": "completed", "st_late": "overdue", "st_wait": "planned", "st_na": "—",
           "v_ok": "on track for the planned shipment", "v_late": "at the current pace {n} days later than planned shipment",
           "v_none": "pace not yet determined", "v_all": "all operations completed", "of": "of",
           "stages": {"Заготовка": "Cutting and blanks", "Детали ВК": "Subcontracted parts (incoming inspection)",
                      "Сборка": "Assembly", "Проверка ОТК": "Quality inspection", "Все работы": "All operations"},
           "miles": "Milestones",
           "ms": {"launch": "Launch to production", "blanks": "Blanks completed", "coop": "Subcontracted parts inspected",
                  "assembly": "Assembly completed", "otk": "Quality acceptance", "ship": "Shipment"}},
}


@bp.get("/ws/report/<int:project_id>")
@module_required("ws")
def customer_report(project_id):
    """Отчёт заказчику о статусе части проекта (Excel, русский или английский): готовность по этапам, вехи план /
    факт, прогноз по темпу, поле для комментария. Руководитель проекта скачивает и отправляет сам."""
    from .charts import _parse, pace, stages
    from .planning import rows as plan_rows
    from .xlreport import XLSX, Report

    lang = "en" if request.args.get("lang") == "en" else "ru"
    T = REPORT_T[lang]
    r = next((x for x in plan_rows(show_all=True) if x["p"].id == project_id), None)
    if r is None:
        abort(404)
    p, pr, today = r["p"], r["pr"], _today()
    r["ship_file"] = _parse(pr.ship_date)
    stages([r])
    pace([r], today)
    rep = Report(T["title"], 6, widths=[34, 14, 14, 16, 16, 20], sheet="Status" if lang == "en" else "Статус проекта")
    rep.header("APL Production", f"{T['title']} · {p.number}", f"{T['date']}: {today:%d.%m.%Y}")
    plan_ship = next((c["plan"].plan_date for c in r["cells"] if c["key"] == "ship" and c["plan"]), None)
    rep.kv([(T["project"], p.number), (T["product"], pr.name or pr.code), (T["client"], pr.partner),
            (T["order"], pr.partner_order), (T["ship"], plan_ship.strftime("%d.%m.%Y") if plan_ship else pr.ship_date),
            (T["pm"], ", ".join(r["pm"]))])
    rep.section(T["progress"])
    rows = [(T["stages"].get(name, name), a[0], a[1], (a[0] / a[1]) if a[1] else None) for name, a in r["stages"] if a[1]]
    rep.table([T["stage"], T["done"], T["total"], T["pct"]], rows, formats={2: "0", 3: "0", 4: "0%"}, bars={4: 1})
    rep.section(T["miles"])
    ms = T.get("ms", {})
    mrows = []
    for c in r["cells"]:
        if not c["need"]:
            continue
        fact = c["fact"] if hasattr(c["fact"], "strftime") else None
        st = ("ok", T["st_done"]) if c["fact"] else (("late", T["st_late"]) if c["late"] else ("act", T["st_wait"]))
        mrows.append((ms.get(c["key"], c["label"]), c["plan"].plan_date if c["plan"] else None, fact,
                      c["slip"] if c["slip"] is not None else None, st))
    rep.table([T["stage"], T["plan"], T["fact"], T["dev"], T["status"]], mrows,
              formats={2: "DD.MM.YYYY", 3: "DD.MM.YYYY", 4: "+0;-0;0"}, status_col=5)
    pc = r.get("pace")
    if pc:
        rep.section(T["fc"])
        if pc["left"] == 0:
            verdict = T["v_all"]
        elif pc["fc"] is None:
            verdict = T["v_none"]
        elif pc["plan_ship"] and pc["fc"] > pc["plan_ship"]:
            verdict = T["v_late"].format(n=(pc["fc"] - pc["plan_ship"]).days)
        else:
            verdict = T["v_ok"]
        rep.kv([(T["works"], f"{pc['done']} {T['of']} {pc['total']}"), (T["rate"], pc["rate"]),
                (T["fc_date"], pc["fc"].strftime("%d.%m.%Y") if pc["fc"] else "—"),
                (T["plan_ship"], pc["plan_ship"].strftime("%d.%m.%Y") if pc["plan_ship"] else "—"),
                (T["verdict"], verdict)])
    rep.section(T["comment"])
    rep.note("", height=90, label=T["comment_hint"])
    _report_sheet2(rep, r, T, lang, today)
    name = f"{'Status' if lang == 'en' else 'Статус'} {p.number.replace('/', '-')} {today:%Y-%m-%d}.xlsx"
    return send_file(rep.save(), as_attachment=True, download_name=name, mimetype=XLSX)


# ---------------------------------------------------------------- риски: в карточке проекта и автоматические

def project_risks(project) -> list:
    """Риски части проекта (для карточки проекта): открытые — по оценке, затем закрытые."""
    from .models import WsRisk

    rs = WsRisk.query.filter_by(project_id=project.id).all()
    rs.sort(key=lambda r: (not r.is_open, -r.score, r.id))
    return rs


RISK_TEMPLATE = [  # шаблон рисков нового заказа (24.11.2026): (название, категория, этап, нужно — флаг отделки)
    ("Материалы: наличие и сроки поставки металла", "Материалы", "blanks", None),
    ("Сроки: реальность даты поставки по договору", "Сроки", "ship", None),
    ("Чертежи: полнота и согласование с заказчиком", "Чертежи и согласование", "", None),
    ("Поставщики кооперации: сроки и качество", "Поставщик", "coop", None),
    ("Покраска у сторонней организации: срок и качество", "Поставщик", "paint", "paint"),
    ("Горячее цинкование у сторонней организации: срок и качество", "Поставщик", "galv", "galv"),
]


def order_risk_template(itp, user=None) -> int:
    """Шаблон рисков заказа: типовой список со статусом «Оценить» для руководителя проекта (один раз на заказ;
    покраска / цинкование — если отмечены в заказе). Возвращает число созданных."""
    from .models import WsRisk, WsRiskOrder

    have = {r.risk.title for r in itp.risk_refs}
    fin = itp.finish
    pm = itp.member("pm")
    n = 0
    for title, cat, stage, flag in RISK_TEMPLATE:
        if title in have or (flag and not (fin is not None and getattr(fin, flag))):
            continue
        rk = WsRisk(title=title, category=cat, stage=stage, probability=3, impact=3, status="assess",
                    owner_user_id=pm.user_id if pm else None, created_by_id=user.id if user else None)
        db.session.add(rk)
        db.session.flush()
        db.session.add(WsRiskOrder(risk_id=rk.id, itp_id=itp.id))
        n += 1
    return n


def order_registers(itp) -> dict:
    """Документы и расчёты заказа (24.11.2026): записи реестров «Документы» и «Расчёты», где в поле «Проекты» указан
    № заказа или изделие заказа. Реестры остаются в «Рабочем пространстве» (расчёт бывает и до заказа — КП)."""
    nums = {itp.number} | {p.number for p in itp.projects}
    out = {}
    for key in ("documents", "calcs"):
        r = _reg(key)
        M = r["model"]
        base = M.query if r.get("shared") else M.query.filter_by(owner_id=current_user.id)
        out[key] = [o for o in base.order_by(M.id.desc()).all() if nums & set(proj_list(o.projects))
                    or any(n.startswith(itp.number + "/") or n.startswith(itp.number + "-") for n in proj_list(o.projects))]
    return out


def order_risks(itp) -> list:
    """Риски заказа: привязанные к заказу и к его изделиям; открытые — по оценке."""
    from .models import WsRisk

    ids = {r.risk_id for r in itp.risk_refs}
    pids = [p.id for p in itp.projects]
    rs = WsRisk.query.filter(db.or_(WsRisk.id.in_(ids or [-1]), WsRisk.project_id.in_(pids or [-1]))).all()
    rs.sort(key=lambda r: (not r.is_open, r.status != "assess", -r.score, r.id))
    return rs


AUTO_RULES = {  # вид: (категория, этап, вероятность, влияние, мера по снижению)
    "coop": ("Поставщик", "coop", 4, 3, "Связаться со снабжением и поставщиком, уточнить новую дату прихода."),
    "late": ("Сроки", "", 4, 3, "Выяснить причину у производства, согласовать новую дату, предупредить заказчика."),
    "pace": ("Сроки", "ship", 3, 4, "Обсудить с руководителем производства ускорение (смены, приоритет, кооперация)."),
    "otk": ("Качество", "otk", 4, 4, "Решения конструктора и технолога по замечаниям ОТК, доработка, повторное предъявление."),
}


def auto_risks(now=None) -> int:
    """Пересчитать автоматические риски по частям проектов в работе. Возвращает число новых / вновь открытых.
    Ответственный — руководитель проекта из «Команды проекта» (если назначен)."""
    from .charts import _parse, pace
    from .models import Part, PartOrder, WsRisk, WsRiskAuto
    from .planning import rows as plan_rows

    today = to_local(now or now_utc()).date()
    want = {}  # ключ -> (проект, вид, название)
    data = plan_rows()
    for r in data:
        p = r["p"]
        late_parts = [x for x in Part.query.join(PartOrder, PartOrder.part_id == Part.id)
                      .filter(Part.project_id == p.id, PartOrder.expected != "", Part.received_at.is_(None))
                      if _date(x.order.expected) and _date(x.order.expected) < today]
        if late_parts:
            want[f"coop:{p.id}"] = (p, "coop", f"Задержка поставки деталей кооперации ({len(late_parts)} шт.)", None)
        for c in r["cells"]:
            if c["late"]:
                want[f"late:{p.id}:{c['key']}"] = (p, "late", f"Отставание от плана: «{c['label']}» — плановая дата "
                                                   f"{c['plan'].plan_date:%d.%m.%Y} прошла", c["key"])
        bad = [c.otk_entry for pr in p.products for c in pr.components
               if c.otk_entry is not None and c.otk_entry.needs_decisions]
        if bad:
            want[f"otk:{p.id}"] = (p, "otk", f"Не принято ОТК: {len(bad)} поз. журнала предъявления", None)
        r["ship_file"] = _parse(r["pr"].ship_date)
    pace(data, today)
    for r in data:
        pc = r.get("pace")
        if pc and pc["late"]:
            p = r["p"]
            want[f"pace:{p.id}"] = (p, "pace", f"По текущему темпу готово к {pc['fc']:%d.%m.%Y} — позже плановой "
                                                f"отгрузки {pc['plan_ship']:%d.%m.%Y} на {(pc['fc'] - pc['plan_ship']).days} дн.", "ship")
    have = {a.key: a for a in WsRiskAuto.query.all()}
    n = 0
    for key, (p, kind, title, stage) in want.items():
        a = have.get(key)
        if a is None:
            cat, st, prob, imp, mit = AUTO_RULES[kind]
            if kind == "late" and stage == "ship":
                imp = 5
            pm = next((m.user_id for m in p.members if m.role_key == "pm"), None)
            rk = WsRisk(title=title, project_id=p.id, stage=stage or st, category=cat, probability=prob, impact=imp,
                        mitigation=mit, owner_user_id=pm, status="found")
            db.session.add(rk)
            db.session.flush()
            db.session.add(WsRiskAuto(risk_id=rk.id, key=key))
            if p.itp_link is not None:  # автоматический риск — и в заказе
                from .models import WsRiskOrder

                db.session.add(WsRiskOrder(risk_id=rk.id, itp_id=p.itp_link.itp_id))
            n += 1
        else:
            rk = a.risk
            rk.title = title  # обновить цифры в названии (сколько деталей, на сколько дней)
            if rk.owner_user_id is None:  # руководителя проекта назначили позже — он становится ответственным
                rk.owner_user_id = next((m.user_id for m in p.members if m.role_key == "pm"), None)
            if rk.status == "closed":
                rk.status = "found"
                n += 1
    for key, a in have.items():
        if key not in want and a.risk.status not in ("closed", "happened"):
            a.risk.status = "closed"  # причина ушла — риск закрыт сам
    from .models import WsRiskOrder

    for ro in WsRiskOrder.query.all():  # риски заказа без ответственного — руководитель проекта заказа
        if ro.risk.owner_user_id is None and ro.itp.member("pm") is not None:
            ro.risk.owner_user_id = ro.itp.member("pm").user_id
    db.session.commit()
    return n


# ---------------------------------------------------------------- повторяющиеся задачи

def _next_due(d: date, rule: str) -> date:
    if rule == "daily":
        return d + timedelta(days=1)
    if rule == "weekdays":
        n = d + timedelta(days=1)
        while n.weekday() > 4:
            n += timedelta(days=1)
        return n
    if rule == "weekly":
        return d + timedelta(days=7)
    if rule == "biweekly":
        return d + timedelta(days=14)
    if rule == "monthly":
        m = d.month % 12 + 1
        y = d.year + (d.month == 12)
        return date(y, m, min(d.day, _cal.monthrange(y, m)[1]))
    return d


def repeat_next(t):
    """Задача с повтором отмечена «Готово» — создать следующую (тот же текст, проект, важность) с новым сроком;
    правило повтора переходит к новой задаче."""
    from .models import WsTaskRepeat

    rp = t.repeat
    if rp is None:
        return None
    nt = WsTask(owner_id=t.owner_id, title=t.title, notes=t.notes, status="next", priority=t.priority,
                due=_next_due(t.due or _today(), rp.rule), project_id=t.project_id, remind=t.remind)
    db.session.add(nt)
    db.session.flush()
    rule = rp.rule
    db.session.delete(rp)
    db.session.flush()
    db.session.add(WsTaskRepeat(task_id=nt.id, rule=rule))
    return nt


# ---------------------------------------------------------------- светофор проекта

def project_lights(rows=None) -> dict:
    """{project_id: {"c": red|yellow|green, "why": [причины]}} по частям проектов в работе.
    Красный — просрочен этап, критический риск или темп позже плановой отгрузки; жёлтый — не хватает плановых дат,
    высокий риск, детали ВК не пришли в срок, позиции ОТК не приняты; иначе — зелёный."""
    from .charts import _parse, pace
    from .models import Part, PartOrder, WsRisk
    from .planning import rows as plan_rows

    today = _today()
    rows = rows if rows is not None else plan_rows()
    for r in rows:
        r.setdefault("ship_file", _parse(r["pr"].ship_date))
    if rows and "pace" not in rows[0]:
        pace(rows, today)
    risks = {}
    for rk in WsRisk.query.filter(WsRisk.status != "closed", WsRisk.project_id.isnot(None)):
        risks.setdefault(rk.project_id, []).append(rk)
    out = {}
    for r in rows:
        p = r["p"]
        red, yellow = [], []
        if r["late"]:
            red.append(f"просрочено этапов: {r['late']}")
        pc = r.get("pace")
        if pc and pc["late"]:
            red.append(f"по темпу готово к {pc['fc']:%d.%m} — позже плановой отгрузки")
        rs = risks.get(p.id, [])
        crit = sum(1 for x in rs if x.level[0] == "crit")
        high = sum(1 for x in rs if x.level[0] == "high")
        if crit:
            red.append(f"критических рисков: {crit}")
        if high:
            yellow.append(f"высоких рисков: {high}")
        if r["missing"]:
            yellow.append(f"нет плановых дат: {r['missing']}")
        late_parts = sum(1 for x in Part.query.join(PartOrder, PartOrder.part_id == Part.id)
                         .filter(Part.project_id == p.id, PartOrder.expected != "", Part.received_at.is_(None))
                         if _date(x.order.expected) and _date(x.order.expected) < today)
        if late_parts:
            yellow.append(f"детали ВК не пришли в срок: {late_parts}")
        bad = sum(1 for pr in p.products for c in pr.components if c.otk_entry is not None and c.otk_entry.needs_decisions)
        if bad:
            yellow.append(f"не принято ОТК: {bad}")
        out[p.id] = {"c": "red" if red else ("yellow" if yellow else "green"), "why": red + yellow,
                     "p": p, "pr": r["pr"]}
    return out


# ---------------------------------------------------------------- расчёт против факта (часы по нормам)

def norm_hours(numbers) -> dict:
    """Часы по нормам и формулам «Норм и загрузки» для частей проектов (номера): выполнено / всего по маршруту и
    доля работ, для которых хватило данных."""
    from .loadplan import _ops, bases, op_minutes, params
    from .models import OpNorm

    projects = [p for p in Project.query.filter(Project.number.in_(list(numbers)))] if numbers else []
    if not projects:
        return {}
    norms = {n.code: n for n in OpNorm.query.all()}
    prm, b = params(), bases()
    done = total = 0.0
    n_all = n_ok = 0
    for op in _ops({p.id for p in projects}):
        n_all += 1
        m = op_minutes(op, b.get(op.code, "piece"), norms, prm)
        if m is None:
            continue
        n_ok += 1
        mins = m * (op.qty_plan or 1)
        total += mins
        if op.state == "d":
            done += mins
    return {"done": round(done / 60, 1), "total": round(total / 60, 1),
            "cover": round(n_ok * 100 / n_all) if n_all else 0}


# ---------------------------------------------------------------- пакет документов на отгрузку

SHIP_DOC_TYPES = ["Сертификат материала 3.1", "Протокол ОТК", "Протокол NDT", "Упаковочный лист", "CMR / накладная",
                  "Декларация соответствия"]


def ship_pack(project) -> list:
    """Чек-лист документов на отгрузку части проекта: (название, готово? True/False/None — не нужно, пояснение,
    тип документа для «＋ добавить»). Данные — из программы (плавки, входной контроль, журнал ОТК, отгрузка) и из
    «Документов» проекта (по типу)."""
    from .models import OpRecord

    docs = project_documents(project)

    def has(*words):
        return [d for d in docs if any(w.lower() in f"{d.doc_type} {d.name}".lower() for w in words)]

    out = []
    heats = sorted({r.heat_no.strip() for pr in project.products for c in pr.components for o in c.ops
                    for r in ([o.record] if o.record else []) if (r.heat_no or "").strip()})
    certs = has("сертификат", "certificate", "3.1")
    covered = [h for h in heats if any(h.lower() in f"{d.number} {d.name} {d.description}".lower() for d in certs)]
    missing = [h for h in heats if h not in covered]
    out.append(("Сертификаты материалов (3.1) по номерам плавок",
                None if not heats else not missing,
                (f"плавок в ведомостях: {len(heats)}; с сертификатом: {len(covered)}"
                 + (f"; нет: {', '.join(missing[:8])}{'…' if len(missing) > 8 else ''}" if missing else ""))
                if heats else "номера плавок в ведомостях участков не внесены", "Сертификат материала 3.1"))
    if project.parts:
        n = sum(1 for x in project.parts if x.inspected_at)
        out.append(("Входной контроль деталей кооперации", n == len(project.parts),
                    f"проверено {n} из {len(project.parts)}", None))
    entries = [c.otk_entry for pr in project.products for c in pr.components if c.otk_entry is not None]
    if entries:
        ok = sum(1 for e in entries if e.verdict_kind == "pass")
        out.append(("Протоколы ОТК (журнал предъявления)", ok == len(entries) or bool(has("протокол отк")),
                    f"принято {ok} из {len(entries)} позиций" + ("; протокол в документах" if has("протокол отк") else ""),
                    "Протокол ОТК"))
    # ITP заказа: пункты NDT (PT/MT/RT/UT) и Q-Docu (декларация / паспорт) — № отчёта и «получен» (23.11.2026)
    itp_ndt, itp_decl = [], []
    if project.itp_link is not None:
        from .itp import itp_data_for, not_needed

        i = project.itp_link.itp
        if not not_needed(i):
            d = itp_data_for(project)
            for s in d["sections"]:
                for it in s["items"]:
                    text = f"{it.get('act', '')} {it.get('rec', '')}".lower()
                    if any(w in text for w in ("ndt", "pt ", "mt ", "rt ", "ut ", "капилляр", "радиограф", "ультразв",
                                               "магнитопорош", "неразруш")):
                        itp_ndt.append(it)
                    if any(w in text for w in ("деклар", "паспорт", "declaration", "doc ")):
                        itp_decl.append((it, d["q"].get(it["id"], {})))
    ndt_ok = [it for it in itp_ndt if it.get("st") in ("Принято", "Н/П")]
    ndt_map = "карта NDT (что проверять) загружена" if project.ndt_files else ""
    out.append(("Протокол NDT — результаты контроля швов",
                bool(has("ndt", "нк ", "неразруш")) or (bool(itp_ndt) and len(ndt_ok) == len(itp_ndt)) or
                (False if (itp_ndt or project.ndt_files) else None),
                "; ".join(x for x in (
                    "протокол есть в документах" if has("ndt", "нк ", "неразруш") else "",
                    f"по ITP: закрыто {len(ndt_ok)} из {len(itp_ndt)}" + (
                        " (№ " + ", ".join(it["rep"] for it in ndt_ok if it.get("rep")) + ")" if any(
                            it.get("rep") for it in ndt_ok) else "") if itp_ndt else "",
                    ndt_map + (" — протокол результатов ещё не добавлен" if ndt_map and not has("ndt", "нк ", "неразруш")
                               else "")) if x) or "добавьте, если NDT требуется по проекту",
                "Протокол NDT"))
    sh = project.shipment
    out.append(("Упаковочный лист", bool(has("упаков", "packing")), "есть в документах" if has("упаков", "packing")
                else "нет в документах", "Упаковочный лист"))
    cmr = has("cmr", "накладн")
    out.append(("CMR / накладная", bool(cmr or (sh and sh.doc_no)),
                f"№ {sh.doc_no} (отгрузка)" if sh and sh.doc_no else ("есть в документах" if cmr else "нет"),
                "CMR / накладная"))
    decl_got = [it for it, q in itp_decl if q.get("rcv") == "Получен"]
    out.append(("Декларация соответствия / паспорт изделия",
                bool(has("деклар", "паспорт", "declaration")) or (bool(itp_decl) and len(decl_got) == len(itp_decl)) or
                (False if itp_decl else None),
                "есть в документах" if has("деклар", "паспорт", "declaration") else (
                    f"требуется по ITP (Q-Docu): получено {len(decl_got)} из {len(itp_decl)}" if itp_decl
                    else "если требуется заказчиком (пункт ITP / Q-Docu)"),
                "Декларация соответствия"))
    return out


# ---------------------------------------------------------------- карточка заказчика и журнал общения

def _customers():
    """{заказчик: [части проектов]} — по «Заказчику» (Product.partner) первого изделия; все проекты, и завершённые."""
    out = {}
    for p in Project.query.order_by(Project.number.desc()):
        if p.products and (p.products[0].partner or "").strip():
            out.setdefault(p.products[0].partner.strip(), []).append(p)
    return out


def _customer_rows(projects):
    from .planning import facts, plans_of
    from .summary import project_stats

    st = project_stats()
    rows = []
    for p in projects:
        pr = p.products[0]
        f = facts(p, st.get(p.id))
        plan = plans_of(p).get("ship")
        target = plan.plan_date if plan else _parse_file_date(pr.ship_date)
        actual = f["ship"] if isinstance(f["ship"], date) else None
        rows.append({"p": p, "pr": pr, "done": bool(st.get(p.id) and st[p.id].completed), "target": target,
                     "actual": actual, "dev": (actual - target).days if actual and target else None,
                     "work": st[p.id].work if p.id in st else [0, 0]})
    return rows


@bp.get("/ws/customers")
@module_required("wscust")
def customers():
    """Заказчики. В списке — те, у кого есть изделия в работе или выполненные за последние N месяцев (IT, «Сколько
    месяцев показывать выполненное»); остальные — вкладка «Архив» (решение владельца 24.11.2026). Надёжность («вовремя»,
    отклонение) считается по всем изделиям заказчика за всё время."""
    edge = to_local(done_since()).date()
    arch = request.args.get("arch") == "1"
    data = []
    n_arch = 0
    for name, projects in sorted(_customers().items(), key=lambda x: x[0].lower()):
        rows = _customer_rows(projects)
        shipped = [r for r in rows if r["dev"] is not None]
        on_time = sum(1 for r in shipped if r["dev"] <= 0)
        n_open = sum(1 for r in rows if not r["done"])
        last = max((r["actual"] for r in rows if r["actual"]), default=None)
        # 25.11.2026 (владелец): «Текущие» — есть изделия в работе; всё отгружено / закрыто — «Архив», виден N месяцев
        # после последней отгрузки (IT, «Сколько месяцев показывать выполненное»), дальше — только в базе
        current = n_open > 0
        in_arch = not current and (last is None or last >= edge)  # закрытое кнопкой — дата закрытия (facts «ship»)
        n_arch += in_arch
        if (arch and not in_arch) or (not arch and not current):
            continue
        data.append({"name": name, "n": len(rows), "open": n_open, "last": last,
                     "shipped": len(shipped), "on_time": on_time,
                     "pct": round(on_time * 100 / len(shipped)) if shipped else None,
                     "avg": round(sum(r["dev"] for r in shipped) / len(shipped), 1) if shipped else None})
    return render_template("ws_customers.html", data=data, arch=arch, n_arch=n_arch, months=done_months())


@bp.get("/ws/customers/<path:name>")
@module_required("wscust")
def customer(name):
    from .models import LOG_KINDS, WsLog, WsRisk

    projects = _customers().get(name)
    if projects is None:
        abort(404)
    rows = _customer_rows(projects)
    ids = {p.id for p in projects}
    nums = {p.number for p in projects}
    first = name.split()[0].lower() if name.split() else name.lower()
    contacts = [c for c in WsContact.query.filter_by(owner_id=current_user.id) if first and first in (c.company or "").lower()
                or nums & set(proj_list(c.projects))]
    docs = [d for d in WsDocument.query.order_by(WsDocument.id.desc()) if nums & set(proj_list(d.projects))]
    risks = [r for r in WsRisk.query.filter(WsRisk.project_id.in_(ids), WsRisk.status != "closed")]
    risks.sort(key=lambda r: -r.score)
    logs = WsLog.query.filter(WsLog.customer == name).order_by(WsLog.on_date.desc(), WsLog.id.desc()).all()
    from .planning import rows as plan_rows

    lights = project_lights([r for r in plan_rows() if r["p"].id in ids])
    shipped = [r for r in rows if r["dev"] is not None]
    on_time = sum(1 for r in shipped if r["dev"] <= 0)
    stats = {"n": len(rows), "open": sum(1 for r in rows if not r["done"]), "shipped": len(shipped), "on_time": on_time,
             "pct": round(on_time * 100 / len(shipped)) if shipped else None}
    return render_template("ws_customer.html", name=name, rows=rows, contacts=contacts, docs=docs, risks=risks,
                           logs=logs, lights=lights, stats=stats, kinds=LOG_KINDS, today=_today(),
                           my_contacts=WsContact.query.filter_by(owner_id=current_user.id).order_by(WsContact.name).all())


@bp.post("/ws/log")
@bp.post("/ws/log/<int:lid>")
@module_required("wscust")
def log_save(lid=None):
    """Запись журнала общения (звонок, письмо, встреча); «следующий шаг» с датой — можно сразу задачей."""
    from .models import WsLog

    lg = _mine(WsLog, lid) if lid else WsLog(owner_id=current_user.id)
    back = request.form.get("back") or url_for("ws.customers")
    if lid and request.form.get("delete"):
        db.session.delete(lg)
        db.session.commit()
        flash("Запись удалена.", "success")
        return redirect(back)
    lg.customer = (request.form.get("customer") or "").strip()[:200]
    pid = request.form.get("project_id", type=int)
    lg.project_id = pid if pid and db.session.get(Project, pid) else None
    cid = request.form.get("contact_id", type=int)
    lg.contact_id = cid if cid and db.session.get(WsContact, cid) else None
    lg.on_date = _date(request.form.get("on_date")) or _today()
    lg.kind = (request.form.get("kind") or "Звонок")[:30]
    lg.text = (request.form.get("text") or "").strip()[:4000]
    lg.next_step = (request.form.get("next_step") or "").strip()[:300]
    lg.next_date = _date(request.form.get("next_date"))
    if not lg.text:
        flash("Напишите, о чём говорили.", "danger")
        return redirect(back)
    db.session.add(lg)
    if request.form.get("make_task") and lg.next_step:
        db.session.add(WsTask(owner_id=current_user.id, title=lg.next_step, status="next", due=lg.next_date,
                              project_id=lg.project_id, notes=f"{lg.customer}: {lg.kind.lower()} {lg.on_date:%d.%m}"))
    db.session.commit()
    flash("Запись журнала сохранена" + (" и задача создана." if request.form.get("make_task") and lg.next_step else "."),
          "success")
    return redirect(back)


def _home_lights():
    """Светофор на «Главной»: проекты по настройке календаря («мои» или все в работе), сначала красные."""
    from .planning import rows as plan_rows

    rows = plan_rows()
    if cal_settings()["scope"] == "mine":
        rows = [r for r in rows if any(m.user_id == current_user.id and m.role_key == "pm" for m in r["p"].members)]
    order = {"red": 0, "yellow": 1, "green": 2}
    return sorted(project_lights(rows).values(), key=lambda x: (order[x["c"]], x["p"].number))


def auto_calcs(user) -> int:
    """Черновик расчёта для каждой части проекта, где пользователь — руководитель проекта в «Команде проекта» (один раз
    на проект; удалённый черновик заново не создаётся). Заполняется: название, клиент, изделие, проект, дата, тип
    «Предварительный», статус «Черновик»; стоимость и часы — руководитель проекта (рядом — часы по нормам)."""
    from .models import ProjectMember, Setting

    key = f"ws.calc.auto.{user.id}"
    s = db.session.get(Setting, key) or Setting(key=key, value="")
    done = {x for x in s.value.split(",") if x}
    n = 0
    for m in ProjectMember.query.filter_by(user_id=user.id, role_key="pm"):
        p = m.project
        if p is None or str(p.id) in done:
            continue
        pr = p.products[0] if p.products else None
        if not any(p.number in proj_list(c.projects) for c in WsCalc.query.filter_by(owner_id=user.id)):
            db.session.add(WsCalc(owner_id=user.id, name=f"Расчёт {p.number}", calc_type="Предварительный",
                                  client=(pr.partner if pr else "") or "", product=((pr.name or pr.code) if pr else "") or "",
                                  projects=p.number, on_date=_today(), status="Черновик",
                                  notes="Создан автоматически: вы назначены руководителем проекта. Заполните стоимость и "
                                        "часы; «По нормам» — для сравнения."))
            n += 1
        done.add(str(p.id))
    s.value = ",".join(sorted(done))
    db.session.add(s)
    db.session.commit()
    return n


def project_light(project):
    """Светофор одной части проекта (для карточки проекта) или None (проект не в работе)."""
    from .planning import rows as plan_rows

    rows = [r for r in plan_rows() if r["p"].id == project.id]
    return project_lights(rows).get(project.id) if rows else None


SHEET2_T = {
    "ru": {"sheet": "Готовность сборок", "title": "Готовность сборок", "kpi": "Ключевые показатели",
           "cut": "Детали вырезаны", "asm": "Сборки собраны", "otk": "Проверки ОТК пройдены", "coop": "Детали ВК получены",
           "dl": "Сроки этапов", "dl2": "Сроки и общая готовность", "all": "Все работы", "of": "из", "done": "выполнено", "left": "осталось",
           "tree": "Сборки 1-го и 2-го уровня: выполнено работ из всех", "nr": "№", "item": "Сборка", "pct": "Готово",
           "total_lbl": "всего работ", "done_lbl": "выполнено",
           "hint": "Готовность сборки — доля выполненных работ маршрута самой сборки и всех её деталей.",
           "dlp": {"ontime": "в срок", "late_done": "с опозданием", "overdue": "просрочено", "ahead": "впереди",
                   "noplan": "без плана"}, "none": "нет данных", "assembled": "собрана"},
    "en": {"sheet": "Assemblies", "title": "Assembly progress", "kpi": "Key figures", "cut": "Parts cut",
           "asm": "Assemblies completed", "otk": "QC inspections passed", "coop": "Subcontracted parts received",
           "dl": "Milestone deadlines", "dl2": "Deadlines and overall progress", "all": "All operations", "of": "of", "done": "done", "left": "remaining",
           "tree": "Level 1 and 2 assemblies: operations completed of total", "nr": "No.", "item": "Assembly", "pct": "Done",
           "total_lbl": "total operations", "done_lbl": "completed",
           "hint": "Assembly progress is the share of completed operations of the assembly and all its parts.",
           "dlp": {"ontime": "on time", "late_done": "late", "overdue": "overdue", "ahead": "upcoming",
                   "noplan": "not planned"}, "none": "no data", "assembled": "assembled"},
}


def _report_sheet2(rep1, r, T1, lang, today):
    """Лист 2 отчёта заказчику (дизайн 43–45): ровная сетка 12 колонок по ~1,7 см (A4 книжная по ширине).
    Ключевые показатели — 4 кольца по 3 колонки, название над кольцом и цифры под ним — в ячейках; сроки этапов —
    кольцо + легенда в ячейках + кольцо «все работы»; сборки 1–2 уровня — горизонтальные полосы в процентах
    (светло-синяя — 100 %, поверх синяя — выполнено), у названия «выполнено из всего»."""
    from openpyxl.styles import Alignment, Font, PatternFill

    from .charts import assembly_tree, project_metrics
    from .xlreport import BLUE, INK, MUTED, add_sheet, doughnut, place

    T = SHEET2_T[lang]
    p = r["p"]
    rep = add_sheet(rep1, T["sheet"], 12, widths=[8.6] * 12)
    ws = rep.ws
    rep.header("APL Production", f"{T['title']} · {p.number}", f"{r['pr'].name or r['pr'].code} · {today:%d.%m.%Y}")
    data = rep.wb.create_sheet("_data")
    data.sheet_state = "hidden"
    m = project_metrics(p, r["cells"])
    work = r["stages"][-1][1] if r.get("stages") else [0, 0]
    row_d = 1

    def text(row, c1, c2, value, size=10, bold=False, color=INK, h="center"):
        cell = ws.cell(row, c1, value)
        cell.font = Font(name="Calibri", size=size, bold=bold, color=color)
        cell.alignment = Alignment(horizontal=h, vertical="center", wrap_text=True)
        if c2 > c1:
            ws.merge_cells(start_row=row, start_column=c1, end_row=row, end_column=c2)

    def ring(row, col, done, total, title):
        nonlocal row_d
        text(row, col, col + 2, title, size=10, bold=True)
        ws.row_dimensions[row].height = 28
        if total:
            ch = doughnut(data, row_d, [T["done"], T["left"]], [done, total - done], [BLUE, "C9DAF0"], None, size_cm=4.2)
            place(ws, ch, row + 1, col, x_off_cm=0.45)
            row_d += 3
            text(row + 10, col, col + 2, f"{round(done * 100 / total)}%", size=16, bold=True, color=BLUE)
            text(row + 11, col, col + 2, f"{done} {T['of']} {total}", size=9, color=MUTED)
        else:
            text(row + 5, col, col + 2, T["none"], size=9, color=MUTED)

    # ---- ключевые показатели
    rep.section(T["kpi"])
    top = rep.row
    for n, key in enumerate(("cut", "asm", "otk", "coop")):
        ring(top, 1 + n * 3, m[key][0], m[key][1], T[key])
    rep.row = top + 13
    # ---- сроки этапов: кольцо, легенда в ячейках, кольцо «все работы»
    rep.section(T["dl2"])
    top2 = rep.row
    dl = m["deadlines"]
    keys = ["ontime", "late_done", "overdue", "ahead", "noplan"]
    colors = ["1D6658", "D39B1E", "C23B3B", BLUE, "B4BDC8"]
    vals = [dl[k] for k in keys]
    text(top2, 1, 3, T["dl"], size=10, bold=True)
    ws.row_dimensions[top2].height = 28
    if sum(vals):
        ch = doughnut(data, row_d, [T["dlp"][k] for k in keys], vals, colors, None, size_cm=4.2)
        place(ws, ch, top2 + 1, 1, x_off_cm=0.45)
        row_d += 6
        for n, (k, col) in enumerate(zip(keys, colors)):
            rr = top2 + 2 + n * 2
            sw = ws.cell(rr, 4)
            sw.fill = PatternFill("solid", fgColor=col)
            ws.cell(rr, 4).value = None
            text(rr, 5, 6, T["dlp"][k], size=10, h="left")
            text(rr, 7, 7, dl[k], size=11, bold=True, h="right")
    else:
        text(top2 + 5, 1, 3, T["none"], size=9, color=MUTED)
    ring(top2, 10, work[0], work[1], T["all"])
    rep.row = top2 + 13
    # ---- сборки 1–2 уровня
    rep.section(T["tree"])
    tree = assembly_tree(p)
    if not tree:
        text(rep.row, 1, 12, T["none"], size=10, color=MUTED, h="left")
        rep.row += 1
    else:
        rep.row = _assembly_bars(ws, data, row_d, rep.row, tree, T)
    rep.row += 1
    text(rep.row, 1, 12, T["hint"], size=9, color=MUTED, h="left")
    rep.wb.active = 0


def _assembly_bars(ws, data, data_row, row, tree, T):
    """Горизонтальная диаграмма Excel по сборкам (стиль образца, синий): светло-синяя полоса — 100 % работ сборки,
    поверх синяя — выполнено (%); подпись слева — сборка и «выполнено из всего». Шкала в процентах — короткие сборки
    читаются так же, как большие. Высота — по числу сборок."""
    from openpyxl.chart import BarChart, Reference
    from openpyxl.chart.label import DataLabelList
    from openpyxl.chart.layout import Layout, ManualLayout
    from openpyxl.chart.shapes import GraphicalProperties
    from openpyxl.chart.text import RichText
    from openpyxl.drawing.line import LineProperties
    from openpyxl.drawing.text import CharacterProperties, Paragraph, ParagraphProperties

    from .xlreport import BLUE, INK, place

    col0 = 4  # данные — в скрытом листе, колонки D…F
    data.cell(data_row, col0, "")
    data.cell(data_row, col0 + 1, T.get("total_lbl", "всего работ"))
    data.cell(data_row, col0 + 2, T.get("done_lbl", "выполнено"))
    for k, a in enumerate(tree, start=1):
        name = f"{a['code']} {a['name']}".strip()
        name = (name[:34] + "…") if len(name) > 35 else name
        label = ("    " if a["level"] > 1 else "") + f"{name}  ({a['done']} {T['of']} {a['total']})"
        data.cell(data_row + k, col0, label)
        data.cell(data_row + k, col0 + 1, 1)
        data.cell(data_row + k, col0 + 2, round(a["pct"], 4))
    n = len(tree)
    ch = BarChart()
    ch.type, ch.grouping, ch.overlap, ch.gapWidth = "bar", "clustered", 100, 40
    ch.add_data(Reference(data, min_col=col0 + 1, max_col=col0 + 2, min_row=data_row, max_row=data_row + n),
                titles_from_data=True)
    ch.set_categories(Reference(data, min_col=col0, min_row=data_row + 1, max_row=data_row + n))
    total_s, done_s = ch.series
    total_s.graphicalProperties.solidFill, total_s.graphicalProperties.line.noFill = "DCE6F4", True
    done_s.graphicalProperties.solidFill, done_s.graphicalProperties.line.noFill = BLUE, True

    def rich(size, color, bold=False):
        return RichText(p=[Paragraph(pPr=ParagraphProperties(defRPr=CharacterProperties(sz=size, b=bold, solidFill=color)),
                                     endParaRPr=CharacterProperties())])

    dl = DataLabelList()
    dl.showVal, dl.showSerName, dl.showCatName, dl.showLegendKey = True, False, False, False
    dl.position = "inEnd"
    dl.numFmt = "0%"
    dl.txPr = rich(900, "FFFFFF", True)
    done_s.dLbls = dl
    ch.x_axis.scaling.orientation = "maxMin"  # первая сборка — сверху
    ch.x_axis.delete = False
    ch.x_axis.majorTickMark = "none"
    ch.x_axis.txPr = rich(900, INK)
    ch.x_axis.spPr = GraphicalProperties(ln=LineProperties(solidFill="D3D9E1"))
    ch.y_axis.delete = False
    ch.y_axis.scaling.min, ch.y_axis.scaling.max = 0, 1
    ch.y_axis.majorUnit = 0.25
    ch.y_axis.number_format = "0%"
    ch.y_axis.majorGridlines.spPr = GraphicalProperties(ln=LineProperties(solidFill="E3E7EC"))
    ch.y_axis.txPr = rich(800, "5B6876")
    ch.y_axis.majorTickMark = "none"
    ch.y_axis.spPr = GraphicalProperties(ln=LineProperties(noFill=True))
    ch.legend.position = "b"
    ch.roundedCorners = False
    ch.graphical_properties = GraphicalProperties(ln=LineProperties(noFill=True))
    ch.width = 19.6
    ch.height = max(4.0, 0.62 * n + 2.2)
    # под полосами — шкала 0–100 % и легенда: оставить ~1,5 см, чтобы легенда не наезжала на последнюю сборку (дизайн 46)
    plot_h = max(0.4, 1 - 0.02 - 1.5 / ch.height)
    ch.plot_area.layout = Layout(manualLayout=ManualLayout(x=0.42, y=0.02, w=0.55, h=round(plot_h, 3),
                                                           xMode="edge", yMode="edge"))
    ch.legend.layout = Layout(manualLayout=ManualLayout(x=0.42, y=round(1 - 0.7 / ch.height, 3), w=0.55,
                                                        h=round(0.55 / ch.height, 3), xMode="edge", yMode="edge"))
    place(ws, ch, row, 1)
    return row + int(ch.height / 0.53) + 2


def rename_project_refs(old: str, new: str) -> int:
    """Изделие переименовано (24.11.2026): в реестрах («Документы», «Расчёты», «Контакты» — поле «Проекты») старый номер
    заменяется новым, чтобы связь не потерялась. Возвращает число исправленных записей."""
    n = 0
    for key in REGISTERS:
        M = REGISTERS[key]["model"]
        if not hasattr(M, "projects"):
            continue
        for o in M.query.filter(M.projects.contains(old)).all():
            items = proj_list(o.projects)
            if old in items:
                o.projects = ", ".join(new if x == old else x for x in items)
                n += 1
    return n


def find_renamed(number: str):
    """Изделие, которое раньше называлось number (последнее переименование), или None."""
    from .models import ProjectRename

    r = ProjectRename.query.filter_by(old_number=number).order_by(ProjectRename.id.desc()).first()
    return r.project if r is not None else None
