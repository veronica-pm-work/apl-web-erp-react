"""Сохранение разобранного Excel в базу (изделие -> позиции -> операции) и хранение исходных файлов.

Повторная загрузка того же изделия (тот же проект + «Код» из шапки) ОБНОВЛЯЕТ его:
* позиции сопоставляются по (Nr ком., код детали); новые добавляются, существующие дополняются;
* позиции, которых нет в новом файле, НЕ удаляются (сообщается их количество);
* отметки пользователей (done_at/done_by) никогда не сбрасываются;
* операции сопоставляются по коду (и порядку, если он известен) — так файлы разных форматов дополняют
  друг друга: «Маршрут по операциям» даёт материал, «Контроль производства» и «Маршрут по компонентам» —
  порядок операций, «Контроль производства» — факт и работника.
"""
import os
import uuid

from flask import current_app

from .excel_import import norm
from .extensions import db
from .models import Component, ComponentOperation, Product, ProjectFile
from .production_import import COMPONENT_FIELDS
from .timeutil import now_utc


# ---------------------------------------------------------------- файлы

def uploads_dir(*parts) -> str:
    """instance/uploads (или UPLOAD_FOLDER) — вне папки static, наружу напрямую не отдаётся."""
    root = current_app.config.get("UPLOAD_FOLDER") or os.path.join(current_app.instance_path, "uploads")
    path = os.path.join(root, *parts)
    os.makedirs(path, exist_ok=True)
    return path


def pending_path(token: str) -> str:
    return os.path.join(uploads_dir("pending"), f"{token}.xlsx")  # token — uuid4.hex, без пользовательского ввода


def save_pending(token: str, data: bytes) -> None:
    with open(pending_path(token), "wb") as f:
        f.write(data)


def discard_pending(token: str) -> None:
    try:
        os.remove(pending_path(token))
    except OSError:
        pass


def stored_path(pf: ProjectFile) -> str:
    return os.path.join(uploads_dir(), pf.stored_name)


def remove_project_files(project) -> None:
    for pf in project.files:
        try:
            os.remove(stored_path(pf))
        except OSError:
            pass


# ---------------------------------------------------------------- база

def find_product(project, header: dict):
    if project is None:
        return None
    return Product.query.filter_by(project_id=project.id, code=header.get("Код", "")).first()


def compare(product, data: dict) -> dict:
    """Для предпросмотра: что произойдёт с уже загруженным изделием."""
    have = {(c.nr, c.code) for c in product.components}
    incoming = {(c["nr"], c["code"]) for c in data["components"]}
    return {"product": product, "new": len(incoming - have), "same": len(incoming & have),
            "missing": len(have - incoming)}


def _same(old, new) -> bool:
    if isinstance(old, (int, float)) or isinstance(new, (int, float)):
        try:
            return abs(float(old) - float(new)) < 1e-9
        except (TypeError, ValueError):
            return False
    return " ".join(str(old).split()) == " ".join(str(new).split())


def _merge_ops(comp: Component, ops: list, track=None) -> int:
    """track(field, old, new) — записать изменение маршрута (только при повторной загрузке, для существующей позиции)."""
    added, used = 0, set()
    for op in ops:
        code = norm(op["code"])
        match = next((e for e in comp.ops if id(e) not in used and e.code == code
                      and (e.seq is None or op["seq"] is None or e.seq == op["seq"])), None)
        if match is None:
            match = ComponentOperation(code=code, code_raw=op["code"])
            comp.ops.append(match)
            added += 1
            if track:
                track("ops", "", f"+ {op['code']}")
        used.add(id(match))
        if op["seq"] is not None:
            match.seq = op["seq"]
        if track and match.id is not None and op.get("qty_plan") not in (None, "") and match.qty_plan is not None \
                and not _same(match.qty_plan, op["qty_plan"]):
            track("ops", f"{match.code_raw}: план {match.qty_plan:g}", f"{match.code_raw}: план {float(op['qty_plan']):g}")
        for attr, key in (("qty_plan", "qty_plan"), ("qty_fact", "qty_fact"), ("fact_worker", "worker"),
                          ("plan_date", "plan_date")):
            if op.get(key) not in (None, ""):
                setattr(match, attr, op[key])
    return added


def ops_text(comp) -> str:
    """Маршрут позиции строкой для правки: «ЛР, Г, СБО»."""
    return ", ".join(o.code_raw for o in comp.ops_sorted)


def edit_ops(comp, text: str, who: str = "") -> dict:
    """Технолог меняет работы позиции в уже загруженной (и запущенной) маршрутке (23.11.2026, решение владельца):
    порядок — как в строке; совпавшие работы остаются со всеми отметками; новые добавляются; убранные удаляются,
    только если по ним ничего не отмечено (иначе остаются — их нельзя потерять). Изменение пишется в component_change
    (ячейка «Операции» подсвечивается, как после повторной загрузки). → {added, removed, kept_done, changed}."""
    import re

    from .models import ComponentChange

    raw_codes = [c for c in re.split(r"[,;→>\s]+", text or "") if c.strip()]
    before = ops_text(comp)
    used, ordered, added = set(), [], []
    for raw in raw_codes:
        code = norm(raw)
        match = next((o for o in comp.ops_sorted if id(o) not in used and o.code == code), None)
        if match is None:
            match = ComponentOperation(code=code, code_raw=raw[:60])
            comp.ops.append(match)
            added.append(raw)
        used.add(id(match))
        ordered.append(match)
    removed, kept = [], []
    for o in list(comp.ops):
        if id(o) in used:
            continue
        if o.done_at or o.marks or o.qty_fact:
            kept.append(o.code_raw)  # выполненную / отмеченную работу не удаляем
            ordered.append(o)
        else:
            removed.append(o.code_raw)
            comp.ops.remove(o)
    for i, o in enumerate(ordered, 1):
        o.seq = i
    after = ", ".join(o.code_raw for o in ordered)
    changed = after != before
    if changed:
        comp.changes.append(ComponentChange(field="ops", old=before[:300], new=after[:300],
                                            file_name=f"правка вручную{(': ' + who) if who else ''}"[:255]))
    return {"added": added, "removed": removed, "kept_done": kept, "changed": changed}


def store_production(project, data: dict, user, token: str, original_name: str) -> dict:
    """Записывает изделие в проект и переносит исходный файл в хранилище. Коммит — на вызывающей стороне."""
    header = data["header"]
    product = find_product(project, header)
    created = product is None
    if created:
        product = Product(project=project, code=header.get("Код", ""))
        db.session.add(product)
    for label, attr in Product.HEADER_FIELDS.items():
        if header.get(label):
            setattr(product, attr, header[label][:300])
    if data.get("technologist"):
        product.technologist = data["technologist"][:128]
    product.updated_at = now_utc()

    existing = {(c.nr, c.code): c for c in product.components}
    before = set(existing)
    next_order = max((c.row_order for c in product.components), default=-1) + 1
    tree = data["fmt"] == "components"  # порядок строк «Маршрута по компонентам» = дерево изделия
    from .models import ComponentChange

    added = ops_added = changed = 0
    fname = (original_name or "")[:255]
    for i, src in enumerate(data["components"]):
        key = (src["nr"], src["code"])
        comp = existing.get(key)
        was_there = comp is not None and key in before

        def track(field, old, new, comp_ref=None):
            nonlocal changed
            (comp_ref or comp).changes.append(ComponentChange(field=field, old=str(old)[:300], new=str(new)[:300],
                                                               file_name=fname))
            changed += 1

        if comp is None:
            comp = Component(nr=src["nr"], code=src["code"][:120], row_order=next_order)
            product.components.append(comp)  # через коллекцию родителя — так объект попадает в сессию
            next_order += 1
            existing[key] = comp
            added += 1
            if not created:  # новая позиция в уже загруженном изделии — изменение конструкции
                track("__new__", "", "новая позиция")
        for f in COMPONENT_FIELDS:
            v = src.get(f)
            if v not in (None, ""):
                v = v[:300] if isinstance(v, str) else v
                old = getattr(comp, f)
                if was_there and old not in (None, "") and not _same(old, v):
                    track(f, old, v)
                setattr(comp, f, v)
        if tree:
            comp.row_order = i
        ops_added += _merge_ops(comp, src["ops"], track if was_there else None)

    stored = f"{uuid.uuid4().hex}.{'pdf' if data['fmt'] == 'trace' else 'xlsx'}"
    src_path = pending_path(token)
    size = os.path.getsize(src_path) if os.path.exists(src_path) else 0
    if os.path.exists(src_path):
        os.replace(src_path, os.path.join(uploads_dir(), stored))
        db.session.add(ProjectFile(project=project, product=product, original_name=original_name[:255],
                                   stored_name=stored, size=size, fmt=data["fmt"], uploaded_by=user))
    incoming = {(c["nr"], c["code"]) for c in data["components"]}
    return {"product": product, "created": created, "added": added, "updated": len(incoming & before),
            "missing": len(before - incoming), "ops_added": ops_added, "changed": changed}
