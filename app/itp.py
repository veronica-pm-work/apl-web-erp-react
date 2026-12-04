"""ITP — план контроля и испытаний заказа (23.11.2026) и цепочка «чертежи → конструктор → технолог → маршрутка».

Цепочка (решение владельца 23.11.2026):
1. Маркетинг (или руководитель проекта) создаёт ITP — ДО загрузки маршрутных карт — и заполняет его.
2. Нажимает «Чертежи переданы в конструкторский отдел» или «… в технологический отдел» (минуя конструкторов).
3. Конструкторский путь: письмо руководителю КО (NOTIFY_DESIGN_HEAD); ITP видит только он; во вкладке «Команда»
   он выбирает конструктора — ITP появляется у конструктора. Конструктор: «Чертежи проработаны и отданы в
   технологический отдел».
4. Технологический этап (после конструктора или сразу): письма главному технологу (NOTIFY_TECHHEAD) и сварочному
   отделу (NOTIFY_SVAR). Сварочный отдел видит все ITP; любой его сотрудник записывает себя «инженером по сварке»
   (один на ITP — у остальных кнопка закрыта). Главный технолог назначает технолога — ITP появляется у технолога.
5. Технолог загружает маршрутные карты и при загрузке привязывает каждую к ITP (части 26120-01, -02, -2.2 —
   подпункты одного ITP). На каждую новую маршрутку — письма мастеру и руководителю производства («новый проект»)
   и руководителю проекта («назначьте бригаду»); мастер и руководитель производства начинают видеть ITP.
6. Мастер запускает заготовку как раньше. Бригада видит сборки только после «Журнал WPS готов» инженера по сварке;
   если заготовка запущена и бригада назначена, а WPS нет — инженеру напоминание раз в 3 дня.

Права: модуль `itp` (видят — по таблице прав); действия — колонки шаблона модуля `itp` (fields.py).
Кто какие ITP видит — visible() ниже. Письма — журнал itp_mail (одно письмо один раз).
"""
import io
import json
import logging
import re
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, send_file, url_for
from flask_login import current_user
from sqlalchemy.exc import IntegrityError

from .extensions import db
from .fields import can_edit
from .menu import can, module_required
from .models import (ITP_CUSTOMERS, ROLE_BLANK, ROLE_DESIGN, ROLE_IT, ROLE_LEAD, ROLE_MARKETING, ROLE_PM, ROLE_QC,
                     ROLE_SVAR, ROLE_TECH, ROLE_TECHHEAD, ROLE_WELD, Assignment, Itp, ItpLink, ItpMail, ItpMember, Project,
                     OrderExpect, ProjectMember, User, UserContact, WpsReady)
from .timeutil import fmt, now_utc

log = logging.getLogger(__name__)
bp = Blueprint("itp", __name__)

WPS_REMIND_DAYS = 3
ROLE_KEYS = {"pm": ("Руководитель проекта", ROLE_PM, "team_pm"),
             "design": ("Конструктор", ROLE_DESIGN, "team_design"),
             "tech": ("Технолог", ROLE_TECH, "team_tech")}
# инженер по сварке — только у изделия (24.11.2026): product_team, project_svar; на заказ больше не записывается

# --------------------------------------------------------------- содержание ITP (как образец ITP_template_blank)

CODES = ["", "H", "W", "R", "SP", "H, R", "W, R", "SP, R", "N/A"]
STATUSES = [("Открыто", "Open"), ("В работе", "In progress"), ("Принято", "Accepted"), ("NCR", "NCR"), ("Н/П", "N/A")]
SECTIONS = [("Инжиниринг", "Engineering", 2), ("Производственная документация", "Manufacturing documents", 2),
            ("Закупка материалов", "Material purchasing", 2), ("Изготовление", "Manufacturing", 2),
            ("Приёмочный контроль", "Final inspection", 2),
            ("Упаковка, маркировка, транспортировка", "Packing, marking and transportation", 2),
            ("Итоговая документация", "Final documentation", 2)]
PROJ_FIELDS = [("itp", "ITP №"), ("equip", "Оборудование / Equipment"), ("project", "Проект / Project"),
               ("wbs", "WBS"), ("po", "Заказ / PO No."), ("tag", "TAG / Серийный №"), ("dwg", "№ чертежа / Dwg No."),
               ("doc", "№ документа / Doc No."), ("customer", "Заказчик / Customer"),
               ("purchaser", "Покупатель / Purchaser"), ("supplier", "Поставщик и площадка / Supplier & workshop"),
               ("sitp", "ITP поставщика №"), ("standard", "Стандарт / Standard"),
               ("special", "Особые требования / Special req."), ("tp", "Инспекция 3-й стороны / 3rd party"),
               ("asof", "Состояние на дату")]
APPROVALS = [("pur", "ITP утверждён покупателем · approved by Purchaser"),
             ("sup", "Принят к производству поставщиком · released by Supplier"),
             ("tp", "Утверждён 3-й стороной · 3rd party"), ("cl", "Рассмотрен заказчиком · Customer review")]
INSPECTORS = ["Поставщик / Supplier", "Поставщик / Supplier", "Покупатель / Purchaser", "Покупатель / Purchaser",
              "3-я сторона / 3rd party", "Заказчик / End customer"]
REVISIONS = ["0", "a", "b", "c", "d"]
GENERAL = [
    "ITP устанавливает минимальные требования. Он не освобождает поставщика от выполнения стандартов, правил и условий "
    "контракта. При расхождениях поставщик связывается с покупателем и предлагает решение.",
    "Если критерии приёмки не выполнены — немедленно оформить NCR и сообщить покупателю. Покупатель может расширить "
    "объём контроля или отклонить изделие. Затраты из‑за несоответствий несёт поставщик.",
    "Документы, отмеченные «Да» в колонке «Q-Docu», входят в итоговую документацию по качеству.",
    "Если используется детальный ITP поставщика, все документы по нему также включаются в итоговую документацию.",
    "Инспекторы ставят инициалы в проверенных пунктах. Подписью сторона подтверждает прослеживаемость и проверку "
    "документов.",
]
LEGEND = [("H", "Hold point", "Точка остановки", "Письменно уведомить покупателя. Дальше работать нельзя, пока сторона "
           "не присутствует или письменно не отказалась от участия."),
          ("W", "Witness point", "Точка присутствия", "Письменное приглашение не позднее чем за 3 дня. Если сторона не "
           "приехала — работу можно выполнить в назначенную дату."),
          ("R", "Review", "Проверка документов", "Передать документ/сертификат указанной стороне к ближайшей "
           "согласованной дате."),
          ("SP", "Spot check", "Выборочный контроль", "Выборочное присутствие и проверки без специального приглашения."),
          ("N/A", "Not applicable", "Не применимо", "Пункт не применяется.")]
ITEM_KEYS = ("act", "spec", "acc", "rec", "sup", "pur", "tp", "cl", "resp", "rem", "st", "date", "rep", "iS", "iP",
             "iT", "cmt")
FILL_KEYS = ("st", "date", "rep", "iS", "iP", "iT", "cmt")


def blank_data(itp=None) -> dict:
    proj = {}
    if itp is not None:
        proj = {"itp": itp.number, "equip": itp.title or "", "customer": itp.customer or "", "project": itp.number}
    n = [0]

    def nid():
        n[0] += 1
        return f"r{n[0]}"

    return {"proj": proj, "sections": [{"id": nid(), "title": f"{ru} · {en}",
                                        "items": [dict({k: "" for k in ITEM_KEYS}, id=nid(), q=False)
                                                  for _ in range(cnt)]} for ru, en, cnt in SECTIONS],
            "q": {}, "appr": {}, "insp": {}, "rev": {}}


def load_data(itp) -> dict:
    try:
        d = json.loads(itp.data) if itp.data else None
    except ValueError:
        d = None
    if not isinstance(d, dict) or "sections" not in d:
        d = blank_data(itp)
    for k in ("proj", "q", "appr", "insp", "rev"):
        d.setdefault(k, {})
    return d


def pm_own_only() -> bool:
    """Переключатель IT («Права доступа»): руководитель проекта видит только свои и ничьи изделия (по умолчанию — да)."""
    from .models import Setting

    s = db.session.get(Setting, "vis.pm_own")
    return s is None or s.value != "0"


def pm_sees(user, project) -> bool:
    """Руководитель проекта (решение владельца 24.11.2026) видит в «Сводной по изделиям», «Плановых датах», «Изделиях в
    производстве» только свои изделия и ничьи: заказ изделия за ним, или у заказа / изделия нет руководителя проекта.
    Изделия заказов другого РП — не видит. Остальные отделы (маркетинг — всю картину) — без ограничения."""
    if user.role != ROLE_PM or not pm_own_only():
        return True
    own = [m.user_id for m in project.members if m.role_key == "pm"]
    i = project.itp_link.itp if project.itp_link is not None else None
    m = i.member("pm") if i is not None else None
    if m is not None:
        own.append(m.user_id)
    return not own or user.id in own


def project_tech_ids(project) -> set:
    """Технологи изделия: загрузивший маршрутку, технолог части проекта, технолог заказа."""
    ids = {m.user_id for m in project.members if m.role_key == "tech"}
    if project.launched_by is not None:
        ids.add(project.launched_by.id)
    if project.bom is not None and project.bom.tech_id:  # технолог, назначенный на BOM
        ids.add(project.bom.tech_id)
    i = project.itp_link.itp if project.itp_link is not None else None
    t = i.member("tech") if i is not None else None
    if t is not None:
        ids.add(t.user_id)
    return ids


def project_designer_ids(project) -> set:
    """Конструкторы изделия: выбранный в изделии, конструктор заказа, конструктор, загрузивший BOM."""
    ids = {pr.designer.id for pr in project.products if pr.designer is not None}
    b = project.bom
    if b is not None and b.uploaded_by is not None and b.uploaded_by.role == ROLE_DESIGN:
        ids.add(b.uploaded_by.id)
    i = project.itp_link.itp if project.itp_link is not None else None
    d = i.member("design") if i is not None else None
    if d is not None:
        ids.add(d.user_id)
    return ids


def sees_project(user, project) -> bool:
    """Видит ли пользователь изделие (часть проекта) в «Журнале предъявления», «NDT», «Дополнительных операциях»
    (решение владельца 24.11.2026):
    маркетинг, IT, ОТК, главный технолог, руководитель сварочного отдела, руководитель КО — все; руководитель проекта —
    свои и ничьи (pm_sees); инженер по сварке — свои и ничьи (инженер не записан); технолог, конструктор — свои;
    мастер, руководитель производства, рабочие, склад, снабжение и остальные — только выданные в производство;
    слесарь — ещё и только своей бригады."""
    from .blanks import released

    if project.bom_archive is not None:  # BOM в архиве (дубль маршрутки) — только загрузивший
        return project.bom is not None and project.bom.uploaded_by_id == user.id
    if project.bom is not None and project.release is None:  # BOM до выдачи — ещё и по правилам модуля BOM
        from .bom import bom_seen

        if not bom_seen(user, project.bom):
            return False
    r = user.role
    if r in (ROLE_MARKETING, ROLE_IT, ROLE_QC, ROLE_TECHHEAD):
        return True
    if r == ROLE_SVAR:  # 24.11.2026: руководитель сварочного отдела — все; инженер по сварке — свои и ничьи
        if _is_head(user, ROLE_SVAR):  # (ничьи — инженер ещё не записан: иначе NDT и журнал некому вести)
            return True
        i = project.itp_link.itp if project.itp_link is not None else None
        ids = {m.user_id for m in project.members if m.role_key == "svar"}
        if i is not None:
            ids |= {m.user_id for m in i.members if m.role_key == "svar"}
        coord = {m.user_id for m in project.members if m.role_key == "svarc"}  # координатор сварки (25.11.2026)
        return not ids or user.id in ids or user.id in coord
    if r == ROLE_PM:
        return pm_sees(user, project)
    if r == ROLE_TECH:
        return user.id in project_tech_ids(project)
    if r == ROLE_DESIGN:  # руководитель КО — все (24.11.2026), конструктор — свои
        return _is_head(user, ROLE_DESIGN) or user.id in project_designer_ids(project)
    if not released(project):
        return False
    if r == ROLE_WELD:
        return any(a.user_id == user.id for a in project.assignments)
    return True


def is_dept_head(user, dept) -> bool:
    """Руководитель отдела (главный технолог — отдельная роль techhead)."""
    return user.role == ROLE_TECHHEAD if dept == ROLE_TECH else _is_head(user, dept)


ORDER_UI = [  # что IT может скрыть в карточке заказа (24.11.2026): (ключ, название)
    ("team", "Вкладка «Команда»"), ("routes", "Вкладка «Изделия»"), ("dates", "Вкладка «Плановые даты»"),
    ("progress", "Вкладка «Progress report»"), ("risks", "Вкладка «Риски»"), ("regs", "Вкладка «Документы и расчёты»"),
    ("mail", "Вкладка «Письма»"), ("asksvar", "«⋯ Ещё» → «Письмо в сварочный отдел»"),
    ("wpsskip", "«⋯ Ещё» → «WPS не нужен»"), ("notneeded", "«⋯ Ещё» → «ITP для заказа не нужен»"),
    ("merge", "«⋯ Ещё» → «Объединить с заказом»"),
]


def order_ui_off() -> set:
    """Что IT скрыл в карточке заказа (Setting order.ui.off — ключи через запятую)."""
    from .models import Setting

    s = db.session.get(Setting, "order.ui.off")
    return {x for x in (s.value if s else "").split(",") if x}


def per_product(itp) -> bool:
    """ITP у каждого изделия свой (выбор руководителя проекта, 24.11.2026); иначе — общий на заказ."""
    return bool(itp.mode is not None and itp.mode.per_product)


def product_data(project) -> dict:
    """ITP изделия; ещё не заведён — копия ITP заказа (шаблон)."""
    own = project.own_itp
    if own is not None and own.data:
        try:
            d = json.loads(own.data)
        except ValueError:
            d = None
        if isinstance(d, dict) and "sections" in d:
            for k in ("proj", "q", "appr", "insp", "rev"):
                d.setdefault(k, {})
            return d
    return load_data(project.itp_link.itp) if project.itp_link is not None else blank_data(None)


def itp_data_for(project) -> dict:
    """Требования ITP, которые действуют для изделия: свой ITP (режим «по изделиям») или ITP заказа."""
    i = project.itp_link.itp if project.itp_link is not None else None
    if i is None:
        return blank_data(None)
    return product_data(project) if per_product(i) else load_data(i)


def all_data(itp) -> list:
    """[(изделие или None, данные)] — все ITP заказа: один общий или по изделиям."""
    if per_product(itp):
        return [(p, product_data(p)) for p in itp.projects]
    return [(None, load_data(itp))]


ITEM_LABELS = {"act": "Действие", "spec": "Документ / норма", "acc": "Критерий", "rec": "Запись", "sup": "Поставщик",
               "pur": "Покупатель", "tp": "3-я сторона", "cl": "Заказчик", "resp": "Ответственный", "rem": "Примечание",
               "st": "Статус", "date": "Дата", "rep": "№ отчёта", "iS": "Инициалы поставщика",
               "iP": "Инициалы покупателя", "iT": "Инициалы 3-й стороны", "cmt": "Комментарий", "q": "Q-Docu"}
VERSION_MERGE_MIN = 10  # правки одного человека подряд в пределах 10 минут — одна версия


def last_version(itp, project=None):
    from .models import ItpVersion

    return ItpVersion.query.filter_by(itp_id=itp.id, project_id=project.id if project else None) \
        .order_by(ItpVersion.id.desc()).first()


def record_version(itp, project, data: dict, user) -> object:
    """Записать версию после сохранения (или дополнить свою последнюю, если она моложе 10 минут). Первая запись при
    уже заполненном ITP сначала сохраняет прежнее состояние — чтобы в истории было «как было до»."""
    from datetime import timedelta

    from .models import ItpVersion

    cur = last_version(itp, project)
    now = now_utc()
    body = json.dumps(data, ensure_ascii=False)
    if cur is not None and cur.by_id == user.id and now - cur.at < timedelta(minutes=VERSION_MERGE_MIN):
        cur.data, cur.at = body, now
        return cur
    v = ItpVersion(itp_id=itp.id, project_id=project.id if project else None, data=body, by_id=user.id, at=now)
    db.session.add(v)
    return v


def baseline_version(itp, project, old: dict, user_id=None) -> None:
    """Перед первой версией: зафиксировать то, что уже было в ITP (если там что-то есть)."""
    from .models import ItpVersion

    if last_version(itp, project) is None and counts(old)["total"]:
        db.session.add(ItpVersion(itp_id=itp.id, project_id=project.id if project else None,
                                  data=json.dumps(old, ensure_ascii=False), by_id=user_id,
                                  at=(itp.updated_at if getattr(itp, "updated_at", None) else now_utc())))
        db.session.flush()


def diff_data(old: dict, new: dict, limit=200) -> list:
    """Что изменилось между двумя состояниями ITP: ["1.3 Статус: Открыто → Принято", "+ 2.4 Визуальный контроль", …]."""
    def items(d):
        out = {}
        for si, s in enumerate(d.get("sections", []), 1):
            for ii, it in enumerate(s.get("items", []), 1):
                out[it.get("id")] = (f"{si}.{ii}", it)
        return out

    a, b = items(old or {}), items(new or {})
    res = []
    for iid, (no, it) in b.items():
        if iid not in a:
            res.append(f"+ {no} {(it.get('act') or '').strip()[:60] or 'новый пункт'}")
            continue
        prev = a[iid][1]
        for k, label in ITEM_LABELS.items():
            x, y = prev.get(k) or "", it.get(k) or ""
            if x != y:
                res.append(f"{no} {label}: {str(x)[:40] or '—'} → {str(y)[:40] or '—'}")
    for iid, (no, it) in a.items():
        if iid not in b:
            res.append(f"− {no} {(it.get('act') or '').strip()[:60] or 'пункт'} (удалён)")
    for key, label in (("proj", "Шапка"), ("q", "Q-Docu"), ("appr", "Согласование"), ("insp", "Инспекторы"),
                       ("rev", "Ревизии")):
        if (old or {}).get(key, {}) != (new or {}).get(key, {}):
            res.append(f"{label}: изменено")
    return res[:limit]


def history(itp, project=None) -> list:
    """История ITP (новые сверху): [{v, diff}] — изменения каждой версии относительно предыдущей."""
    from .models import ItpVersion

    vs = ItpVersion.query.filter_by(itp_id=itp.id, project_id=project.id if project else None) \
        .order_by(ItpVersion.id).all()
    out, prev = [], None
    for v in vs:
        try:
            d = json.loads(v.data)
        except ValueError:
            d = {}
        out.append({"v": v, "diff": diff_data(prev, d) if prev is not None else ["исходное состояние"]})
        prev = d
    return out[::-1]


def _clean_str(v, limit=1000) -> str:
    return str(v if v is not None else "")[:limit]


def can_override_fill(user) -> bool:
    """Исправить чужую отметку выполнения пункта ITP (инспектор ошибся, в отпуске, уволился): руководитель ОТК или IT."""
    return user.role == ROLE_IT or (user.role == ROLE_QC and user.is_head)


def _lock_fill(new_items: dict, old_items: dict, uid, uname, override=False) -> None:
    """Отметки выполнения пункта (статус, дата, № отчёта, инициалы, NCR) закрепляются за тем, кто их внёс: другой
    пользователь их не изменит (решение владельца 23.11.2026 — ОТК)."""
    for iid, it in new_items.items():
        prev = old_items.get(iid, {})
        changed = any((it.get(k) or "") != (prev.get(k) or "") for k in FILL_KEYS)
        owner = prev.get("by")
        if changed and owner and uid is not None and str(owner) != str(uid) and not override:
            for k in FILL_KEYS:
                it[k] = prev.get(k, "")
            it["by"], it["by_name"] = owner, prev.get("by_name", "")
        elif changed and uid is not None:
            it["by"], it["by_name"] = uid, uname
        else:
            it["by"], it["by_name"] = prev.get("by"), prev.get("by_name", "")


def sanitize(raw: dict, old: dict, can_compose: bool, can_fill: bool, uid=None, uname="", override=False) -> dict:
    """Данные из редактора: только известные ключи и строки; без права «составлять» требования не меняются,
    без права «выполнение» — статусы, даты, инициалы. Возвращает новые данные."""
    if not isinstance(raw, dict) or not isinstance(raw.get("sections"), list):
        raise ValueError("Неверный формат ITP")
    old_items = {it["id"]: it for s in old["sections"] for it in s["items"]}
    out = {"proj": dict(old.get("proj", {})), "sections": [], "q": dict(old.get("q", {})),
           "appr": dict(old.get("appr", {})), "insp": dict(old.get("insp", {})), "rev": dict(old.get("rev", {}))}
    if can_compose:
        p = raw.get("proj") if isinstance(raw.get("proj"), dict) else {}
        out["proj"] = {k: _clean_str(p.get(k), 300) for k, _ in PROJ_FIELDS if p.get(k)}
        for key, limit in (("appr", 200), ("insp", 200), ("rev", 300)):
            src = raw.get(key) if isinstance(raw.get(key), dict) else {}
            out[key] = {str(k)[:10]: {str(a)[:4]: _clean_str(b, limit) for a, b in (v or {}).items()}
                        for k, v in src.items() if isinstance(v, dict)}
        for s in raw["sections"][:40]:
            if not isinstance(s, dict):
                continue
            items = []
            for it in (s.get("items") or [])[:80]:
                if not isinstance(it, dict):
                    continue
                prev = old_items.get(str(it.get("id")), {})
                new = {k: _clean_str(it.get(k)) for k in ITEM_KEYS}
                new["id"] = _clean_str(it.get("id"), 40) or f"r{len(items)}x"
                new["q"] = bool(it.get("q"))
                if not can_fill:
                    for k in FILL_KEYS:
                        new[k] = prev.get(k, "")
                items.append(new)
            out["sections"].append({"id": _clean_str(s.get("id"), 40), "title": _clean_str(s.get("title"), 200),
                                    "items": items})
    else:  # только выполнение: требования прежние, меняются статусы и отметки инспектора
        if not can_fill:
            raise PermissionError
        incoming = {str(it.get("id")): it for s in raw["sections"] if isinstance(s, dict)
                    for it in (s.get("items") or []) if isinstance(it, dict)}
        for s in old["sections"]:
            items = []
            for it in s["items"]:
                new = dict(it)
                src = incoming.get(it["id"])
                if src:
                    for k in FILL_KEYS:
                        new[k] = _clean_str(src.get(k))
                items.append(new)
            out["sections"].append(dict(s, items=items))
    if can_fill:
        src = raw.get("q") if isinstance(raw.get("q"), dict) else {}
        out["q"] = {str(k)[:40]: {a: _clean_str(b, 200) for a, b in (v or {}).items() if a in ("rcv", "doc")}
                    for k, v in src.items() if isinstance(v, dict)}
    if can_fill:
        _lock_fill({it["id"]: it for s in out["sections"] for it in s["items"]}, old_items, uid, uname, override)
    st_ok = {s for s, _ in STATUSES} | {""}
    for s in out["sections"]:
        for it in s["items"]:
            if it.get("st") not in st_ok:
                it["st"] = ""
            for k in ("sup", "pur", "tp", "cl"):
                if it.get(k) not in CODES:
                    it[k] = ""
    return out


def counts(data) -> dict:
    """Сводка по пунктам: всего (заполненных), принято, NCR, открытых H / W покупателя, процент."""
    its = [it for s in data["sections"] for it in s["items"] if (it.get("act") or "").strip()]
    st = lambda it: it.get("st") or "Открыто"  # noqa: E731
    is_open = lambda it: st(it) not in ("Принято", "Н/П")  # noqa: E731
    ok = sum(1 for it in its if st(it) == "Принято")
    na = sum(1 for it in its if st(it) == "Н/П")
    return {"total": len(its), "ok": ok, "na": na, "ncr": sum(1 for it in its if st(it) == "NCR"),
            "wip": sum(1 for it in its if st(it) == "В работе"),
            "h": sum(1 for it in its if "H" in (it.get("pur") or "") and is_open(it)),
            "w": sum(1 for it in its if "W" in (it.get("pur") or "") and is_open(it)),
            "pct": round((ok + na) * 100 / len(its)) if its else 0}


# --------------------------------------------------------------- кто что видит

def _is_head(user, dept) -> bool:
    return user.role == dept and user.is_head


def archived_template(itp) -> bool:
    """Шаблон заказа (создан загрузкой без заказа), все изделия которого — BOM в архиве загрузившего."""
    return itp.empty is not None and bool(itp.links) and all(lk.project.bom_archive is not None for lk in itp.links)


def visible(user, itps=None) -> list:
    """ITP, которые видит пользователь (решение владельца 23.11.2026):
    маркетинг, РП, IT — все; руководитель КО — переданные в КО и заказы с конструктором; конструктор — где он
    конструктор заказа или изделия; главный технолог — все (просмотр, планирование загрузки; назначает после передачи
    чертежей, 24.11.2026); сварочный отдел — дошедшие до технологического отдела или с маршрутками; технолог — где он
    технолог; мастер, руководитель производства и остальные — ITP с маршрутками, выданными в производство."""
    itps = itps if itps is not None else Itp.query.order_by(Itp.number).all()
    # шаблон заказа, созданный загрузкой BOM, у которого все изделия — BOM в архиве (предварительный расчёт, «В архив»):
    # виден только тому, кто загрузил BOM; «Вернуть из архива» — заказ снова виден всем (24.11.2026)
    itps = [i for i in itps if not archived_template(i) or any(
        lk.project.bom is not None and lk.project.bom.uploaded_by_id == user.id for lk in i.links)]
    r = user.role
    if r in (ROLE_MARKETING, ROLE_IT):
        return itps
    out = []
    for i in itps:
        if r == ROLE_TECHHEAD:  # все заказы, кроме тех, где только чужие BOM без отправки в ТО (предварительный расчёт РП)
            if not i.links or any(sees_project(user, lk.project) for lk in i.links):
                out.append(i)
            continue
        mine = any(m.user_id == user.id for m in i.members)
        if r == ROLE_PM:  # руководитель проекта — только свои: назначенные маркетингом или созданные им
            pm = i.member("pm")
            ok = pm.user_id == user.id if pm is not None else i.created_by_id == user.id
        elif r == ROLE_DESIGN:  # конструктор заказа или конструктор изделия заказа; руководитель КО — ещё переданные в КО
            designers = {pr.designer.id for lk in i.links for pr in lk.project.products if pr.designer is not None}
            ok = mine or user.id in designers or (_is_head(user, ROLE_DESIGN) and (
                i.handed_to == "design" or i.member("design") is not None or bool(designers)))
        elif r == ROLE_TECH:  # технолог заказа, технолог изделия, загрузивший маршрутку, технолог BOM
            ok = mine or any(user.id in project_tech_ids(lk.project) for lk in i.links)
        elif r == ROLE_SVAR:
            ok = (i.tech_open or bool(i.links)) and i.wps_skip is None
        elif r == "qc":  # ОТК — заказы с ITP и выданными в производство изделиями (проверки по ITP)
            ok = not not_needed(i) and any(lk.project.release is not None for lk in i.links)
        else:  # мастер, руководитель производства — ITP с маршрутками, запущенными технологом
            ok = any(lk.project.release is not None for lk in i.links)
        if ok:
            out.append(i)
    return out


def can_manage(itp, right="edit") -> bool:
    """Вести ITP (составлять, выполнение, передать чертежи, бригада, закрыть): маркетинг — любой ITP; руководитель
    проекта — только свой (назначен маркетингом или создал сам). Плюс право IT на колонку itp.<right>."""
    if not can_edit("itp", right):
        return False
    if current_user.role != ROLE_PM:
        return True
    m = itp.member("pm")
    return m.user_id == current_user.id if m is not None else itp.created_by_id == current_user.id


def order_closed(project) -> bool:
    """Заказ части проекта закрыт (в архиве): отметки работ в нём не принимаются, пока IT или РП не вернут заказ в работу."""
    link = getattr(project, "itp_link", None)
    return link is not None and link.itp.closed_at is not None


CLOSED_MSG = "Заказ закрыт (в архиве) — отметки не принимаются. Вернуть заказ в работу может IT или руководитель проекта."


def can_close(itp) -> bool:
    """«Закрыть заказ» кнопкой — экстренный случай (04.12.2026): право itp.close (по умолчанию IT / суперпользователь)."""
    return can_edit("itp", "close")


def can_reopen(itp) -> bool:
    """«Вернуть в работу»: право itp.reopen (по умолчанию IT и РП); РП — только свой заказ."""
    if not can_edit("itp", "reopen"):
        return False
    return current_user.role != ROLE_PM or can_manage(itp, "edit")


def open_works(itp) -> list:
    """Не выполненные работы изделий заказа: «СБО S-1» (для предупреждения при закрытии / отгрузке)."""
    from .summary import open_ops

    out = []
    for p in itp.projects:
        out += open_ops(p)
    return out


def can_edit_order(itp) -> bool:
    """Данные заказа (заказчик, PO, договор, поставка): маркетинг / свой РП; у шаблона заказа, созданного при загрузке
    маршрутки без заказа, — ещё и руководитель технологического отдела (исключительный случай, решение владельца)."""
    return can_manage(itp, "edit") or (itp.empty is not None and current_user.role == ROLE_TECHHEAD)


def _get_visible(itp_id):
    i = db.get_or_404(Itp, itp_id)
    if i not in visible(current_user, [i]):
        abort(403)
    return i


def not_needed(itp) -> bool:
    """«ITP не нужен» (пустой ITP или заказ маркетинга без ITP): сварщики выпадают из цепочки, правило WPS не действует."""
    return itp.skip is not None or (itp.empty is not None and itp.empty.not_needed_at is not None)


def wps_gate(itp) -> bool:
    """Действует ли для заказа правило «бригада видит сборки после «Журнал WPS готов»». Да — всегда, пока руководитель
    технологического отдела не отметил «WPS не нужен» (решение владельца 23.11.2026; «ITP не нужен» WPS не отменяет)."""
    return itp.wps_skip is None


def brigade_may_see(project) -> bool:
    """Бригада видит сборки части проекта: проект не привязан к ITP (как раньше), правило WPS не действует или
    «Журнал WPS готов»."""
    link = getattr(project, "itp_link", None)
    return link is None or not wps_gate(link.itp) or project.wps_ready is not None


def itp_of_number(number: str):
    """ITP по номеру части проекта: 26120/01, 26120-01, 26120-2.2, 26120.01 → ITP «26120» (если есть)."""
    base = re.split(r"[/\-.\s]", (number or "").strip())[0]
    return Itp.query.filter_by(number=base).first() if base else None


def open_itps():
    return Itp.query.filter(Itp.closed_at.is_(None)).order_by(Itp.number).all()


# --------------------------------------------------------------- письма

def _personal(user) -> str:
    c = db.session.get(UserContact, user.id) if user else None
    return (c.email or "").strip() if c else ""


def _addr(*parts) -> str:
    seen, out = set(), []
    for p in parts:
        for a in re.split(r"[,;\s]+", p or ""):
            if a and a.lower() not in seen:
                seen.add(a.lower())
                out.append(a)
    return ", ".join(out)


def _link_itp(itp) -> str:
    base = current_app.config.get("BASE_URL") or ""
    if not base:
        try:
            base = request.host_url.rstrip("/")
        except RuntimeError:
            base = ""
    return f"{base}/itp/{itp.id}"


def send_itp_mail(itp, kind: str, to_addr: str, lid: str, **ctx):
    """Письмо по ITP один раз на (ITP, вид). Без адреса письмо не создаётся. Сбой — в журнал, страница работает."""
    from . import notifications
    from .mailtpl import render

    if not to_addr:
        return None
    if ItpMail.query.filter_by(itp_id=itp.id, kind=kind).first():
        return None
    ctx.setdefault("itp", itp.number)
    ctx.setdefault("title", itp.title or "")
    ctx.setdefault("customer", itp.customer or "")
    ctx.setdefault("link", _link_itp(itp))
    subject, body = render(lid, **ctx)
    m = ItpMail(itp_id=itp.id, kind=kind[:60], to_addr=to_addr[:300], subject=subject[:300], body=body)
    db.session.add(m)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return None
    m.attempts += 1
    try:
        notifications.telegram_copy(m.to_addr, m.subject, m.body)  # копия в Telegram (если IT указал)
    except Exception:  # noqa: BLE001
        log.exception("ITP %s: Telegram-копия не отправлена", itp.number)
    try:
        notifications._send_smtp(m.to_addr, m.subject, m.body)
        m.status, m.error, m.sent_at = "sent", "", now_utc()
    except Exception as exc:  # noqa: BLE001 — сбой почты не роняет страницу
        m.status, m.error = "error", f"{type(exc).__name__}: {exc}"[:500]
        log.exception("ITP %s: письмо %s не отправлено", itp.number, kind)
    db.session.commit()
    return m


def _flash_mail(m):
    if m is not None and m.status != "sent":
        flash(f"Письмо «{m.subject}» не отправлено ({m.to_addr}): {m.error}. Адреса — IT в «Почте уведомлений».",
              "warning")


def mail_tech_stage(itp):
    """Чертежи в технологическом отделе: главному технологу и сварочному отделу."""
    from .notifications import recipient

    via = "после проработки конструктором" if itp.design_done_at else "сразу, минуя конструкторский отдел"
    _flash_mail(send_itp_mail(itp, "tech", recipient("NOTIFY_TECHHEAD"), "itp_tech", via=via))
    _flash_mail(send_itp_mail(itp, "svar", recipient("NOTIFY_SVAR"), "itp_svar", via=via))


def notify_route_loaded(project, user=None):
    """«Чертежи выданы в производство»: мастеру — «новый проект», руководителю производства — «новый проект, назначьте
    бригаду» (бригады назначает только он — решение владельца 23.11.2026). Один раз на часть проекта."""
    from .notifications import recipient

    link = project.itp_link
    if link is None:
        return []
    itp = link.itp
    pr = project.products[0] if project.products else None
    ctx = {"project": project.number, "product": (pr.name or pr.code) if pr else "",
           "tech": user.display_name if user else ""}
    out = [send_itp_mail(itp, f"new:{project.id}:master", recipient("NOTIFY_MASTER"), "itp_new_route", **ctx),
           send_itp_mail(itp, f"brigade:{project.id}", recipient("NOTIFY_LEAD"), "itp_brigade_lead", **ctx)]
    return [m for m in out if m is not None]


def itp_for_upload(number: str, choice, user):
    """ITP для загружаемой маршрутки / BOM. choice — выбранный ITP или «none» («ITP нет»): тогда, если ITP с таким
    номером заказа уже есть (технолог его просто не видел), маршрутка привязывается к нему — без задвоения; иначе
    создаётся пустой ITP (шаблон) с отметкой ItpEmpty. → (itp, "chosen" | "found" | "created")."""
    from .models import ItpEmpty

    if choice is not None and choice != "none":
        return choice, "chosen"
    found = itp_of_number(number)
    if found is not None:
        return found, "found"
    base = re.split(r"[/\-.\s]", (number or "").strip())[0] or number
    i = Itp(number=base[:50], created_by=user, updated_by=user, handed_to="tech", handed_at=now_utc(), handed_by=user)
    db.session.add(i)
    db.session.flush()
    i.data = json.dumps(blank_data(i), ensure_ascii=False)
    head = user.role == ROLE_TECHHEAD or (user.role == ROLE_DESIGN and user.is_head)
    db.session.add(ItpEmpty(itp=i, by=user, by_head=head))
    from .models import OrderCard

    db.session.add(OrderCard(itp=i, updated_by=user))  # пустая карточка заказа — маркетинг заполнит
    if user.role == ROLE_TECH:
        db.session.add(ItpMember(itp=i, role_key="tech", user=user, assigned_by=user))
    return i, "created"


def empty_reminders(now=None) -> list:
    """Пустой ITP: маркетингу «добавьте данные» — сразу, если создал руководитель отдела; иначе через сутки, если
    руководитель ТО не нажал «ITP не нужен»."""
    from .models import ItpEmpty
    from .notifications import recipient

    now = now or now_utc()
    out = []
    from .notifications import remind_days

    delay = remind_days("empty")
    if not delay:
        return []
    for e in ItpEmpty.query.filter(ItpEmpty.not_needed_at.is_(None)):
        if now - e.at < timedelta(days=delay):  # время на решение руководителя ТО («Сообщить маркетингу» / «ITP не нужен»)
            continue
        m = _mail_empty(e.itp)
        if m is not None:
            out.append(m)
    return out


def _mail_empty(itp):
    """Письмо маркетингу «заполните пустой ITP» — один раз (кнопкой «Заполнить ITP» или через сутки)."""
    from .notifications import recipient

    e = itp.empty
    return send_itp_mail(itp, "empty", recipient("NOTIFY_MARKETING"), "itp_empty",
                         who=e.by.display_name if e and e.by else "",
                         projects=", ".join(p.number for p in itp.projects) or "—")


@bp.post("/itp/<int:itp_id>/wps-skip")
@module_required("itp")
def wps_skip(itp_id):
    """«WPS не нужен» (бригада видит сборки без инженера по сварке) / undo=1 — руководитель технологического отдела
    или руководитель проекта своего заказа."""
    from .models import ItpWpsSkip

    i = _get_visible(itp_id)
    if not (current_user.role == ROLE_TECHHEAD or (current_user.role == ROLE_PM and can_manage(i, "edit"))):
        abort(403)
    if request.form.get("undo"):
        if i.wps_skip is not None:
            db.session.delete(i.wps_skip)
        flash(f"Заказ {i.number}: WPS нужен — бригада видит сборки после «Журнал WPS готов».", "success")
    elif i.wps_skip is None:
        i.wps_skip = ItpWpsSkip(by=current_user)
        flash(f"Заказ {i.number}: «WPS не нужен» — бригада видит сборки без журнала WPS.", "success")
    db.session.commit()
    return redirect(url_for("itp.view", itp_id=i.id))


def can_ship_skip(i) -> bool:
    """«Упаковка и отгрузка не нужны» — руководитель проекта заказа (и суперпользователь), 25.11.2026."""
    if current_user.is_super:
        return True
    pm = i.member("pm")
    return current_user.role == ROLE_PM and pm is not None and pm.user_id == current_user.id


@bp.post("/itp/<int:itp_id>/ship-skip")
@module_required("itp")
def ship_skip(itp_id):
    """«Упаковка и отгрузка не нужны» / «… нужны — включить» (undo=1): готовые изделия заказа сами в архив."""
    from .models import ShipSkip
    from .shipping import ship_skip_apply

    i = _get_visible(itp_id)
    if not can_ship_skip(i):
        abort(403)
    if request.form.get("undo"):
        if i.ship_skip is not None:
            db.session.delete(i.ship_skip)
            db.session.commit()
        flash(f"Заказ {i.number}: упаковка и отгрузка нужны — изделия ждут «Упаковано» / «Отгружено».", "success")
        return redirect(url_for("itp.view", itp_id=i.id))
    if i.ship_skip is None:
        i.ship_skip = ShipSkip(by=current_user)
        db.session.commit()
    n = ship_skip_apply(i)
    flash(f"Заказ {i.number}: упаковка и отгрузка не нужны — изделия с выполненными работами уходят в архив сами"
          + (f" (сейчас: {n})." if n else "."), "success")
    return redirect(url_for("itp.view", itp_id=i.id))


@bp.post("/itp/<int:itp_id>/ask-svar")
@module_required("itp")
def ask_svar(itp_id):
    """«Письмо в сварочный отдел — записать инженера по сварке» (общий адрес отдела); дальше повтор сам (настройка IT)."""
    from .notifications import recipient

    i = _get_visible(itp_id)
    if current_user.role not in (ROLE_TECHHEAD, ROLE_MARKETING, ROLE_PM):
        abort(403)
    if i.projects and all(project_svar(p) is not None for p in i.projects):
        flash(f"Заказ {i.number}: у всех изделий уже есть инженер по сварке.", "info")
        return redirect(url_for("itp.view", itp_id=i.id))
    m = send_itp_mail(i, f"svar_ask:{now_utc():%Y%m%d%H%M}", recipient("NOTIFY_SVAR"), "itp_svar",
                      via="руководитель отдела просит записать инженера по сварке")
    if m is None:
        flash("Нет адреса сварочного отдела в «Почте уведомлений» (IT).", "warning")
    else:
        _flash_mail(m)
        if m.status == "sent":
            flash(f"Заказ {i.number}: письмо в сварочный отдел отправлено; пока никто не запишется — повтор сам.",
                  "success")
    return redirect(url_for("itp.view", itp_id=i.id))


@bp.post("/itp/<int:itp_id>/request-fill")
@module_required("itp")
def request_fill(itp_id):
    """Руководитель ТО у пустого ITP: «Заполнить ITP» — маркетингу сразу письмо «заполните ITP» (вместо ожидания суток)."""
    i = _get_visible(itp_id)
    if i.empty is None or i.empty.not_needed_at is not None or current_user.role not in (ROLE_TECHHEAD, ROLE_MARKETING):
        abort(403)
    m = _mail_empty(i)
    if m is None:
        flash(f"ITP {i.number}: маркетинг уже получил письмо (или в «Почте уведомлений» нет адреса маркетинга).", "warning")
    elif m.status != "sent":
        flash(f"ITP {i.number}: письмо маркетингу не отправлено ({m.to_addr}): {m.error}", "warning")
    else:
        flash(f"ITP {i.number}: маркетинг получил письмо — заполнить ITP.", "success")
    return redirect(url_for("itp.view", itp_id=i.id))


@bp.post("/itp/<int:itp_id>/not-needed")
@module_required("itp")
def set_not_needed(itp_id):
    """«ITP не нужен» у пустого ITP — главный технолог или маркетинг (undo=1 — снова нужен)."""
    i = _get_visible(itp_id)
    if i.empty is None:  # заказ маркетинга: «ITP не нужен» — маркетинг и РП своего заказа
        from .models import ItpSkip

        if not (current_user.role == ROLE_MARKETING or (current_user.role == ROLE_PM and can_manage(i, "edit"))):
            abort(403)
        if request.form.get("undo"):
            if i.skip is not None:
                db.session.delete(i.skip)
            flash(f"Заказ {i.number}: ITP нужен.", "success")
        elif i.skip is None:
            i.skip = ItpSkip(by=current_user)
            flash(f"Заказ {i.number}: «ITP не нужен» — без журнала WPS для бригады.", "success")
        db.session.commit()
        return redirect(url_for("itp.view", itp_id=i.id))
    if current_user.role not in (ROLE_TECHHEAD, ROLE_MARKETING):
        abort(403)
    if request.form.get("undo"):
        i.empty.not_needed_at = i.empty.not_needed_by_id = None
        flash(f"ITP {i.number}: снова нужен — данные заполняет маркетинг.", "success")
    elif i.empty.not_needed_at is None:
        i.empty.not_needed_at, i.empty.not_needed_by = now_utc(), current_user
        flash(f"ITP {i.number}: отмечено «ITP не нужен» — маршрутки работают без цепочки ITP и журнала WPS.", "success")
    db.session.commit()
    return redirect(url_for("itp.view", itp_id=i.id))


def merge_into(src, dst, user) -> int:
    """Перенести маршрутки пустого ITP src в ITP dst (команду — где у dst роль свободна) и удалить src."""
    moved = 0
    for m in list(src.members):
        if dst.member(m.role_key) is None:
            dst.members.append(ItpMember(role_key=m.role_key, user=m.user, assigned_by=m.assigned_by,
                                         assigned_at=m.assigned_at))
    db.session.flush()
    for lk in list(src.links):
        link_project(lk.project, dst, user, "merge")  # та же строка itp_link переходит к dst
        moved += 1
    db.session.flush()
    db.session.delete(src)
    return moved


def qc_items(user) -> list:
    """Пункты ITP для «Журнала предъявления» ОТК: заполненные пункты заказов в работе, которые видит пользователь;
    NCR — первыми. [{itp, no, it}]"""
    out = []
    for i in visible(user, Itp.query.filter(Itp.closed_at.is_(None)).all()):
        if not_needed(i):
            continue
        for p, d in all_data(i):
            for si, s in enumerate(d["sections"], 1):
                for ii, it in enumerate(s["items"], 1):
                    if (it.get("act") or "").strip() and (it.get("pur") or it.get("st") or it.get("tp") or it.get("cl")):
                        out.append({"itp": i, "p": p, "no": f"{si}.{ii}", "it": it})
    order = {"NCR": 0, "В работе": 1, "": 2, "Открыто": 2, "Принято": 3, "Н/П": 4}
    return sorted(out, key=lambda x: (order.get(x["it"].get("st") or "", 2), x["itp"].number, x["no"]))


def can_delete(itp) -> bool:
    """Удалить ITP может только создавший его сам (маркетинг или руководитель проекта)."""
    return itp.created_by_id == current_user.id and current_user.role in (ROLE_MARKETING, ROLE_PM) \
        and can_edit("itp", "edit")


@bp.post("/itp/<int:itp_id>/delete")
@module_required("itp")
def delete(itp_id):
    """Удалить ошибочно созданный ITP (решение владельца 23.11.2026). Маршрутные карты и BOM не удаляются: каждая
    привязывается к ITP с тем же номером заказа (если есть) или к новому пустому ITP; конструктор, технолог и сварщик
    удалённого ITP переходят в пустой ITP. Письма и Progress report удалённого ITP удаляются."""
    i = _get_visible(itp_id)
    if not can_delete(i):
        abort(403)
    number = i.number
    keep = {m.role_key: m.user for m in i.members if m.role_key in ("design", "tech")}
    projects = list(i.projects)
    i.number = f"~del{i.id}"  # номер освобождается: «ITP нет» найдёт другой ITP с этим номером или создаст пустой
    db.session.flush()
    moved = []
    for p in projects:
        new, how = itp_for_upload(p.number, "none", current_user)
        if how == "created":
            for key, user in keep.items():
                if new.member(key) is None:
                    db.session.add(ItpMember(itp=new, role_key=key, user=user, assigned_by=current_user))
            db.session.flush()
        link_project(p, new, current_user, "relink")  # та же строка itp_link переходит к новому ITP
        db.session.flush()
        moved.append(f"{p.number} → ITP {new.number}{' (пустой)' if how == 'created' else ''}")
    db.session.delete(i)
    db.session.commit()
    flash(f"ITP {number} удалён." + (" Маршрутные карты / BOM сохранены и привязаны: " + "; ".join(moved) + "."
                                     if moved else ""), "success")
    return redirect(url_for("itp.index"))


@bp.post("/itp/<int:itp_id>/merge")
@module_required("itp")
def merge(itp_id):
    """Пустой ITP — «ITP есть»: маршрутки переносятся в выбранный ITP, пустой удаляется (маркетинг, главный технолог,
    РП — в свой ITP)."""
    src = _get_visible(itp_id)
    if src.empty is None or current_user.role not in (ROLE_MARKETING, ROLE_TECHHEAD, ROLE_PM):
        abort(403)
    dst = db.session.get(Itp, request.form.get("target_id", type=int) or -1)
    if dst is None or dst.id == src.id or (current_user.role == ROLE_PM and not can_manage(dst, "edit")):
        flash("Выберите ITP, к которому привязать маршрутки.", "warning")
        return redirect(url_for("itp.view", itp_id=src.id))
    n, number = merge_into(src, dst, current_user), src.number
    db.session.commit()
    flash(f"Пустой ITP {number} объединён с ITP {dst.number}: маршрутных карт перенесено — {n}.", "success")
    return redirect(url_for("itp.view", itp_id=dst.id, tab="routes"))


def wps_reminders(now=None) -> list:
    """Заготовка запущена и бригада назначена, а «Журнал WPS готов» не нажат — инженеру по сварке (сварочному отделу)
    письмо сразу и далее раз в WPS_REMIND_DAYS дня."""
    from .notifications import recipient

    from .notifications import remind_days

    now = now or now_utc()
    step = remind_days("wps")
    if not step:
        return []
    out = []
    for lk in ItpLink.query.all():
        p = lk.project
        if p is None or p.wps_ready is not None or p.launch is None or not p.assignments or not wps_gate(lk.itp):
            continue
        days = max(0, (now - p.launch.launched_at).days)
        n = days // step
        svar = project_svar(p)
        to = _addr(recipient("NOTIFY_SVAR"), _personal(svar.user) if svar else "")
        m = send_itp_mail(lk.itp, f"wps:{p.id}:{n}", to, "itp_wps_remind", project=p.number, days=days,
                          brigade=" / ".join(a.user.display_name for a in p.assignments),
                          engineer=svar.user.display_name if svar else "не записан")
        if m is not None:
            out.append(m)
    return out


def project_svar(project):
    """Инженер по сварке изделия (команда изделия; один на изделие)."""
    from .models import ProjectMember

    return ProjectMember.query.filter_by(project_id=project.id, role_key="svar").first()  # только у изделия


def svar_reminders(now=None) -> list:
    """Сварочному отделу: заказ в технологическом отделе, WPS нужен, а инженер по сварке не записан — повтор раз в N
    дней (настройка IT «svar»; 0 — выключено)."""
    from .notifications import recipient, remind_days

    now = now or now_utc()
    step = remind_days("svar")
    if not step or not recipient("NOTIFY_SVAR"):
        return []
    out = []
    for i in Itp.query.filter(Itp.closed_at.is_(None)).all():
        if not i.tech_open or i.wps_skip is not None:
            continue
        free = [p for p in i.projects if project_svar(p) is None]  # изделия без инженера по сварке
        if not free:
            continue
        since = min(p.created_at for p in free)
        n = max(0, (now - since).days) // step
        if n == 0:
            continue  # первое письмо уже ушло при передаче чертежей в ТО
        m = send_itp_mail(i, f"svar:{n}", recipient("NOTIFY_SVAR"), "itp_svar_remind", days=(now - since).days,
                          projects=", ".join(p.number for p in free))
        if m is not None:
            out.append(m)
    return out


def pm_reminders(now=None) -> list:
    """Маркетингу: у заказа не назначен руководитель проекта — повтор раз в N дней (настройка IT «pm»)."""
    from .notifications import recipient, remind_days

    now = now or now_utc()
    step = remind_days("pm")
    if not step or not recipient("NOTIFY_MARKETING"):
        return []
    out = []
    for i in Itp.query.filter(Itp.closed_at.is_(None)).all():
        if i.member("pm") is not None:
            continue
        n = max(0, (now - i.created_at).days) // step
        m = send_itp_mail(i, f"pm:{n}", recipient("NOTIFY_MARKETING"), "itp_pm_missing", days=(now - i.created_at).days)
        if m is not None:
            out.append(m)
    return out


def release_reminders(now=None) -> list:
    """Технологу и главному технологу: маршрутка загружена N дней назад, а «Чертежи выданы в производство» не нажато
    (повтор раз в N дней, настройка IT «release»). Письмо — в журнал писем изделия."""
    from . import notifications
    from .mailtpl import render
    from .notifications import recipient, remind_days

    now = now or now_utc()
    step = remind_days("release")
    if not step:
        return []
    out = []
    for p in Project.query.all():
        if p.release is not None or not p.products or p.bom_archive is not None:
            continue
        days = (now - p.created_at).days
        if days < step:
            continue
        tech = p.launched_by
        to = _addr(recipient("NOTIFY_TECH"), recipient("NOTIFY_TECHHEAD"), _personal(tech) if tech else "")
        if not to:
            continue
        pr = p.products[0]
        subject, body = render("release_remind", project=p.number, product=pr.name or pr.code, days=days,
                               tech=tech.display_name if tech else "", link=notifications._link(p))
        m = notifications._send_once(p, f"release:{days // step}", to, subject, body)
        if m is not None:
            out.append(m)
    return out


def expected_n(i) -> int | None:
    """Сколько изделий в заказе по данным маркетинга / РП; None — не указано."""
    return i.expect.n_products if i.expect is not None else None


def order_pending(i) -> str:
    """Почему заказ ещё нельзя закрыть как завершённый; пустая строка — можно (04.12.2026): число изделий указано,
    загружено не меньше, и каждое изделие отгружено или помечено «отгрузка не нужна»."""
    ps = i.projects
    n = expected_n(i)
    if n is None:
        return "не указано число изделий в заказе (указывают маркетинг или руководитель проекта)" if ps else "нет изделий"
    if len(ps) < n:
        return f"загружено изделий {len(ps)} из {n}"
    waiting = [p.number for p in ps if not (p.shipment is not None and p.shipment.shipped_on)]
    if waiting:
        return "не отгружено: " + ", ".join(waiting[:6]) + ("…" if len(waiting) > 6 else "")
    return ""


def auto_close_orders(now=None) -> int:
    """Заказ уходит в архив сам, только когда указано число изделий, все они загружены и каждое отгружено либо помечено
    «отгрузка не нужна» (решение владельца 04.12.2026: раньше закрывался, когда отгружены все ЗАГРУЖЕННЫЕ изделия —
    технологи грузят изделия по очереди и числа не знают)."""
    now = now or now_utc()
    n = 0
    for i in Itp.query.filter(Itp.closed_at.is_(None)).all():
        if i.projects and not order_pending(i):
            i.closed_at = now
            n += 1
    if n:
        db.session.commit()
    return n


# --------------------------------------------------------------- страницы

def _steps(itp) -> list:
    """Ход ITP — рамки как в «Отгрузке»: [(название, ok, cur, подпись)]."""
    d, t = itp.member("design"), itp.member("tech")
    projects = itp.projects
    ready = [p for p in projects if p.wps_ready is not None]
    steps = [("Заказ открыт", True, False, f"{fmt(itp.created_at)[:10]} · {itp.created_by.display_name if itp.created_by else ''}")]
    handed = bool(itp.handed_to)
    steps.append(("Чертежи переданы", handed, not handed,
                  ({"design": "в конструкторский отдел", "tech": "в технологический отдел"}[itp.handed_to]
                   + f" · {fmt(itp.handed_at)[:10]}"
                   + (f" · {itp.handed_by.display_name}" if itp.handed_by else "")) if handed else "ждёт маркетинг / РП"))
    if itp.handed_to == "tech":
        steps.append(("Конструктор", bool(d), False, d.user.display_name if d else "без проработки конструктора"))
    else:
        steps.append(("Конструктор", bool(itp.design_done_at), handed and not itp.design_done_at,
                      (d.user.display_name if d else "не назначен")
                      + (f" · проработано {fmt(itp.design_done_at)[:10]}" if itp.design_done_at else "")))
    steps.append(("Технолог", bool(t), itp.tech_open and not t, t.user.display_name if t else "не назначен"))
    with_svar = [p for p in projects if project_svar(p) is not None]
    if itp.wps_skip is not None:
        steps.append(("Инженеры по сварке", False, False, "WPS не нужен"))
    else:
        steps.append(("Инженеры по сварке", bool(projects) and len(with_svar) == len(projects),
                      bool(projects) and len(with_svar) < len(projects),
                      f"на изделиях: {len(with_svar)} из {len(projects)}" if projects else "после загрузки изделий"))
    steps.append(("Маршрутные карты", bool(projects), bool(t) and not projects,
                  f"загружено: {len(projects)}" if projects else "не загружены"))
    if not wps_gate(itp):
        steps.append(("Журнал WPS", False, False, "не требуется, пока ITP пустой / не нужен"))
    else:
        steps.append(("Журнал WPS", bool(projects) and len(ready) == len(projects),
                      bool(projects) and len(ready) < len(projects),
                      f"готов: {len(ready)} из {len(projects)}" if projects else "—"))
    # текущий шаг — один (дизайн-система): первый невыполненный из отмеченных «текущими»
    first = next((k for k, s in enumerate(steps) if s[2] and not s[1]), None)
    return [(t, ok, k == first, note) for k, (t, ok, cur, note) in enumerate(steps)]


def _next_action(itp) -> str:
    """Чего ITP ждёт сейчас (для плашки в списке)."""
    if not_needed(itp):
        return ""
    if itp.empty is not None and counts(load_data(itp))["total"] == 0:
        return "Шаблон заказа: заполнить или «ITP не нужен»"
    if not itp.handed_to:
        return "Передать чертежи"
    if itp.handed_to == "design" and not itp.design_done_at:
        return "Конструктор: назначить" if not itp.member("design") else "Конструктор прорабатывает"
    if not itp.member("tech"):
        return "Назначить технолога"
    if itp.wps_skip is None and any(project_svar(p) is None for p in itp.projects):
        return "Нет инженера по сварке на изделии"
    if not itp.links:
        return "Ждёт маршрутные карты"
    if any(p.wps_ready is None for p in itp.projects):
        return "Ждёт журнал WPS"
    return ""


def design_decisions(itp, user) -> list:
    """Предъявления журнала QSP по изделиям заказа, где ОТК: «Не принято» / «Доработка» и нет решения конструктора —
    его изделия (руководитель КО — все). У конструктора журнала в меню нет (25.11.2026) — поэтому это «Что мне сделать».
    С 25.11.2026 так же технолог (решение технолога): его изделия — технолог заказа или тот, кто загрузил изделие;
    главный технолог — все."""
    from .models import Component, OtkEntry, Product

    if user is None or user.role not in (ROLE_DESIGN, ROLE_TECH, ROLE_TECHHEAD):
        return []
    design = user.role == ROLE_DESIGN
    head = user.dept_role_code == "design_head" if design else user.role == ROLE_TECHHEAD
    tech_m = itp.member("tech")
    names = {n for n in (user.full_name, user.display_name) if n}
    out = []
    for p in itp.projects:
        q = (OtkEntry.query.join(Component, Component.id == OtkEntry.component_id)
             .join(Product, Product.id == Component.product_id).filter(Product.project_id == p.id))
        for e in q:
            done = e.designer_decision if design else e.tech_decision
            if not e.needs_decisions or (done or "").strip():
                continue
            pr = e.component.product
            if design:
                link = pr.designer_link
                mine = link is not None and link.user_id == user.id
            else:
                mine = (tech_m is not None and tech_m.user_id == user.id) or pr.technologist_name in names
            if head or mine:
                out.append(e)
    return out


def _my_todo(itp) -> bool:
    """Нужно действие текущего пользователя (полоса st-act у карточки)."""
    u = current_user
    if design_decisions(itp, u):
        return True
    from .order_add import may_approve, pending_for

    if any(may_approve(u, r) for r in pending_for(itp)):  # «Добавить в заказ» ждёт его решения (25.11.2026)
        return True
    if not_needed(itp):
        return False
    if itp.empty is not None and counts(load_data(itp))["total"] == 0 and u.role in (ROLE_TECHHEAD, ROLE_MARKETING):
        return True
    if itp.member("pm") is None and can_edit("itp", "team_pm"):
        return True  # маркетинг: назначить руководителя проекта
    if not itp.handed_to:
        return can_manage(itp, "hand")
    if itp.handed_to == "design" and not itp.design_done_at:
        d = itp.member("design")
        return (d is None and can_edit("itp", "team_design")) or (d is not None and d.user_id == u.id)
    if itp.tech_open and itp.member("tech") is None and can_edit("itp", "team_tech"):
        return True
    if u.role == ROLE_SVAR and itp.wps_skip is None and any(project_svar(p) is None for p in itp.projects):
        return True
    if any(p.wps_ready is None and (project_svar(p) is not None and project_svar(p).user_id == u.id)
           for p in itp.projects):
        return True
    t = itp.member("tech")
    return t is not None and t.user_id == u.id and not itp.links


@bp.get("/itp")
@module_required("itp")
def index():
    show = request.args.get("f", "work")
    items = visible(current_user)
    rows = []
    for i in items:
        d = load_data(i)
        rows.append({"itp": i, "c": counts(d), "next": _next_action(i), "todo": _my_todo(i),
                     "projects": i.projects, "ready": sum(1 for p in i.projects if p.wps_ready is not None)})
    # закрытые и «предварительные» (шаблон заказа, все изделия — BOM в архиве; видит только загрузивший) — во вкладке
    # «закрыто», не «в работе» (решение владельца 24.11.2026)
    def _closed(r):
        return bool(r["itp"].closed_at) or archived_template(r["itp"])

    for r in rows:
        r["bom_arch"] = archived_template(r["itp"])
    n = {"work": sum(1 for r in rows if not _closed(r)), "todo": sum(1 for r in rows if r["todo"] and not _closed(r)),
         "closed": sum(1 for r in rows if _closed(r))}
    if show == "todo":
        rows = [r for r in rows if r["todo"] and not _closed(r)]
    elif show == "closed":
        rows = [r for r in rows if _closed(r)]
    else:
        rows = [r for r in rows if not _closed(r)]
    return render_template("itp_list.html", rows=rows, n=n, f=show, can_create=can_edit("itp", "edit"),
                           customers=ITP_CUSTOMERS)


@bp.post("/itp/new")
@module_required("itp")
def create():
    if not can_edit("itp", "edit"):
        abort(403)
    number = " ".join((request.form.get("number") or "").split())[:50]
    if not number:
        flash("Укажите № заказа (например 26120).", "warning")
        return redirect(url_for("itp.index"))
    if Itp.query.filter_by(number=number).first():
        flash(f"Заказ {number} уже есть.", "warning")
        return redirect(url_for("itp.index"))
    kind = request.form.get("cust_kind", "generic")
    i = Itp(number=number, title=(request.form.get("title") or "").strip()[:300],
            customer=(request.form.get("customer") or "").strip()[:200],
            cust_kind=kind if kind in dict(ITP_CUSTOMERS) else "generic", created_by=current_user,
            updated_by=current_user)
    db.session.add(i)
    db.session.flush()
    i.data = json.dumps(blank_data(i), ensure_ascii=False)
    if current_user.role == ROLE_PM:  # руководитель проекта создал заказ сам — он его и ведёт
        db.session.add(ItpMember(itp=i, role_key="pm", user=current_user._get_current_object(),
                                 assigned_by=current_user._get_current_object()))
    save_order_fields(i)
    if request.form.get("itp_needed") == "0":
        from .models import ItpSkip

        i.skip = ItpSkip(by=current_user)
    db.session.flush()
    from .workspace import order_risk_template

    order_risk_template(i, current_user)  # типовые риски заказа — «Оценить» для руководителя проекта
    db.session.commit()
    flash(f"Заказ {number} открыт. Назначьте руководителя проекта (вкладка «Команда»), заполните ITP и передайте "
          "чертежи.", "success")
    return redirect(url_for("itp.view", itp_id=i.id))


def save_order_fields(i) -> None:
    """Данные договора в карточке заказа (order_card): PO, № договора, поставка по договору, примечание."""
    from datetime import datetime as _dt

    from .models import OrderCard

    o = i.order or OrderCard(itp=i)
    f = request.form
    for key, n in (("po", 80), ("contract_no", 80), ("note", 500)):
        if key in f:
            setattr(o, key, f.get(key, "").strip()[:n])
    if "contract_date" in f:
        raw = f.get("contract_date", "").strip()
        try:
            o.contract_date = _dt.strptime(raw, "%Y-%m-%d").date() if raw else None
        except ValueError:
            flash("Неверная дата поставки по договору.", "warning")
    o.updated_by = current_user
    db.session.add(o)
    if "finish_form" in f:  # отделка по договору у сторонних организаций
        from .models import OrderFinish

        fin = i.finish or OrderFinish(itp=i)
        fin.paint, fin.galv = f.get("paint") == "1", f.get("galv") == "1"
        db.session.add(fin)
    db.session.flush()
    for p in i.projects:
        default_ship_plan(p, i)
    if o.po:  # № PO — и в шапке ITP
        d = load_data(i)
        d["proj"]["po"] = o.po
        i.data = json.dumps(d, ensure_ascii=False)


def _team_rows(itp) -> list:
    """Вкладка «Команда»: роль, кто назначен, кто может назначить, варианты."""
    rows = []
    for key, (title, dept, right) in ROLE_KEYS.items():
        if key == "design" and itp.handed_to == "tech" and itp.member("design") is None:
            continue  # чертежи сразу в ТО: конструктора может добавить технолог при загрузке маршрутки
        m = itp.member(key)
        open_ = True if key == "pm" else (itp.handed_to == "design" if key == "design" else itp.tech_open)
        can_set = can_edit("itp", right) and open_
        if key == "pm" and m is None and itp.empty is not None and current_user.role == ROLE_TECHHEAD:
            rows.append({"key": key, "title": title, "m": m, "can": can_set, "self": True, "drop": False,
                         "locked": False, "choices": User.query.filter_by(role=dept).order_by(User.full_name).all()
                         if can_set else []})
            continue
        choices = User.query.filter_by(role=dept).order_by(User.full_name, User.username).all() if can_set else []
        if can_set and key == "tech" and current_user.role == ROLE_TECHHEAD:
            choices.append(current_user._get_current_object())  # руководитель ТО может взять заказ себе (25.11.2026)
        rows.append({"key": key, "title": title, "m": m, "can": can_set, "choices": choices, "self": False,
                     "drop": False, "locked": False})
    return rows


def product_tech(project):
    """Технолог изделия: назначенный главным технологом (команда изделия) или загрузивший маршрутку."""
    m = next((m for m in project.members if m.role_key == "tech"), None)
    return m.user if m is not None else project.launched_by


def _route_rows(itp) -> list:
    out = []
    techs = User.query.filter_by(role=ROLE_TECH).order_by(User.full_name, User.username).all() \
        if can_edit("itp", "team_tech") else []
    designers = User.query.filter_by(role=ROLE_DESIGN).order_by(User.full_name, User.username).all() \
        if can_edit("itp", "team_design") else []
    # 25.11.2026: инженера по сварке и координатора сварки (необязательно) назначают руководитель проекта своего заказа
    # и руководитель сварочного отдела — из сотрудников сварочного отдела; инженер может и записать себя сам
    svar_assign = can_assign_svar(itp)
    svar_people = User.query.filter_by(role=ROLE_SVAR).order_by(User.full_name, User.username).all() \
        if svar_assign else []
    for p in itp.projects:
        pr = p.products[0] if p.products else None
        svar = project_svar(p)
        own_svar = next((m for m in p.members if m.role_key == "svar"), None)
        coord = next((m for m in p.members if m.role_key == SVAR_COORD), None)
        out.append({"p": p, "pr": pr, "launched": p.launch is not None, "brigade": [a.user for a in p.assignments],
                    "wps": p.wps_ready, "wps_files": len(p.wps_files), "svar": svar, "tech": product_tech(p),
                    "designer": pr.designer if pr else None, "techs": techs, "designers": designers, "lk": p.itp_link,
                    "how": LINK_HOW.get(p.link_info.how if p.link_info else "upload", ("", "")),
                    "svar_self": current_user.role == ROLE_SVAR and can_edit("itp", "team_svar") and own_svar is None,
                    "svar_drop": own_svar is not None and (own_svar.user_id == current_user.id
                                                           or can_edit("itp", "team_svar_any") or svar_assign),
                    "svar_people": svar_people, "coord": coord,
                    "coord_self": current_user.role == ROLE_SVAR and can_edit("itp", "team_svar") and coord is None,
                    "coord_drop": coord is not None and (coord.user_id == current_user.id or svar_assign)})
    return out


SVAR_COORD = "svarc"  # координатор сварки изделия (ProjectMember.role_key), поле необязательное (25.11.2026)


def can_assign_svar(itp) -> bool:
    """Назначить инженера по сварке / координатора сварки изделию: руководитель проекта своего заказа (и маркетинг —
    can_manage) или руководитель сварочного отдела (право team_svar_any)."""
    return can_edit("itp", "team_svar_any") or (current_user.role in (ROLE_PM, ROLE_MARKETING) and can_manage(itp))


@bp.post("/itp/<int:itp_id>/attach")
@module_required("itp")
def attach(itp_id):
    """«Привязать изделие» к заказу (из изделий без заказа или с шаблоном заказа) — маркетинг, РП, главный технолог."""
    i = _get_visible(itp_id)
    if current_user.role not in (ROLE_MARKETING, ROLE_PM, ROLE_TECHHEAD):
        abort(403)
    p = db.get_or_404(Project, request.form.get("project_id", type=int) or -1)
    old = p.itp_link.itp if p.itp_link else None
    if old is not None and old.empty is None:
        flash(f"{p.number} уже в заказе {old.number}.", "warning")
        return redirect(url_for("itp.view", itp_id=i.id, tab="routes"))
    link_project(p, i, current_user, "manual")
    db.session.flush()
    if old is not None and old.empty is not None and not old.links:
        db.session.delete(old)
    db.session.commit()
    flash(f"{p.number}: привязано к заказу {i.number}.", "success")
    return redirect(url_for("itp.view", itp_id=i.id, tab="routes", _anchor=f"rt-{p.id}"))


@bp.post("/itp/<int:itp_id>/product-team/<int:project_id>")
@module_required("itp")
def product_team(itp_id, project_id):
    """Команда изделия (решение владельца 23.11.2026: в заказе дроби ведут разные люди): технолог — назначает
    главный технолог; инженер по сварке — записывается сам (один на изделие). remove=1 — снять."""
    from .models import ProjectMember

    i = _get_visible(itp_id)
    p = db.get_or_404(Project, project_id)
    if p.itp_link is None or p.itp_link.itp_id != i.id:
        abort(404)
    key = request.form.get("role_key")
    back = url_for("itp.view", itp_id=i.id, tab="routes", _anchor=f"rt-{p.id}")
    cur = ProjectMember.query.filter_by(project_id=p.id, role_key=key).first() if key in ("tech", "svar") else None
    if key == "design":  # конструктор изделия — руководитель конструкторского отдела (24.11.2026)
        if not can_edit("itp", "team_design"):
            abort(403)
        from .models import ProductDesigner

        u = User.query.filter_by(id=request.form.get("user_id", type=int) or -1, role=ROLE_DESIGN).first()
        if u is None:
            flash("Выберите конструктора.", "warning")
            return redirect(back)
        for pr in p.products:
            if pr.designer_link is None:
                pr.designer_link = ProductDesigner(user=u, set_by=current_user)
            else:
                pr.designer_link.user, pr.designer_link.set_by = u, current_user
        flash(f"{p.number}: конструктор изделия — {u.display_name}.", "success")
    elif key == "tech":
        if not can_edit("itp", "team_tech"):
            abort(403)
        u = User.query.filter_by(id=request.form.get("user_id", type=int) or -1, role=ROLE_TECH).first()
        if u is None:
            flash("Выберите технолога.", "warning")
            return redirect(back)
        if cur is None:
            db.session.add(ProjectMember(project=p, role_key="tech", user=u, assigned_by=current_user))
        else:
            cur.user, cur.assigned_by = u, current_user
        flash(f"{p.number}: технолог изделия — {u.display_name}.", "success")
    elif key in ("svar", SVAR_COORD):
        title = "инженер по сварке" if key == "svar" else "координатор сварки"
        cur = ProjectMember.query.filter_by(project_id=p.id, role_key=key).first()
        if request.form.get("remove"):
            if cur is None or not (cur.user_id == current_user.id or can_edit("itp", "team_svar_any")
                                   or can_assign_svar(i)):
                abort(403)
            db.session.delete(cur)
            flash(f"{p.number}: {title} изделия снят.", "success")
        elif request.form.get("user_id"):  # назначает руководитель проекта / руководитель сварочного отдела
            if not can_assign_svar(i):
                abort(403)
            u = User.query.filter_by(id=request.form.get("user_id", type=int) or -1, role=ROLE_SVAR).first()
            if u is None:
                flash("Выберите сотрудника сварочного отдела.", "warning")
                return redirect(back)
            if cur is None:
                db.session.add(ProjectMember(project=p, role_key=key, user=u, assigned_by=current_user._get_current_object()))
            else:
                cur.user, cur.assigned_by = u, current_user._get_current_object()
            flash(f"{p.number}: {title} изделия — {u.display_name}.", "success")
        else:  # записать себя (пока место свободно)
            if current_user.role != ROLE_SVAR or not can_edit("itp", "team_svar") or cur is not None:
                abort(403)
            db.session.add(ProjectMember(project=p, role_key=key, user=current_user._get_current_object(),
                                         assigned_by=current_user._get_current_object()))
            flash(f"{p.number}: вы — {title} изделия.", "success")
    else:
        abort(400)
    db.session.commit()
    return redirect(back)


@bp.get("/itp/<int:itp_id>")
@module_required("itp")
def view(itp_id):
    from .production import FITTER_ROLE

    i = _get_visible(itp_id)
    tab = request.args.get("tab", "main")
    # вкладка без права (ссылка «по памяти», 25.11.2026: была ошибка 500 на «Документы и расчёты») — «Что мне сделать»
    allowed = {"main", "team", "plan", "routes", "dates", "mail"}
    if can(current_user, "prg"):
        allowed.add("progress")
    if can(current_user, "wsrisk"):
        allowed.add("risks")
    if can(current_user, "wsdocs") or can(current_user, "wscalc"):
        allowed.add("regs")
    if can(current_user, "ship"):
        allowed.add("ship")
    if can(current_user, "ndt"):
        allowed.add("ndt")
    if can(current_user, "charts"):
        allowed.add("charts")
    if tab not in allowed:
        tab = "main"
    pp = per_product(i)
    cur_p = None
    if pp and i.projects:  # ITP по изделиям: какое изделие открыто на вкладке ITP
        pid = request.args.get("p", type=int)
        cur_p = next((p for p in i.projects if p.id == pid), i.projects[0])
    data = product_data(cur_p) if cur_p is not None else load_data(i)
    fitters = User.query.filter_by(role=FITTER_ROLE).order_by(User.full_name, User.username).all()
    extra = {}
    if tab == "dates":  # плановые даты всех изделий заказа (ставят в модуле «Плановые даты»)
        from .planning import MILESTONES, facts, plans_of

        extra["milestones"] = MILESTONES
        extra["dates"] = [{"p": p, "plans": plans_of(p), "facts": facts(p)} for p in i.projects]
        extra["can_plan"] = can(current_user, "plan")
        extra["edit_dates"] = extra["can_plan"] and can_edit("plan", "dates") and not i.closed_at  # даты — прямо во вкладке (25.11.2026)
        from .planning import can_mark_stage

        extra["can_stage"] = can_mark_stage(current_user)
    extra["can_regs"] = can(current_user, "wsdocs") or can(current_user, "wscalc")
    if tab == "regs" and extra["can_regs"]:
        from .workspace import order_registers

        extra["regs"] = order_registers(i)
    extra["can_risks"] = can(current_user, "wsrisk")
    extra["can_ship"] = can(current_user, "ship")  # кнопка «Отгрузка» в карточке заказа (25.11.2026)
    extra["can_ship_skip"] = can_ship_skip(i)
    if i.ship_skip is not None:  # «Упаковка и отгрузка не нужны» — готовые изделия сразу в архив
        from .shipping import ship_skip_apply

        ship_skip_apply(i)
    extra["can_ndt"] = can(current_user, "ndt")
    extra["can_charts"] = can(current_user, "charts")
    if tab == "charts":  # «Диаграммы» — вкладка заказа (25.11.2026): изделия заказа, в работе и выполненные
        from .charts import VIEWS, _today, chart_ctx, plan_rows

        v = request.args.get("v", "gantt")
        ids = {p.id for p in i.projects}
        extra["ch"] = chart_ctx(v if v in dict(VIEWS) else "gantt",
                                [r for r in plan_rows(show_all=True) if r["p"].id in ids], _today())
    if tab == "ndt":  # «NDT» — вкладка заказа (25.11.2026): NDT всех изделий заказа, которые пользователь видит
        from .ndt import project_ctx

        extra.update(ndt_list=[project_ctx(p) for p in sorted(i.projects, key=lambda x: x.number)
                               if sees_project(current_user, p)],
                     back=url_for("itp.view", itp_id=i.id, tab="ndt"))
    if tab == "ship":  # «Отгрузка» — вкладка заказа, как остальные (25.11.2026)
        from .fields import can_edit as _ce
        from .shipping import SHIP_PHOTO_DAYS, rows as ship_rows
        from .timeutil import now_utc as _now
        from .timeutil import to_local

        ids = {p.id for p in i.projects}
        extra.update(ship=[r for r in ship_rows("todo") + ship_rows("done") if r["p"].id in ids],
                     today=to_local(_now()).date(), photo_days=SHIP_PHOTO_DAYS, edit_pack=_ce("ship", "packed"),
                     edit_ship=_ce("ship", "shipped"), back=url_for("itp.view", itp_id=i.id, tab="ship"))
    if tab == "main":
        extra["decisions"] = design_decisions(i, current_user)
        from .order_add import days as oadd_days, may_approve, pending_for

        extra["oadd"] = [(r, may_approve(current_user, r)) for r in pending_for(i)]  # «Добавить в заказ» (25.11.2026)
        extra["oadd_days"] = oadd_days()
    if tab == "main" and qc_in_order(current_user):
        extra["qc"] = order_qc(i)
        extra["qc_links"] = (can(current_user, "otkj"), can(current_user, "pc"), can(current_user, "ndt"))  # «открыть» — только если модуль доступен
    if tab == "risks" and extra["can_risks"]:
        from .workspace import order_risks

        extra["risks"] = order_risks(i)
    if tab in ("progress", "main") and can(current_user, "prg") and i.links:
        from .progress import compute

        extra["prog"] = compute(i, "ru")
    return render_template(
        "itp.html", itp=i, tab=tab, data=data, c=counts(data), steps=_steps(i), team=_team_rows(i), **extra,
        routes=_route_rows(i), fitters=fitters, customers=ITP_CUSTOMERS,
        attachable=[p for p in Project.query.order_by(Project.number).all() if p.products and (
            p.itp_link is None or p.itp_link.itp.empty is not None) and (p.itp_link is None or p.itp_link.itp_id != i.id)]
        if tab == "routes" and current_user.role in (ROLE_MARKETING, ROLE_PM, ROLE_TECHHEAD) else [],
        can_close=can_close(i), can_reopen=can_reopen(i), open_works=open_works(i),
        can_compose=can_manage(i, "edit"), can_fill=can_manage(i, "fill") or can_edit("itp", "fill_qc"),
        can_hand=can_manage(i, "hand"), me=current_user.id, can_design_toggle=can_toggle_design(i),
        unshipped=[p.number for p in i.projects if not (p.shipment is not None and p.shipment.shipped_on)],
        can_brigade=can_edit("orders", "brigade"),  # бригады назначает только руководитель производства
        can_wps=can_edit("itp", "wps_any") or any(
            project_svar(p) is not None and project_svar(p).user_id == current_user.id for p in i.projects),
        is_designer=bool(i.member("design") and i.member("design").user_id == current_user.id),
        is_empty=i.empty is not None, is_not_needed=not_needed(i), can_delete=can_delete(i), order=i.order,
        can_override=can_override_fill(current_user), per_product=pp, cur_p=cur_p, ui_off=order_ui_off(),
        rev=(last_version(i, cur_p).id if last_version(i, cur_p) else 0) if tab == "plan" else 0,
        hist=history(i, cur_p) if tab == "plan" else [],
        can_mode=can_manage(i, "edit") and current_user.role in (ROLE_PM, ROLE_MARKETING),
        can_wps_skip=current_user.role == ROLE_TECHHEAD or (current_user.role == ROLE_PM and can_manage(i, "edit")),
        can_order=can_edit_order(i),
        can_not_needed=(current_user.role in (ROLE_TECHHEAD, ROLE_MARKETING)) if i.empty is not None
        else (current_user.role == ROLE_MARKETING or (current_user.role == ROLE_PM and can_manage(i, "edit"))),
        merge_targets=[x for x in visible(current_user, open_itps()) if x.id != i.id
                       and (current_user.role != ROLE_PM or can_manage(x, "edit"))]
        if i.empty is not None and current_user.role in (ROLE_MARKETING, ROLE_TECHHEAD, ROLE_PM) else [],
        can_progress=can(current_user, "prg"), can_wps_module=can(current_user, "wps"),
        codes=CODES, statuses=STATUSES, proj_fields=PROJ_FIELDS, approvals=APPROVALS, inspectors=INSPECTORS,
        revisions=REVISIONS, general=GENERAL, legend=LEGEND, next_action=_next_action(i))


@bp.post("/itp/<int:itp_id>/data")
@module_required("itp")
def save_data(itp_id):
    """Автосохранение редактора ITP (JSON). Составлять — право itp.edit; выполнение (статусы, инициалы) — itp.fill."""
    i = _get_visible(itp_id)
    compose = can_manage(i, "edit")
    fill = can_manage(i, "fill") or can_edit("itp", "fill_qc")  # ОТК — отметки выполнения пунктов
    if not (compose or fill):
        abort(403)
    raw = request.get_json(silent=True)
    proj = None
    if per_product(i):  # ITP изделия
        proj = next((p for p in i.projects if p.id == request.args.get("p", type=int)), None)
        if proj is None:
            abort(400)
    # защита от одновременной правки (24.11.2026): клиент сообщает, от какой версии он начал; если после неё план
    # сохранил другой человек — отказ с предупреждением, а не тихая перезапись
    cur = last_version(i, proj)
    base = request.headers.get("X-Itp-Rev", type=int)
    if base is not None and cur is not None and cur.id != base and cur.by_id != current_user.id:
        return jsonify(ok=False, conflict=True, by=cur.by.display_name if cur.by else "другой пользователь",
                       at=fmt(cur.at)), 409
    old_state = product_data(proj) if proj is not None else load_data(i)
    try:
        new = sanitize(raw, old_state, compose, fill, current_user.id,
                       current_user.display_name, can_override_fill(current_user))
    except PermissionError:
        abort(403)
    except ValueError as exc:
        return jsonify(ok=False, error=str(exc)), 400
    if proj is not None:
        from .models import ProductItp

        if proj.own_itp is None:
            proj.own_itp = ProductItp()
        proj.own_itp.data, proj.own_itp.updated_by = json.dumps(new, ensure_ascii=False), current_user
        baseline_version(i, proj, old_state)
        v = record_version(i, proj, new, current_user)
        db.session.commit()
        return jsonify(ok=True, saved=fmt(now_utc())[-5:], c=counts(new), rev=v.id)
    baseline_version(i, None, old_state, i.updated_by_id if hasattr(i, "updated_by_id") else None)
    i.data = json.dumps(new, ensure_ascii=False)
    i.updated_by = current_user
    if compose:  # шапка ITP ↔ поля карточки
        i.title = new["proj"].get("equip", i.title or "")[:300]
        i.customer = new["proj"].get("customer", i.customer or "")[:200]
    v = record_version(i, None, new, current_user)
    db.session.commit()
    return jsonify(ok=True, saved=fmt(now_utc())[-5:], c=counts(new), rev=v.id)


@bp.get("/itp/<int:itp_id>/version/<int:vid>")
@module_required("itp")
def version_view(itp_id, vid):
    """Версия ITP (только просмотр): пункты как были + что изменено по сравнению с текущим ITP."""
    from .models import ItpVersion

    i = _get_visible(itp_id)
    v = db.get_or_404(ItpVersion, vid)
    if v.itp_id != i.id:
        abort(404)
    proj = db.session.get(Project, v.project_id) if v.project_id else None
    data = json.loads(v.data or "{}")
    now_d = product_data(proj) if proj is not None else load_data(i)
    return render_template("itp_version.html", itp=i, v=v, proj=proj, data=data, statuses=dict(STATUSES),
                           to_now=diff_data(data, now_d))


@bp.post("/itp/<int:itp_id>/itp-mode")
@module_required("itp")
def itp_mode(itp_id):
    """Руководитель проекта (маркетинг) выбирает: один ITP на заказ или у каждого изделия свой. При переходе
    «по изделиям» ITP заказа становится шаблоном — каждое изделие получает его копию при первом открытии; данные
    изделий не удаляются при возврате к общему ITP."""
    from .models import ItpMode

    i = _get_visible(itp_id)
    if not (can_manage(i, "edit") and current_user.role in (ROLE_PM, ROLE_MARKETING)):
        abort(403)
    on = request.form.get("mode") == "product"
    if i.mode is None:
        i.mode = ItpMode(per_product=on, by=current_user)
    else:
        i.mode.per_product, i.mode.by, i.mode.at = on, current_user, now_utc()
    db.session.commit()
    flash(f"Заказ {i.number}: " + ("у каждого изделия свой ITP (шаблон — ITP заказа)." if on
                                    else "один ITP на весь заказ."), "success")
    return redirect(url_for("itp.view", itp_id=i.id, tab="plan"))


@bp.post("/itp/<int:itp_id>/head")
@module_required("itp")
def save_head(itp_id):
    """Карточка ITP: название, заказчик и вид заказчика (влияет на листы Progress report)."""
    i = _get_visible(itp_id)
    if not can_edit_order(i):
        abort(403)
    kind = request.form.get("cust_kind", i.cust_kind)
    i.title = (request.form.get("title") or "").strip()[:300]
    i.customer = (request.form.get("customer") or "").strip()[:200]
    i.cust_kind = kind if kind in dict(ITP_CUSTOMERS) else i.cust_kind
    raw = (request.form.get("n_products") or "").strip()
    if raw:  # сколько изделий в заказе (04.12.2026): без этого числа заказ сам не закрывается
        if not raw.isdigit() or not 1 <= int(raw) <= 99:
            flash("Число изделий в заказе — целое от 1 до 99.", "danger")
            return redirect(url_for("itp.view", itp_id=i.id))
        if i.expect is None:
            i.expect = OrderExpect(n_products=int(raw), set_by=current_user)
        else:
            i.expect.n_products, i.expect.set_by = int(raw), current_user
    d = load_data(i)
    d["proj"]["equip"], d["proj"]["customer"] = i.title, i.customer
    i.data = json.dumps(d, ensure_ascii=False)
    save_order_fields(i)
    db.session.commit()
    auto_close_orders()  # число изделий могли уменьшить — заказ мог стать завершённым
    flash(f"Заказ {i.number}: сохранено.", "success")
    return redirect(url_for("itp.view", itp_id=i.id))


@bp.post("/itp/<int:itp_id>/hand")
@module_required("itp")
def hand(itp_id):
    """«Чертежи переданы в конструкторский / технологический отдел» (маркетинг, РП)."""
    from .notifications import recipient

    i = _get_visible(itp_id)
    if not can_manage(i, "hand"):
        abort(403)
    to = request.form.get("to")
    if to not in ("design", "tech"):
        abort(400)
    if i.handed_to:
        flash(f"ITP {i.number}: чертежи уже переданы.", "warning")
        return redirect(url_for("itp.view", itp_id=i.id))
    i.handed_to, i.handed_at, i.handed_by = to, now_utc(), current_user
    db.session.commit()
    _chain()
    if to == "design":
        _flash_mail(send_itp_mail(i, "design", recipient("NOTIFY_DESIGN_HEAD"), "itp_design"))
        flash(f"ITP {i.number}: чертежи переданы в конструкторский отдел — руководитель отдела назначит конструктора.",
              "success")
    else:
        mail_tech_stage(i)
        flash(f"ITP {i.number}: чертежи переданы в технологический отдел — главный технолог назначит технолога, "
              "сварочный отдел — инженера по сварке.", "success")
    return redirect(url_for("itp.view", itp_id=i.id))


@bp.post("/itp/<int:itp_id>/design-done")
@module_required("itp")
def design_done(itp_id):
    """Конструктор: «Чертежи проработаны и отданы в технологический отдел»."""
    i = _get_visible(itp_id)
    d = i.member("design")
    if i.handed_to != "design" or d is None or (d.user_id != current_user.id and not can_edit("itp", "team_design")):
        abort(403)
    if i.design_done_at:
        flash(f"ITP {i.number}: чертежи уже отданы в технологический отдел — повторно нажимать не нужно.", "warning")
        return redirect(url_for("itp.view", itp_id=i.id))
    if not i.design_done_at:
        i.design_done_at, i.design_done_by = now_utc(), current_user
        db.session.commit()
        _chain()
        mail_tech_stage(i)
        flash(f"ITP {i.number}: чертежи отданы в технологический отдел. Письма — главному технологу и сварочному "
              "отделу.", "success")
    return redirect(url_for("itp.view", itp_id=i.id))


@bp.post("/itp/<int:itp_id>/team")
@module_required("itp")
def team(itp_id):
    """Назначить конструктора (руководитель КО), технолога (главный технолог) или записать себя инженером по сварке."""
    i = _get_visible(itp_id)
    key = request.form.get("role_key", "")
    if key == "svar":  # прежний путь «инженер по сварке на весь заказ» убран — только на изделие
        flash("Инженер по сварке записывается на изделие: вкладка «Изделия» → «Записать себя на изделие».", "info")
        return redirect(url_for("itp.view", itp_id=i.id, tab="routes"))
    if key not in ROLE_KEYS:
        abort(400)
    title, dept, right = ROLE_KEYS[key]
    m = i.member(key)
    back = url_for("itp.view", itp_id=i.id, tab="team")
    if request.form.get("remove"):
        if m is None:
            return redirect(back)
        if key == "svar":
            if m.user_id != current_user.id and not can_edit("itp", "team_svar_any"):
                abort(403)
        elif not can_edit("itp", right):
            abort(403)
        db.session.delete(m)
        db.session.commit()
        _chain()  # снятый сотрудник — его задача цепочки исчезает (25.11.2026)
        flash(f"ITP {i.number}: {title.lower()} снят(а).", "success")
        return redirect(back)
    if key == "pm" and request.form.get("self") == "1":  # руководитель ТО — сам РП заказа, созданного при загрузке
        if current_user.role != ROLE_TECHHEAD or i.empty is None or m is not None:
            abort(403)
        user = current_user._get_current_object()
    else:
        stage_ok = True if key == "pm" else (i.handed_to == "design" if key == "design" else i.tech_open)
        if not can_edit("itp", right) or not stage_ok:
            abort(403)
        user = db.session.get(User, request.form.get("user_id", type=int) or -1)
        self_head = key == "tech" and user is not None and user.id == current_user.id and user.role == ROLE_TECHHEAD
        if user is None or (user.role != dept and not self_head):
            flash("Выберите сотрудника отдела.", "warning")
            return redirect(back)
    if m is None:
        m = ItpMember(itp=i, role_key=key, user=user, assigned_by=current_user)
        db.session.add(m)
    else:
        m.user, m.assigned_by, m.assigned_at = user, current_user, now_utc()
    try:
        db.session.commit()
    except IntegrityError:  # двое одновременно — второй получает отказ
        db.session.rollback()
        flash(f"ITP {i.number}: роль уже занята.", "warning")
        return redirect(back)
    if key == "pm":  # руководитель проекта заказа — и в команде его изделий
        for p in i.projects:
            _sync_member(p, key, user)
        db.session.commit()
    _chain()  # назначен / переназначен — задача цепочки у него (у прежнего исчезает)
    mail = None
    if key in ("design", "tech", "pm") and _personal(user):
        mail = send_itp_mail(i, f"assigned:{key}:{user.id}", _personal(user), "itp_assigned", role=title.lower(),
                             who=user.display_name)
    _flash_mail(mail)
    flash(f"ITP {i.number}: {title.lower()} — {user.display_name}.", "success")
    return redirect(back)


def _chain():
    """Задачи цепочки заказа — по новому состоянию (app/chain.py, 25.11.2026)."""
    from .chain import safe_sync

    safe_sync()


def _sync_member(project, key, user):
    """Член команды ITP (svar, pm) — и в команде части проекта (ProjectMember), если его там нет."""
    if user is None:
        return
    if not ProjectMember.query.filter_by(project_id=project.id, role_key=key, user_id=user.id).first():
        db.session.add(ProjectMember(project=project, role_key=key, user=user, assigned_by=current_user))


def default_ship_plan(project, itp=None) -> bool:
    """Плановая отгрузка изделия по умолчанию = поставка по договору заказа (если отгрузка ещё не задана; потом её
    можно изменить в «Плановых датах» — например, отправят раньше)."""
    from .models import ProjectPlan

    itp = itp or (project.itp_link.itp if project.itp_link else None)
    o = itp.order if itp is not None else None
    if o is None or not o.contract_date or any(pl.milestone == "ship" for pl in project.plans):
        return False
    db.session.add(ProjectPlan(project=project, milestone="ship", plan_date=o.contract_date))
    return True


LINK_HOW = {"upload": ("автоматически", "по № заказа при загрузке маршрутки"),
            "template": ("автоматически", "при загрузке маршрутки создан шаблон заказа"),
            "bom": ("автоматически", "по № заказа при загрузке BOM"),
            "manual": ("вручную", "«Привязать / сменить заказ»"),
            "merge": ("вручную", "перенос из шаблона заказа"),
            "relink": ("автоматически", "прежний заказ удалён — перепривязка")}


def take_into_tech(itp, user, project=None) -> bool:
    """Исключение (решение владельца 24.11.2026): технолог (или главный технолог) привязал изделие к заказу, где
    маркетинг / РП ещё не нажали «Чертежи переданы…». Заказ считается переданным в технологический отдел (передал —
    этот технолог): его видят технолог, главный технолог, сварочный отдел. Конструктор, выбранный в изделии, становится
    конструктором заказа; не выбран — «без проработки конструктора» (конструкторы заказ не видят), пока маркетинг, РП
    или главный технолог не нажмут «Нужна проработка конструктора».
    То же, если привязал кто-то другой (маркетинг «Привязать вручную»), а маршрутку загрузил технолог — «передал» он."""
    if itp.handed_to:
        return False
    techs = (ROLE_TECH, ROLE_TECHHEAD)
    if user is None or user.role not in techs:
        user = project.launched_by if project is not None else None
        if user is None or user.role not in techs:
            return False
    itp.handed_to, itp.handed_at, itp.handed_by = "tech", now_utc(), user
    if project is not None and itp.member("design") is None:
        designer = next((pr.designer for pr in project.products if pr.designer is not None), None)
        if designer is not None:
            db.session.add(ItpMember(itp=itp, role_key="design", user=designer, assigned_by=user))
    return True


def can_toggle_design(itp) -> bool:
    """Переключить «Нужна проработка конструктора» / «Без проработки конструктора»: маркетинг, свой РП, главный
    технолог — пока конструктор не назначен и не закончил."""
    if itp.closed_at or itp.design_done_at or itp.member("design") is not None or itp.handed_to not in ("tech", "design"):
        return False
    if current_user.role == ROLE_TECHHEAD:
        return True
    return current_user.role in (ROLE_MARKETING, ROLE_PM) and can_manage(itp, "hand")


@bp.post("/itp/<int:itp_id>/design-need")
@module_required("itp")
def design_need(itp_id):
    """«Нужна проработка конструктора» (заказ уходит руководителю КО — он назначит конструктора) или обратно
    «Без проработки конструктора»."""
    from .notifications import recipient

    i = _get_visible(itp_id)
    if not can_toggle_design(i):
        abort(403)
    need = request.form.get("need") == "1"
    if need and i.handed_to == "tech":
        i.handed_to, i.handed_at, i.handed_by = "design", now_utc(), current_user
        db.session.commit()
        _chain()
        _flash_mail(send_itp_mail(i, "design", recipient("NOTIFY_DESIGN_HEAD"), "itp_design"))
        flash(f"Заказ {i.number}: нужна проработка конструктора — руководитель конструкторского отдела назначит "
              "конструктора.", "success")
    elif not need and i.handed_to == "design":
        i.handed_to, i.handed_at, i.handed_by = "tech", now_utc(), current_user
        db.session.commit()
        _chain()
        flash(f"Заказ {i.number}: без проработки конструктора.", "success")
    return redirect(url_for("itp.view", itp_id=i.id))


def link_project(project, itp, user, how="upload", defer_tech=False):
    """Привязать часть проекта к ITP (при загрузке маршрутки). Конструктор ITP — конструктор изделия (если не выбран),
    инженер по сварке ITP — в команду части проекта. Письма — notify_route_loaded.
    defer_tech (25.11.2026): маршрутка «в обход» к заказу с руководителем проекта — заказ не меняется («передан в ТО»,
    «без проработки конструктора») до «Добавить в заказ» (order_add.decide)."""
    from .models import ProductDesigner

    if project.itp_link is not None and project.itp_link.itp_id == itp.id:
        return False
    from .models import ItpLinkInfo

    if project.link_info is None:
        project.link_info = ItpLinkInfo(how=how)
    else:
        project.link_info.how = how
    if project.itp_link is not None:
        project.itp_link.itp, project.itp_link.linked_by, project.itp_link.linked_at = itp, user, now_utc()
    else:
        project.itp_link = ItpLink(itp=itp, linked_by=user)
    if not defer_tech:
        take_into_tech(itp, user, project)
    d = itp.member("design")
    if d is not None:
        for pr in project.products:
            if pr.designer_link is None:
                pr.designer_link = ProductDesigner(user=d.user, set_by=user)
    m = itp.member("pm")  # инженер по сварке, технолог, конструктор — у изделия (решение владельца), не с заказа
    if m is not None:
        _sync_member(project, "pm", m.user)
    db.session.flush()
    default_ship_plan(project, itp)
    return True


@bp.post("/itp/<int:itp_id>/wps/<int:project_id>")
@module_required("itp")
def wps_ready(itp_id, project_id):
    """Инженер по сварке ITP: «Журнал WPS готов» по части проекта — бригада начинает видеть сборки."""
    i = _get_visible(itp_id)
    p = db.get_or_404(Project, project_id)
    if p.itp_link is None or p.itp_link.itp_id != i.id:
        abort(404)
    s = project_svar(p)  # инженер по сварке изделия (или заказа)
    if not ((s is not None and s.user_id == current_user.id) or can_edit("itp", "wps_any")):
        abort(403)
    if request.form.get("undo"):
        if p.wps_ready is not None:
            db.session.delete(p.wps_ready)
            flash(f"{p.number}: отметка «Журнал WPS готов» снята — бригада сборки не видит.", "success")
    elif p.wps_ready is None:
        if not p.wps_files and not (p.wps_journal is not None and p.wps_journal.welds):
            flash(f"{p.number}: журнал WPS пуст — заполните швы или загрузите Excel в «Журнале WPS».", "warning")
            return redirect(request.form.get("next") or url_for("itp.view", itp_id=i.id, tab="routes"))
        p.wps_ready = WpsReady(by=current_user)
        flash(f"{p.number}: журнал WPS готов — бригада видит сборки.", "success")
    db.session.commit()
    nxt = request.form.get("next")
    from .auth import _is_safe_next

    return redirect(nxt if _is_safe_next(nxt) else url_for("itp.view", itp_id=i.id, tab="routes"))


def qc_in_order(user) -> bool:
    """Блок «Контроль качества» в карточке заказа (25.11.2026): руководитель проекта, руководитель производства,
    маркетинг, мастер, конструкторы (25.11.2026; и суперпользователь). ОТК и сварочный отдел работают по меню — у них
    блока нет."""
    from .models import ROLE_DESIGN, ROLE_MARKETING, ROLE_PM, ROLE_TECH, ROLE_TECHHEAD
    from .pc import is_master

    return bool(user.is_super or user.role in (ROLE_PM, ROLE_MARKETING, ROLE_DESIGN, ROLE_TECH, ROLE_TECHHEAD)
                or is_master(user))


def order_qc(i, user=None) -> list:
    """По изделиям заказа: предъявления журнала QSP (проверки по видам) и производственный контроль — работы, которые
    ждут обязательного контроля, и открытые несоответствия. Только просмотр; действия — в модулях."""
    from .models import Component, Nonconformity, OtkEntry, Product
    from .otk import can_plan, check_label
    from .pc import op_status
    from .summary import project_stats

    stats = project_stats()
    out = []
    for p in sorted(i.projects, key=lambda x: x.number):
        done = bool(stats.get(p.id) and stats[p.id].completed)  # завершённое изделие — контроля никто не ждёт
        entries = (OtkEntry.query.join(Component, Component.id == OtkEntry.component_id)
                   .join(Product, Product.id == Component.product_id).filter(Product.project_id == p.id)
                   .order_by(Component.row_order).all())
        rows = []
        for e in entries:
            checks = []
            for c in e.active_checks:
                if c.result is not None:
                    st = (c.result.verdict, "s-d" if c.result.kind == "pass" else "s-l")
                else:
                    st = ("предъявлено", "s-p") if c.presented_at else ("ждёт предъявления", "")
                checks.append((check_label(c), st[0], st[1]))
            rows.append({"e": e, "checks": checks})
        ctrl = [] if done else [o for pr in p.products for c in pr.components for o in c.ops if op_status(o) == "ctrl"]
        ncs = Nonconformity.query.filter_by(project_id=p.id).filter(Nonconformity.closed_at.is_(None)).all()
        # контроль швов NDT (25.11.2026): файл заказчика и сверка с маршрутом — как в модуле NDT
        ndt_f = p.ndt_files[0] if p.ndt_files else None
        from .ndt import may_skip

        ndt = {"file": ndt_f, "skip": None if ndt_f else p.ndt_skip, "problems": 0, "checks": 0, "ok": 0,
               "can_skip": not ndt_f and not done and may_skip(p, user or current_user)}  # «NDT не нужен» — и РП
        if ndt_f is not None:
            from .ndt import check_rows

            needs = [ok for r in check_rows(p, ndt_f) for _, ok, _ in r["need"]]
            ndt.update(problems=needs.count(False), checks=len(needs), ok=needs.count(True))
        from .otk_skip import may_skip as otk_may_skip

        out.append({"p": p, "rows": rows, "ctrl": ctrl, "ncs": ncs, "done": done, "ndt": ndt,
                    "otk_skip": p.otk_skip, "can_otk_skip": not done and otk_may_skip(p, user or current_user),
                    "can_plan": not done and can_plan(user or current_user, p),  # плановая дата проверки ОТК — прямо здесь
                    "n_open": 0 if done else sum(1 for r in rows if any(cls != "s-d" for _, _, cls in r["checks"]))})
    return out


@bp.post("/itp/<int:itp_id>/brigade/<int:project_id>")
@module_required("itp")
def brigade(itp_id, project_id):
    """Бригада части проекта из ITP — только руководитель производства (право orders.brigade, как в «Заказах в работе»)."""
    from .production import FITTER_ROLE

    i = _get_visible(itp_id)
    if not can_edit("orders", "brigade"):
        abort(403)
    p = db.get_or_404(Project, project_id)
    if p.itp_link is None or p.itp_link.itp_id != i.id:
        abort(404)
    add, remove = request.form.get("add", type=int), request.form.get("remove", type=int)
    if add:
        u = User.query.filter_by(id=add, role=FITTER_ROLE).first()
        if u is None:
            flash("Такого слесаря-сборщика нет в списке — выберите человека из выпадающего списка.", "danger")
            return redirect(url_for("itp.view", itp_id=i.id, tab="routes", _anchor=f"rt-{p.id}"))
        if not Assignment.query.filter_by(project_id=p.id, user_id=u.id).first():
            p.assignments.append(Assignment(user=u))
            flash(f"{p.number}: в бригаду — {u.display_name}.", "success")
    if remove:
        a = Assignment.query.filter_by(project_id=p.id, user_id=remove).first()
        if a is not None:
            p.assignments.remove(a)
            flash(f"{p.number}: из бригады убран(а) {a.user.display_name}.", "success")
    db.session.commit()
    return redirect(url_for("itp.view", itp_id=i.id, tab="routes", _anchor=f"rt-{p.id}"))


@bp.post("/itp/<int:itp_id>/close")
@module_required("itp")
def close(itp_id):
    i = _get_visible(itp_id)
    if request.form.get("undo"):
        if not can_reopen(i):
            abort(403)
    elif not can_close(i):
        abort(403)
    from .models import ProjectClosed

    note = f"Заказ {i.number} закрыт кнопкой без отгрузки"
    if request.form.get("undo"):
        i.closed_at = None
        back = [p.number for p in i.projects if p.closed is not None and (p.closed.note or "").startswith(note)]
        for p in i.projects:
            if p.closed is not None and (p.closed.note or "").startswith(note):
                db.session.delete(p.closed)
        db.session.commit()
        flash(f"Заказ {i.number}: снова в работе" + (f"; вернулись в работу: {', '.join(back)}" if back else "") + ".",
              "success")
        return redirect(url_for("itp.view", itp_id=i.id))
    # решение владельца 24.11.2026: в архив — после отгрузки или кнопкой «Закрыть» с сообщением; неотгруженные
    # изделия заказа уходят в «Архив проектов» с пометкой, кто закрыл
    reason = " ".join((request.form.get("reason") or "").split())[:200]
    if not reason:  # экстренная кнопка: причина обязательна, пишется в архив рядом с именем
        flash(f"Заказ {i.number}: укажите причину закрытия кнопкой (записывается в «Архив проектов»).", "danger")
        return redirect(url_for("itp.view", itp_id=i.id))
    left = open_works(i)
    note = f"{note} ({reason})" + (f"; не закрыты работы: {', '.join(left[:12])}" + ("…" if len(left) > 12 else "") if left else "")
    i.closed_at = now_utc()
    unshipped = [p for p in i.projects if not (p.shipment is not None and p.shipment.shipped_on)]
    for p in unshipped:
        if p.closed is None:
            p.closed = ProjectClosed(closed_by=current_user, note=f"{note}: {current_user.display_name}")
    db.session.commit()
    if unshipped:
        flash(f"Заказ {i.number} закрыт кнопкой. Без отметки «Отгружено» в архив ушли: "
              + ", ".join(p.number for p in unshipped) + f" — закрыл(а) {current_user.display_name}. "
              "«Вернуть заказ в работу» вернёт и их.", "warning")
    else:
        flash(f"Заказ {i.number}: закрыт (в архиве) — все изделия отгружены.", "success")
    return redirect(url_for("itp.view", itp_id=i.id))


@bp.post("/itp/<int:itp_id>/mail/<int:mail_id>/retry")
@module_required("itp")
def mail_retry(itp_id, mail_id):
    from . import notifications

    i = _get_visible(itp_id)
    m = db.get_or_404(ItpMail, mail_id)
    if m.itp_id != i.id or m.status == "sent":
        return redirect(url_for("itp.view", itp_id=i.id, tab="mail"))
    m.attempts += 1
    try:
        notifications._send_smtp(m.to_addr, m.subject, m.body)
        m.status, m.error, m.sent_at = "sent", "", now_utc()
        flash("Письмо отправлено.", "success")
    except Exception as exc:  # noqa: BLE001
        m.status, m.error = "error", f"{type(exc).__name__}: {exc}"[:500]
        flash(f"Не отправлено: {m.error}", "danger")
    db.session.commit()
    return redirect(url_for("itp.view", itp_id=i.id, tab="mail"))


# --------------------------------------------------------------- выгрузка в Excel (новый файл по образцу)

def build_order_zip(i, user) -> bytes:
    """Архив заказа одним ZIP (25.11.2026, кнопка «⬇ Выгрузить»): по каждому изделию — «Архив проекта» / «Рабочий
    проект» (Excel «Контроля производства»), маршрутка с плавками, исходный файл NDT, PDF протоколов ОТК; на заказ —
    ITP и Progress report (RU). Что не удалось собрать — в «Состав архива.txt» (архив всё равно отдаётся)."""
    import os
    import zipfile

    from .archive_xlsx import archive_filename, build_archive, build_route_heats
    from .summary import project_stats

    def clean(s):
        return re.sub(r'[\\/:*?"<>|]+', "_", s or "").strip() or "файл"

    stats = project_stats()
    lines, buf = [f"Заказ {i.number} {i.title or ''}".strip(), ""], io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        def put(name, data, what):
            z.writestr(name, data)
            lines.append(f"✓ {name} — {what}")

        def fail(what, exc):
            lines.append(f"✗ {what}: не удалось ({exc.__class__.__name__})")

        for p in sorted(i.projects, key=lambda x: x.number):
            if not sees_project(user, p):
                continue
            folder = clean(p.number.replace("/", "."))
            done = bool(stats.get(p.id) and stats[p.id].completed)
            try:
                put(f"{folder}/{archive_filename(p, done)}", build_archive(p, done),
                    "архив изделия" if done else "рабочий проект (не закончен)")
            except Exception as exc:  # noqa: BLE001 — одна часть не должна ломать весь архив
                fail(f"{p.number}: Excel изделия", exc)
            try:
                put(f"{folder}/Маршрутка с плавками {folder}.xlsx", build_route_heats(p), "маршрутка с номерами плавок")
            except Exception as exc:  # noqa: BLE001
                fail(f"{p.number}: маршрутка с плавками", exc)
            from .production_store import uploads_dir

            for nf in p.ndt_files[:1]:
                path = os.path.join(uploads_dir("ndt"), nf.stored_name)
                if os.path.exists(path):
                    z.write(path, f"{folder}/NDT/{clean(nf.original_name)}")
                    lines.append(f"✓ {folder}/NDT/{clean(nf.original_name)} — файл NDT")
            from .otk import qc_dir

            for qf in getattr(p, "qc_files", []):
                path = os.path.join(qc_dir(), qf.stored_name)
                if os.path.exists(path):
                    name = f"{folder}/Протоколы ОТК/{qf.id}_{clean(qf.original_name)}"
                    z.write(path, name)
                    lines.append(f"✓ {name} — PDF контроля")
        if not not_needed(i):
            try:
                from .xl_itp import build_itp_workbook

                wb = build_itp_workbook(i, load_data(i))
                b = io.BytesIO()
                wb.save(b)
                put(f"ITP_{clean(i.number)}.xlsx", b.getvalue(), "ITP заказа")
            except Exception as exc:  # noqa: BLE001
                fail("ITP", exc)
        if i.links:
            try:
                from .progress import compute
                from .xl_progress import build_progress_workbook

                wb = build_progress_workbook(compute(i, "ru"), "ru")
                b = io.BytesIO()
                wb.save(b)
                put(f"Progress report {clean(i.number)} RU.xlsx", b.getvalue(), "Progress report")
            except Exception as exc:  # noqa: BLE001
                fail("Progress report", exc)
        z.writestr("Состав архива.txt", "\r\n".join(lines) + "\r\n")
    return buf.getvalue()


@bp.get("/itp/<int:itp_id>/archive.zip")
@module_required("itp")
def export_zip(itp_id):
    """«⬇ Выгрузить» — весь заказ одним архивом (всем, у кого есть «Заказы» и кто видит заказ)."""
    i = _get_visible(itp_id)
    name = re.sub(r"[^\w\-]+", "_", f"Заказ_{i.number}_{i.title or ''}").strip("_")[:80]
    return send_file(io.BytesIO(build_order_zip(i, current_user)), as_attachment=True,
                     download_name=f"{name}_{date.today():%Y-%m-%d}.zip", mimetype="application/zip")


@bp.get("/itp/<int:itp_id>/xlsx")
@module_required("itp")
def export_xlsx(itp_id):
    """Новый файл Excel по образцу ITP_template_blank.xlsx: листы «Титул», «ITP», «Q-Docu», «Легенда»."""
    from .xl_itp import build_itp_workbook

    i = _get_visible(itp_id)
    proj = next((p for p in i.projects if p.id == request.args.get("p", type=int)), None) if per_product(i) else None
    wb = build_itp_workbook(i, product_data(proj) if proj is not None else load_data(i))
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    name = re.sub(r"[^\w\-]+", "_", f"ITP_{i.number}_{i.title or ''}").strip("_")[:80]
    return send_file(buf, as_attachment=True, download_name=f"{name}_{date.today():%Y-%m-%d}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
