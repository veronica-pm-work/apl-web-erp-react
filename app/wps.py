"""«WPS» — журнал WPS (сварочные технологии) к части проекта (23.11.2026), сварочный отдел — как NDT.

Журнал по образцу «List of used WPS's» (files/Pic/26114.01 List of used WPS's.xls, решение владельца 24.11.2026):
* таблица в программе — шапка (Serial #, Order number, DWG, наименование, Designer, Welding coordinator, Customer,
  Quality inspector, Date of acceptance) и строки швов (WpsJournal / WpsWeld). Шапка по умолчанию — из программы
  (defaults(): № изделия, код и наименование изделия, конструктор, инженер по сварке, заказчик); поправленное вручную
  или взятое из Excel хранится в WpsJournal и важнее данных программы;
* сварщик заполняет строки в программе ИЛИ загружает Excel (.xls / .xlsx, xl_wps.read_wps) — «добавить строки» или
  «заменить строки»; исходный файл сохраняется (WpsFile — история загрузок);
* «⬇ Excel по образцу» — НОВЫЙ файл с раскладкой образца (xl_wps.build_wps); пустой журнал = шаблон для заполнения.
* «Журнал WPS готов» ставит инженер по сварке ITP (или у кого право wps_any) — только после этого бригада видит
  сборки части проекта; до этого — напоминание раз в 3 дня (itp.wps_reminders).
Права: модуль `wps`; заполнять и загружать — колонка `wps.upload` шаблона модуля.
"""
import io
import json
import os
import uuid

from flask import Blueprint, abort, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user
from openpyxl import load_workbook

from .excel_import import _to_text
from .extensions import db
from .fields import can_edit
from .menu import module_required
from .models import ItpLink, Project, WpsFile, WpsJournal, WpsWeld
from .production_store import uploads_dir
from .timeutil import now_utc
from .xl_wps import HEAD_FIELDS, WELD_COLS, WELD_FIELDS, WpsReadError, build_wps, read_wps

bp = Blueprint("wps", __name__)

HEAD_TITLES = {"serial": "Serial #", "order_no": "Order number", "dwg": "DWG", "title": "Наименование изделия",
               "designer": "Designer (конструктор)", "coordinator": "Welding coordinator (инженер по сварке)",
               "customer": "Customer (заказчик)", "inspector": "Quality inspector name (ОТК)",
               "accepted": "Date of acceptance of the construction"}
WELD_TITLES = {"weld_no": "№ шва", "wps_no": "WPS №", "thickness": "Толщина", "diameter": "Нар. диаметр",
               "stamp": "Клеймо сварщика", "heat_no": "Плавка присадки", "weld_date": "Дата сварки",
               "info": "VT / доп. информация"}


class WpsError(ValueError):
    pass


def parse_wps(stream) -> dict:
    """Excel → {"columns": [...], "rows": [[...], ...]} (первый лист с данными) — прежний разбор «как есть»,
    для файлов не по образцу (оставлен для совместимости)."""
    try:
        wb = load_workbook(stream, read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001
        raise WpsError("Файл не читается как Excel (.xlsx).") from exc
    try:
        sheets = [[[_to_text(v) for v in r] for r in ws.iter_rows(values_only=True)] for ws in wb.worksheets]
    finally:
        wb.close()
    for rows in sheets:
        head = next((i for i, r in enumerate(rows[:40]) if any("wps" in c.lower() for c in r if c)
                     and sum(1 for c in r if c) >= 2), None)
        if head is None:
            head = next((i for i, r in enumerate(rows[:40]) if sum(1 for c in r if c) >= 3), None)
        if head is None:
            continue
        cols_idx = [i for i, c in enumerate(rows[head]) if c]
        columns = [rows[head][i][:80] for i in cols_idx]
        body = []
        for r in rows[head + 1:]:
            vals = [(r[i] if i < len(r) else "")[:200] for i in cols_idx]
            if any(vals):
                body.append(vals)
        if body:
            return {"columns": columns, "rows": body[:2000]}
    raise WpsError("В файле не найдена таблица WPS (строка заголовков и строки ниже).")


def _projects():
    """Части проектов, привязанные к ITP, которые видит пользователь (сварочный отдел — все)."""
    from .itp import visible

    itps = {i.id for i in visible(current_user)}
    links = [lk for lk in ItpLink.query.all() if lk.itp_id in itps]
    return sorted((lk.project for lk in links), key=lambda p: p.number)


def _project(project_id):
    p = db.get_or_404(Project, project_id)
    if p not in _projects():
        abort(403)
    return p


def _can_ready(project) -> bool:
    from .itp import project_svar

    s = project_svar(project)  # инженер по сварке изделия (или заказа)
    return (s is not None and s.user_id == current_user.id) or can_edit("itp", "wps_any")


def defaults(project) -> dict:
    """Шапка журнала из данных программы."""
    from .itp import project_svar

    prs = project.products
    pr = prs[0] if prs else None
    itp = project.itp_link.itp if project.itp_link is not None else None
    s = project_svar(project)
    return {"serial": "", "order_no": project.number, "dwg": (pr.code if pr else "") or "",
            "title": ", ".join(x.name or x.code for x in prs), "designer": pr.designer_name if pr else "",
            "coordinator": s.user.display_name if s is not None else "",
            "customer": (itp.customer if itp is not None and itp.customer else "") or (pr.partner if pr else "") or "",
            "inspector": "", "accepted": ""}


def head_of(project) -> dict:
    """Шапка: что поправлено вручную / из Excel, остальное — из программы."""
    d = defaults(project)
    j = project.wps_journal
    if j is not None:
        for k in HEAD_FIELDS:
            v = getattr(j, k) or ""
            if v:
                d[k] = v
    return d


def _journal(project) -> WpsJournal:
    if project.wps_journal is None:
        project.wps_journal = WpsJournal()
    return project.wps_journal


def _has_journal(project) -> bool:
    return bool(project.wps_files) or (project.wps_journal is not None and bool(project.wps_journal.welds))


@bp.get("/wps")
@module_required("wps")
def index():
    from .summary import project_stats

    stats = project_stats()
    show_done = request.args.get("done") == "1"  # отгружено / закрыто — только по «И завершённые» (24.11.2026)
    projects = _projects()
    n_done = sum(1 for p in projects if stats[p.id].completed)
    rows = [{"p": p, "itp": p.itp_link.itp, "file": p.wps_files[0] if p.wps_files else None, "ready": p.wps_ready,
             "welds": len(p.wps_journal.welds) if p.wps_journal is not None else 0, "has": _has_journal(p),
             "can_ready": _can_ready(p), "need": not stats[p.id].completed and p.launch is not None and bool(p.assignments) and p.wps_ready is None}
            for p in projects if (stats[p.id].completed if show_done else not stats[p.id].completed)]
    return render_template("wps.html", rows=rows, project=None, can_upload=can_edit("wps", "upload") and (current_user.is_super or not __import__("app.pc", fromlist=["x"]).is_weld_ctrl(current_user)),
                           show_done=show_done, n_done=n_done)


def _may_edit(project) -> bool:
    """Правка журнала: право на колонку и не «чистый» контролёр. Сварочный контролёр (обязанность weld_ctrl) журнал
    только смотрит (04.12.2026) — правит инженер по сварке изделия / заказа или тот, у кого есть «wps_any»."""
    from .itp import project_svar
    from .pc import is_weld_ctrl

    if not can_edit("wps", "upload"):
        return False
    if current_user.is_super or not is_weld_ctrl(current_user):
        return True
    s = project_svar(project)
    return (s is not None and s.user_id == current_user.id) or can_edit("itp", "wps_any")


@bp.get("/wps/<int:project_id>")
@module_required("wps")
def view(project_id):
    p = _project(project_id)
    f = p.wps_files[0] if p.wps_files else None
    j = p.wps_journal
    old = None  # прежний файл не по образцу (до 24.11.2026) — показываем как был
    if f is not None and (j is None or not j.welds) and f.columns:
        old = {"columns": json.loads(f.columns or "[]"), "rows": json.loads(f.rows or "[]")}
    return render_template("wps.html", project=p, f=f, head=head_of(p), defaults=defaults(p),
                           welds=j.welds if j is not None else [], old=old, head_fields=HEAD_FIELDS,
                           head_titles=HEAD_TITLES, weld_fields=WELD_FIELDS, weld_titles=WELD_TITLES,
                           sample_titles={k: t for k, t, _ in WELD_COLS},
                           can_upload=_may_edit(p), has=_has_journal(p),
                           last_change=__import__("app.undo", fromlist=["last"]).last("wps", p),
                           can_ready=_can_ready(p), itp=p.itp_link.itp if p.itp_link else None)


def _need_edit(project_id):
    p = _project(project_id)
    if not _may_edit(p):
        abort(403)
    return p


@bp.post("/wps/<int:project_id>/head")
@module_required("wps")
def save_head(project_id):
    """Шапка журнала: пустое поле — снова из программы."""
    p = _need_edit(project_id)
    from .undo import snap_wps

    snap_wps(p, "шапка журнала")  # откат на шаг назад
    j = _journal(p)
    base = defaults(p)
    for k in HEAD_FIELDS:
        v = " ".join((request.form.get(k) or "").split())[:200]
        setattr(j, k, "" if v == base.get(k, "") else v)
    j.updated_by, j.updated_at = current_user, now_utc()
    db.session.commit()
    flash(f"{p.number}: шапка журнала WPS сохранена.", "success")
    return redirect(url_for("wps.view", project_id=p.id))


@bp.post("/wps/<int:project_id>/rows")
@module_required("wps")
def save_rows(project_id):
    """Строки швов одной формой: правка, новые строки, «удалить» по галочке. Пустые новые строки не сохраняются."""
    p = _need_edit(project_id)
    from .undo import snap_wps

    snap_wps(p, "правка строк")  # откат на шаг назад
    j = _journal(p)
    f = request.form
    have = {w.id: w for w in j.welds}
    ids = f.getlist("id")
    cols = {k: f.getlist(k) for k in WELD_FIELDS}
    drop = set(f.getlist("drop"))
    n_new = n_del = 0
    for i, raw_id in enumerate(ids):
        vals = {k: " ".join((cols[k][i] if i < len(cols[k]) else "").split())[:200] for k in WELD_FIELDS}
        w = have.get(int(raw_id)) if raw_id.isdigit() else None
        if w is not None and raw_id in drop:
            db.session.delete(w)
            n_del += 1
            continue
        if w is None:
            if not any(vals.values()):
                continue
            w = WpsWeld()
            j.welds.append(w)
            n_new += 1
        for k, v in vals.items():
            setattr(w, k, v)
        w.sort = i + 1
    j.updated_by, j.updated_at = current_user, now_utc()
    db.session.commit()
    flash(f"{p.number}: журнал WPS сохранён" + (f", новых строк {n_new}" if n_new else "")
          + (f", удалено {n_del}" if n_del else "") + ".", "success")
    return redirect(url_for("wps.view", project_id=p.id, _anchor="welds"))


@bp.post("/wps/<int:project_id>/upload")
@module_required("wps")
def upload(project_id):
    """Excel по образцу (.xls / .xlsx): шапка из файла заменяет поля, где в файле что-то есть; строки — добавить
    к журналу или заменить (mode=replace). Исходный файл — в истории загрузок."""
    p = _need_edit(project_id)
    f = request.files.get("file")
    name = os.path.basename(f.filename or "") if f else ""
    ext = os.path.splitext(name.lower())[1]
    if not f or ext not in (".xls", ".xlsx"):
        flash("Выберите журнал WPS в формате Excel (.xls или .xlsx).", "danger")
        return redirect(url_for("wps.view", project_id=p.id))
    raw = f.read()
    try:
        data = read_wps(raw, name)
    except WpsReadError as exc:
        flash(f"{name}: {exc}", "danger")
        return redirect(url_for("wps.view", project_id=p.id))
    from .undo import snap_wps

    snap_wps(p, f"загрузка {name}")  # откат на шаг назад
    stored = uuid.uuid4().hex + ext
    with open(os.path.join(uploads_dir("wps"), stored), "wb") as out:
        out.write(raw)
    columns = [WELD_TITLES[k] for k in WELD_FIELDS]
    db.session.add(WpsFile(project=p, original_name=name[:255], stored_name=stored, uploaded_by=current_user,
                           columns=json.dumps(columns, ensure_ascii=False),
                           rows=json.dumps([[w[k] for k in WELD_FIELDS] for w in data["welds"]], ensure_ascii=False)))
    j = _journal(p)
    base = defaults(p)
    for k, v in data["head"].items():
        if k in HEAD_FIELDS and v:
            setattr(j, k, "" if v == base.get(k, "") else v[:200])
    replace = request.form.get("mode") == "replace"
    removed = 0
    if replace:
        removed = len(j.welds)
        j.welds.clear()  # delete-orphan — прежние строки удаляются
    start = max((w.sort or 0 for w in j.welds), default=0)
    for i, w in enumerate(data["welds"], 1):
        j.welds.append(WpsWeld(sort=start + i, **w))
    j.updated_by, j.updated_at = current_user, now_utc()
    db.session.commit()
    flash(f"{p.number}: из файла {name} — строк {len(data['welds'])}"
          + (f" (прежние {removed} заменены)" if replace else " добавлено к журналу")
          + ". Когда журнал готов, нажмите «Журнал WPS готов» — бригада увидит сборки.", "success")
    return redirect(url_for("wps.view", project_id=p.id))


@bp.post("/wps/<int:project_id>/undo")
@module_required("wps")
def undo(project_id):
    """«↶ Отменить последнее изменение» журнала WPS (откат на шаг назад; можно повторять)."""
    from .undo import undo_wps

    p = _need_edit(project_id)
    what = undo_wps(p)
    db.session.commit()
    flash(f"{p.number}: отменено — {what}." if what else f"{p.number}: отменять нечего.", "success" if what else "warning")
    return redirect(url_for("wps.view", project_id=p.id, _anchor="welds"))


@bp.get("/wps/<int:project_id>/export")
@module_required("wps")
def export(project_id):
    """«⬇ Excel по образцу» — новый файл «List of used WPS's» (пустой журнал — шаблон для заполнения)."""
    p = _project(project_id)
    welds = p.wps_journal.welds if p.wps_journal is not None else []
    data = build_wps(head_of(p), welds)
    return send_file(io.BytesIO(data), as_attachment=True,
                     download_name=f"{p.number.replace('/', '.')} List of used WPS's.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@bp.get("/wps/file/<int:file_id>")
@module_required("wps")
def download(file_id):
    wf = db.get_or_404(WpsFile, file_id)
    _project(wf.project_id)
    return send_file(os.path.join(uploads_dir("wps"), wf.stored_name), as_attachment=True,
                     download_name=wf.original_name)


def remove_wps_files(project) -> None:
    for wf in project.wps_files:
        try:
            os.remove(os.path.join(uploads_dir("wps"), wf.stored_name))
        except OSError:
            pass
