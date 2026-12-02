"""«Итоги по материалам» — сколько материала уйдёт на часть проекта (информационно, связи со складом нет).

* Технолог загружает Excel «Итоги по материалам» (выгрузка учётной системы; шапка как у «Контроля производства»,
  колонки: Код, Наименование, Кол.мат., Ед., Кол.2, Ед.2, В произв., Атрибут) — кнопка «⬆ Материалы» в шапке
  проекта. Строки записываются в `material_line`; действует последний файл по изделию (Код из шапки).
* Группа материала — по коду (PL* — лист, PR* — трубы…): по группам считаются итоги (кг, м, шт).
* Видят: технолог — вкладка «Материалы» в проекте; руководство, маркетинг, РП, снабжение, мастер — строка итогов
  на странице проекта; мастер — сумма по запущенным проектам на «Запуске в производство».
* PDF-ведомости (QSP 04.01.F1) — позже, в те же таблицы (`source = "pdf"`).
"""
import io
import json
import os
import re
import uuid
from collections import OrderedDict

from flask import Blueprint, abort, flash, redirect, request, url_for
from flask_login import current_user
from openpyxl import load_workbook

from .auth import roles_required
from .excel_import import _to_number, _to_text, norm, parse_header_lines
from .extensions import db
from .models import (ROLE_TECH, ROLE_TECHHEAD,
                     GoodsItem, MaterialFile, MaterialLine, Project)
from .production_store import uploads_dir

bp = Blueprint("mat", __name__)

# кто видит итоги материалов — право IT (fields: модуль pcard, b_mat); по умолчанию: технолог, главный технолог,
# маркетинг, РП, снабжение, мастер (руководителю производства — нет, решение владельца 21.11.2026)

# группа по началу кода материала (порядок = порядок показа); цвет — палитра уровней маршрутки (--lv1…)
GROUPS = [
    ("Лист", r"PLP?\*"),
    ("Трубы и профиль", r"(PR|PS|AB|PRS|PRR)\*"),
    ("Пруток", r"(RBP?|SB)\*"),
    ("Фланцы, фитинги", r"(FL|EL|CAP|PLUG|NB|WN|CLAMP|TEE|RED)\*"),
    ("Крепёж", r"(B|N|W|S|P)\*"),
    ("Уплотнения, изоляция", r"(KLINGER|PTFE|STP|GLASS|SBR|ANDR)"),
]
OTHER = "Прочее / покупное"
CUSTOMER = "Поставка заказчика"
GROUP_ORDER = [g for g, _ in GROUPS] + [CUSTOMER, OTHER]
# «Код группы» справочника товаров (первые две цифры) -> группа. Выведено по данным справочника и 26098/01
# (названий групп в файле нет): 01–02 лист, 03–10 трубы, профиль, уголок, 11–13 пруток и квадрат,
# 19–24 отводы, фитинги, фланцы, 28 уплотнения, 29–30 крепёж.
GROUP_BY_CATALOG = {**{f"{i:02d}": "Лист" for i in (1, 2)},
                    **{f"{i:02d}": "Трубы и профиль" for i in range(3, 11)},
                    **{f"{i:02d}": "Пруток" for i in range(11, 14)},
                    **{f"{i:02d}": "Фланцы, фитинги" for i in range(19, 25)},
                    "28": "Уплотнения, изоляция", "29": "Крепёж", "30": "Крепёж"}
UNITS = {"tk": "шт", "pcs": "шт", "шт": "шт", "m": "м", "м": "м", "kg": "кг", "кг": "кг", "m2": "м²", "м2": "м²"}
# главная единица группы для итогов (у листа — кг, у труб — м…); остальные единицы тоже показываются
MAIN_UNIT = {"Лист": "кг", "Трубы и профиль": "м", "Пруток": "м", "Крепёж": "шт", "Фланцы, фитинги": "шт"}


class MaterialError(ValueError):
    pass


def amount(v) -> str:
    """Количество для людей: 1186.7349 -> «1 186,7»; 0.0345 -> «0,035»."""
    if v is None:
        return ""
    v = round(float(v), 1 if abs(v) >= 10 else 3)
    s = f"{v:,.3f}".rstrip("0").rstrip(".")
    return s.replace(",", " ").replace(".", ",")


def group_of(code: str, item=None) -> str:
    """Группа материала: по справочнику товаров («Код группы», «Тип»), если код в нём есть; иначе — по началу кода."""
    if item is not None:
        if (item.gtype or "").startswith("07"):
            return CUSTOMER
        g = GROUP_BY_CATALOG.get((item.group_code or "")[:2])
        if g:
            return g
        return OTHER
    for name, pattern in GROUPS:
        if re.match(pattern, code or "", re.I):
            return name
    return OTHER


def unit_ru(u: str) -> str:
    return UNITS.get((u or "").strip().lower(), u or "")


def parse_materials(stream) -> dict:
    """Excel «Итоги по материалам» -> {"header": {...}, "lines": [{code, name, qty, unit, qty2, unit2, in_prod, attr}]}."""
    try:
        wb = load_workbook(stream, read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001
        raise MaterialError("Файл не читается как Excel (.xlsx).") from exc
    try:
        rows = [list(r) for r in wb.worksheets[0].iter_rows(values_only=True)]
    finally:
        wb.close()
    want = {norm("Код"): "code", norm("Наименование"): "name", norm("Кол.мат."): "qty", norm("Ед."): "unit",
            norm("Кол.2"): "qty2", norm("Ед.2"): "unit2", norm("В произв."): "in_prod", norm("Атрибут"): "attr"}
    head = None
    for i, r in enumerate(rows[:40]):
        cols = {want[norm(_to_text(v))]: j for j, v in enumerate(r) if norm(_to_text(v)) in want}
        if {"code", "name", "qty"} <= set(cols):
            head = (i, cols)
            break
    if head is None:
        raise MaterialError("Не похоже на «Итоги по материалам»: нужны колонки «Код», «Наименование», «Кол.мат.».")
    h, c = head
    header = parse_header_lines(rows[:h])
    lines = []
    for r in rows[h + 1:]:
        def get(key, row=r):
            j = c.get(key)
            return row[j] if j is not None and j < len(row) else None

        code = _to_text(get("code"))
        if not code or norm(code) in (norm("Всего"), norm("Исполнитель")):
            continue
        lines.append({"code": code[:80], "name": _to_text(get("name"))[:300], "qty": _to_number(get("qty")),
                      "unit": _to_text(get("unit"))[:12], "qty2": _to_number(get("qty2")),
                      "unit2": _to_text(get("unit2"))[:12], "in_prod": _to_number(get("in_prod")),
                      "attr": _to_text(get("attr"))[:300]})
    if not lines:
        raise MaterialError("В файле нет строк материалов.")
    return {"header": header, "lines": lines}


def active_files(project) -> list:
    """Действующие файлы: последний по каждому изделию (Код из шапки)."""
    seen, out = set(), []
    for f in project.material_files:  # от новых к старым
        if f.product_code not in seen:
            seen.add(f.product_code)
            out.append(f)
    return out


def _add(totals: dict, qty, unit):
    if qty:
        u = unit_ru(unit)
        totals[u] = totals.get(u, 0.0) + qty


def summarize(lines) -> list:
    """Строки материалов -> [{group, n, totals {ед: сумма}, main: (сумма, ед) | None, mats: [...]}] по GROUP_ORDER.
    mats — по коду: одинаковый код из разных файлов / проектов складывается (projects — откуда)."""
    groups = OrderedDict((g, {"group": g, "n": 0, "totals": {}, "mats": OrderedDict()}) for g in GROUP_ORDER)
    for ln, project in lines:
        g = groups[ln.grp or group_of(ln.code)]
        it = g["mats"].get(ln.code)
        if it is None:
            it = g["mats"][ln.code] = {"code": ln.code, "name": ln.name, "attr": ln.attr, "totals": {}, "projects": {}}
            g["n"] += 1
        _add(it["totals"], ln.qty, ln.unit)
        _add(it["totals"], ln.qty2, ln.unit2)
        _add(g["totals"], ln.qty, ln.unit)
        _add(g["totals"], ln.qty2, ln.unit2)
        if project is not None:
            pt = it["projects"].setdefault(project.number, {})
            _add(pt, ln.qty, ln.unit)
    out = []
    for i, g in enumerate(groups.values(), 1):
        if not g["n"]:
            continue
        mu = MAIN_UNIT.get(g["group"])
        g["main"] = (g["totals"][mu], mu) if mu and g["totals"].get(mu) else None
        g["mats"] = sorted(g["mats"].values(), key=lambda x: x["code"])
        g["lv"] = GROUP_ORDER.index(g["group"]) + 1
        out.append(g)
    return out


def project_summary(project):
    """Итоги материалов части проекта (None — файла нет): {groups, files, by, at}."""
    files = active_files(project)
    if not files:
        return None
    from .timeutil import fmt

    lines = [(ln, None) for f in files for ln in f.lines]
    last = files[0]
    return {"groups": summarize(lines), "files": files, "n": len(lines),
            "by": last.uploaded_by.display_name if last.uploaded_by else "", "at": fmt(last.uploaded_at).split(" ")[0]}


def launched_summary():
    """Мастер: материалы запущенных (и незавершённых) частей проектов, сложенные по коду."""
    from .summary import project_stats

    stats = project_stats()
    projects = [p for p in Project.query.order_by(Project.number).all()
                if p.launch is not None and not stats[p.id].completed and p.material_files]
    lines = [(ln, p) for p in projects for f in active_files(p) for ln in f.lines]
    return {"groups": summarize(lines), "projects": projects} if lines else None


def can_view_materials(user) -> bool:
    """Блок «Материалы» — право IT: «Шаблоны модулей → Страница проекта — блоки → Материалы» («Видит»)."""
    from .fields import can_view

    return user.is_authenticated and can_view("pcard", "b_mat", user)


@bp.post("/projects/<int:project_id>/materials")
@roles_required(ROLE_TECH, ROLE_TECHHEAD)
def upload(project_id):
    p = db.get_or_404(Project, project_id)
    if current_user.role == ROLE_TECHHEAD and not p.launched_by_user(current_user):
        abort(403)  # главный технолог — только в свои проекты
    back = url_for("main.project", project_id=p.id, _anchor="mat")
    f = request.files.get("file")
    if not f or not f.filename:
        flash("Выберите файл «Итоги по материалам» (.xlsx).", "danger")
        return redirect(back)
    if not f.filename.lower().endswith(".xlsx"):
        flash("Пока загружается только Excel «Итоги по материалам» (.xlsx).", "danger")
        return redirect(back)
    raw = f.read()
    try:
        data = parse_materials(io.BytesIO(raw))
    except MaterialError as exc:
        flash(f"{f.filename}: {exc}", "danger")
        return redirect(back)
    hint = re.sub(r"[^0-9a-z]", "", (data["header"].get("Проект") or "").lower())
    if hint and hint != re.sub(r"[^0-9a-z]", "", p.number.lower()):
        flash(f"В файле указан проект «{data['header'].get('Проект')}», а открыт {p.number} — проверьте файл. "
              "Материалы загружены.", "warning")
    # справочник товаров — до создания файла (иначе автосохранение сессии на полпути)
    cat = {g.code: g for g in GoodsItem.query.filter(GoodsItem.code.in_([ln["code"] for ln in data["lines"]]))}
    stored = uuid.uuid4().hex + ".xlsx"
    with open(os.path.join(uploads_dir("materials"), stored), "wb") as out:
        out.write(raw)
    mf = MaterialFile(project=p, product_code=(data["header"].get("Код") or "")[:64], source="xlsx",
                      original_name=os.path.basename(f.filename)[:255], stored_name=stored, uploaded_by=current_user,
                      header=json.dumps(data["header"], ensure_ascii=False))
    mf.lines = [MaterialLine(grp=group_of(ln["code"], cat.get(ln["code"])), **ln) for ln in data["lines"]]
    db.session.add(mf)
    db.session.commit()
    missing = [ln["code"] for ln in data["lines"] if ln["code"] not in cat]
    flash(f"{p.number}: материалы загружены — строк {len(data['lines'])}."
          + (f" Нет в справочнике товаров: {len(missing)} ({', '.join(missing[:5])}{'…' if len(missing) > 5 else ''})."
             if missing and GoodsItem.query.first() is not None else ""), "success")
    return redirect(back)


def remove_material_files(project) -> None:
    """При удалении проекта — исходные файлы материалов с диска (строки удаляет каскад)."""
    for mf in project.material_files:
        try:
            os.remove(os.path.join(uploads_dir("materials"), mf.stored_name))
        except OSError:
            pass

# ---------------------------------------------------------------- справочник товаров («Кодировка товаров»)

def parse_goods(stream) -> list:
    """Excel «Товары» учётной системы -> [{code, name, unit, group_code, gtype, weight}]."""
    try:
        wb = load_workbook(stream, read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001
        raise MaterialError("Файл не читается как Excel (.xlsx).") from exc
    try:
        want = {norm("Код"): "code", norm("Наименование"): "name", norm("Ед."): "unit",
                norm("Код группы"): "group_code", norm("Тип"): "gtype", norm("Вес нетто"): "weight"}
        cols, out = None, []
        for r in wb.worksheets[0].iter_rows(values_only=True):
            if cols is None:
                found = {want[norm(_to_text(v))]: j for j, v in enumerate(r) if norm(_to_text(v)) in want}
                if {"code", "name", "group_code"} <= set(found):
                    cols = found
                continue

            def get(k, row=r):
                return row[cols[k]] if k in cols and cols[k] < len(row) else None

            code = _to_text(get("code"))
            if not code or norm(code) == norm("Исполнитель"):
                continue
            out.append({"code": code[:80], "name": _to_text(get("name"))[:300], "unit": _to_text(get("unit"))[:12],
                        "group_code": _to_text(get("group_code"))[:10], "gtype": _to_text(get("gtype"))[:60],
                        "weight": _to_number(get("weight"))})
    finally:
        wb.close()
    if cols is None:
        raise MaterialError("Не похоже на справочник товаров: нужны колонки «Код», «Наименование», «Код группы».")
    if not out:
        raise MaterialError("В файле нет товаров.")
    return out


def import_goods(items) -> dict:
    """Загрузить справочник: новые — добавить, есть — обновить, нет в файле — пометить неактивными (не удалять)."""
    have = {g.code: g for g in GoodsItem.query.all()}
    added = updated = 0
    seen = set()
    for it in items:
        if it["code"] in seen:
            continue
        seen.add(it["code"])
        g = have.get(it["code"])
        if g is None:
            db.session.add(GoodsItem(**it))
            added += 1
        else:
            changed = any(getattr(g, k) != v for k, v in it.items()) or not g.active
            for k, v in it.items():
                setattr(g, k, v)
            g.active = True
            updated += changed
    off = 0
    for code, g in have.items():
        if code not in seen and g.active:
            g.active = False
            off += 1
    db.session.commit()
    regroup_lines()
    return {"total": len(seen), "added": added, "updated": updated, "deactivated": off}


def regroup_lines() -> int:
    """Группы уже загруженных материалов — заново по справочнику (после его загрузки или обновления)."""
    lines = MaterialLine.query.all()
    cat = {g.code: g for g in GoodsItem.query.filter(GoodsItem.code.in_({ln.code for ln in lines}))} if lines else {}
    n = 0
    for ln in lines:
        grp = group_of(ln.code, cat.get(ln.code))
        if ln.grp != grp:
            ln.grp, n = grp, n + 1
    db.session.commit()
    return n

# ---------------------------------------------------------------- металл в производстве (мастер)

METAL = ("Лист", "Трубы и профиль", "Пруток")       # швеллеры, уголки, квадратные трубы — в «Трубы и профиль»
CUT_CODES = ("ЛР", "ПЛА", "ПЛР", "ТЛ", "П", "Н")     # работы резки заготовки


def _cut_share(comp) -> float:
    """Какая доля позиции уже вырезана: работа резки выполнена — 1; отмечено частично — факт / план; нет — 0."""
    ops = [o for o in comp.ops if o.code in CUT_CODES]
    if not ops:
        return 0.0
    o = sorted(ops, key=lambda x: (x.seq is None, x.seq or 0, x.id))[0]  # первая резка в маршруте
    if o.state == "d":
        return 1.0
    plan = o.qty_plan if o.qty_plan else (comp.qty or 0)
    return min((o.qty_fact or 0) / plan, 1.0) if plan else 0.0


def metal_in_production():
    """Лист, трубы и профиль, пруток запущенных незавершённых частей проектов — сколько нужно, сколько уже ушло в
    резку, сколько осталось. Ушло = количество материала × доля веса (вес × кол-во позиции) уже вырезанных позиций
    из этого материала (позиция ↔ материал — по «Наименованию мат.»). None — данных нет."""
    from .summary import project_stats

    stats = project_stats()
    projects = [p for p in Project.query.order_by(Project.number).all()
                if p.launch is not None and not stats[p.id].completed and p.material_files]
    groups = OrderedDict((g, {"group": g, "lv": GROUP_ORDER.index(g) + 1, "mats": OrderedDict(),
                              "total": {}, "left": {}}) for g in METAL)
    for p in projects:
        weights = {}  # наименование материала -> [вес всех позиций, вес вырезанного]
        for pr in p.products:
            for c in pr.components:
                if c.material and c.weight:
                    w = c.weight * (c.qty or 1)
                    acc = weights.setdefault(c.material.strip(), [0.0, 0.0])
                    acc[0] += w
                    acc[1] += w * _cut_share(c)
        for f in active_files(p):
            for ln in f.lines:
                g = groups.get(ln.grp or group_of(ln.code))
                if g is None or not ln.qty:
                    continue
                allw, cutw = weights.get((ln.name or "").strip(), [0.0, 0.0])
                share = cutw / allw if allw else 0.0
                u = unit_ru(ln.unit)
                it = g["mats"].setdefault(ln.code, {"code": ln.code, "name": ln.name, "unit": u, "total": 0.0,
                                                    "left": 0.0, "projects": [], "linked": False})
                it["total"] += ln.qty
                it["left"] += ln.qty * (1 - share)
                it["linked"] = it["linked"] or allw > 0
                it["projects"].append((p.number, ln.qty, ln.qty * (1 - share)))
                g["total"][u] = g["total"].get(u, 0.0) + ln.qty
                g["left"][u] = g["left"].get(u, 0.0) + ln.qty * (1 - share)
    out = []
    for g in groups.values():
        if not g["mats"]:
            continue
        mu = MAIN_UNIT.get(g["group"])
        g["main"] = (g["total"].get(mu, 0.0), g["left"].get(mu, 0.0), mu) if mu in g["total"] else None
        g["mats"] = sorted(g["mats"].values(), key=lambda x: x["code"])
        out.append(g)
    return {"groups": out, "projects": projects} if out else None


@bp.get("/blanks/metal")
def metal():
    """«Металл в производстве» (мастер): лист, трубы и профиль, пруток запущенных проектов — сколько осталось."""
    from flask import render_template

    from .menu import can

    if not can(current_user, "metal"):
        abort(403)
    return render_template("metal.html", data=metal_in_production())
