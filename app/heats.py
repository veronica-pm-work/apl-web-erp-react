"""Номера плавок по части проекта (решение владельца 24.11.2026).

* Плавка нужна позиции с первичной резкой заготовки (ЛР, ТЛ, П, ПЛА, ПЛР, Н — blanks.PRIMARY_CUT). Номер вносят на
  участке резки (OpRecord.heat_no); вторичным участкам он переходит сам (blanks.primary_heat). Покупным (ПК), поставке
  заказчика (ПЗ) и сборкам (СБО) плавка не нужна.
* Страница проекта: «Плавки: N из M заполнено» и список позиций без плавки; когда заполнены все — кнопка «Выгрузить
  маршрутку с плавками» (отдельная колонка «Номер плавки») и ОДНО письмо технологу изделия и руководителю проекта.
* ВКО (входной контроль материала: сертификаты, плавки) показывается рядом — сколько работ ВКО выполнено.
"""
from .blanks import PRIMARY_CUT, primary_heat
from .profiles import is_stud_bolt

NO_HEAT = {"ПК", "ПЗ", "СБО"}  # покупные, поставка заказчика, сборки — плавка не нужна
KIND = "heats_done"


def needs_heat(comp) -> bool:
    codes = {o.code for o in comp.ops}
    return bool(codes & set(PRIMARY_CUT)) and not codes & NO_HEAT and not is_stud_bolt(comp)


def heat_status(project) -> dict:
    """{total, filled, missing: [(изделие, позиция)], complete, vko: (выполнено, всего)}."""
    total, filled, missing = 0, 0, []
    vko = [0, 0]
    for pr in project.products:
        for c in pr.components_sorted:
            for o in c.ops:
                if o.code == "ВКО":
                    vko[1] += 1
                    vko[0] += o.state == "d"
            if not needs_heat(c):
                continue
            total += 1
            if primary_heat(c)[0]:
                filled += 1
            else:
                missing.append((pr, c))
    return {"total": total, "filled": filled, "missing": missing, "complete": total > 0 and filled == total,
            "vko": tuple(vko)}


def heat_rows(project, ocr: bool = False, budget: float = 0) -> list:
    """Позиции с резкой заготовки: изделие, Nr, код, название, материал, работа, плавка и сертификаты 3.1 к ней
    (03.12.2026: видно на странице проекта и выгружается в Excel в любой момент). Плавка в ячейке может быть «A; B» —
    сертификаты берутся к каждой."""
    import time

    from .heat_insp import cert_number
    from .models import HeatCert

    until = time.monotonic() + budget if budget else 0
    certs = {}
    for c in HeatCert.query.filter_by(project_id=project.id).all():
        certs.setdefault(c.heat_no.strip(), []).append(c)
    rows = []
    for pr in project.products:
        for c in pr.components_sorted:
            if not needs_heat(c):
                continue
            heat, work = primary_heat(c)
            hs = [h.strip() for h in heat.split(";") if h.strip()]
            found = [x for h in hs for x in certs.get(h, [])]
            rows.append({"product": pr.code, "nr": c.nr, "code": c.code, "name": c.name or "", "material": c.material or "",
                         "work": work or ", ".join(o.code_raw for o in c.ops_sorted if o.code in PRIMARY_CUT),
                         "heat": heat, "certs": found,
                         "cert_nos": [n for n in dict.fromkeys(cert_number(c, ocr=ocr, until=until) for c in found) if n],
                         "cert_names": "; ".join(dict.fromkeys(x.original_name for x in found)),
                         "no_cert": [h for h in hs if h not in certs]})
    return rows


def _recipients(project) -> str:
    """Личные e-mail технологов изделия и руководителей проекта; у кого нет личного — адрес отдела из «Почты
    уведомлений» (NOTIFY_TECH / NOTIFY_PM)."""
    from .extensions import db
    from .itp import _addr, _personal, project_tech_ids
    from .models import User
    from .notifications import recipient

    pm_ids = {m.user_id for m in project.members if m.role_key == "pm"}
    i = project.itp_link.itp if project.itp_link is not None else None
    if i is not None and i.member("pm") is not None:
        pm_ids.add(i.member("pm").user_id)
    parts = []
    for ids, dept_key in ((project_tech_ids(project), "NOTIFY_TECH"), (pm_ids, "NOTIFY_PM")):
        own = [_personal(db.session.get(User, uid)) for uid in ids]
        own = [a for a in own if a]
        parts += own or [recipient(dept_key)]
    return _addr(*parts)


def notify_if_complete(project) -> list:
    """Все плавки заполнены — одно письмо (один раз на раунд проекта; повторно не уходит)."""
    st = heat_status(project)
    if not st["complete"]:
        return []
    to = _recipients(project)
    if not to:
        return []
    from .mailtpl import render
    from .notifications import _link, _send_once

    subject, body = render(KIND, project=project.number, count=st["total"], link=_link(project))
    sent = _send_once(project, KIND, to, subject, body)
    return [sent] if sent else []


def after_heat_saved(op) -> None:
    """Вызывать после сохранения номера плавки (лазер, ведомости участков): проверка «всё заполнено» и письмо."""
    from flask import flash

    project = op.component.product.project
    for n in notify_if_complete(project):
        if n.status == "sent":
            flash(f"{project.number}: все плавки заполнены — технолог и руководитель проекта получили письмо.", "info")
        else:
            flash(f"{project.number}: все плавки заполнены; письмо не ушло ({n.to_addr or 'адрес не задан'}).",
                  "warning")
