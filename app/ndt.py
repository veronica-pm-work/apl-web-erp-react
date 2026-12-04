"""«NDT» — карта неразрушающего контроля сварных швов (QSP 07.04.F2) к части проекта.

* Модуль одинаковый у инженера по сварке и конструктора (права — «Права доступа» / «Шаблоны модулей», колонка
  «Загрузка NDT»): список частей проектов, у каждой — «Загрузить NDT»; просмотр загруженного.
* Информационный журнал: какой объём контроля нужен (VT 100% — все швы; PT/MT, RT/UT — как в файле) и сверка с
  маршрутом технолога: есть ли у сборки (по № чертежа) работа контроля — PT/MT → ДСЦ или МПД, RT/UT → ГАМ или УЗК.
* Хранится последний загруженный файл (предыдущие — в списке загрузок); исходный файл можно скачать.
"""
import json
import os
import re
import uuid

from flask import Blueprint, abort, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from openpyxl import load_workbook

from .excel_import import _to_text, norm
from .extensions import db
from .fields import can_edit
from .menu import module_required
from .itp import sees_project
from .models import Component, NdtFile, NdtSkip, NdtWeld, Product, Project
from .production_store import uploads_dir

bp = Blueprint("ndt", __name__)

# Метод контроля в NDT -> какие работы маршрута его выполняют
CHECKS = {"pt_mt": ("PT/MT", ("ДСЦ", "МПД")), "rt_ut": ("RT/UT", ("ГАМ", "УЗК"))}
META = {"order no": "Заказ", "client": "Клиент", "designer": "Конструктор", "ref.standards": "Стандарты",
        "wql": "Уровень качества (WQL)", "data": "Дата", "joint coeff.": "Коэфф. сварного шва", "serial no.": "Серийный №"}


class NdtError(ValueError):
    pass


def _needed(value: str) -> bool:
    v = (value or "").strip()
    return bool(v) and v not in ("-", "—", "0")


def parse_ndt(stream) -> dict:
    """Excel NDT -> {"meta": {...}, "order_no": "26098.01", "form": "QSP 07.04.F2", "welds": [...]}."""
    try:
        wb = load_workbook(stream, read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001
        raise NdtError("Файл не читается как Excel (.xlsx).") from exc
    try:
        rows = [[_to_text(v) for v in r] for r in wb.worksheets[0].iter_rows(values_only=True)]
    finally:
        wb.close()
    head = next((i for i, r in enumerate(rows[:40]) if any(norm(c) == norm("Drawing No.") for c in r)), None)
    if head is None:
        raise NdtError("Не найдена таблица NDT: нужна колонка «Drawing No.» (форма QSP 07.04.F2).")
    hdr, sub = rows[head], rows[head + 1] if head + 1 < len(rows) else []

    def col(names, row):
        return next((i for i, c in enumerate(row) if norm(c) in {norm(n) for n in names}), None)

    c_weld, c_drw = col(["Weld No."], hdr), col(["Drawing No."], hdr)
    c_desc, c_rem = col(["Description"], hdr), col(["REMARKS"], hdr)
    c_pt, c_rt = col(["PT/MT"], sub) or col(["PT/MT"], hdr), col(["RT/UT"], sub) or col(["RT/UT"], hdr)
    meta, form = {}, ""
    for r in rows[:head]:
        for i, cell in enumerate(r):
            if not cell:
                continue
            if re.match(r"QSP\s", cell):
                form = cell
            m = re.match(r"\s*([A-Za-z. ]+?):\s*(.*)$", cell)
            if m and m.group(1).strip().lower() in META:
                nxt = next((x for x in r[i + 1:] if x), "")
                # пустая подпись («Serial No.:») — значение в соседней ячейке, если там не другая подпись
                value = m.group(2).strip() or ("" if re.match(r"\s*[A-Za-z. ]+:", nxt) else nxt)
                meta[META[m.group(1).strip().lower()]] = value
    welds = []
    for r in rows[head + 2:]:
        get = lambda i: r[i] if i is not None and i < len(r) else ""  # noqa: E731
        if not get(c_drw):
            continue
        welds.append({"weld_no": get(c_weld)[:20], "drawing": get(c_drw)[:120], "description": get(c_desc)[:300],
                      "pt_mt": get(c_pt)[:20], "rt_ut": get(c_rt)[:20], "remarks": get(c_rem)[:300]})
    if not welds:
        raise NdtError("В NDT нет строк со швами (заполнены «Drawing No.»).")
    return {"meta": meta, "order_no": meta.get("Заказ", ""), "form": form, "welds": welds}


def _same_project(order_no: str, number: str) -> bool:
    """«26098.01» в NDT = часть проекта «26098/01»."""
    a = re.sub(r"[^0-9a-zа-я]", "", (order_no or "").lower())
    return not a or a == re.sub(r"[^0-9a-zа-я]", "", number.lower())


def check_rows(project, ndt) -> list:
    """Строки NDT + сверка с маршрутом: [{weld, comp, need: [(метод, ok, коды маршрута)]}, ...]."""
    comps = {}
    for c in (Component.query.join(Product, Product.id == Component.product_id)
              .filter(Product.project_id == project.id)):
        comps.setdefault(norm(c.code), c)
    out = []
    for w in ndt.welds:
        comp = comps.get(norm(w.drawing))
        route = {o.code for o in comp.ops} if comp else set()
        need = []
        for key, (label, codes) in CHECKS.items():
            if _needed(getattr(w, key)):
                # ok: True — работа контроля в маршруте есть; False — нет; None — чертежа нет в составе проекта
                ok = None if comp is None else any(c in route for c in codes)
                need.append((label, ok, " / ".join(codes)))
        out.append({"weld": w, "comp": comp, "need": need})
    return out


def _go(default):
    """Из вкладки «NDT» карточки заказа (25.11.2026) — обратно туда (поле next), иначе — как раньше."""
    from .auth import _is_safe_next

    nxt = request.form.get("next")
    return redirect(nxt if _is_safe_next(nxt) else default)


def may_skip(p, user=None) -> bool:
    """«NDT не нужен»: кто загружает NDT (конструктор, сварочный отдел) и руководитель проекта этого изделия или его
    заказа (решение владельца 25.11.2026, pict 47)."""
    from flask_login import current_user as cu

    from .models import ROLE_PM

    user = user or cu
    if can_edit("ndt", "upload", user) or user.is_super:
        return True
    if user.role != ROLE_PM:
        return False
    if any(m.role_key == "pm" and m.user_id == user.id for m in p.members):
        return True
    itp = p.itp_link.itp if p.itp_link is not None else None
    pm = itp.member("pm") if itp is not None else None
    return pm is not None and pm.user_id == user.id


def project_ctx(p) -> dict:
    """Данные NDT части проекта: страница NDT и вкладка «NDT» карточки заказа."""
    ndt = p.ndt_files[0] if p.ndt_files else None
    rows = check_rows(p, ndt) if ndt else []
    groups = {}  # швы по чертежам (сборкам): сколько проверок нужно и сколько не хватает в маршруте
    for r in rows:
        g = groups.setdefault(r["weld"].drawing, {"drawing": r["weld"].drawing, "comp": r["comp"], "rows": [],
                                                  "bad": 0, "need": 0, "methods": set()})
        g["rows"].append(r)
        for label, ok, _ in r["need"]:
            g["need"] += 1
            g["bad"] += ok is False
            g["methods"].add(label)
    return dict(project=p, ndt=ndt, rows=rows, groups=list(groups.values()),
                meta=json.loads(ndt.meta or "{}") if ndt else {}, can_upload=can_edit("ndt", "upload"),
                can_skip=may_skip(p),
                last_change=__import__("app.undo", fromlist=["last"]).last("ndt", p),
                problems=sum(1 for r in rows for _, ok, _ in r["need"] if ok is False),
                not_found=sum(1 for r in rows if r["comp"] is None))


def _project(project_id):
    """Часть проекта, которую пользователь видит (itp.sees_project), иначе 403."""
    p = db.get_or_404(Project, project_id)
    if not sees_project(current_user, p):
        abort(403)
    return p


@bp.get("/ndt")
@module_required("ndt")
def index():
    from .summary import project_stats

    stats = project_stats()
    show_done = request.args.get("done") == "1"
    projects = [p for p in Project.query.order_by(Project.number).all()
                if p.products and (stats[p.id].completed if show_done else not stats[p.id].completed)  # закрыто — в «Архив»
                and sees_project(current_user, p)]  # кто какие изделия видит — itp.sees_project
    rows = []
    for p in projects:
        ndt = p.ndt_files[0] if p.ndt_files else None
        problems = checks = ok_n = 0
        if ndt:
            needs = [ok for r in check_rows(p, ndt) for _, ok, _ in r["need"]]
            problems, checks, ok_n = needs.count(False), len(needs), needs.count(True)
        rows.append({"project": p, "ndt": ndt, "skip": None if ndt else p.ndt_skip,
                     "problems": problems, "checks": checks, "ok": ok_n,
                     "drawings": len({w.drawing for w in ndt.welds}) if ndt else 0})
    return render_template("ndt.html", rows=rows, project=None, can_upload=can_edit("ndt", "upload"),
                           show_done=show_done, may_skip=may_skip)


@bp.get("/ndt/<int:project_id>")
@module_required("ndt")
def view(project_id):
    return render_template("ndt.html", **project_ctx(_project(project_id)))


@bp.post("/ndt/<int:project_id>/upload")
@module_required("ndt")
def upload(project_id):
    if not can_edit("ndt", "upload"):
        abort(403)
    p = _project(project_id)
    f = request.files.get("file")
    if not f or not f.filename:
        flash("Выберите файл NDT (.xlsx).", "danger")
        return _go(url_for("ndt.index", _anchor=f"p-{p.id}"))
    raw = f.read()
    try:
        import io

        data = parse_ndt(io.BytesIO(raw))
    except NdtError as exc:
        flash(f"{f.filename}: {exc}", "danger")
        return _go(url_for("ndt.index", _anchor=f"p-{p.id}"))
    if not _same_project(data["order_no"], p.number):
        flash(f"В файле указан заказ «{data['order_no']}», а выбрана часть проекта {p.number} — проверьте файл. "
              "NDT загружен.", "warning")
    stored = uuid.uuid4().hex + ".xlsx"
    with open(os.path.join(uploads_dir("ndt"), stored), "wb") as out:
        out.write(raw)
    meta = dict(data["meta"], **({"Форма": data["form"]} if data["form"] else {}))
    nf = NdtFile(project=p, original_name=os.path.basename(f.filename)[:255], stored_name=stored,
                 uploaded_by=current_user, order_no=data["order_no"][:40], meta=json.dumps(meta, ensure_ascii=False))
    nf.welds = [NdtWeld(**w) for w in data["welds"]]
    db.session.add(nf)
    db.session.flush()
    from .undo import snap_ndt_upload

    snap_ndt_upload(p, nf, f"загрузка {nf.original_name}")  # откат на шаг назад — отменить загрузку
    if p.ndt_skip:  # NDT всё-таки загружен — отметка «не нужен» снимается
        db.session.delete(p.ndt_skip)
    db.session.commit()
    flash(f"{p.number}: NDT загружен — швов {len(data['welds'])}.", "success")
    return _go(url_for("ndt.view", project_id=p.id))


@bp.post("/ndt/<int:project_id>/rows")
@module_required("ndt")
def save_rows(project_id):
    """Правка строк действующего NDT одной формой: изменить, «удалить» по галочке, добавить строку (24.11.2026).
    Перед изменением — копия (откат на шаг назад)."""
    from .undo import NDT_FIELDS, snap_ndt_rows

    if not can_edit("ndt", "upload"):
        abort(403)
    p = _project(project_id)
    nf = p.ndt_files[0] if p.ndt_files else None
    if nf is None:
        flash("NDT ещё не загружен.", "warning")
        return _go(url_for("ndt.index"))
    snap_ndt_rows(p, "правка строк NDT")
    f = request.form
    have = {w.id: w for w in nf.welds}
    ids, drop = f.getlist("id"), set(f.getlist("drop"))
    cols = {k: f.getlist(k) for k in NDT_FIELDS}
    n_new = n_del = 0
    for i, raw_id in enumerate(ids):
        vals = {k: " ".join((cols[k][i] if i < len(cols[k]) else "").split())[:300] for k in NDT_FIELDS}
        w = have.get(int(raw_id)) if raw_id.isdigit() else None
        if w is not None and raw_id in drop:
            db.session.delete(w)
            n_del += 1
            continue
        if w is None:
            if not any(vals.values()):
                continue
            w = NdtWeld()
            nf.welds.append(w)
            n_new += 1
        for k, v in vals.items():
            setattr(w, k, v[:20] if k in ("weld_no", "pt_mt", "rt_ut") else v[:120] if k == "drawing" else v)
    db.session.commit()
    flash(f"{p.number}: NDT сохранён" + (f", новых строк {n_new}" if n_new else "")
          + (f", удалено {n_del}" if n_del else "") + ".", "success")
    return _go(url_for("ndt.view", project_id=p.id, _anchor="edit"))


@bp.post("/ndt/<int:project_id>/undo")
@module_required("ndt")
def undo(project_id):
    """«↶ Отменить последнее изменение» NDT: загрузку (действует прежний файл) или правку строк."""
    from .undo import undo_ndt

    if not can_edit("ndt", "upload"):
        abort(403)
    p = _project(project_id)
    what = undo_ndt(p)
    db.session.commit()
    flash(f"{p.number}: отменено — {what}." if what else f"{p.number}: отменять нечего.", "success" if what else "warning")
    return _go(url_for("ndt.view", project_id=p.id) if p.ndt_files else url_for("ndt.index"))


@bp.post("/ndt/<int:project_id>/skip")
@login_required  # 25.11.2026: и руководитель проекта (у него модуля NDT нет) — право проверяет may_skip
def skip(project_id):
    """«NDT не нужен» / «NDT нужен» (undo=1) — у кого есть право загружать NDT и руководитель проекта (25.11.2026)."""
    p = _project(project_id)
    if not may_skip(p):
        abort(403)
    if request.form.get("undo"):
        if p.ndt_skip:
            db.session.delete(p.ndt_skip)
            flash(f"{p.number}: снова ждёт NDT.", "success")
    elif not p.ndt_skip and not p.ndt_files:
        db.session.add(NdtSkip(project=p, by=current_user))
        flash(f"{p.number}: отмечено «NDT не нужен».", "success")
    db.session.commit()
    return _go(url_for("ndt.index", _anchor=f"p-{p.id}"))


@bp.get("/ndt/file/<int:file_id>")
@module_required("ndt")
def download(file_id):
    nf = db.get_or_404(NdtFile, file_id)
    _project(nf.project_id)
    return send_file(os.path.join(uploads_dir("ndt"), nf.stored_name), as_attachment=True,
                     download_name=nf.original_name)


def remove_ndt_files(project) -> None:
    """При удалении проекта — исходные файлы NDT с диска (строки удаляет каскад)."""
    for nf in project.ndt_files:
        try:
            os.remove(os.path.join(uploads_dir("ndt"), nf.stored_name))
        except OSError:
            pass
