"""Заготовительный участок: запуск частей проектов в производство и ведомости заготовок участков.

* «Запуск в производство» (/blanks): мастер заготовительного участка нажимает «Отправить в производство»
  у части проекта (таблица project_launch). Только после этого часть проекта видят рабочие участков
  (и «Лазерная резка»). Там же — сколько работ сделано на каждом участке и загрузка участков.
* Ведомости участков (/blanks/<участок>): как бумажные «Ведомости заготовок» — трубный лазер, пила, ножницы,
  вальцы, кромкогиб, механическая обработка, плазменная резка. В ведомость попадают позиции, у которых
  в маршруте есть работа участка (коды — STATIONS). Отметка «сколько сделано» и номер плавки — как в лазерной
  резке (ComponentOperation.qty_fact / done_at / done_by, OpRecord.heat_no).
* Цепочка: если предыдущая работа маршрута (по порядку seq) ещё не выполнена, строка показывается
  «Ждёт: <код>», но отметить её можно (на время внедрения мастер вносит отметки по бумажным ведомостям).
* Архив участка: часть проекта, где на участке всё сделано, уходит из списка участка кнопкой «В архив»
  (таблица station_archive) или сама через ARCHIVE_AFTER_DAYS дней после последней отметки.
* Права: модуль — «Права доступа» (id участка), колонки «Сделано» (cut) и «Номер плавки» (heat) —
  «Шаблоны модулей». Проверки на сервере в каждом обработчике.
"""
import io
import os
import re
from datetime import timedelta

from flask import Blueprint, abort, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from .extensions import db
from .fields import can_edit, can_view, custom_fields, field_required, values_for
from .menu import can, module_required
from .models import (STATION_LIST, Component, ComponentOperation, OpRecord, Product, Project, ProjectLaunch,
                     StationArchive)
from .production import REQUIREMENTS, parse_blank, parse_material
from .profiles import is_stud_bolt
from .timeutil import now_utc

bp = Blueprint("blk", __name__)

ARCHIVE_AFTER_DAYS = 7  # всё сделано и прошла неделя после последней отметки — часть проекта уходит в архив сама


REQ_BEND = ("Общие требования: при отсутствии указаний по разделке кромок под сварку на чертеже вид и параметры "
            "фаски должны быть согласованы со сварочным и конструкторским отделами.")
REQ_ROLL = REQ_BEND[:-1] + ". Маркировать: № н/з и № поз. по МК."

# Колонки ведомостей — как на бумажных бланках участков
_NR, _DRW, _POS = ("nr", "№ поз. по МК"), ("drawing", "№ чертежа"), ("pos", "поз.")
_NAME, _QTY, _NEXT = ("name", "Наименование"), ("qty", "Кол-во"), ("next", "Далее")
_SKETCH, _NOTE = ("sketch", "Эскиз"), ("note", "Примечание")
_THICK, _LEN, _WID = ("thick", "Толщина"), ("length", "Длина"), ("width", "Ширина")
LAYOUTS = {
    "sheet": [_NR, _DRW, _POS, ("standard", "Стандарт"), ("grade", "Материал"), _THICK, _LEN, _WID, _QTY, _NEXT,
              _SKETCH, _NOTE],
    "profile": [_NR, _DRW, _POS, _NAME, ("standard", "Сортамент"), ("grade", "Марка"), ("length", "Длина детали"),
                _QTY, _NEXT, _SKETCH, _NOTE],
    "shear": [_NR, _DRW, _POS, _NAME, ("standard", "Сортамент"), ("grade", "Марка"), _THICK, _LEN, _WID, _QTY, _NEXT,
              _SKETCH, _NOTE],
    "edge": [_NR, _DRW, _POS, _NAME, ("standard", "Сортамент"), ("grade", "Марка"), _THICK, _QTY,
             ("prev", "Предыдущая операция"), _NEXT, _SKETCH, _NOTE],
    "roll": [_NR, _DRW, _POS, ("grade", "Материал"), _THICK, _LEN, _WID, _QTY, _NEXT, _SKETCH, _NOTE],
    "mach": [_NR, _DRW, _POS, _NAME, ("standard", "Тип / стандарт"), ("grade", "Марка"), ("thick", "S"),
             ("length", "L"), ("width", "B"), _QTY, ("route", "Маршрут"), _NOTE],
}

# Участки: id модуля -> название, коды работ (нормализованные), вид ведомости. Рабочие — отдел «Заготовительный
# участок» (blank); какую ведомость видит рабочий — личные закладки (IT).
# «Лазерная резка» (ЛР) — свой модуль в production.py; здесь она только для обзора и запуска.
STATIONS = {
    "plasma": {"t": "Резка плазменная", "codes": ("ПЛА", "ПЛР"), "layout": "sheet",
               "req": REQUIREMENTS, "verb": "Вырезано"},
    "tube": {"t": "Трубный лазер", "codes": ("ТЛ",), "layout": "profile", "req": "",
             "verb": "Вырезано"},
    "saw": {"t": "Пила", "codes": ("П",), "layout": "profile", "req": "", "verb": "Отпилено"},
    "shear": {"t": "Ножницы", "codes": ("Н",), "layout": "shear", "req": "", "verb": "Нарезано"},
    "mach": {"t": "Механическая обработка", "codes": ("ПТ", "Т", "Р", "Ф", "ШК", "ШП", "ЭЭ"), "layout": "mach",
             "req": "", "verb": "Обработано", "heat_auto": True, "comment": True},  # комментарий работника (02.12.2026)
    "roll": {"t": "Вальцы", "codes": ("В",), "layout": "roll", "req": REQ_ROLL,
             "verb": "Сделано", "heat_auto": True},
    # + гибка, правка (25.11.2026): Г, ГФ, ТГ, ХР
    "edge": {"t": "Кромкогиб", "codes": ("КГ", "Г", "ГФ", "ТГ", "ХР"), "layout": "edge", "req": REQ_BEND,
             "verb": "Согнуто", "heat_auto": True},
    # сверлильная (СВ): ведомость как у участков, отмечают слесари своих бригад и мастер (решение владельца 24.11.2026)
    "drill": {"t": "Сверлильная", "codes": ("СВ",), "layout": "mach", "req": "", "verb": "Просверлено",
              "heat_auto": True},
    # травление нержавейки (ТР) — делаем у себя, отправляет и отмечает мастер (решение владельца 25.11.2026)
    "pickle": {"t": "Травление", "codes": ("ТР",), "layout": "mach", "req": "", "verb": "Протравлено",
               "heat_auto": True},
    # очистка абразивом (АО) — как травление, мастер (25.11.2026)
    "abrasive": {"t": "Очистка абразивом", "codes": ("АО",), "layout": "mach", "req": "", "verb": "Очищено",
                 "heat_auto": True},
}
# «▦ Материал» на ведомости: список профилей / прутков проекта по правилу зажима Ø220 (app/profiles.py)
MATERIAL_STATIONS = ("tube", "saw")
# Все участки заготовительного цеха по порядку (для «Запуска в производство» и загрузки участков)
OVERVIEW = [("laser", "Лазерная резка", ("ЛР",))] + [(sid, STATIONS[sid]["t"], STATIONS[sid]["codes"])
                                                  for sid, _ in STATION_LIST]  # порядок — как в меню мастера


def split_code(code: str):
    """«703793619 поз.2» (код из PDF Traceability List) -> («703793619», «2»); без «поз.» — (код, "")."""
    m = re.match(r"^(.*?)\s*поз\.?\s*(\S+)$", code or "")
    return (m.group(1), m.group(2)) if m else (code or "", "")


# ---------------------------------------------------------------- запуск и архив (общие для всех участков)

def released(project) -> bool:
    """Технолог нажал «Запустить в производство» (или мастер уже отправил в производство): только тогда часть проекта
    видят мастер и руководитель производства (решение владельца 23.11.2026)."""
    return project.release is not None or project.launch is not None


def launched_ids() -> set:
    return {pid for (pid,) in db.session.query(ProjectLaunch.project_id)}


def _ops(codes, project_ids=None):
    q = (ComponentOperation.query.filter(ComponentOperation.code.in_(list(codes)))
         .join(Component, Component.id == ComponentOperation.component_id)
         .join(Product, Product.id == Component.product_id))
    if project_ids is not None:
        q = q.filter(Product.project_id.in_(list(project_ids)))
    return q.all()


def station_totals(codes, project_ids=None) -> dict:
    """{id проекта: {"total", "done", "ready", "last"}} по работам участка; ready — не сделаны, но предыдущая
    работа маршрута выполнена; last — время последней отметки «всё сделано»."""
    result = {}
    for op in _ops(codes, project_ids):
        s = result.setdefault(op.component.product.project_id, {"total": 0, "done": 0, "ready": 0, "last": None})
        s["total"] += 1
        if op.state == "d":
            s["done"] += 1
            if op.done_at and (s["last"] is None or op.done_at > s["last"]):
                s["last"] = op.done_at
        elif prev_op(op) is None or prev_ready(prev_op(op)):
            s["ready"] += 1
    return result


def prev_ready(o) -> bool:
    """Предыдущая работа выполнена и (если IT включил для неё обязательный контроль) проверена — следующий этап открыт."""
    if o.state != "d":
        return False
    from .pc import op_status

    return op_status(o) == "done"


def archived(station: str, totals: dict) -> set:
    """Части проектов в архиве участка: убраны кнопкой, всё сделано больше ARCHIVE_AFTER_DAYS дней назад или изделие
    уже в общем архиве — отгружено / закрыто (решение владельца 24.11.2026: закрытые заказы нигде не висят в работе)."""
    from .summary import project_stats

    manual = {a.project_id for a in StationArchive.query.filter_by(station=station)}
    edge = now_utc() - timedelta(days=ARCHIVE_AFTER_DAYS)
    auto = {pid for pid, s in totals.items()
            if s["total"] and s["done"] == s["total"] and s["last"] and s["last"] < edge}
    stats = project_stats()
    closed = {pid for pid in totals if pid in stats and stats[pid].completed}
    return manual | auto | closed


def open_by_project(station: str, codes) -> dict:
    """{id проекта: сколько работ участка не сделано} — запущенные части проектов, не в архиве участка
    (подпункты меню и список частей проектов на странице участка)."""
    totals = station_totals(codes, launched_ids())
    gone = archived(station, totals)
    return {pid: s["total"] - s["done"] for pid, s in totals.items() if pid not in gone}


def prev_op(op):
    """Предыдущая работа маршрута позиции (если порядок известен)."""
    if op.seq is None:
        return None
    earlier = [o for o in op.component.ops if o.seq is not None and o.seq < op.seq]
    return max(earlier, key=lambda o: o.seq) if earlier else None


def next_op(op):
    if op.seq is None:
        return None
    later = [o for o in op.component.ops if o.seq is not None and o.seq > op.seq]
    return min(later, key=lambda o: o.seq) if later else None


def archive_toggle(station: str, project, field_module: str, endpoint: str, **kw):
    """«В архив» / «Вернуть из архива» для участка (право — «Изменяет» колонку cut участка)."""
    if not can_edit(field_module, "cut"):
        abort(403)
    rec = StationArchive.query.filter_by(station=station, project_id=project.id).first()
    if request.form.get("undo") == "1":
        if rec:
            db.session.delete(rec)
            db.session.commit()
            flash(f"{project.number}: возвращено из архива.", "success")
        else:
            flash(f"{project.number}: часть проекта ушла в архив сама (всё сделано больше {ARCHIVE_AFTER_DAYS} "
                  "дней назад) — вернуть нельзя.", "warning")
        return redirect(url_for(endpoint, **kw))
    if rec is None:
        db.session.add(StationArchive(station=station, project_id=project.id, archived_by=current_user))
        db.session.commit()
        flash(f"{project.number}: убрано в архив участка.", "success")
    return redirect(url_for(endpoint, **{k: v for k, v in kw.items() if k != "project"}))


# ---------------------------------------------------------------- блокировка отметки (решение владельца 22.11.2026)
# На участке несколько рабочих (механика — 4 токаря, лазер — 3, трубный лазер — 2, вальцы — 2), ведомость одна:
# кто первым отметил деталь — тот её «занял». Другой рабочий (пользователь со «своими закладками») эту отметку
# изменить не может; мастер и остальные, кому IT дал право отмечать, — могут (исправить, снять).

def locked_by(op, user):
    """Кто занял отметку, если она закрыта для user; None — можно отмечать."""
    # рабочий = свой набор закладок (подгруппа участка или личные); начальник отдела не блокируется
    if (op.done_by_id and op.done_by_id != user.id and getattr(user, "restricted", False)
            and not getattr(user, "is_head", False)):
        return op.done_by
    return None


def locked_count(codes, project, user) -> int:
    """Сколько несделанных работ участка в части проекта занято другими рабочими (для «Всё сделано и в архив»)."""
    return sum(1 for op in _ops(codes, [project.id]) if op.state != "d" and locked_by(op, user) is not None)


def locked_flash(op, who):
    flash(f"{op.component.code}: отметку уже поставил {who.display_name} — изменить её может он или мастер.", "danger")


# ---------------------------------------------------------------- ведомость участка

def _station_or_404(sid):
    st = STATIONS.get(sid)
    if st is None:
        abort(404)
    if not can(current_user, sid):
        abort(403)
    return st


# первичные работы — резка заготовки (лазер, трубный лазер, пила, плазма, ножницы): номер плавки вносят здесь;
# вторичные участки (heat_auto: механика, вальцы, кромкогиб) берут его у той же позиции из первой резки с номером
PRIMARY_CUT = ("ЛР", "ТЛ", "П", "ПЛА", "ПЛР", "Н")


def primary_heat(comp):
    """(номер плавки, код работы) из первой резки позиции, где номер внесён; ("", "") — нет."""
    for o in comp.ops_sorted:
        if o.code in PRIMARY_CUT and o.record is not None and o.record.heat_no:
            return o.record.heat_no, o.code_raw
    return "", ""


def station_rows(st, project) -> list:
    rows = []
    for op in _ops(st["codes"], [project.id]):
        comp = op.component
        standard, grade, thick = parse_material(comp.material)
        length, width = parse_blank(comp.blank)
        drawing, pos = split_code(comp.code)
        prev, nxt = prev_op(op), next_op(op)
        plan = op.qty_plan if op.qty_plan is not None else comp.qty
        rows.append({
            "op": op, "comp": comp, "nr": comp.nr, "drawing": drawing, "pos": pos, "name": comp.name,
            "standard": standard, "grade": grade, "thick": thick, "length": length, "width": width,
            "qty": plan or 0, "plan": plan or 0, "prev": prev.code_raw if prev else "",
            "next": nxt.code_raw if nxt else "", "sketch": comp.mat_note, "note": comp.note,
            "route": [(o.code_raw, o.state, o.id == op.id) for o in comp.ops_sorted],
            "heat": (primary_heat(comp)[0] if st.get("heat_auto") else (op.record.heat_no if op.record else "")),
            "heat_src": primary_heat(comp)[1] if st.get("heat_auto") else "",
            "no_heat": is_stud_bolt(comp), "done_qty": op.qty_fact or 0, "state": op.state,
            "comment": op.record.comment if op.record is not None else "",
            "waits": (prev.code_raw + (" — контроль" if prev.state == "d" else "")) if prev is not None
            and not prev_ready(prev) and op.state != "d" else "",
        })
    rows.sort(key=lambda r: (r["thick"] is None, r["thick"] or 0, r["grade"], r["standard"],
                             -(r["length"] if isinstance(r["length"], float) else 0), r["nr"].zfill(6)))
    return rows


def _status(r) -> str:
    if r["state"] == "d":
        return "d"
    if r["state"] == "p":
        return "p"
    return "wait" if r["waits"] else "ready"


def _dir_back(sid: str) -> str:
    """Куда вернуться после сохранения папки: в часть проекта, если форма была в ней."""
    pid = request.form.get("project_id", type=int)
    return url_for("blk.station_page", sid=sid, project=pid) if pid else url_for("blk.station_page", sid=sid)


def _tube_dir() -> str:
    from .heat_tube import folder

    return folder()


def _saw_dir() -> str:
    from .heat_saw import folder

    return folder()


@bp.get("/blanks/<sid>")
@login_required  # модуль участка (его id = sid) проверяет _station_or_404
def station_page(sid):
    st = _station_or_404(sid)
    project_id = request.args.get("project", type=int)
    see_archive = can(current_user, "blkarch")  # видеть архив участка — разрешение IT (рабочим по умолчанию нет)
    show_archive = request.args.get("archive") == "1" and see_archive
    launched = launched_ids()
    totals = station_totals(st["codes"], launched)
    gone = archived(sid, totals)
    manual = {a.project_id for a in StationArchive.query.filter_by(station=sid)}
    ids = [pid for pid in totals if (pid in gone) == show_archive]
    brigade = _brigade_ids()
    if brigade is not None:  # слесарь (сверлильная) — только части проектов своей бригады
        ids = [pid for pid in ids if pid in brigade]
    parts = [(p, totals[p.id]) for p in Project.query.filter(Project.id.in_(ids)).order_by(Project.number)] if ids else []
    not_launched = {pid for (pid,) in db.session.query(Product.project_id)
                    .join(Component, Component.product_id == Product.id)
                    .join(ComponentOperation, ComponentOperation.component_id == Component.id)
                    .filter(ComponentOperation.code.in_(list(st["codes"]))).distinct()} - launched
    ctx = {"st": st, "sid": sid, "parts": parts, "show_archive": show_archive, "waiting_launch": len(not_launched),
           "archive_days": ARCHIVE_AFTER_DAYS, "saw_dir": _saw_dir() if sid == "saw" else "", "tube_dir": _tube_dir() if sid == "tube" else "",
           "archived_count": len([p for p in totals if p in gone]) if see_archive else 0}
    if not project_id:
        return render_template("station.html", project=None, **ctx)
    project = db.get_or_404(Project, project_id)
    if brigade is not None and project.id not in brigade:
        abort(403)
    if project.id not in launched:
        flash(f"{project.number} ещё не отправлен в производство — мастер заготовительного участка запускает его "
              "в «Запуске в производство».", "warning")
        return redirect(url_for("blk.station_page", sid=sid))
    rows = station_rows(st, project)
    f = request.args.get("f", "all")
    counts = {k: sum(1 for r in rows if _status(r) == k) for k in ("ready", "wait", "p", "d")}
    shown = [r for r in rows if f == "all" or _status(r) == f]
    cfields = custom_fields(sid)
    columns = list(LAYOUTS[st["layout"]])
    if len(st["codes"]) > 1:  # на участке несколько работ (механика: ПТ, Т, Р) — какая именно
        columns.insert(3, ("opcode", "Операция"))
    t = totals.get(project.id, {"total": 0, "done": 0})
    mats = None
    if sid in MATERIAL_STATIONS and request.args.get("view") == "mat":
        from .profiles import station_materials

        mats = station_materials(sid, project)
    return render_template(
        "station.html", project=project, rows=shown, all_count=len(rows), counts=counts, f=f, columns=columns,
        product=project.products[0] if project.products else None, cfields=cfields,
        cvals=values_for(cfields, [r["op"].id for r in shown]), status=_status,
        all_done=bool(t["total"]) and t["done"] == t["total"], in_archive=project.id in gone,
        manual_archive=project.id in manual, mats=mats, has_mat=sid in MATERIAL_STATIONS,
        locked=lambda op: locked_by(op, current_user), **ctx)


def _brigade_ids():
    """Слесарь бригады — id частей проектов его бригады; остальным — None (без ограничения)."""
    from .models import ROLE_WELD, Assignment

    if current_user.role != ROLE_WELD or current_user.is_super:
        return None
    return {a.project_id for a in Assignment.query.filter_by(user_id=current_user.id)}


def _op_for(sid, op_id):
    st = _station_or_404(sid)
    op = db.get_or_404(ComponentOperation, op_id)
    if op.code not in st["codes"]:
        abort(400)
    if op.component.product.project_id not in launched_ids():
        abort(403)  # часть проекта не отправлена в производство
    brigade = _brigade_ids()
    if brigade is not None and op.component.product.project_id not in brigade:
        abort(403)  # слесарь — только своя бригада
    return st, op


def _back(sid, op):
    return redirect(url_for("blk.station_page", sid=sid, project=op.component.product.project_id,
                            f=request.form.get("f") or None, _anchor=f"r-{op.id}"))


@bp.post("/blanks/<sid>/<int:op_id>/done")
@login_required
def station_done(sid, op_id):
    """«Отметить»: сколько штук сделано. Всё — работа выполнена (кто и когда), 0 — отметка снимается."""
    st, op = _op_for(sid, op_id)
    if not can_edit(sid, "cut"):
        abort(403)
    from .itp import CLOSED_MSG, order_closed

    if order_closed(op.component.product.project):  # заказ закрыт — отметок нет (04.12.2026)
        flash(CLOSED_MSG, "danger")
        return _back(sid, op)
    who = locked_by(op, current_user)
    if who is not None:
        locked_flash(op, who)
        return _back(sid, op)
    try:
        qty = float(request.form.get("qty", "0").replace(",", "."))
    except ValueError:
        qty = -1
    plan = op.qty_plan if op.qty_plan is not None else (op.component.qty or 0)
    prev = prev_op(op)
    if qty and prev is not None and not prev_ready(prev):  # нельзя сделать деталь, которой ещё нет (решение владельца)
        flash(f"{op.component.code}: сначала должна быть выполнена предыдущая операция — {prev.code_raw}.", "danger")
        return _back(sid, op)
    if qty < 0 or (plan and qty > plan):
        flash(f"Укажите количество от 0 до {plan:g}.", "danger")
        return _back(sid, op)
    from . import correct

    msg = correct.block(op, qty)  # после «Отметить» рабочий количество сам не уменьшает (04.12.2026)
    if msg:
        flash(msg, "danger")
        return _back(sid, op)
    correct.log_fix(op, qty)
    op.qty_fact = qty or None
    op.fact_worker = ""  # отметка пользователя системы, не «из файла»
    op.done_by = current_user if qty else None
    op.done_at = now_utc() if plan and qty >= plan else None
    if st.get("comment") and "comment" in request.form:  # комментарий работника к отметке (механика)
        text = " ".join(request.form.get("comment", "").split())[:300]
        rec = op.record
        if rec is None and text:
            rec = OpRecord(op=op)
            db.session.add(rec)
        if rec is not None:
            rec.comment, rec.updated_by = text, current_user
    db.session.commit()
    nxt = next_op(op)
    tail = f" Следующая операция — {nxt.code_raw}." if nxt and op.done_at else ""
    flash(f"{op.component.code}: {st['verb'].lower()} {qty:g} из {plan:g}.{tail}", "success")
    return _back(sid, op)


@bp.post("/blanks/saw/xls")
@login_required
def saw_xls():
    """«⇪ Ведомость пилы (Excel)» (27.11.2026, app/saw_xls.py): Excel, перенесённый со сканов → предпросмотр."""
    import json
    import os
    import uuid

    from .production_store import uploads_dir
    from .saw_xls import plan, read_xlsx

    _station_or_404("saw")
    if not can_edit("saw", "heat"):
        abort(403)
    f = request.files.get("file")
    if not f or not f.filename.lower().endswith(".xlsx"):
        flash("Выберите Excel (.xlsx) ведомости пилы.", "warning")
        return redirect(url_for("blk.station_page", sid="saw"))
    token = uuid.uuid4().hex
    folder = uploads_dir("sawxls", token)
    path = os.path.join(folder, "src.xlsx")
    f.save(path)
    data = read_xlsx(path)
    with open(os.path.join(folder, "rows.json"), "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False)
    result = plan(data["rows"]) if not data["error"] else {"rows": []}
    return render_template("saw_xls.html", token=token, name=os.path.basename(f.filename)[:200],
                           error=data["error"], n_src=len(data["rows"]), **result,
                           n_ok=sum(1 for r in result["rows"] if r["ok"] and r["action"] != "уже есть"))


@bp.post("/blanks/saw/xls/<token>")
@login_required
def saw_xls_apply(token):
    """Записать плавки из проверенного предпросмотра (сопоставление пересчитывается по текущим данным)."""
    import json
    import os

    from .heat_pdf import apply
    from .production_store import uploads_dir
    from .saw_xls import plan

    _station_or_404("saw")
    if not can_edit("saw", "heat") or not re.fullmatch(r"[0-9a-f]{32}", token):
        abort(403)
    path = os.path.join(uploads_dir("sawxls", token), "rows.json")
    if not os.path.exists(path):
        abort(404)
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    n = apply(plan(data["rows"])["rows"], current_user._get_current_object())
    flash(f"Записано плавок: {n}.", "success")
    return redirect(url_for("blk.station_page", sid="saw"))


@bp.post("/blanks/saw/heat-dir")
@login_required
def saw_heat_dir_set():
    """Папка со сканами ведомости пилы (одна на всех; сервер читает её у себя на диске)."""
    from .heat_saw import set_folder

    _station_or_404("saw")
    if not can_edit("saw", "heat"):
        abort(403)
    path = request.form.get("path", "").strip().strip('"')
    if path and not os.path.isdir(path):
        flash(f"Папка «{path}» не найдена на сервере.", "danger")
        return redirect(_dir_back("saw"))
    set_folder(path)
    flash("Папка со сканами пилы сохранена." if path else "Папка со сканами пилы убрана.", "success")
    return redirect(_dir_back("saw"))


@bp.post("/blanks/saw/heat-scan", defaults={"project_id": None})
@bp.post("/blanks/saw/project/<int:project_id>/heat-scan")
@login_required
def saw_heat_scan(project_id=None):
    """«⟳ Плавки из папки (сканы)»: PDF-сканы ведомости пилы → предпросмотр «как прочитано» с галочками (app/heat_saw.py)."""
    import json
    import uuid

    from .heat_pdf import parse_many
    from .heat_saw import CACHE_FILE, folder, parse_scan, plan, scan_paths
    from .production_store import uploads_dir

    _station_or_404("saw")
    if not can_edit("saw", "heat"):
        abort(403)
    root = folder()
    only = None
    if project_id is not None:  # из карточки части проекта: только этот проект (05.12.2026)
        from .models import Project
        only = db.get_or_404(Project, project_id)
    if not root or not os.path.isdir(root):
        flash("Папка со сканами пилы не задана или недоступна — укажите её над ведомостью.", "warning")
        return redirect(url_for("blk.station_page", sid="saw"))
    paths = scan_paths(root)
    if not paths:
        flash(f"В папке «{root}» нет PDF.", "warning")
        return redirect(url_for("blk.station_page", sid="saw"))
    parsed, n_left = parse_many(paths, parser=parse_scan, cache_file=CACHE_FILE)
    token = uuid.uuid4().hex
    with open(os.path.join(uploads_dir("sawscan", token), "parsed.json"), "w", encoding="utf-8") as fh:
        json.dump(parsed, fh, ensure_ascii=False)
    if only is not None:
        with open(os.path.join(uploads_dir("sawscan", token), "only.txt"), "w", encoding="utf-8") as fh:
            fh.write(only.number.split()[0])
    result = plan(parsed, only.number.split()[0] if only is not None else None)
    return render_template("saw_heat_scan.html", token=token, project=only, source=root, n_files=len(paths), n_left=n_left,
                           errors=[(p["name"], p["error"]) for p in parsed if p.get("error")],
                           n_sug=sum(1 for r in result["rows"] if r.get("suggest") and r["action"] != "уже есть"),
                           **result)


@bp.post("/blanks/saw/project/<int:project_id>/heat-files")
@login_required
def saw_heat_files(project_id):
    """«⇪ Плавки из фото / PDF» пилы: файлы выбирает человек (фото листа с телефона или скан), не из папки;
    читаются так же, как папка, только для этой части проекта → предпросмотр с галочками."""
    import json
    import uuid

    from .heat_saw import IMAGE_EXT, parse_scan, plan
    from .production_store import uploads_dir

    _station_or_404("saw")
    if not can_edit("saw", "heat"):
        abort(403)
    project = db.get_or_404(Project, project_id)
    back = url_for("blk.station_page", sid="saw", project=project.id)
    files = [f for f in request.files.getlist("file") if f and f.filename]
    if not files:
        flash("Выберите фото листа или скан (jpg, png, PDF).", "warning")
        return redirect(back)
    token = uuid.uuid4().hex
    folder = uploads_dir("sawscan", token)
    parsed = []
    for k, f in enumerate(files[:20]):
        name = os.path.basename(f.filename.replace("\\", "/"))[:200]
        ext = os.path.splitext(name)[1].lower()
        if ext not in (".pdf",) + IMAGE_EXT:
            parsed.append({"name": name, "ocr": False, "lines": [], "error": "не PDF и не фото (jpg, png)"})
            continue
        path = os.path.join(folder, f"{k}{ext}")
        f.save(path)
        parsed.append(parse_scan(path, name))
    only = project.number.split()[0]
    with open(os.path.join(folder, "parsed.json"), "w", encoding="utf-8") as fh:
        json.dump(parsed, fh, ensure_ascii=False)
    with open(os.path.join(folder, "only.txt"), "w", encoding="utf-8") as fh:
        fh.write(only)
    result = plan(parsed, only)
    return render_template("saw_heat_scan.html", token=token, project=project, source="выбранные файлы", n_files=len(files), n_left=0,
                           errors=[(p["name"], p["error"]) for p in parsed if p.get("error")],
                           n_sug=sum(1 for r in result["rows"] if r.get("suggest") and r["action"] != "уже есть"), **result)


@bp.post("/blanks/saw/heat-scan/<token>")
@login_required
def saw_heat_scan_apply(token):
    """«Записать» отмеченное: сопоставление пересчитывается по текущим данным; пишутся только строки с галочкой «да»."""
    import json
    import shutil

    from .heat_pdf import apply
    from .heat_saw import plan
    from .production_store import uploads_dir

    _station_or_404("saw")
    if not can_edit("saw", "heat") or not re.fullmatch(r"[0-9a-f]{32}", token):
        abort(403)
    folder = uploads_dir("sawscan", token)
    path = os.path.join(folder, "parsed.json")
    if not os.path.exists(path):
        flash("Предпросмотр устарел — нажмите «Плавки из папки» ещё раз.", "warning")
        return redirect(url_for("blk.station_page", sid="saw"))
    with open(path, encoding="utf-8") as fh:
        parsed = json.load(fh)
    only, only_file = None, os.path.join(folder, "only.txt")
    if os.path.exists(only_file):
        with open(only_file, encoding="utf-8") as fh:
            only = fh.read().strip() or None
    n = apply(plan(parsed, only)["rows"], current_user._get_current_object(), confirmed=request.form.getlist("confirm"))
    shutil.rmtree(folder, ignore_errors=True)
    flash(f"Записано плавок пилы: {n}.", "success" if n else "warning")
    proj = None
    if only:
        from .heat_saw import known_projects
        proj = known_projects().get(only)
    return redirect(url_for("blk.station_page", sid="saw", project=proj.id) if proj else url_for("blk.station_page", sid="saw"))


@bp.post("/blanks/<sid>/<int:op_id>/heat")
@login_required
def station_heat(sid, op_id):
    _, op = _op_for(sid, op_id)
    if STATIONS.get(sid, {}).get("heat_auto") or not can_edit(sid, "heat"):
        abort(403)
    if is_stud_bolt(op.component):
        flash(f"{op.component.code}: у шпилек номер плавки не вносится.", "warning")
        return _back(sid, op)
    rec = op.record or OpRecord(op=op)
    rec.heat_no, rec.updated_by = request.form.get("heat", "").strip()[:60], current_user
    db.session.add(rec)
    db.session.commit()
    flash(f"{op.component.code}: номер плавки сохранён.", "success")
    from .heats import after_heat_saved

    after_heat_saved(op)  # все плавки части проекта заполнены — письмо технологу и РП (один раз)
    return _back(sid, op)


def _tube_project_or_403(project_id):
    _station_or_404("tube")
    if not can_edit("tube", "heat"):
        abort(403)
    project = db.get_or_404(Project, project_id)
    if project.id not in launched_ids():
        abort(403)
    return project


@bp.post("/blanks/tube/heat-dir")
@login_required
def tube_heat_dir_set():
    """Папка с отчётами раскроя труб (.yxy / PDF): одна на всех; сервер читает её у себя на диске."""
    from .heat_tube import set_folder

    _station_or_404("tube")
    if not can_edit("tube", "heat"):
        abort(403)
    path = request.form.get("path", "").strip().strip('"')
    if path and not os.path.isdir(path):
        flash(f"Папка «{path}» не найдена на сервере.", "danger")
        return redirect(_dir_back("tube"))
    set_folder(path)
    flash("Папка с отчётами раскроя труб сохранена." if path else "Папка с отчётами раскроя труб убрана.", "success")
    return redirect(_dir_back("tube"))


@bp.post("/blanks/tube/project/<int:project_id>/heat-scan")
@login_required
def tube_heat_scan(project_id):
    """«⟳ Плавки из папки» трубного лазера: файлы этой части проекта (.yxy и PDF) → тот же предпросмотр, что при загрузке
    файлов; запись — «Записать плавки» (tube_heat_pdf_apply)."""
    import json
    import uuid

    from .heat_pdf import parse_many
    from .heat_tube import CACHE_FILE, folder, parse_any, plan, scan_paths
    from .production_store import uploads_dir

    project = _tube_project_or_403(project_id)
    if not can_edit("tube", "heat"):
        abort(403)
    root = folder()
    back = url_for("blk.station_page", sid="tube", project=project.id)
    if not root or not os.path.isdir(root):
        flash("Папка с отчётами раскроя труб не задана или недоступна — укажите её на странице «Трубный лазер».", "warning")
        return redirect(back)
    paths = scan_paths(root, project)
    if not paths:
        flash(f"В папке «{root}» нет файлов раскроя (.yxy / PDF) для {project.number}.", "warning")
        return redirect(back)
    parsed, n_left = parse_many(paths, parser=parse_any, cache_file=CACHE_FILE)
    token = uuid.uuid4().hex
    with open(os.path.join(uploads_dir("heatpdf", token), "parsed.json"), "w", encoding="utf-8") as fh:
        json.dump(parsed, fh, ensure_ascii=False)
    result = plan(project, parsed)
    return render_template("laser_heat_pdf.html", project=project, token=token, tube=True, **result, source=root,
                           n_files=len(paths), n_left=n_left,
                           n_ok=sum(1 for r in result["rows"] if r["ok"] and r["action"] != "уже есть"))


@bp.post("/blanks/tube/project/<int:project_id>/heat-pdf")
@login_required
def tube_heat_pdf(project_id):
    """«Плавки из PDF» трубного лазера (02.12.2026): отчёты раскроя труб (картинка → OCR) → предпросмотр
    (app/heat_tube.py); запись — кнопкой «Записать плавки»."""
    import json
    import os
    import uuid

    from .heat_tube import parse_pdf, parse_yxy, plan
    from .production_store import uploads_dir

    project = _tube_project_or_403(project_id)
    files = [f for f in request.files.getlist("file") if f and f.filename]
    if not files:
        flash("Выберите отчёты раскроя труб: PDF или файлы CypTube (.yxy).", "warning")
        return redirect(url_for("blk.station_page", sid="tube", project=project.id))
    token = uuid.uuid4().hex
    folder = uploads_dir("heatpdf", token)
    parsed = []
    for f in files[:30]:
        name = os.path.basename(f.filename.replace("\\", "/"))[:200]
        head = f.stream.read(5)
        f.stream.seek(0)
        if name.lower().endswith(".yxy") and head[:2] == b"PK":  # файл раскроя CypTube (03.12.2026): читается без OCR
            path = os.path.join(folder, f"{len(parsed)}.yxy")
            f.save(path)
            parsed.append(parse_yxy(path, name))
            continue
        if not name.lower().endswith(".pdf") or head != b"%PDF-":
            parsed.append({"name": name, "error": "не PDF и не .yxy", "parts": [], "heats": []})
            continue
        path = os.path.join(folder, f"{len(parsed)}.pdf")
        f.save(path)
        parsed.append(parse_pdf(path, name))
    with open(os.path.join(folder, "parsed.json"), "w", encoding="utf-8") as fh:
        json.dump(parsed, fh, ensure_ascii=False)
    result = plan(project, parsed)
    return render_template("laser_heat_pdf.html", project=project, token=token, tube=True, **result,
                           n_ok=sum(1 for r in result["rows"] if r["ok"] and r["action"] != "уже есть"))  # sugg — в шаблоне


@bp.post("/blanks/tube/project/<int:project_id>/heat-pdf/<token>")
@login_required
def tube_heat_pdf_apply(project_id, token):
    """«Записать плавки» после предпросмотра: сопоставление пересчитывается по текущим данным."""
    import json
    import os
    import re
    import shutil

    from .heat_pdf import apply
    from .heat_tube import plan
    from .heats import after_heat_saved
    from .production_store import uploads_dir

    if not re.fullmatch(r"[0-9a-f]{32}", token):
        abort(404)
    project = _tube_project_or_403(project_id)
    folder = uploads_dir("heatpdf", token)
    try:
        with open(os.path.join(folder, "parsed.json"), encoding="utf-8") as fh:
            parsed = json.load(fh)
    except OSError:
        flash("Предпросмотр устарел — загрузите PDF ещё раз.", "warning")
        return redirect(url_for("blk.station_page", sid="tube", project=project.id))
    result = plan(project, parsed)
    n = apply(result["rows"], current_user._get_current_object(), confirmed=request.form.getlist("confirm"))
    shutil.rmtree(folder, ignore_errors=True)
    bad = sum(1 for r in result["rows"] if not r["ok"]) - len(request.form.getlist("confirm"))
    flash(f"{project.number}: плавки из PDF записаны в {n} поз." + (f" Не записано (не совпало): {bad}." if bad else ""),
          "success" if n else "warning")
    ops = [db.session.get(ComponentOperation, r["op_id"]) for r in result["rows"] if r["ok"] and r["op_id"]]
    if ops:
        after_heat_saved(ops[0])  # все плавки части проекта заполнены — письмо технологу и РП (один раз)
    return redirect(url_for("blk.station_page", sid="tube", project=project.id))


def _plasma_project_or_403(project_id):
    _station_or_404("plasma")
    if not can_edit("plasma", "heat"):
        abort(403)
    project = db.get_or_404(Project, project_id)
    if project.id not in launched_ids():
        abort(403)
    return project


@bp.post("/blanks/plasma/project/<int:project_id>/heat-files")
@login_required
def plasma_heat_files(project_id):
    """«Плавки из файлов» плазмы (03.12.2026): отчёты MGM-PLASMA (.oxps, текст читается напрямую) или PDF → предпросмотр
    → «Записать плавки» (app/heat_pdf.py: parse_oxps, plan(station="plasma"))."""
    import json
    import os
    import uuid

    from .heat_pdf import parse_oxps, parse_pdf, plan
    from .production_store import uploads_dir

    project = _plasma_project_or_403(project_id)
    files = [f for f in request.files.getlist("file") if f and f.filename]
    if not files:
        flash("Выберите отчёты раскроя плазмы: OXPS или PDF.", "warning")
        return redirect(url_for("blk.station_page", sid="plasma", project=project.id))
    token = uuid.uuid4().hex
    folder = uploads_dir("heatpdf", token)
    parsed = []
    for f in files[:30]:
        name = os.path.basename(f.filename.replace("\\", "/"))[:200]
        head = f.stream.read(5)
        f.stream.seek(0)
        low = name.lower()
        if low.endswith(".oxps") and head[:2] == b"PK":
            path = os.path.join(folder, f"{len(parsed)}.oxps")
            f.save(path)
            parsed.append(parse_oxps(path, name))
        elif low.endswith(".pdf") and head == b"%PDF-":
            path = os.path.join(folder, f"{len(parsed)}.pdf")
            f.save(path)
            parsed.append(parse_pdf(path, name))
        else:
            parsed.append({"name": name, "error": "не OXPS и не PDF", "parts": [], "title": "", "proj": "", "heat": ""})
    with open(os.path.join(folder, "parsed.json"), "w", encoding="utf-8") as fh:
        json.dump(parsed, fh, ensure_ascii=False)
    result = plan(project, parsed, station="plasma")
    return render_template("laser_heat_pdf.html", project=project, token=token, plasma=True, **result,
                           n_ok=sum(1 for r in result["rows"] if r["ok"] and r["action"] != "уже есть"))


@bp.post("/blanks/plasma/project/<int:project_id>/heat-files/<token>")
@login_required
def plasma_heat_apply(project_id, token):
    """«Записать плавки» после предпросмотра: сопоставление пересчитывается по текущим данным."""
    import json
    import os
    import re
    import shutil

    from .heat_pdf import apply, plan
    from .heats import after_heat_saved
    from .production_store import uploads_dir

    if not re.fullmatch(r"[0-9a-f]{32}", token):
        abort(404)
    project = _plasma_project_or_403(project_id)
    folder = uploads_dir("heatpdf", token)
    try:
        with open(os.path.join(folder, "parsed.json"), encoding="utf-8") as fh:
            parsed = json.load(fh)
    except OSError:
        flash("Предпросмотр устарел — загрузите файлы ещё раз.", "warning")
        return redirect(url_for("blk.station_page", sid="plasma", project=project.id))
    result = plan(project, parsed, station="plasma")
    n = apply(result["rows"], current_user._get_current_object(), confirmed=request.form.getlist("confirm"))
    shutil.rmtree(folder, ignore_errors=True)
    bad = sum(1 for r in result["rows"] if not r["ok"]) - len(request.form.getlist("confirm"))
    flash(f"{project.number}: плавки из файлов записаны в {n} поз." + (f" Не записано (не совпало): {bad}." if bad else ""),
          "success" if n else "warning")
    ops = [db.session.get(ComponentOperation, r["op_id"]) for r in result["rows"] if r["ok"] and r["op_id"]]
    if ops:
        after_heat_saved(ops[0])
    return redirect(url_for("blk.station_page", sid="plasma", project=project.id))


@bp.post("/blanks/<sid>/project/<int:project_id>/archive")
@login_required
def station_archive(sid, project_id):
    _station_or_404(sid)
    project = db.get_or_404(Project, project_id)
    if request.form.get("undo") != "1":
        t = station_totals(STATIONS[sid]["codes"], [project.id]).get(project.id)
        if not t or t["done"] < t["total"]:
            flash("В архив можно убрать, когда на участке всё сделано.", "danger")
            return redirect(url_for("blk.station_page", sid=sid, project=project.id))
    return archive_toggle(sid, project, sid, "blk.station_page", sid=sid)


def mark_all_and_archive(station: str, codes, project, user) -> int:
    """«Всё сделано по бумажной ведомости»: все работы участка в части проекта — выполнены (кол-во = план),
    часть проекта — в архив участка. Возвращает, сколько работ отмечено."""
    from .extra import close_marking_after_laser

    n = 0
    for op in _ops(codes, [project.id]):
        if op.state != "d":
            plan = op.qty_plan if op.qty_plan is not None else (op.component.qty or 0)
            op.qty_fact, op.done_by, op.done_at, op.fact_worker = plan or None, user, now_utc(), ""
            if op.code == "ЛР":
                close_marking_after_laser(op, True)
            n += 1
    if not StationArchive.query.filter_by(station=station, project_id=project.id).first():
        db.session.add(StationArchive(station=station, project_id=project.id, archived_by=user))
    db.session.commit()
    return n


@bp.post("/blanks/<sid>/project/<int:project_id>/all")
@login_required
def station_all(sid, project_id):
    st = _station_or_404(sid)
    if not can_edit(sid, "cut"):
        abort(403)
    project = db.get_or_404(Project, project_id)
    brigade = _brigade_ids()
    if project.id not in launched_ids() or (brigade is not None and project.id not in brigade):
        abort(403)
    busy = locked_count(st["codes"], project, current_user)
    if busy:
        flash(f"{project.number}: {busy} дет. уже начаты другим рабочим — их отмечает он или мастер. "
              "«Всё сделано и в архив» не выполнено.", "danger")
        return redirect(url_for("blk.station_page", sid=sid))
    n = mark_all_and_archive(sid, st["codes"], project, current_user)
    flash(f"{project.number}: {st['t']} — отмечено выполненными {n}, часть проекта в архиве участка.", "success")
    return redirect(url_for("blk.station_page", sid=sid))


@bp.get("/blanks/<sid>/export")
@login_required
def station_export(sid):
    """Ведомость участка в Excel — как бумажный бланк."""
    st = _station_or_404(sid)
    project = db.get_or_404(Project, request.args.get("project", type=int))
    rows = station_rows(st, project)
    pr = project.products[0] if project.products else None
    columns = list(LAYOUTS[st["layout"]]) + ([("opcode", "Операция")] if len(st["codes"]) > 1 else [])
    show_heat, show_done = can_view(sid, "heat"), can_view(sid, "cut")
    wb = Workbook()
    ws = wb.active
    ws.title = "Ведомость заготовок"
    ws.append(["н/з", project.number, "ВЕДОМОСТЬ ЗАГОТОВОК", "", "Конструктор:", pr.designer_name if pr else ""])
    ws.append(["Заказчик:", pr.partner if pr else "", st["t"].upper(), "", "Технолог:",
               pr.technologist_name if pr else ""])
    ws.append([st["req"]])
    ws.append([])
    head = [label for _, label in columns] + ["Статус"] + (["Номер плавки"] if show_heat else []) \
        + ([st["verb"]] if show_done else [])
    ws.append(head)
    for cell in ws[5]:
        cell.font, cell.fill = Font(bold=True), PatternFill("solid", fgColor="E9ECEF")
    labels = {"d": "Готово", "p": "В работе", "ready": "Можно изготавливать", "wait": "Ждёт предыдущую операцию"}
    for r in rows:
        values = []
        for key, _ in columns:
            if key == "route":
                values.append(" → ".join(code for code, _, _ in r["route"]))
            elif key == "opcode":
                values.append(r["op"].code_raw)
            else:
                values.append(r[key])
        values.append(labels[_status(r)])
        if show_heat:
            values.append(r["heat"])
        if show_done:
            values.append(r["done_qty"])
        ws.append(values)
    for i in range(1, len(head) + 1):
        ws.column_dimensions[get_column_letter(i)].width = 14
    ws.freeze_panes = "A6"
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    name = f"Ведомость {st['t']} " + re.sub(r"[^\w.-]+", "-", project.number) + ".xlsx"
    return send_file(buf, as_attachment=True, download_name=name,
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ---------------------------------------------------------------- «Запуск в производство» (мастер)

@bp.get("/blanks")
@module_required("launch")
def launch():
    """Части проектов: отправлена ли в производство, сколько работ сделано на каждом участке; загрузка участков."""
    from .summary import project_stats

    stats = project_stats()
    show_done = request.args.get("done") == "1"
    projects = [p for p in Project.query.order_by(Project.number).all()
                if p.products and released(p) and (stats[p.id].completed if show_done else not stats[p.id].completed)]
    ids = [p.id for p in projects]
    launched = launched_ids()
    by_station = {sid: station_totals(codes, ids) for sid, _, codes in OVERVIEW}
    stations = [(sid, t) for sid, t, _ in OVERVIEW if any(by_station[sid].values())]
    # загрузка участков: несделанные работы в запущенных частях проектов, из них «можно делать сейчас»
    load = []
    for sid, t in stations:
        live = [s for pid, s in by_station[sid].items() if pid in launched]
        load.append({"sid": sid, "t": t, "open": sum(s["total"] - s["done"] for s in live),
                     "ready": sum(s["ready"] for s in live), "parts": sum(1 for s in live if s["done"] < s["total"])})
    rows = [{"project": p, "launch": p.launch, "deadline": p.work_order.deadline if p.work_order else None,
             "cells": [by_station[sid].get(p.id) for sid, _ in stations]} for p in projects]
    rows.sort(key=lambda r: (r["launch"] is not None, r["project"].number))
    # материалы запущенных проектов — отдельная закладка «Металл в производстве» (materials.metal)
    return render_template("launch.html", rows=rows, stations=stations, load=load, show_done=show_done,
                           can_go=can_edit("launch", "go"), can_see_go=can_view("launch", "go"))


@bp.post("/blanks/launch/<int:project_id>")
@field_required("launch", "go")
@module_required("launch")
def launch_go(project_id):
    p = db.get_or_404(Project, project_id)
    if not released(p):
        abort(403)  # технолог ещё не запустил маршрутку в производство
    if request.form.get("undo") == "1":
        if p.launch:
            db.session.delete(p.launch)
            db.session.commit()
            flash(f"{p.number}: запуск отменён — рабочие участков больше не видят эту часть проекта.", "success")
    elif p.launch is None:
        p.launch = ProjectLaunch(launched_by=current_user)
        db.session.commit()
        flash(f"{p.number}: отправлено в производство — часть проекта появилась у рабочих участков.", "success")
    return redirect(url_for("blk.launch", _anchor=f"p-{p.id}"))


BLANK_CODES = {"ЛР", *(c for s in STATIONS.values() for c in s["codes"])}


def blank_progress(project) -> list:
    """[деталей прошли заготовительный участок, деталей с работами заготовительного участка] — для руководства."""
    done = total = 0
    for pr in project.products:
        for c in pr.components:
            ops = [o for o in c.ops if o.code in BLANK_CODES]
            if ops:
                total += 1
                done += all(o.state == "d" for o in ops)
    return [done, total]
