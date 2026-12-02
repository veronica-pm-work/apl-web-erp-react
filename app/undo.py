"""«↶ Отменить последнее изменение» — откат на шаг назад для сварочного отдела (журнал WPS, NDT), 24.11.2026.

Перед каждым изменением (правка строк, удаление, шапка, загрузка файла) сохраняется копия состояния (edit_snapshot).
Отмена возвращает последнюю копию и удаляет её — можно отменять шаг за шагом. Хранятся последние 20 копий на часть
проекта и модуль. Права на отмену — те же, что на изменение (шаблоны wps.upload / ndt.upload).
"""
import json

from flask_login import current_user

from .extensions import db
from .models import EditSnapshot, NdtFile, NdtWeld, WpsWeld

KEEP = 20
NDT_FIELDS = ("weld_no", "drawing", "description", "pt_mt", "rt_ut", "remarks")


def _save(module, project, what, data) -> None:
    db.session.add(EditSnapshot(module=module, project_id=project.id, what=what[:200],
                                data=json.dumps(data, ensure_ascii=False, default=str), by=current_user))
    db.session.flush()
    old = (EditSnapshot.query.filter_by(module=module, project_id=project.id)
           .order_by(EditSnapshot.id.desc()).offset(KEEP).all())
    for s in old:
        db.session.delete(s)


def last(module, project):
    return (EditSnapshot.query.filter_by(module=module, project_id=project.id)
            .order_by(EditSnapshot.id.desc()).first())


# ---------------------------------------------------------------- журнал WPS

def snap_wps(project, what) -> None:
    from .xl_wps import HEAD_FIELDS, WELD_FIELDS

    j = project.wps_journal
    data = {"none": True} if j is None else {
        "head": {k: getattr(j, k) or "" for k in HEAD_FIELDS},
        "welds": [dict({k: getattr(w, k) or "" for k in WELD_FIELDS}, sort=w.sort) for w in j.welds]}
    _save("wps", project, what, data)


def undo_wps(project) -> str:
    """Вернуть журнал WPS к последней копии. Пустая строка — отменять нечего, иначе — что отменено."""
    from .wps import _journal
    from .xl_wps import HEAD_FIELDS, WELD_FIELDS

    s = last("wps", project)
    if s is None:
        return ""
    data = json.loads(s.data)
    j = _journal(project)
    for w in list(j.welds):
        db.session.delete(w)
    db.session.flush()
    db.session.expire(j, ["welds"])
    if not data.get("none"):
        for k in HEAD_FIELDS:
            setattr(j, k, data["head"].get(k, ""))
        for w in data["welds"]:
            j.welds.append(WpsWeld(**{k: w.get(k, "") for k in WELD_FIELDS}, sort=w.get("sort")))
    what = s.what
    db.session.delete(s)
    return what


# ---------------------------------------------------------------- NDT

def snap_ndt_rows(project, what) -> None:
    nf = project.ndt_files[0] if project.ndt_files else None
    data = {"kind": "rows", "file_id": nf.id if nf else None,
            "welds": [{k: getattr(w, k) or "" for k in NDT_FIELDS} for w in nf.welds] if nf else []}
    _save("ndt", project, what, data)


def snap_ndt_upload(project, new_file, what) -> None:
    _save("ndt", project, what, {"kind": "upload", "file_id": new_file.id})


def undo_ndt(project) -> str:
    s = last("ndt", project)
    if s is None:
        return ""
    data = json.loads(s.data)
    nf = db.session.get(NdtFile, data.get("file_id")) if data.get("file_id") else None
    if data["kind"] == "upload":  # отменить загрузку: новый файл убирается, действует прежний
        if nf is not None:
            db.session.delete(nf)
    elif nf is not None:  # вернуть строки
        for w in list(nf.welds):
            db.session.delete(w)
        db.session.flush()
        db.session.expire(nf, ["welds"])
        for w in data["welds"]:
            nf.welds.append(NdtWeld(**{k: w.get(k, "") for k in NDT_FIELDS}))
    what = s.what
    db.session.delete(s)
    return what
