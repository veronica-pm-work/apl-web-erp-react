"""Ведомость пилы из Excel → «Номер плавки» в ведомости участка «Пила» (27.11.2026, решение владельца).

Бумажная «Ведомость приёма-передачи материалов между складом и цехом» (рукопись) сканируется; ИИ переносит строки в Excel
по образцу (колонки: Дата, Марка стали, Материал, размер, № заказа, № позиции, № плавки, Выданный остаток, Получено на
склад, Место хранения, Примечание, Сомнение, Проверено (ФИО)). Человек сверяет строки со сканом и вписывает ФИО в
«Проверено» — только такие строки пишутся. Порядок как у «Плавок из PDF»: загрузка → предпросмотр → «Записать».

Сопоставление строки: № заказа «26120/01» = часть проекта (первое слово номера); № позиции «172,194» — Nr ком. через
запятую (слова — «Приспособа», «ручки» — не позиция, строка пропускается); у позиции должна быть работа пилы (П);
марка стали из Excel сверяется с маркой из «Наименования мат.» позиции (если её удалось разобрать). Запись — как в
`heat_pdf.apply`: та же плавка второй раз не пишется, другая добавляется через «; ».
"""
import re

COLS = {  # ключ → варианты заголовка (сравнение без регистра и пробелов, по началу)
    "date": ("дата",), "grade": ("маркастали",), "mat": ("материал",), "proj": ("№заказа", "заказ"),
    "pos": ("№позиции", "позиц"), "heat": ("№плавки", "плавк"), "checked": ("проверено",),
    "doubt": ("сомнение",), "file": ("скан",), "page": ("стр",),
}
POS_RE = re.compile(r"^[\d\s,;.…\-]+$")


def _key(s) -> str:
    return re.sub(r"\s+", "", str(s or "")).lower()


def _grade(s) -> str:
    return _key(s).replace(",", ".").replace("en", "")


def read_xlsx(path: str) -> dict:
    """{rows: [{n, date, grade, mat, proj, pos, heat, checked, file, page}], error}."""
    from openpyxl import load_workbook

    try:
        wb = load_workbook(path, read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001 — не Excel: в отчёт
        return {"rows": [], "error": f"не удалось открыть Excel ({type(exc).__name__})"}
    ws = wb.worksheets[0]
    it = ws.iter_rows(values_only=True)
    head = next(it, None) or ()
    idx = {}
    for k, names in COLS.items():
        for i, h in enumerate(head):
            if any(_key(h).startswith(n) for n in names):
                idx[k] = i
                break
    miss = [n for n in ("proj", "pos", "heat") if n not in idx]
    if miss:
        wb.close()
        return {"rows": [], "error": "нет колонок: " + ", ".join({"proj": "№ заказа", "pos": "№ позиции",
                                                                   "heat": "№ плавки"}[m] for m in miss)}
    rows = []
    for n, r in enumerate(it, start=2):
        get = lambda k: str(r[idx[k]]).strip() if k in idx and idx[k] < len(r) and r[idx[k]] is not None else ""  # noqa: E731
        if not any(get(k) for k in ("proj", "pos", "heat")):
            continue
        rows.append({"n": n, **{k: get(k) for k in COLS}})
    wb.close()
    return {"rows": rows, "error": ""}


def plan(rows: list) -> dict:
    """→ {rows: [{n, proj, project_id, nr, code, heat, current, ok, why, action, checked}], projects: n}."""
    from .extensions import db
    from .models import Component, ComponentOperation, Product, Project
    from .production import parse_material
    from .profiles import is_stud_bolt

    projects = {p.number.split()[0]: p for p in Project.query.all() if p.number}
    out, done = [], set()
    for r in rows:
        base = {"n": r["n"], "proj": r["proj"], "pos": r["pos"], "heat": r["heat"], "grade": r["grade"],
                "checked": r["checked"], "project_id": None, "nr": "", "code": "", "current": "", "op_id": None,
                "ok": False, "action": ""}
        proj = (r["proj"].split() or [""])[0]
        if not r["heat"]:
            out.append({**base, "why": "нет номера плавки"})
            continue
        if not r["pos"] or not POS_RE.match(r["pos"]):
            out.append({**base, "why": f"«{r['pos'] or '—'}» — не номер позиции (материал не на деталь проекта)"})
            continue
        p = projects.get(proj)
        if p is None:
            out.append({**base, "why": f"части проекта {proj or '—'} нет в WEB ERP"})
            continue
        for nr in [x for x in re.findall(r"\d+", r["pos"])]:
            row = {**base, "project_id": p.id, "nr": nr}
            ops = (ComponentOperation.query.join(Component).join(Product)
                   .filter(Product.project_id == p.id, ComponentOperation.code == "П").all())
            ops = [o for o in ops if (str(o.component.nr).strip().lstrip("0") or "0") == (nr.lstrip("0") or "0")]
            if ops and all(is_stud_bolt(o.component) for o in ops):
                out.append({**row, "code": ops[0].component.code, "why": "шпилька: плавка не вносится"})
                continue
            if not ops:
                has = (Component.query.join(Product).filter(Product.project_id == p.id).all())
                exists = any((str(c.nr).strip().lstrip("0") or "0") == (nr.lstrip("0") or "0") for c in has)
                out.append({**row, "why": "у позиции нет работы пилы (П)" if exists else f"нет позиции Nr ком. {nr}"})
                continue
            for op in ops:
                comp = op.component
                _, grade, _ = parse_material(comp.material)
                why = []
                if grade and r["grade"] and _grade(grade) != _grade(r["grade"]):
                    why.append(f"марка: в позиции {grade}, в ведомости {r['grade']}")
                if not r["checked"]:
                    why.append("не проверено человеком (пустая колонка «Проверено»)")
                cur = op.record.heat_no if op.record else ""
                have = [h.strip() for h in (cur or "").split(";") if h.strip()]
                action = ""
                if not why:
                    if (op.id, r["heat"]) in done:
                        continue
                    done.add((op.id, r["heat"]))
                    action = "уже есть" if r["heat"] in have else ("добавить" if have else "записать")
                out.append({**row, "op_id": op.id, "code": comp.code, "current": cur, "ok": not why,
                            "why": "; ".join(why), "action": action})
    db.session.rollback()  # только чтение
    return {"rows": out}
