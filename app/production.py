"""Производство: «Заказы в работе» (руководитель производства) и «Сборка» (слесарь-сборщик).

* Руководитель производства назначает на часть проекта бригаду (слесарей-сборщиков) и срок изготовления.
* Слесарь-сборщик видит только проекты, на которые назначен, и в них только сборки (позиции с операцией СБО).
  Галочка «Сделано» ставит отметку его отдела на операции СБО (ComponentOperationMark): кто и когда.
* Проверки на сервере: модуль разрешён отделу; отмечать может только назначенный на проект сотрудник,
  чей отдел указан у операции СБО в справочнике «Операции и отделы».
"""
import io
import re
from collections import OrderedDict
from datetime import date, datetime

from flask import Blueprint, abort, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from .extensions import db
from .fields import can_edit, can_view, custom_fields, display, field_required, values_for
from . import correct
from .menu import module_required
from .models import (ROLE_BLANK, ROLE_WELD, Assignment, Component, ComponentOperation, ComponentOperationMark, Department,
                     OpRecord, Operation, OrderComment, Product, Project, StationArchive, User, WorkOrder)
from .summary import project_stats
from .timeutil import now_utc

bp = Blueprint("prod", __name__)

FITTER_ROLE = ROLE_WELD       # из какого отдела набираются бригады
# Отделы со своим комментарием к заказу (колонка шаблона orders «note_<код>»). Добавить отдел — строка здесь.
NOTE_DEPTS = [("marketing", "Маркетинг")]
# Кто назначает бригады и сроки, кто ставит «Сделано» — задаёт IT в «Шаблонах модулей» (app/fields.py)


def assembly_progress(project) -> list:
    """[готово, всего] по сборкам (операциям СБО) проекта."""
    ops = project.assembly_ops()
    return [sum(1 for _, _, o in ops if o.state == "d"), len(ops)]


def my_open_assemblies(user) -> int:
    """Для счётчика в меню: сколько сборок ещё не сделано в проектах пользователя."""
    from .itp import brigade_may_see

    total = 0
    for a in Assignment.query.filter_by(user_id=user.id):
        if not brigade_may_see(a.project):  # ITP: сборки — после «Журнал WPS готов»
            continue
        done, all_ = assembly_progress(a.project)
        total += all_ - done
    return total


def _qty(text: str) -> str:
    """«1tk / 1kg» -> «1tk» (как колонка «КОЛ-ВО» в «Заказах в работе»)."""
    return (text or "").split("/")[0].strip()


def _order_rows(show_done=False):
    from .blanks import blank_progress, released

    stats = project_stats()
    rows = []
    for p in Project.query.order_by(Project.number).all():
        if not p.products or (stats[p.id].completed and not show_done) or not released(p):
            continue  # незапущенную технологом маршрутку руководитель производства не видит
        brigade = [a.user for a in p.assignments]
        wo = p.work_order
        rows.append({
            "project": p, "products": p.products, "brigade": brigade,
            "brigade_text": " / ".join(u.display_name for u in brigade),
            "deadline": wo.deadline if wo else None, "asm": assembly_progress(p), "blank": blank_progress(p),
            "comment": p.order_comment.text if p.order_comment else "",
            # для экрана: сначала заказы без бригады, внутри — по сроку
            "has_brigade": bool(brigade), "deadline_key": (wo.deadline if wo and wo.deadline else date.max),
            "stations": _station_breakdown(p), "coop": [p.inspected_count, len(p.parts)], "otk": _otk_progress(p),
            "notes": order_notes(p),
        })
    # как в Excel: по бригадам, внутри — по сроку
    rows.sort(key=lambda r: (not r["brigade"], r["brigade_text"], r["deadline"] or date.max, r["project"].number))
    return rows


WAITING_ROLES = ("marketing", "pm", "techhead", "it")  # кому видна серая группа «Ждут выдачи в производство»


def waiting_rows(user, until="release") -> list:
    """Изделия, которые ещё не дошли до производства (решение владельца 24.11.2026): серая группа в «Изделиях в
    работе» (until="release" — технолог не нажал «Чертежи выданы в производство») и в «Изделиях в производстве»
    РП (until="launch" — ещё и не запущенные мастером). Руководитель проекта — свои и ничьи (pm_sees)."""
    from .itp import pm_sees

    if user.role not in WAITING_ROLES:
        return []
    stats = project_stats()
    out = []
    for p in Project.query.order_by(Project.number).all():
        if not p.products or p.bom_archive is not None or not pm_sees(user, p):
            continue
        if p.bom is not None and p.release is None:
            from .bom import bom_seen

            if not bom_seen(user, p.bom):  # BOM технолога до «Показать», предварительный BOM РП — не показываем
                continue
        if stats[p.id].completed and p.release is not None:  # BOM без работ «завершён» по счёту, но ещё не выдан
            continue
        if p.release is not None and (until == "release" or p.launch is not None):
            continue
        who = p.launched_by
        out.append({"project": p, "products": p.products, "itp": p.itp_link.itp if p.itp_link else None,
                    "by": who.display_name if who else "", "at": p.created_at,
                    "wait": "технолог: «Чертежи выданы в производство»" if p.release is None
                    else "мастер: «Отправить в производство»"})
    return out


def _station_breakdown(project) -> list:
    """[(код участка, сделано, всего)] — работы заготовительного участка по видам (ЛР, ТЛ, П…), только имеющиеся."""
    from .blanks import OVERVIEW

    order = [(c, sid) for sid, _, codes in OVERVIEW for c in codes]
    counts = {}
    for pr in project.products:
        for c in pr.components:
            for o in c.ops:
                for code, _ in order:
                    if o.code == code:
                        d = counts.setdefault(code, [0, 0])
                        d[1] += 1
                        d[0] += o.state == "d"
    return [(code, *counts[code]) for code, _ in order if code in counts]


def order_notes(project) -> list:
    """Комментарии к заказу, которые видит пользователь: руководителя производства (OrderComment) и отделов
    (ProjectNote). [{key, label, text, by, at, edit, url}]"""
    out = []
    if can_view("orders", "comment"):
        oc = project.order_comment
        out.append({"key": "comment", "label": "Руководитель производства", "text": oc.text if oc else "",
                    "by": oc.updated_by if oc else None, "at": oc.updated_at if oc and oc.text else None,
                    "edit": can_edit("orders", "comment"), "url": url_for("prod.order_save", project_id=project.id)})
    notes = {n.dept_code: n for n in project.notes}
    for dept, label in NOTE_DEPTS:
        key = f"note_{dept}"
        if can_view("orders", key):
            n = notes.get(dept)
            out.append({"key": key, "label": label, "text": n.text if n else "", "by": n.updated_by if n else None,
                        "at": n.updated_at if n and n.text else None, "edit": can_edit("orders", key),
                        "url": url_for("prod.note_save", project_id=project.id, dept=dept)})
    return out


def _otk_progress(project) -> list:
    """[проверка пройдена, позиций в журнале ОТК] по части проекта."""
    entries = [c.otk_entry for pr in project.products for c in pr.components if c.otk_entry]
    return [sum(1 for e in entries if e.verdict_kind == "pass"), len(entries)]


# ---------------------------------------------------------------- «Заказы в работе»

@bp.get("/orders")
@module_required("orders")
def orders():
    fitters = User.query.filter_by(role=FITTER_ROLE).order_by(User.full_name, User.username).all()
    fitter_dept = Department.query.filter_by(code=FITTER_ROLE).first()
    rows = _order_rows()
    cfields = custom_fields("orders")
    # группы по заказу (26100 → 26100/01, 26100-02…): у заказа — ITP или красное «ITP не привязан»
    from .order import order_base

    groups = {}
    for r in rows:
        g = groups.setdefault(order_base(r["project"].number), {"base": order_base(r["project"].number), "rows": [],
                                                                  "itps": {}, "no_itp": 0})
        g["rows"].append(r)
        lk = r["project"].itp_link
        if lk is None:
            g["no_itp"] += 1
        else:
            g["itps"][lk.itp_id] = lk.itp
    groups = sorted(groups.values(), key=lambda g: g["base"])
    return render_template("orders.html", rows=rows, groups=groups, fitters=fitters, today=date.today(),
                           cfields=cfields, cvals=values_for(cfields, [r["project"].id for r in rows]),
                           fitter_dept=fitter_dept.name if fitter_dept else FITTER_ROLE,
                           waiting=waiting_rows(current_user))


@bp.post("/orders/<int:project_id>")
@module_required("orders")
def order_save(project_id):
    """Строка «Заказов в работе»: бригада (добавить / убрать слесаря), срок, комментарий.
    Каждое поле меняется, только если оно пришло в форме И у отдела право «Изменяет» на эту колонку."""
    f = request.form
    edit = {k: can_edit("orders", k) for k in ("brigade", "deadline", "comment")}
    if not any(edit.values()):
        abort(403)
    p = db.get_or_404(Project, project_id)
    msg = []

    if edit["brigade"]:
        fitter_q = User.query.filter(User.role == FITTER_ROLE)
        if "fitters" in f or f.get("brigade_all") == "1":        # весь список сразу
            chosen = set(f.getlist("fitters", type=int))
            wanted = {u.id: u for u in fitter_q.filter(User.id.in_(chosen))} if chosen else {}
        else:                                                   # «добавить слесаря» / «убрать»
            wanted = {a.user_id: a.user for a in p.assignments}
            add = f.get("add_fitter", type=int)
            if add:
                u = fitter_q.filter(User.id == add).first()
                if u is None:
                    flash("Можно назначить только сотрудника Слесарно-сборочной группы.", "danger")
                else:
                    wanted[u.id] = u
            remove = f.get("remove", type=int)
            if remove:
                wanted.pop(remove, None)
        before = {a.user_id for a in p.assignments}
        if set(wanted) != before:
            for a in list(p.assignments):
                if a.user_id not in wanted:
                    p.assignments.remove(a)
            for uid, u in wanted.items():
                if uid not in before:
                    p.assignments.append(Assignment(user=u))
            msg.append("бригада: " + (" / ".join(u.display_name for u in wanted.values()) or "не назначена"))

    if edit["deadline"] and "deadline" in f:
        raw = f.get("deadline", "").strip()
        try:
            deadline = datetime.strptime(raw, "%Y-%m-%d").date() if raw else None
        except ValueError:
            flash("Некорректная дата срока изготовления.", "danger")
            return redirect(url_for("prod.orders", _anchor=f"o-{p.id}"))
        current = p.work_order.deadline if p.work_order else None
        if current != deadline:
            wo = p.work_order or WorkOrder(project=p)
            wo.deadline = deadline
            db.session.add(wo)
            msg.append(f"срок {deadline:%d.%m.%Y}" if deadline else "срок не задан")

    if edit["comment"] and "comment" in f:
        text = f.get("comment", "").strip()[:1000]
        if (p.order_comment.text if p.order_comment else "") != text:
            oc = p.order_comment or OrderComment(project=p)
            oc.text, oc.updated_by = text, current_user
            db.session.add(oc)
            msg.append("комментарий сохранён" if text else "комментарий удалён")

    db.session.commit()
    flash(f"Заказ {p.number}: " + (", ".join(msg) if msg else "без изменений") + ".", "success")
    nxt = f.get("next")
    from .auth import _is_safe_next

    if _is_safe_next(nxt):
        return redirect(nxt)
    return redirect(url_for("prod.orders", saved=p.id, _anchor=f"o-{p.id}"))


@bp.post("/orders/<int:project_id>/note/<dept>")
@module_required("orders")
def note_save(project_id, dept):
    """Комментарий отдела к заказу (например маркетинга). Право — «Изменяет» колонку note_<отдел> модуля orders."""
    from .models import ProjectNote

    if dept not in dict(NOTE_DEPTS) or not can_edit("orders", f"note_{dept}"):
        abort(403)
    p = db.get_or_404(Project, project_id)
    text = request.form.get("text", "").strip()[:1000]
    n = next((x for x in p.notes if x.dept_code == dept), None)
    if n is None:
        n = ProjectNote(project=p, dept_code=dept)
        db.session.add(n)
    if n.text != text:
        n.text, n.updated_by = text, current_user
    db.session.commit()
    flash(f"Заказ {p.number}: комментарий {'сохранён' if text else 'удалён'}.", "success")
    nxt = request.form.get("next")
    from .auth import _is_safe_next

    return redirect(nxt if _is_safe_next(nxt) else url_for("prod.orders", saved=p.id, _anchor=f"o-{p.id}"))


@bp.get("/orders/export")
@module_required("orders")
def orders_export():
    """Выгрузка в формате файла «Заказы в работе» (+ колонка готовности сборок)."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Изделия в работе"
    rows = _order_rows()
    cfields = custom_fields("orders")  # колонки IT, которые видит отдел пользователя
    cvals = values_for(cfields, [r["project"].id for r in rows])
    head = ["ЗАКАЗЫ", "КОЛ-ВО", "ЗАКАЗЧИК", "НАИМЕНОВАНИЕ", "БРИГАДА", "СРОК ИЗГОТОВЛЕНИЯ", "СБОРКИ ГОТОВО",
            "КОММЕНТАРИЙ"]
    ws.append(head + [f.label.upper() for f in cfields])
    for cell in ws[1]:
        cell.font, cell.fill = Font(bold=True), PatternFill("solid", fgColor="E9ECEF")
    show_b, show_d, show_c = (can_view("orders", k) for k in ("brigade", "deadline", "comment"))
    for r in rows:
        pr = r["products"][0]
        ws.append([r["project"].number, _qty(pr.qty_text), pr.partner, " / ".join(x.name for x in r["products"]),
                   r["brigade_text"] if show_b else "", r["deadline"] if show_d else None,
                   f"{r['asm'][0]} из {r['asm'][1]}" if r["asm"][1] else "", r["comment"] if show_c else ""]
                  + [display(f, cvals.get((f.id, r["project"].id), "")) for f in cfields])
        ws.cell(ws.max_row, 6).number_format = "DD.MM.YYYY"
    for i, w in enumerate((12, 8, 22, 30, 30, 18, 14, 40) + (18,) * len(cfields), 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name=f"Изделия в работе {now_utc():%Y-%m-%d}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ---------------------------------------------------------------- «Лазерная резка» (оператор лазерного станка)

LASER = "ЛР"
REQUIREMENTS = ("Общие требования: 1. К вырезанным деталям приложить сертификат на металл. 2. Маркировать: № з/н и "
                "№ поз. по МК. 3. Допустимые отклонения вырезаемых деталей по ISO 9013-111.")


def parse_material(text: str):
    """«Plate EN1.4301 (AISI 304) s3 EN10028-7» -> («Plate S3 EN10028-7», «1.4301», 3.0)."""
    text = text or ""
    thick = re.search(r"(?<![A-Za-z])[sS]\s?(\d+(?:[.,]\d+)?)\b", text)
    grade, standard = "", text
    m = re.search(r"EN\s?(\d\.\d{4})\s*(\([^)]*\))?", text)
    # из PDF «Traceability List» марка идёт отдельно: «Plate S1 EN10088-2 1,4307 2B», «Plate S10 EN10025-2 S235JR»
    m = m or re.search(r"(?<![\d.,])(1[.,]4\d{3})(?!\d)", text) or re.search(r"\b(S\d{3}[A-Z][A-Z0-9]*)\b", text)
    if m:
        grade = m.group(1).replace(",", ".")
        standard = text[:m.start()] + text[m.end():]
    standard = re.sub(r"(?<![A-Za-z])s(\d)", r"S\1", " ".join(standard.split()))
    return standard, grade, (float(thick.group(1).replace(",", ".")) if thick else None)


def parse_blank(text: str):
    """«3760.4*1990» -> (3760.4, 1990); «Ø1300/Ø1200» -> («Ø1300/Ø1200», ""); «L=380» -> (380, "")."""
    text = (text or "").strip()
    m = re.fullmatch(r"(\d+(?:[.,]\d+)?)\s*[*xх×]\s*(\d+(?:[.,]\d+)?)", text)
    if m:
        return float(m.group(1).replace(",", ".")), float(m.group(2).replace(",", "."))
    m = re.fullmatch(r"L\s*=\s*(\d+(?:[.,]\d+)?)", text)
    if m:
        return float(m.group(1).replace(",", ".")), ""
    return text, ""


def _laser_ops(project_id=None):
    q = (ComponentOperation.query.filter(ComponentOperation.code == LASER)
         .join(Component, Component.id == ComponentOperation.component_id)
         .join(Product, Product.id == Component.product_id))
    if project_id:
        q = q.filter(Product.project_id == project_id)
    return q.all()


def laser_open_by_project() -> dict:
    """{id проекта: сколько деталей ещё не вырезано} — для меню: только части проектов, отправленные мастером
    в производство и не убранные в архив участка (app/blanks.py)."""
    from .blanks import open_by_project

    return open_by_project("laser", (LASER,))


def _laser_rows(project):
    rows = []
    for op in _laser_ops(project.id):
        comp = op.component
        standard, grade, thick = parse_material(comp.material)
        length, width = parse_blank(comp.blank)
        ops = comp.ops_sorted
        nxt = ""
        if op.seq is not None:  # порядок операций известен («Маршрут по компонентам» / «Контроль производства»)
            later = [o for o in ops if o.seq is not None and o.seq > op.seq]
            nxt = later[0].code_raw if later else ""
        plan = op.qty_plan if op.qty_plan is not None else comp.qty
        rows.append({"op": op, "comp": comp, "product": comp.product, "standard": standard, "grade": grade,
                     "thick": thick, "length": length, "width": width, "plan": plan or 0, "next": nxt,
                     "note": comp.mat_note, "heat": op.record.heat_no if op.record else "",
                     "cut": op.qty_fact or 0, "state": op.state})
    # как в ведомости: по толщине, затем по материалу и размеру
    rows.sort(key=lambda r: (r["thick"] is None, r["thick"] or 0, r["grade"], r["standard"],
                             -(r["length"] if isinstance(r["length"], float) else 0), r["comp"].nr.zfill(6)))
    return rows


def _is_sheet(row) -> bool:
    """Лист: в «Материале» есть толщина (s3) или наименование начинается с Plate / Лист (пруток, профиль — нет)."""
    return row["thick"] is not None or re.match(r"\s*(plate|лист)", row["standard"] or "", re.I) is not None


def laser_sheet_summary(rows):
    """«Материал» на странице лазера: какие листы есть в части проекта — список без количеств (решение владельца
    22.11.2026: участку нужен только перечень материала). Уникальные толщина + марка + стандарт, по толщине."""
    seen = OrderedDict()
    for r in rows:
        if _is_sheet(r):
            seen.setdefault((r["thick"], r["grade"], r["standard"]),
                            {"thick": r["thick"], "grade": r["grade"], "standard": r["standard"]})
    return sorted(seen.values(), key=lambda g: (g["thick"] is None, g["thick"] or 0, g["grade"], g["standard"]))


_UID_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"  # без 0/O/1/I — чтобы не путать на наклейке


def ensure_uid(comp) -> str:
    """Индивидуальный номер детали (QR-наклейка): «D-XXXXXXXX», уникален, присваивается один раз и хранится в базе."""
    import secrets

    if comp.uid:
        return comp.uid
    while True:
        uid = "D-" + "".join(secrets.choice(_UID_ALPHABET) for _ in range(8))
        if not Component.query.filter_by(uid=uid).first():
            break
    comp.uid = uid
    db.session.commit()
    return uid


def qr_svg(url: str) -> str:
    """QR-код ссылкой на карточку детали — готовая картинка SVG (пусто, если библиотека segno не установлена)."""
    try:
        import segno
    except ImportError:
        return ""
    return segno.make(url, error="m").svg_inline(scale=4, border=1, dark="#000", light="#fff", omitsize=True)


@bp.get("/p/<uid>")
def part_by_uid(uid):
    """Ссылка из QR-кода: открывает карточку детали по индивидуальному номеру (нужен вход в систему)."""
    comp = Component.query.filter_by(uid=uid.upper()).first_or_404()
    return redirect(url_for("prod.part_card", comp_id=comp.id))


@bp.get("/part/<int:comp_id>")
def part_card(comp_id):
    """«Карточка детали» (образец по gm, 03.12.2026) — только просмотр: чертёж / контур DXF, свойства, маршрут изготовления
    с отметками, примечание. Открывается значком-глазом в ведомостях. Ничего не меняет."""
    from .blanks import launched_ids
    from .fields import can_edit
    from .menu import _BY_ID, can

    if not current_user.is_authenticated:
        return redirect(url_for("auth.login", next=request.path))
    views = ("laser", "lparts", "launch", "rcard", "asm", "extra", "pview", "metal", "proj", "sum") + tuple(
        k for k in STATIONS_VIEW() if k in _BY_ID)
    if not (current_user.is_super or any(m in _BY_ID and can(current_user, m) for m in views)):
        abort(403)
    comp = db.get_or_404(Component, comp_id)
    product = comp.product
    project = product.project
    if project.id not in launched_ids() and not (current_user.is_super or can(current_user, "launch") or can(current_user, "proj")):
        abort(403)
    standard, grade, thick = parse_material(comp.material)
    length, width = parse_blank(comp.blank)
    names = {o.code: (o.name_ru or o.name_en or o.code_raw) for o in Operation.query.all()}
    steps, current = [], None
    for op in comp.ops_sorted:
        st = op.state
        plan = op.qty_plan if op.qty_plan is not None else comp.qty
        if st != "d" and current is None:
            current = op.code_raw
        steps.append({"op": op, "name": names.get(op.code, ""), "state": st, "plan": plan or 0,
                      "fact": op.qty_fact or ((plan or 0) if st == "d" else 0),
                      "heat": op.record.heat_no if op.record else "", "note": op.record.comment if op.record else ""})
    done = sum(1 for x in steps if x["state"] == "d")
    back = request.args.get("back") or ""
    if not back.startswith("/") or back.startswith("//"):
        back = url_for("prod.laser", project=project.id)
    from flask import current_app

    uid = ensure_uid(comp)
    base = (current_app.config.get("BASE_URL") or request.host_url).rstrip("/")
    link = f"{base}/p/{uid}"
    return render_template("part_card.html", uid=uid, qr=qr_svg(link), link=link, comp=comp, product=product, project=project, standard=standard, grade=grade,
                           thick=thick, length=length, width=width, steps=steps, current=current or "—", done=done,
                           back=back, dxf=getattr(comp, "dxf", None),
                           can_dxf_up=_is_tech_user() or can_edit("lparts", "upload"))


def STATIONS_VIEW():
    from .blanks import STATIONS

    return list(STATIONS)


@bp.get("/laser")
@module_required("laser")
def laser():
    from .blanks import ARCHIVE_AFTER_DAYS, archived, launched_ids, locked_by, station_totals

    project_id = request.args.get("project", type=int)
    from .menu import can

    see_archive = can(current_user, "blkarch")  # видеть архив участка — разрешение IT (рабочим по умолчанию нет)
    show_archive = request.args.get("archive") == "1" and see_archive
    launched = launched_ids()
    totals = station_totals((LASER,), launched)
    gone = archived("laser", totals)
    ids = [pid for pid in totals if (pid in gone) == show_archive]
    parts = [(p, totals[p.id]["total"] - totals[p.id]["done"], totals[p.id])
             for p in Project.query.filter(Project.id.in_(ids)).order_by(Project.number)] if ids else []
    ctx = {"parts": parts, "show_archive": show_archive, "archive_days": ARCHIVE_AFTER_DAYS,
           "archived_count": len(gone & set(totals)) if see_archive else 0}
    if not project_id:
        return render_template("laser.html", project=None, **ctx)
    project = db.get_or_404(Project, project_id)
    if project.id not in launched:
        flash(f"{project.number} ещё не отправлен в производство — мастер заготовительного участка запускает его "
              "в «Запуске в производство».", "warning")
        return redirect(url_for("prod.laser"))
    rows = _laser_rows(project)
    cfields = custom_fields("laser")
    counts = {s: sum(1 for r in rows if r["state"] == s) for s in ("w", "p", "d")}
    product = project.products[0] if project.products else None
    manual = StationArchive.query.filter_by(station="laser", project_id=project.id).first() is not None
    from .heat_pdf import folder

    return render_template("laser.html", project=project, rows=rows, counts=counts, product=product, heat_dir=folder(),
                           requirements=REQUIREMENTS, cfields=cfields,
                           cvals=values_for(cfields, [r["op"].id for r in rows]),
                           all_done=bool(rows) and counts["d"] == len(rows), in_archive=project.id in gone,
                           manual_archive=manual, view=request.args.get("view", ""),
                           locked=lambda op: locked_by(op, current_user),
                           sheets=laser_sheet_summary(rows) if request.args.get("view") == "mat" else None, **ctx)


@bp.post("/laser/project/<int:project_id>/all")
@field_required("laser", "cut")
@module_required("laser")
def laser_all(project_id):
    """«Всё вырезано и в архив» — для участка, который ведёт бумажную ведомость."""
    from .blanks import launched_ids, locked_count, mark_all_and_archive

    project = db.get_or_404(Project, project_id)
    if project.id not in launched_ids():
        abort(403)
    busy = locked_count((LASER,), project, current_user)
    if busy:
        flash(f"{project.number}: {busy} дет. уже начаты другим рабочим — их отмечает он или мастер. "
              "«Всё вырезано и в архив» не выполнено.", "danger")
        return redirect(url_for("prod.laser"))
    n = mark_all_and_archive("laser", (LASER,), project, current_user)
    flash(f"{project.number}: лазерная резка — отмечено вырезанными {n}, часть проекта в архиве участка.", "success")
    return redirect(url_for("prod.laser"))


@bp.post("/laser/project/<int:project_id>/archive")
@module_required("laser")
def laser_archive(project_id):
    """«В архив» — когда всё вырезано; «Вернуть из архива» — если убрали кнопкой."""
    from .blanks import archive_toggle

    project = db.get_or_404(Project, project_id)
    if request.form.get("undo") != "1":
        rows = _laser_rows(project)
        if not rows or any(r["state"] != "d" for r in rows):
            flash("В архив можно убрать, когда вырезаны все детали.", "danger")
            return redirect(url_for("prod.laser", project=project.id))
    return archive_toggle("laser", project, "laser", "prod.laser")


def _laser_op_or_403(op_id):
    op = db.get_or_404(ComponentOperation, op_id)
    if op.code != LASER:
        abort(400)
    from .blanks import launched_ids

    if op.component.product.project_id not in launched_ids():
        abort(403)  # часть проекта не отправлена в производство
    required = op.required_depts
    # мастер заготовительного участка тоже может отмечать: на время внедрения он вносит отметки по бумажным ведомостям
    if required and current_user.role not in required and current_user.role != ROLE_BLANK:
        flash("Операция ЛР не назначена вашему отделу в справочнике «Операции и отделы». Обратитесь в IT.", "danger")
        return op, False
    return op, True


@bp.post("/laser/<int:op_id>/cut")
@field_required("laser", "cut")
@module_required("laser")
def laser_cut(op_id):
    """«Отметить»: сколько штук вырезано. Всё — работа выполнена (кто и когда); 0 — отметка снимается."""
    op, ok = _laser_op_or_403(op_id)
    pid = op.component.product.project_id
    from .blanks import locked_by, locked_flash
    from .itp import CLOSED_MSG, order_closed

    if ok and order_closed(op.component.product.project):
        flash(CLOSED_MSG, "danger")
        ok = False

    who = locked_by(op, current_user)  # отметку занял другой рабочий — менять может он или мастер
    if ok and who is not None:
        locked_flash(op, who)
        ok = False
    if ok:
        try:
            qty = float(request.form.get("qty", "0").replace(",", "."))
        except ValueError:
            qty = -1
        plan = op.qty_plan if op.qty_plan is not None else (op.component.qty or 0)
        if qty < 0 or (plan and qty > plan):
            flash(f"Укажите количество от 0 до {plan:g}.", "danger")
        elif correct.block(op, qty):  # после «Отметить» рабочий количество сам не уменьшает (04.12.2026)
            flash(correct.block(op, qty), "danger")
        else:
            correct.log_fix(op, qty)
            op.qty_fact = qty or None
            op.fact_worker = ""  # отметка пользователя системы, не «из файла»
            op.done_by = current_user if qty else None
            op.done_at = now_utc() if plan and qty >= plan else None
            from .extra import close_marking_after_laser

            close_marking_after_laser(op, op.done_at is not None)  # МРК сразу после ЛР — вместе с лазером
            db.session.commit()
            flash(f"{op.component.code}: вырезано {qty:g} из {plan:g}.", "success")
    return redirect(url_for("prod.laser", project=pid, _anchor=f"l-{op.id}"))


@bp.post("/laser/<int:op_id>/heat")
@field_required("laser", "heat")
@module_required("laser")
def laser_heat(op_id):
    op, ok = _laser_op_or_403(op_id)
    if ok:
        rec = op.record or OpRecord(op=op)
        rec.heat_no, rec.updated_by = request.form.get("heat", "").strip()[:60], current_user
        db.session.add(rec)
        db.session.commit()
        flash(f"{op.component.code}: номер плавки сохранён.", "success")
        from .heats import after_heat_saved

        after_heat_saved(op)  # все плавки части проекта заполнены — письмо технологу и РП (один раз)
    return redirect(url_for("prod.laser", project=op.component.product.project_id, _anchor=f"l-{op.id}"))


@bp.post("/laser/project/<int:project_id>/heat-pdf")
@field_required("laser", "heat")
@module_required("laser")
def laser_heat_pdf(project_id):
    """Мастер: «Плавки из PDF» — отчёты лазерного раскроя (один или несколько) → предпросмотр (app/heat_pdf.py)."""
    import json
    import os
    import uuid

    from .blanks import launched_ids
    from .heat_pdf import parse_pdf, plan
    from .production_store import uploads_dir

    project = db.get_or_404(Project, project_id)
    if project.id not in launched_ids():
        abort(403)
    files = [f for f in request.files.getlist("file") if f and f.filename]
    if not files:
        flash("Выберите PDF-отчёты раскроя.", "warning")
        return redirect(url_for("prod.laser", project=project.id))
    token = uuid.uuid4().hex
    folder = uploads_dir("heatpdf", token)
    parsed = []
    for f in files[:50]:
        name = os.path.basename(f.filename.replace("\\", "/"))[:200]
        head = f.stream.read(5)
        f.stream.seek(0)
        if not name.lower().endswith(".pdf") or head != b"%PDF-":
            parsed.append({"name": name, "error": "не PDF", "parts": []})
            continue
        path = os.path.join(folder, f"{len(parsed)}.pdf")
        f.save(path)
        parsed.append(parse_pdf(path, name))
    with open(os.path.join(folder, "parsed.json"), "w", encoding="utf-8") as fh:
        json.dump(parsed, fh, ensure_ascii=False)
    result = plan(project, parsed)
    return render_template("laser_heat_pdf.html", project=project, token=token, **result,
                           n_ok=sum(1 for r in result["rows"] if r["ok"] and r["action"] != "уже есть"),
                           n_sug=sum(1 for r in result["rows"] if r.get("suggest") and r["action"] != "уже есть"))


@bp.post("/laser/heat-dir")
@field_required("laser", "heat")
@module_required("laser")
def laser_heat_dir_set():
    """Папка с PDF-отчётами раскроя (одна на всех; сервер читает её у себя на диске)."""
    import os

    from .heat_pdf import set_folder

    path = request.form.get("path", "").strip().strip('"')
    back = url_for("prod.laser", project=request.form.get("project_id", type=int) or None)
    if path and not os.path.isdir(path):
        flash(f"Папка «{path}» не найдена на сервере.", "danger")
        return redirect(back)
    set_folder(path)
    flash("Папка с PDF раскроя сохранена." if path else "Папка с PDF раскроя убрана.", "success")
    return redirect(back)


@bp.post("/laser/project/<int:project_id>/heat-scan")
@field_required("laser", "heat")
@module_required("laser")
def laser_heat_scan(project_id):
    """«Плавки из папки»: PDF этой части проекта (25097-05-<толщина>-<материал>…) с листами, которые есть в ведомости,
    → тот же предпросмотр, что и при загрузке файлов; запись — «Записать плавки»."""
    import json
    import os
    import uuid

    from .blanks import launched_ids
    from .heat_pdf import folder, parse_many, plan, scan_folder
    from .production_store import uploads_dir

    project = db.get_or_404(Project, project_id)
    if project.id not in launched_ids():
        abort(403)
    root = folder()
    if not root or not os.path.isdir(root):
        flash("Папка с PDF раскроя не задана или недоступна — укажите её в ведомости.", "warning")
        return redirect(url_for("prod.laser", project=project.id))
    paths, not_sheet = scan_folder(project, root)
    if not paths:
        flash(f"В папке «{root}» нет PDF для {project.number} с листами из ведомости"
              + (f" (есть, но не подходят: {len(not_sheet)})." if not_sheet else "."), "warning")
        return redirect(url_for("prod.laser", project=project.id))
    parsed, n_left = parse_many(paths)  # все файлы; прочитанные запоминаются, за раз — не дольше минуты (SCAN_BUDGET)
    token = uuid.uuid4().hex
    with open(os.path.join(uploads_dir("heatpdf", token), "parsed.json"), "w", encoding="utf-8") as fh:
        json.dump(parsed, fh, ensure_ascii=False)
    result = plan(project, parsed, quiet_foreign=True)
    result["skipped_files"] = not_sheet + result["skipped_files"]
    return render_template("laser_heat_pdf.html", project=project, token=token, **result, source=root,
                           n_files=len(paths), n_left=n_left,
                           n_ok=sum(1 for r in result["rows"] if r["ok"] and r["action"] != "уже есть"),
                           n_sug=sum(1 for r in result["rows"] if r.get("suggest") and r["action"] != "уже есть"))


@bp.post("/laser/project/<int:project_id>/heat-pdf/<token>")
@field_required("laser", "heat")
@module_required("laser")
def laser_heat_pdf_apply(project_id, token):
    """«Записать» после предпросмотра: сопоставление пересчитывается по текущим данным и записывается."""
    import json
    import os
    import shutil

    from .heat_pdf import apply, missing_positions, plan
    from .heats import after_heat_saved
    from .production_store import uploads_dir

    if not re.fullmatch(r"[0-9a-f]{32}", token):
        abort(404)
    project = db.get_or_404(Project, project_id)
    folder = uploads_dir("heatpdf", token)
    try:
        with open(os.path.join(folder, "parsed.json"), encoding="utf-8") as fh:
            parsed = json.load(fh)
    except OSError:
        flash("Предпросмотр устарел — загрузите PDF ещё раз.", "warning")
        return redirect(url_for("prod.laser", project=project.id))
    result = plan(project, parsed)
    n = apply(result["rows"], current_user._get_current_object(), confirmed=request.form.getlist("confirm"))
    shutil.rmtree(folder, ignore_errors=True)
    bad = sum(1 for r in result["rows"] if not r["ok"]) - len(request.form.getlist("confirm"))
    flash(f"{project.number}: плавки из PDF записаны в {n} поз." + (f" Не записано (не совпало): {bad}." if bad else ""),
          "success" if n else "warning")
    left = missing_positions(project, [])
    if left:
        flash(f"Проверить плавки: у {sum(len(g['positions']) for g in left)} поз. {project.number} плавки всё ещё нет — "
              "загрузите недостающие PDF или нажмите «Плавки из PDF» ещё раз, чтобы увидеть список.", "danger")
    ops = [db.session.get(ComponentOperation, r["op_id"]) for r in result["rows"] if r["ok"] and r["op_id"]]
    if ops:
        after_heat_saved(ops[0])  # все плавки части проекта заполнены — письмо технологу и РП (один раз)
    return redirect(url_for("prod.laser", project=project.id))


@bp.get("/laser/export")
@module_required("laser")
def laser_export():
    """Ведомость заготовок части проекта в Excel (как бланк «Ведомость заготовок»)."""
    project = db.get_or_404(Project, request.args.get("project", type=int))
    rows = _laser_rows(project)
    pr = project.products[0] if project.products else None
    wb = Workbook()
    ws = wb.active
    ws.title = "Ведомость заготовок"
    ws.append(["н/з", project.number, "ВЕДОМОСТЬ ЗАГОТОВОК", "", "", "Технолог:", pr.technologist_name if pr else "",
               "Конструктор:", pr.designer_name if pr else ""])
    ws.append(["Заказчик:", pr.partner if pr else "", "ЛАЗЕРНАЯ РЕЗКА"])
    ws.append([REQUIREMENTS])
    ws.append([])
    head = ["№ поз. по МК", "№ чертежа", "Стандарт", "Материал", "Толщина", "Длина", "Ширина", "Кол-во",
            "Следующая операция", "Примечание", "Номер плавки", "Вырезано"]
    ws.append(head)
    for cell in ws[5]:
        cell.font, cell.fill = Font(bold=True), PatternFill("solid", fgColor="E9ECEF")
    for r in rows:
        ws.append([r["comp"].nr, r["comp"].code, r["standard"], r["grade"], r["thick"], r["length"], r["width"],
                   r["plan"], r["next"], r["note"], r["heat"], r["cut"]])
    for i, w in enumerate((10, 24, 26, 10, 9, 14, 10, 8, 12, 14, 14, 10), 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A6"
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    name = "Ведомость ЛР " + re.sub(r"[^\w.-]+", "-", project.number) + ".xlsx"
    return send_file(buf, as_attachment=True, download_name=name,
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ---------------------------------------------------------------- DXF деталей (27.11.2026, docs/05 раздел 48)

DXF_MAX_FILES = 500
DXF_MAX_BYTES = 20 * 1024 * 1024


def _dxf_path(project_id: int, comp_id: int) -> str:
    import os

    from .production_store import uploads_dir

    return os.path.join(uploads_dir("dxf", str(int(project_id))), f"{int(comp_id)}.dxf")


def _dxf_incoming(files):
    """(имя, байты) из выбранных файлов: .dxf и .zip с .dxf внутри (папки в zip не важны, берётся только имя)."""
    import os
    import zipfile

    out, skipped = [], []
    for f in files:
        name = os.path.basename((f.filename or "").replace("\\", "/"))[:200]
        is_zip = name.lower().endswith(".zip")
        data = f.stream.read((200 * 1024 * 1024 if is_zip else DXF_MAX_BYTES) + 1)  # ZIP с раскроями — до 200 МБ (03.12.2026)
        if len(data) > (200 * 1024 * 1024 if is_zip else DXF_MAX_BYTES):
            skipped.append(f"{name} — больше 20 МБ")
        elif name.lower().endswith(".dxf"):
            out.append((name, data))
        elif name.lower().endswith(".zip"):
            try:
                with zipfile.ZipFile(io.BytesIO(data)) as z:
                    for info in z.infolist():
                        inner = os.path.basename(info.filename.replace("\\", "/"))
                        if not inner.lower().endswith(".dxf") or info.file_size > DXF_MAX_BYTES:
                            continue
                        out.append((inner[:200], z.read(info)))
                        if len(out) >= DXF_MAX_FILES:
                            break
            except zipfile.BadZipFile:
                skipped.append(f"{name} — повреждённый ZIP")
        elif name:
            skipped.append(f"{name} — не DXF")
        if len(out) >= DXF_MAX_FILES:
            break
    return out[:DXF_MAX_FILES], skipped


def _dxf_expand(incoming, project_id):
    """Файл раскроя с несколькими деталями («25075-01 S10 S235JR EN10025-2.dxf», на листе надписи «pos. 129, 1 pc.») разрезается
    на файлы по деталям «pos<Nr>_<имя>.dxf»; остальные файлы — как есть (03.12.2026, dxf_view.split_nested)."""
    from .dxf_view import split_nested

    out, tmp = [], _dxf_path(project_id, 0)
    for name, data in incoming:
        with open(tmp, "wb") as fh:
            fh.write(data)
        parts = split_nested(tmp)
        if parts:
            stem = re.sub(r"\.dxf$", "", name, flags=re.I)
            out += [(f"pos{p['pos']}_{stem}.dxf"[:200], p["data"]) for p in parts]
        else:
            out.append((name, data))
    import os

    if os.path.exists(tmp):
        os.remove(tmp)
    return out


def _dxf_ingest(project, files, back):
    """Общая загрузка DXF: разрезать раскрои, найти позицию, посчитать и сохранить; flash-сообщение; → redirect."""
    import os

    from .dxf_view import analyze, match_component
    from .models import ComponentDxf

    incoming, skipped = _dxf_incoming(files)
    if not incoming:
        flash("Выберите DXF-файлы (можно несколько) или ZIP с ними." + (" " + "; ".join(skipped[:5]) if skipped else ""),
              "warning")
        return redirect(back)
    incoming = _dxf_expand(incoming, project.id)
    rows = _laser_rows(project)
    ok, bad, unmatched = 0, [], []
    for name, data in incoming:
        tmp = _dxf_path(project.id, 0)
        with open(tmp, "wb") as fh:
            fh.write(data)
        info = analyze(tmp)
        row = match_component(name, info["text"], rows)
        if row is None:
            unmatched.append(name)
            continue
        comp = row["comp"]
        os.replace(tmp, _dxf_path(project.id, comp.id))
        rec = comp.dxf or ComponentDxf(component=comp)
        rec.filename, rec.uploaded_by = name, current_user._get_current_object()
        for k in ("cut_len", "pierces", "bbox_w", "bbox_h", "svg", "error"):
            setattr(rec, k, info[k])
        db.session.add(rec)
        if info["error"]:
            bad.append(f"{name}: {info['error']}")
        else:
            ok += 1
    if os.path.exists(_dxf_path(project.id, 0)):
        os.remove(_dxf_path(project.id, 0))  # последний файл без позиции
    db.session.commit()
    msg = f"{project.number}: DXF загружено {ok}"
    if bad:
        msg += f"; не прочитано {len(bad)} ({'; '.join(bad[:3])})"
    if unmatched:
        msg += f"; не нашлась позиция для {len(unmatched)}: {', '.join(unmatched[:8])}{' …' if len(unmatched) > 8 else ''}"
    if skipped:
        msg += f"; пропущено: {'; '.join(skipped[:3])}"
    flash(msg + ".", "success" if ok and not (bad or unmatched) else "warning")
    return redirect(back)


def _is_tech_user() -> bool:
    return current_user.is_super or current_user.role in ("technologist", "techhead")


@bp.post("/laser/project/<int:project_id>/dxf")
@field_required("lparts", "upload")
@module_required("lparts")
def laser_dxf_upload(project_id):
    """«⇪ DXF»: файлы или ZIP → к какой позиции (pos<Nr>_…, надпись pos=pos.<Nr>, № чертежа) → расчёт и картинка."""
    from .blanks import launched_ids

    project = db.get_or_404(Project, project_id)
    if project.id not in launched_ids():
        abort(403)
    return _dxf_ingest(project, [f for f in request.files.getlist("file") if f and f.filename],
                       url_for("prod.laser_parts", project=project.id))


@bp.post("/projects/<int:project_id>/dxf")
@login_required
def tech_dxf_upload(project_id):
    """Технолог: «⇪ DXF» на странице проекта (03.12.2026) — раскрои по толщине и марке или DXF деталей; без запуска в производство."""
    if not _is_tech_user():
        abort(403)
    project = db.get_or_404(Project, project_id)
    return _dxf_ingest(project, [f for f in request.files.getlist("file") if f and f.filename],
                       url_for("main.project", project_id=project.id))


@bp.post("/part/<int:comp_id>/dxf")
@login_required
def part_dxf_upload(comp_id):
    """Загрузить DXF прямо в карточку детали (технолог или у кого есть колонка «Загрузка» модуля «Лазер: детали»):
    файл относится к этой детали без поиска позиции; раскрой с несколькими деталями — берётся деталь с её Nr."""
    import os

    from .dxf_view import analyze, split_nested
    from .fields import can_edit
    from .models import ComponentDxf

    comp = db.get_or_404(Component, comp_id)
    project = comp.product.project
    if not (_is_tech_user() or can_edit("lparts", "upload")):
        abort(403)
    back = url_for("prod.part_card", comp_id=comp.id, back=request.form.get("back") or None)
    files, skipped = _dxf_incoming([f for f in request.files.getlist("file") if f and f.filename][:1])
    if not files:
        flash("Выберите файл DXF." + (" " + "; ".join(skipped) if skipped else ""), "warning")
        return redirect(back)
    name, data = files[0]
    tmp = _dxf_path(project.id, 0)
    with open(tmp, "wb") as fh:
        fh.write(data)
    parts = split_nested(tmp)
    if parts:
        mine = [p for p in parts if p["pos"].strip() == comp.nr.strip()]
        if not mine:
            os.remove(tmp)
            flash(f"В файле {name} нет надписи «pos. {comp.nr}» — деталь не найдена (есть: "
                  f"{', '.join(p['pos'] for p in parts[:10])}).", "warning")
            return redirect(back)
        with open(tmp, "wb") as fh:
            fh.write(mine[0]["data"])
        stem = re.sub(r"\.dxf$", "", name, flags=re.I)
        name = f"pos{comp.nr}_{stem}.dxf"
    info = analyze(tmp)
    if info["error"]:
        os.remove(tmp)
        flash(f"{name}: {info['error']}.", "warning")
        return redirect(back)
    os.replace(tmp, _dxf_path(project.id, comp.id))
    rec = comp.dxf or ComponentDxf(component=comp)
    rec.filename, rec.uploaded_by = name[:200], current_user._get_current_object()
    for k in ("cut_len", "pierces", "bbox_w", "bbox_h", "svg", "error"):
        setattr(rec, k, info[k])
    db.session.add(rec)
    db.session.commit()
    flash(f"DXF загружен в карточку детали Nr {comp.nr}.", "success")
    return redirect(back)


def _dxf_rows_or_403(project_id):
    from .blanks import launched_ids

    project = db.get_or_404(Project, project_id)
    if project.id not in launched_ids():
        abort(403)
    return project, _laser_rows(project)


@bp.get("/laser/dxf/<int:comp_id>")
@module_required("lparts")
def laser_dxf_file(comp_id):
    """Один DXF позиции (скачать)."""
    import os

    from .dxf_view import safe_name

    comp = db.get_or_404(Component, comp_id)
    project, rows = _dxf_rows_or_403(comp.product.project_id)
    if comp.dxf is None or not any(r["comp"].id == comp.id for r in rows):
        abort(404)
    path = _dxf_path(project.id, comp.id)
    if not os.path.isfile(path):
        abort(404)
    return send_file(path, as_attachment=True, download_name=safe_name(comp.dxf.filename) or f"{comp.nr}.dxf",
                     mimetype="application/dxf")


@bp.post("/laser/project/<int:project_id>/dxf.zip")
@module_required("lparts")
def laser_dxf_zip(project_id):
    """«⬇ DXF для станка»: отмеченные (или все невырезанные / все) → ZIP, папки по толщине и марке, как LR.
    Пишется, кто и когда скачал (dxf_download)."""
    project, rows = _dxf_rows_or_403(project_id)
    picked = {int(x) for x in request.form.getlist("op") if x.isdigit()}
    scope = request.form.get("scope", "")
    if picked:
        rows = [r for r in rows if r["op"].id in picked]
    elif scope == "open":
        rows = [r for r in rows if r["state"] != "d"]
    return _dxf_zip(project, rows, url_for("prod.laser_parts", project=project.id))


def _dxf_zip(project, rows, back):
    """ZIP с DXF позиций: папки по толщине и марке, как LR; пишется, кто и когда скачал (dxf_download)."""
    import os
    import zipfile

    from .dxf_view import folder_name, safe_name
    from .models import DxfDownload

    rows = [r for r in rows if r["comp"].dxf is not None and os.path.isfile(_dxf_path(project.id, r["comp"].id))]
    if not rows:
        flash("Нет DXF для выбранных позиций — сначала загрузите DXF («⇪ DXF»).", "warning")
        return redirect(back)
    buf = io.BytesIO()
    used = set()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for r in rows:
            name = safe_name(r["comp"].dxf.filename) or f"pos{r['comp'].nr}.dxf"
            arc = f"{folder_name(project, r)}/{name}"
            n = 2
            while arc.lower() in used:  # одинаковые имена в одной папке — не затираем
                arc = f"{folder_name(project, r)}/{n}_{name}"
                n += 1
            used.add(arc.lower())
            z.write(_dxf_path(project.id, r["comp"].id), arc)
    db.session.add(DxfDownload(project_id=project.id, user=current_user._get_current_object(), count=len(rows)))
    db.session.commit()
    buf.seek(0)
    return send_file(buf, as_attachment=True, mimetype="application/zip",
                     download_name="DXF " + re.sub(r"[^\w.-]+", "-", project.number) + ".zip")


@bp.get("/projects/<int:project_id>/dxf.zip")
@login_required
def tech_dxf_zip(project_id):
    """Технолог: все загруженные DXF части проекта одним ZIP (03.12.2026)."""
    if not _is_tech_user():
        abort(403)
    project = db.get_or_404(Project, project_id)
    return _dxf_zip(project, _laser_rows(project), url_for("main.project", project_id=project.id))


@bp.get("/laser/parts")
@module_required("lparts")
def laser_parts():
    """«Лазер: детали (DXF)» — отдельный модуль (27.11.2026): те же детали ЛР запущенных частей проекта, но с картинкой
    из DXF, длиной реза, пробивками и выгрузкой DXF для станка. Ведомость «Лазерная резка» не меняется."""
    from .blanks import launched_ids, station_totals
    from .models import DxfDownload

    from .summary import project_stats

    launched = launched_ids()
    totals = station_totals((LASER,), launched)
    stats = project_stats()
    show_done = request.args.get("done") == "1"  # 04.12.2026: по умолчанию только действующие, завершённые — «Архив»
    every = [(p, totals[p.id]["total"] - totals[p.id]["done"])
             for p in Project.query.filter(Project.id.in_(list(totals))).order_by(Project.number)] if totals else []
    n_done = sum(1 for p, _ in every if stats[p.id].completed)
    parts = [(p, n) for p, n in every if stats[p.id].completed == show_done]
    project_id = request.args.get("project", type=int)
    if not project_id:
        return render_template("laser_parts.html", project=None, parts=parts, show_done=show_done, n_done=n_done)
    project = db.get_or_404(Project, project_id)
    if project.id not in launched:
        abort(403)
    rows = _laser_rows(project)
    return render_template("laser_parts.html", project=project, parts=parts, rows=rows,
                           n_dxf=sum(1 for r in rows if r["comp"].dxf is not None),
                           downloads=DxfDownload.query.filter_by(project_id=project.id)
                           .order_by(DxfDownload.at.desc()).limit(5).all())


# ---------------------------------------------------------------- «Сборка» (слесарь-сборщик)

def _has_sbo(comp) -> bool:
    return any(o.code == "СБО" for o in comp.ops)


def assembly_readiness(project) -> dict:
    """{id операции СБО: [позиции, которые ещё не готовы]} — сборку можно делать, когда пройдены маршруты всех
    входящих в неё позиций (деталей, подсборок, ВК, покупных), кроме слесарной «С» (её закрывает сама сборка), и
    выполнены работы самой сборки до СБО. Входящие — по «Nr уровня» или по коду (extra.parent_map)."""
    from .blanks import prev_op
    from .extra import parent_map

    out = {}
    for pr in project.products:
        parents = parent_map(pr)
        for c in pr.components:
            for o in c.ops:
                if o.code != "СБО":
                    continue
                # С закрывает сама сборка; у входящей позиции без собственной СБО так же — её СК (сварка идёт при
                # сборке родителя; 02.12.2026: иначе СК висит и сборку не закрыть)
                missing = [x.code for x in pr.components
                           if parents.get(x.id) is c and any(
                               op.state != "d" for op in x.ops
                               if op.code != "С" and not (op.code == "СК" and not _has_sbo(x)))]
                p = prev_op(o)
                if p is not None and p.state != "d":
                    missing.insert(0, f"{c.code}: {p.code_raw}")
                out[o.id] = missing
    return out


@bp.get("/assembly")
@module_required("asm")
def assembly():
    """Урезанный вид: только проекты, на которые назначен пользователь, и в них только сборки (СБО).
    Не слесарь с правом «Сделано» (РП, мастер — на время внедрения) видит все части проектов в работе и отмечает
    за бригаду."""
    cards = []
    for p in _assembly_projects():
        ops = p.assembly_ops()
        done = sum(1 for _, _, o in ops if o.state == "d")
        cards.append({"project": p, "ops": ops, "done": done, "total": len(ops),
                      "launched": p.launch is not None, "missing": assembly_readiness(p),
                      "brigade": " / ".join(x.user.display_name for x in p.assignments),
                      "deadline": p.work_order.deadline if p.work_order else None})
    cards.sort(key=lambda c: (c["total"] and c["done"] == c["total"], c["deadline"] or date.max, c["project"].number))
    active = [c for c in cards if not (c["total"] and c["done"] == c["total"])]
    finished = [c for c in cards if c["total"] and c["done"] == c["total"]]
    cfields = custom_fields("asm")
    op_ids = [o.id for c in cards for _, _, o in c["ops"]]
    from .itp import brigade_may_see
    from .logist import tasks_for_brigade

    fitter = current_user.role == FITTER_ROLE
    wait_wps = [a.project for a in Assignment.query.filter_by(user_id=current_user.id)
                if not brigade_may_see(a.project)] if fitter else []
    return render_template("assembly.html", active=active, finished=finished, today=date.today(),
                           my_dept=FITTER_ROLE, cfields=cfields, cvals=values_for(cfields, op_ids),
                           on_behalf=not fitter, wait_wps=wait_wps,
                           moves=tasks_for_brigade(current_user) if fitter else [])


def _assembly_projects():
    stats = project_stats()
    if current_user.role == FITTER_ROLE:  # ITP: сборки бригада видит после «Журнал WPS готов»; отгружено / закрыто — нет
        from .itp import brigade_may_see

        return [a.project for a in Assignment.query.filter_by(user_id=current_user.id).all()
                if brigade_may_see(a.project) and not stats[a.project_id].completed]
    # за бригаду: все части проектов в работе, где есть сборки
    return [p for p in Project.query.order_by(Project.number).all()
            if p.products and not stats[p.id].completed and p.assembly_ops()]


@bp.post("/assembly/<int:op_id>")
@field_required("asm", "done")
@module_required("asm")
def assembly_mark(op_id):
    """Галочка «Сделано» у сборки: ставит или снимает отметку отдела пользователя на операции СБО."""
    cop = db.get_or_404(ComponentOperation, op_id)
    project = cop.component.product.project
    fitter = current_user.role == FITTER_ROLE
    from .itp import CLOSED_MSG, brigade_may_see, order_closed

    if order_closed(project):
        flash(CLOSED_MSG, "danger")
        return redirect(url_for("prod.assembly", _anchor=f"p-{project.id}"))
    if cop.code != "СБО" or (fitter and (not Assignment.query.filter_by(project_id=project.id,
                                                                        user_id=current_user.id).first()
                                         or not brigade_may_see(project))):
        abort(403)  # слесарь отмечает только сборки своих проектов; другие — за бригаду (право asm.done)
    if fitter and current_user.role not in cop.required_depts:
        flash("Операция СБО не назначена вашему отделу в справочнике «Операции и отделы». Обратитесь в IT.", "danger")
        return redirect(url_for("prod.assembly", _anchor=f"p-{project.id}"))
    mark = next((m for m in cop.marks if m.dept_code == FITTER_ROLE), None)  # отметка бригады
    done = request.form.get("done") == "1"
    if done and mark is None:  # собрать можно, когда проект запущен и все входящие позиции готовы (решение владельца)
        if project.launch is None:
            flash(f"{project.number}: проект ещё не запущен в производство мастером — сборку отметить нельзя.", "danger")
            return redirect(url_for("prod.assembly", _anchor=f"c-{cop.id}"))
        missing = assembly_readiness(project).get(cop.id) or []
        if missing:
            flash(f"Сборка {cop.component.code}: не готовы входящие позиции ({len(missing)}): "
                  + ", ".join(missing[:5]) + ("…" if len(missing) > 5 else "") + ".", "danger")
            return redirect(url_for("prod.assembly", _anchor=f"c-{cop.id}"))
    from .extra import auto_fitting, close_after_assembly
    from .otk import present_by_assembly

    if done and mark is None:
        cop.marks.append(ComponentOperationMark(dept_code=FITTER_ROLE, done_by=current_user))
        db.session.flush()
        n = auto_fitting(cop, True) if cop.state == "d" else 0  # слесарная (С) входящих деталей — выполнена
        k = close_after_assembly(cop, True) if cop.state == "d" else 0  # СК и С сразу за СБО — вместе с ней
        otk = present_by_assembly(cop.component, current_user, True)  # сборка из журнала — предъявлена ОТК
        flash(f"Сборка {cop.component.code} отмечена как готовая."
              + (f" Слесарная (С) входящих позиций закрыта: {n}." if n else "")
              + (f" Следующие за сборкой СК / С выполнены: {k}." if k else "")
              + (" В журнале ОТК — предъявлена на проверку." if otk else ""), "success")
    elif not done and mark is not None:
        cop.marks.remove(mark)
        auto_fitting(cop, False)
        close_after_assembly(cop, False)
        present_by_assembly(cop.component, current_user, False)
        flash(f"Отметка о готовности сборки {cop.component.code} снята.", "success")
    db.session.commit()
    if done and cop.component.otk_entry is not None and cop.component.otk_entry.presented_by_id == current_user.id \
            and not cop.component.otk_entry.qc_at:
        from .otk import mail_presented

        mail_presented(cop.component.otk_entry)  # письмо ОТК — один раз на предъявление
    return redirect(url_for("prod.assembly", _anchor=f"c-{cop.id}"))

# ---------------------------------------------------------------- «Маршрутная карта» (слесарь)

def _bought(comp) -> bool:
    """Покупная позиция или поставка заказчика: тип «01 …» / «07 …» или в маршруте только ПК / ПЗ."""
    if (comp.ctype or "").startswith(("01", "07")):
        return True
    codes = {o.code for o in comp.ops}
    return bool(codes) and codes <= {"ПК", "ПЗ"}


def _where(comp, names) -> tuple:
    """Где позиция сейчас: (подпись, класс чипа). Все работы сделаны — «готова»; иначе первая несделанная работа."""
    ops = comp.ops_sorted
    if not ops:
        return "", ""
    left = [o for o in ops if o.state != "d"]
    if not left:
        return "готова", "s-d"
    o = left[0]
    return f"сейчас: {o.code_raw}", ("s-p" if o.state == "p" else "s-w")


@bp.get("/routecard")
@module_required("rcard")
def route_card():
    """«Маршрутная карта» (слесарь): весь состав части проекта, как загрузил технолог, — урезанно (№ компонента,
    № чертежа, наименование, кол-во, материал, маршрут), где позиция сейчас, «можно собирать» у сборок, повторяющиеся
    сборки; поиск по № чертежа и № компонента с подсветкой строки. Слесарь видит назначенные ему проекты, остальные
    (кому IT дал закладку) — все запущенные в работе."""
    from .models import Operation

    stats = project_stats()
    if current_user.role == ROLE_WELD:  # ITP: маршрутку бригада видит после «Журнал WPS готов»
        from .itp import brigade_may_see

        projects = [a.project for a in Assignment.query.filter_by(user_id=current_user.id)
                    if brigade_may_see(a.project)]
    else:
        projects = [p for p in Project.query.order_by(Project.number) if p.launch is not None]
    projects = sorted({p.id: p for p in projects if p.products and not stats[p.id].completed}.values(),
                      key=lambda p: p.number)
    pid = request.args.get("project", type=int)
    if pid:
        project = next((p for p in projects if p.id == pid), None)
        if project is None:
            abort(403)  # чужой (не назначенный) проект
    else:
        project = projects[0] if len(projects) == 1 else None  # один проект — сразу его маршрутка
    if project is None:
        return render_template("route_card.html", project=None, projects=projects)
    names = {o.code: o.name for o in Operation.query.all()}
    missing = assembly_readiness(project)
    rows, by_code = [], {}
    for pr in project.products:
        for c in pr.components_sorted:
            sbo = next((o for o in c.ops if o.code == "СБО"), None)
            where, cls = _where(c, names)
            ready = None
            if sbo is not None and sbo.state != "d":
                ready = not missing.get(sbo.id) and project.launch is not None
            rows.append({"c": c, "where": where, "cls": cls, "asm": sbo is not None, "ready": ready,
                         "miss": missing.get(sbo.id, []) if sbo else [], "lv": min(c.level or 1, 7),
                         "route": [(o.code_raw, o.state, names.get(o.code, "")) for o in c.ops_sorted]})
            by_code.setdefault(c.code, []).append(c)
    # повторяющиеся сборки: один и тот же № чертежа И то же наименование в нескольких позициях (решение владельца:
    # разные чертежи с одинаковым названием — не повтор)
    # два списка: сборки (есть СБО) и детали (без СБО)
    repeats, rep_parts = [], []
    for code, cs in by_code.items():
        names = {(x.name or "").strip().upper() for x in cs}
        if len(cs) > 1 and len(names) == 1:
            item = {"code": code, "name": cs[0].name or "", "times": len(cs),
                    "qty": sum(x.qty or 0 for x in cs), "nrs": [x.nr for x in cs]}
            if any(x.is_assembly for x in cs):
                repeats.append(item)
            elif not all(_bought(x) for x in cs):  # покупной крепёж и поставка заказчика — не детали слесаря
                rep_parts.append(item)
    rep_parts.sort(key=lambda x: -x["times"])
    repeats.sort(key=lambda x: -x["times"])
    rep_codes = {x.code for cs in by_code.values() if len(cs) > 1 for x in cs}
    return render_template("route_card.html", project=project, projects=projects, rows=rows, repeats=repeats,
                           rep_parts=rep_parts,
                           rep_count={code: len(cs) for code, cs in by_code.items() if len(cs) > 1},
                           counts={"all": len(rows), "asm": sum(1 for r in rows if r["asm"]),
                                   "ready": sum(1 for r in rows if r["ready"]),
                                   "done": sum(1 for r in rows if r["where"] == "готова")}, rep_codes=rep_codes)

@bp.post("/routecard/<int:comp_id>/question")
@module_required("rcard")
def route_question(comp_id):
    """«? вопрос» в «Маршрутной карте»: вопрос по позиции конструктору или технологу — сохраняется комментарием к
    позиции (💬 на странице проекта) и уходит письмом на адрес отдела («Почта уведомлений»)."""
    from . import notifications
    from .models import ComponentComment

    comp = db.get_or_404(Component, comp_id)
    project = comp.product.project
    if current_user.role == ROLE_WELD and not Assignment.query.filter_by(project_id=project.id,
                                                                        user_id=current_user.id).first():
        abort(403)  # слесарь спрашивает только по своим проектам
    who = request.form.get("who", "")
    text = " ".join((request.form.get("text") or "").split())[:900]
    back = url_for("prod.route_card", project=project.id, _anchor=f"nr-{comp.nr}")
    if who not in ("design", "tech") or not text:
        flash("Выберите, кому вопрос (конструктор или технолог), и напишите его.", "warning")
        return redirect(back)
    label = "конструктору" if who == "design" else "технологу"
    cm = ComponentComment(component=comp, user=current_user, text=f"❓ Вопрос {label}: {text}")
    db.session.add(cm)
    db.session.commit()
    flash(f"{comp.code}: вопрос {label} отправлен.", "success")
    for n in notifications.notify_drawing_question(comp, who, cm):
        if n.status != "sent":
            flash(f"Вопрос сохранён у позиции (💬 на странице проекта), но письмо не ушло "
                  f"({n.to_addr or 'адрес не задан'}). Адрес — IT в «Почте уведомлений».", "warning")
    return redirect(back)
