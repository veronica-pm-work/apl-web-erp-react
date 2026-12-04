"""«Сторож шагов» (04.12.2026, решение владельца): если шаг цепочки не сделан, ответственный получает напоминание,
затем — его руководитель, затем — руководитель производства и РП; все зависшие шаги видны на странице «Зависшие».

Лестница (сроки меняет IT в «Почте уведомлений», настройки remind.stall1 / stall2 / stall3; 0 — уровень выключен):
  1 (2 дня)  — ответственному за шаг;
  2 (4 дня)  — ему повторно и руководителю его отдела;
  3 (7 дней) — руководителю производства и руководителю проекта; шаг попадает на страницу «Зависшие».
Каждое письмо уходит один раз на (шаг, уровень): для шагов проекта — запись `notification` (kind `stall:<шаг>:<уровень>`),
для шагов заказа до маршрутки — `itp_mail`. Адреса — из «Почты уведомлений» (NOTIFY_*); нет адреса — письма нет,
но шаг на странице виден. Шаги участков (работа не отмечена в ведомости) здесь не контролируются: их срок — плановые даты
и «Нормы и загрузка». Данные шага вычисляются по текущему состоянию базы, ничего нового в неё не пишется.
"""
from collections import namedtuple

from flask import Blueprint, flash, redirect, render_template, request, url_for

from .extensions import db
from .menu import module_required
from .models import Itp, PartCheck, PartReceipt, Project
from .timeutil import now_utc

bp = Blueprint("stall", __name__)

# ключ: (что не сделано, кто делает, адрес ответственного, адрес его руководителя, где исправить)
STEPS = {
    "hand": ("Заказ не передан в конструкторский / технологический отдел", "руководитель проекта",
             "NOTIFY_PM", "NOTIFY_MARKETING", "Заказы → «Чертежи переданы…»"),
    "design_assign": ("Не назначен конструктор", "руководитель конструкторского отдела",
                      "NOTIFY_DESIGN_HEAD", "NOTIFY_MARKETING", "Заказ → Команда"),
    "design_done": ("Конструктор не нажал «Чертежи проработаны»", "конструктор",
                    "NOTIFY_DESIGN", "NOTIFY_DESIGN_HEAD", "Заказ → «Что мне сделать»"),
    "tech_assign": ("Не назначен технолог", "главный технолог", "NOTIFY_TECHHEAD", "NOTIFY_MARKETING",
                    "Заказ → Команда"),
    "route": ("Маршрутка к заказу не загружена", "технолог", "NOTIFY_TECH", "NOTIFY_TECHHEAD",
              "Проекты и загрузка"),
    "order": ("Снабжение не нажало «Заказано» по деталям ВК", "снабжение", "NOTIFY_SUPPLY", "NOTIFY_LEAD",
              "Заказ деталей ВК"),
    "launch": ("Мастер не запустил часть проекта в производство", "мастер", "NOTIFY_MASTER", "NOTIFY_LEAD",
               "Запуск в производство"),
    "dispatch": ("Мастер не нажал «Отправлено на ВК»", "мастер", "NOTIFY_MASTER", "NOTIFY_LEAD",
                 "Отправка и выдача ВК"),
    "receive": ("Склад не принял детали ВК", "склад", "NOTIFY_STOREKEEPER", "NOTIFY_LEAD", "Приёмка ВК по количеству"),
    "inspect": ("ОТК не проверил принятые детали ВК", "ОТК", "NOTIFY_QC", "NOTIFY_PM", "Контроль качества ВК"),
    "issue": ("Мастер не выдал проверенные детали ВК в бригаду", "мастер", "NOTIFY_MASTER", "NOTIFY_LEAD",
              "Отправка и выдача ВК"),
    "present": ("Позиция ждёт предъявления в журнал ОТК (сборка без неё не откроется)", "мастер / бригада",
                "NOTIFY_MASTER", "NOTIFY_LEAD", "Журнал предъявления"),
    "assembly": ("Сборка / работы после сборки (СК, С…) не отмечены, хотя все детали готовы", "бригада (назначает руководитель производства)",
                 "NOTIFY_LEAD", "NOTIFY_PM", "Сборка, Дополнительные операции"),
    "ship": ("Все работы сделаны, а «Упаковано» / «Отгружено» не нажато", "мастер", "NOTIFY_MASTER", "NOTIFY_LEAD",
             "Отгрузка"),
    "count": ("Не указано, сколько изделий в заказе — без этого заказ сам не закроется", "маркетинг / руководитель проекта",
              "NOTIFY_MARKETING", "NOTIFY_PM", "Заказ → «Ход заказа и данные» → «Данные заказа»"),
    "more": ("В заказе загружены не все изделия", "технологи", "NOTIFY_TECH", "NOTIFY_TECHHEAD", "Проекты и загрузка"),
}

Item = namedtuple("Item", "step itp project since what")  # what — детали для письма (позиции, номер)


def _days(since, now) -> int:
    return max(0, (now - since).days)


def scan(now=None) -> list:
    """Все шаги, которые готовы к выполнению, но не сделаны (без учёта сроков)."""
    from .otk import qc_closing_codes
    from .summary import project_stats

    out = []
    for i in Itp.query.filter(Itp.closed_at.is_(None)).all():
        if i.empty is not None:  # шаблон заказа без решения руководителя ТО — не контролируем
            continue
        pm = i.member("pm")
        if pm is not None and i.handed_at is None and not i.tech_open:
            out.append(Item("hand", i, None, i.created_at, i.number))
        if i.handed_to == "design" and i.design_done_at is None:
            d = i.member("design")
            if d is None:
                out.append(Item("design_assign", i, None, i.handed_at or i.created_at, i.number))
            else:
                out.append(Item("design_done", i, None, i.handed_at or i.created_at, i.number))
        if i.tech_open:
            since = i.design_done_at or i.handed_at or i.created_at
            if i.member("tech") is None:
                out.append(Item("tech_assign", i, None, since, i.number))
            elif not i.links:
                out.append(Item("route", i, None, since, i.number))
        if i.links:  # число изделий в заказе знают маркетинг и РП, а не технологи (04.12.2026)
            n = i.expect.n_products if i.expect is not None else None
            if n is None:
                out.append(Item("count", i, None, min(x.linked_at for x in i.links), f"{i.number}: загружено {len(i.links)}"))
            elif len(i.links) < n:
                out.append(Item("more", i, None, max(x.linked_at for x in i.links), f"{i.number}: загружено {len(i.links)} из {n}"))
    stats = project_stats()
    qc_codes = set(qc_closing_codes())
    for p in Project.query.all():
        st = stats.get(p.id)
        if st is None or st.completed or p.closed is not None or not p.products:
            continue
        itp = p.itp_link.itp if getattr(p, "itp_link", None) else None
        if itp is not None and itp.closed_at is not None:
            continue
        parts = list(p.parts)
        if p.release is not None:
            if p.launch is None:
                out.append(Item("launch", itp, p, p.release.at, p.number))
            _parts(out, itp, p, parts)
        if p.launch is not None:
            _present(out, itp, p, qc_codes)
            _assembly(out, itp, p)
            skip = itp is not None and itp.ship_skip is not None
            if st.work_done and not skip and not (p.shipment is not None and p.shipment.shipped_on):
                packed = p.shipment is not None and p.shipment.packed_at
                last = max([o.done_at for o in _ops(p) if o.done_at] or [p.launch.launched_at])
                out.append(Item("ship", itp, p, last, p.number + (" (упаковано, не отгружено)" if packed else "")))
    return out


def _ops(p):
    return [o for pr in p.products for c in pr.components for o in c.ops]


def _parts(out, itp, p, parts):
    def names(ps):
        return ", ".join(x.drawing_no for x in ps[:6]) + ("…" if len(ps) > 6 else "")

    sheet = [x for x in parts if x.sheet is not None]
    todo = [x for x in sheet if x.order is None]
    if todo:
        out.append(Item("order", itp, p, min(x.sheet.sent_at for x in todo), names(todo)))
    todo = [x for x in parts if x.order is not None and x.dispatch is None]
    if todo:
        out.append(Item("dispatch", itp, p, min(x.order.ordered_at for x in todo), names(todo)))
    todo = [x for x in parts if x.dispatch is not None and x.qty_to_receive > 0]
    if todo:
        out.append(Item("receive", itp, p, min(x.dispatch.sent_at for x in todo), names(todo)))
    todo = [x for x in parts if x.qty_wait_qc > 0]
    if todo:
        def last_receipt(x):
            r = PartReceipt.query.filter_by(part_id=x.id).order_by(PartReceipt.received_at.desc()).first()
            return r.received_at if r is not None else now_utc()

        since = min(last_receipt(x) for x in todo)
        out.append(Item("inspect", itp, p, since, names(todo)))
    todo = [x for x in parts if x.qty_to_issue > 0]
    if todo:
        def last_check(x):
            c = PartCheck.query.filter_by(part_id=x.id).order_by(PartCheck.checked_at.desc()).first()
            return c.checked_at if c is not None else now_utc()

        since = min(last_check(x) for x in todo)
        out.append(Item("issue", itp, p, since, names(todo)))


def _assembly(out, itp, p):
    """СБО готова к отметке (все входящие позиции сделаны), а не отмечена; либо СБО сделана, а работы после неё
    (СК, С…) открыты. Срок — от последней сделанной работы проекта / отметки сборки."""
    from .production import assembly_readiness

    ready = assembly_readiness(p)
    done_all = [o.done_at for o in _ops(p) if o.done_at]
    rows = []
    for pr in p.products:
        for c in pr.components:
            ops = sorted(c.ops, key=lambda o: o.seq)
            sbo = next((o for o in ops if o.code == "СБО"), None)
            if sbo is None:
                continue
            if sbo.state != "d":
                if not ready.get(sbo.id) and itp_visible_to_brigade(p):
                    rows.append((max(done_all or [p.launch.launched_at]), f"СБО {c.code}"))
            else:
                after = [o for o in ops if o.seq > sbo.seq and o.state != "d" and o.code not in ("ВИК", "ДСЦ")]
                if after:
                    rows.append((sbo.done_at or p.launch.launched_at, ", ".join(f"{o.code} {c.code}" for o in after)))
    if rows:
        out.append(Item("assembly", itp, p, min(r[0] for r in rows), "; ".join(r[1] for r in rows[:5]) + ("…" if len(rows) > 5 else "")))


def itp_visible_to_brigade(p) -> bool:
    from .itp import brigade_may_see

    return brigade_may_see(p)


def _present(out, itp, p, qc_codes):
    """Позиции с работой ОТК (ДСЦ, ВИК…), у которых предыдущая работа готова, а в журнал их никто не предъявил.
    Строки журнала создаются при его открытии, поэтому смотрим по маршруту, а не по журналу."""
    rows = []
    for pr in p.products:
        for c in pr.components:
            ops = sorted(c.ops, key=lambda o: o.seq)
            entry = c.otk_entry
            for k, o in enumerate(ops):
                if o.code not in qc_codes or o.state == "d":
                    continue
                prev = ops[k - 1] if k else None
                if prev is not None and prev.state != "d":
                    continue
                if entry is not None and entry.presented_at is not None:
                    continue
                rows.append((prev.done_at if prev is not None and prev.done_at else p.launch.launched_at, f"{o.code} {c.code}"))
    if rows:
        out.append(Item("present", itp, p, min(r[0] for r in rows), ", ".join(r[1] for r in rows[:6]) + ("…" if len(rows) > 6 else "")))


_CACHE = {"at": None, "n": 0}


def stalled_count() -> int:
    """Сколько шагов уже достигли первого уровня — число у пункта меню «Зависшие» (кэш на минуту: считается на каждой странице)."""
    now = now_utc()
    if _CACHE["at"] is None or (now - _CACHE["at"]).total_seconds() > 60:
        levels = level_days()
        _CACHE["n"] = sum(1 for it in scan(now) if level_of(_days(it.since, now), levels) > 0)
        _CACHE["at"] = now
    return _CACHE["n"]


def level_days() -> list:
    from .notifications import remind_days

    return [remind_days("stall1"), remind_days("stall2"), remind_days("stall3")]


def level_of(days: int, levels=None) -> int:
    """Какой уровень лестницы достигнут (0 — ещё рано)."""
    lv = 0
    for n, d in enumerate(levels or level_days(), 1):
        if d and days >= d:
            lv = n
    return lv


def _targets(step, level) -> list:
    from .notifications import recipient

    _, _, owner, head, _ = STEPS[step]
    keys = {1: [owner], 2: [owner, head], 3: ["NOTIFY_LEAD", "NOTIFY_PM"]}[level]
    seen, out = set(), []
    for k in keys:
        a = recipient(k)
        if a and a not in seen:
            seen.add(a)
            out.append(a)
    return out


def run(now=None) -> list:
    """Разослать напоминания по достигнутым уровням (каждое — один раз). Возвращает созданные письма."""
    from . import notifications
    from .itp import _link_itp, send_itp_mail
    from .mailtpl import render

    now = now or now_utc()
    levels = level_days()
    out = []
    for it in scan(now):
        days = _days(it.since, now)
        lv = level_of(days, levels)
        title, who, _, _, where = STEPS[it.step]
        for n in range(1, lv + 1):  # пропущенные уровни (сервер был выключен) не теряются
            to = ", ".join(_targets(it.step, n))
            if not to:
                continue
            ctx = dict(step=title, who=who, days=days, what=it.what, where=where, level=n,
                       order=it.itp.number if it.itp else "", project=it.project.number if it.project else "")
            if it.project is not None:
                ctx["link"] = notifications._link(it.project)
                subject, body = render("stall", **ctx)
                r = notifications._send_once(it.project, f"stall:{it.step}:{n}", to, subject, body)
            elif it.itp is not None:
                ctx["link"] = _link_itp(it.itp)
                subject, body = render("stall", **ctx)
                r = send_itp_mail(it.itp, f"stall:{it.step}:{n}", to, "stall", **{k: v for k, v in ctx.items() if k != "link"})
            else:
                r = None
            if r is not None:
                out.append(r)
    return out


# ------------------------------------------------------------- страница «Зависшие»

@bp.get("/stall")
@module_required("stall")
def index():
    now = now_utc()
    levels = level_days()
    rows = []
    for it in scan(now):
        days = _days(it.since, now)
        lv = level_of(days, levels)
        if lv == 0:
            continue
        title, who, _, _, where = STEPS[it.step]
        rows.append({"it": it, "days": days, "level": lv, "title": title, "who": who, "where": where})
    rows.sort(key=lambda r: (-r["level"], -r["days"]))
    return render_template("stall.html", rows=rows, levels=levels, steps=STEPS)


@bp.post("/stall/remind")
@module_required("stall")
def remind_now():
    """«Напомнить сейчас»: письмо ответственному по выбранному шагу, не дожидаясь срока (ещё раз — не уйдёт)."""
    step, pid, iid = request.form.get("step", ""), request.form.get("project", type=int), request.form.get("itp", type=int)
    if step not in STEPS:
        flash("Неизвестный шаг.", "danger")
        return redirect(url_for("stall.index"))
    from . import notifications
    from .itp import _link_itp, send_itp_mail
    from .mailtpl import render

    p = db.session.get(Project, pid) if pid else None
    i = db.session.get(Itp, iid) if iid else None
    to = ", ".join(_targets(step, 1))
    if not to:
        flash("Адрес ответственного не задан в «Почте уведомлений».", "warning")
        return redirect(url_for("stall.index"))
    title, who, _, _, where = STEPS[step]
    ctx = dict(step=title, who=who, days="—", what="", where=where, level=0,
               order=i.number if i else "", project=p.number if p else "")
    kind = f"stall:{step}:m{now_utc():%d%H%M}"
    if p is not None:
        ctx["link"] = notifications._link(p)
        subject, body = render("stall", **ctx)
        r = notifications._send_once(p, kind, to, subject, body)
    elif i is not None:
        ctx.pop("link", None)
        r = send_itp_mail(i, kind, to, "stall", **ctx)
    else:
        r = None
    flash("Напоминание отправлено." if r is not None else "Не отправлено (уже было или нет адреса).",
          "success" if r is not None else "warning")
    return redirect(url_for("stall.index"))
