"""Отделы, права по умолчанию и справочник работ («Услуги и работы», группа 03).

seed_defaults() вызывается при старте приложения и заполняет ТОЛЬКО пустые таблицы — изменения,
сделанные IT, не перезаписываются.
"""
from openpyxl import load_workbook

from .excel_import import ExcelFormatError, _to_text, norm
from .extensions import db
from .timeutil import now_utc
from .models import (ROLE_BLANK, ROLE_DESIGN, ROLE_HR, ROLE_TECHHEAD, ROLE_IT, ROLE_LEAD, ROLE_MARKETING, ROLE_MECH, ROLE_PM, ROLE_QC, ROLE_STORE,
                     ROLE_SUPPLY, ROLE_SVAR, ROLE_TECH, ROLE_WELD, ROLE_LABELS, Department, FieldAccess, ModuleAccess, Operation,
                     OperationDept, Part, PartOrder, PartSheet, Setting)

# Отделы из каркаса (DEPTS); код = User.role
DEFAULT_DEPARTMENTS = [
    (ROLE_TECH, "Технологи"), (ROLE_PM, "Проектное руководство"), (ROLE_LEAD, "Руководство производства"),
    (ROLE_STORE, "Склад"), (ROLE_QC, "ОТК"), (ROLE_BLANK, "Заготовительный участок"),
    (ROLE_WELD, "Слесарно-сборочная группа"), (ROLE_SVAR, "Сварочный отдел"), (ROLE_IT, "IT"),
    (ROLE_DESIGN, "Конструкторский отдел"), (ROLE_SUPPLY, "Снабжение"),
]
# Отделы, появившиеся позже: в существующую базу добавляются один раз (метка в Setting)
LATER_DEPARTMENTS = [(ROLE_DESIGN, "Конструкторский отдел", "dept_design_seeded"),
                     (ROLE_SUPPLY, "Снабжение", "dept_supply_seeded"),
                     (ROLE_MARKETING, "Маркетинг", "dept_marketing_seeded"),
                     (ROLE_HR, "HR", "dept_hr_seeded"),
                     (ROLE_TECHHEAD, "Руководство технологического отдела", "dept_techhead_seeded")]
# Отделы, на которые завязаны действия в программе (заказ, приёмка, контроль, импорт, администрирование,
# выбор конструктора изделия): удалять нельзя
PROTECTED_DEPARTMENTS = {ROLE_TECH, ROLE_STORE, ROLE_QC, ROLE_IT, ROLE_DESIGN, ROLE_SUPPLY}

# Предварительное назначение отделов при первой загрузке справочника — как OPS в каркасе.
# Показывается как «предварительно», пока IT не подтвердит.
PRELIMINARY = {norm("ЛР"): ROLE_BLANK, norm("С"): ROLE_WELD, norm("СБО"): ROLE_WELD, norm("СК"): ROLE_SVAR,
               norm("ОТК(ВК)"): ROLE_QC}

GROUP = "03"  # TOOTMINE — производственные операции


def seed_defaults() -> None:
    from .menu import DEFAULT_ACCESS

    if Department.query.count() == 0:
        for i, (code, name) in enumerate(DEFAULT_DEPARTMENTS):
            db.session.add(Department(code=code, name=name, sort_order=(i + 1) * 10))
    db.session.flush()
    for code, name, key in LATER_DEPARTMENTS:
        if db.session.get(Setting, key) is None:
            if not Department.query.filter_by(code=code).first():
                last = max((d.sort_order or 0 for d in Department.query.all()), default=0)
                db.session.add(Department(code=code, name=name, sort_order=last + 10))
            db.session.add(Setting(key=key, value="1"))
            db.session.flush()
    # Переход на «сначала снабжение»: уже принятые складом детали считаются заказанными — один раз.
    # Непринятые проходят новую цепочку (снабжение -> склад -> ОТК).
    if db.session.get(Setting, "part_orders_seeded2") is None:
        for part in Part.query.filter(~Part.order.has(), Part.received_at.isnot(None)).all():
            part.order = PartOrder(ordered_at=part.received_at, note="принято до введения снабжения")
        db.session.add(Setting(key="part_orders_seeded2", value="1"))
    db.session.flush()
    # «Отправлено на ВК» (мастер, 02.12.2026): у уже заказанных деталей отметка считается поставленной — один раз
    if db.session.get(Setting, "part_dispatch_seeded") is None:
        from .models import PartDispatch

        for part in Part.query.filter(~Part.dispatch.has(), Part.order.has()).all():
            part.dispatch = PartDispatch(sent_at=part.order.ordered_at)
        db.session.add(Setting(key="part_dispatch_seeded", value="1"))
        db.session.flush()
    # «Ведомость отправлена» появилась позже: у уже заказанных деталей ведомость считается отправленной — один раз
    if db.session.get(Setting, "part_sheets_seeded") is None:
        for part in Part.query.filter(~Part.sheet.has(), Part.order.has()).all():
            part.sheet = PartSheet(sent_at=part.order.ordered_at)
        # «Заказано» отмечает только снабжение: у технолога право на колонку — «Видит»
        for fa in FieldAccess.query.filter_by(module="sup", field="ordered", dept_code=ROLE_TECH, mode="edit"):
            fa.mode = "view"
        db.session.add(Setting(key="part_sheets_seeded", value="1"))
    # Права по умолчанию записываются для каждого модуля ОДИН раз (список — в Setting «access_seeded»):
    # новый модуль получает начальные галочки, а снятые IT галочки при перезапуске не возвращаются.
    marker = db.session.get(Setting, "access_seeded")
    if marker is None:  # первая версия: если права уже есть, считаем записанными модули, у которых есть галочки
        have = {a.module for a in ModuleAccess.query.all()}
        marker = Setting(key="access_seeded", value=",".join(sorted(have)))
        db.session.add(marker)
    seeded = set(filter(None, marker.value.split(",")))
    for module, roles in DEFAULT_ACCESS.items():
        if module not in seeded:
            for role in roles:
                db.session.add(ModuleAccess(module=module, dept_code=role))
            seeded.add(module)
    marker.value = ",".join(sorted(seeded))
    # Переход на «несколько отделов у операции»: отдел, назначенный раньше одним полем, переносится в список
    for op in Operation.query.filter(Operation.dept_code.isnot(None)).all():
        if not op.depts:
            op.depts.append(OperationDept(dept_code=op.dept_code))
    db.session.flush()
    _seed_blanks_v1()
    _seed_otkj_rights_v2()
    _seed_blanks_v2()
    _seed_mech_to_hr()
    _seed_roles_v3()
    _seed_ops_v4()
    _seed_lead_plan()
    _seed_mkt_orders()
    _seed_mkt_no_launch()
    _seed_comp_comments()
    _seed_techhead()
    _seed_techhead_pview()
    _seed_techhead_projects()
    _seed_design_otk()
    _seed_pm_present()
    _seed_team_split()
    _seed_pm_launched()
    _seed_metal()
    _seed_master_no_sum()
    _seed_rcard()
    _seed_techhead_card()
    _seed_svar_engineer()
    db.session.commit()


def _grant(module, field, dept, mode="edit"):
    """Право отдела на колонку модуля: добавить или поднять до mode (никогда не понижает)."""
    fa = FieldAccess.query.filter_by(module=module, field=field, dept_code=dept).first()
    if fa is None:
        db.session.add(FieldAccess(module=module, field=field, dept_code=dept, mode=mode))
    elif mode == "edit":
        fa.mode = "edit"


def _module(module, dept):
    if not ModuleAccess.query.filter_by(module=module, dept_code=dept).first():
        db.session.add(ModuleAccess(module=module, dept_code=dept))


def _seed_blanks_v1():
    """Один раз (21.11.2026): ведомости участков заготовительного цеха.
    * мастер заготовительного участка видит «Лазерную резку» и может отмечать её (вносит отметки с бумаги).
    (Назначение работ отделам участков из первой версии отменено — см. _seed_blanks_v2.)"""
    if db.session.get(Setting, "blanks_v1") is not None:
        return
    if db.session.get(Setting, "fields_seeded") is not None:  # в новой базе всё запишут значения по умолчанию
        _module("laser", ROLE_BLANK)
        for key in ("cut", "heat"):
            _grant("laser", key, ROLE_BLANK)
    db.session.add(Setting(key="blanks_v1", value="1"))


def _seed_otkj_rights_v2():
    """Один раз (21.11.2026), решение владельца по журналу ОТК: инспектор по сварке добавляет сборки в журнал,
    ставит плановую дату и может предъявлять; мастер тоже ставит плановую дату. Чтобы инспектор видел таблицу
    изделия с галочкой «в журнал», ему открыта «Сводная» (просмотр колонок таблицы изделия)."""
    if db.session.get(Setting, "otkj_rights_v2") is not None:
        return
    if db.session.get(Setting, "fields_seeded") is not None:  # в новой базе всё запишут значения по умолчанию
        for field in ("include", "plan", "presented"):
            _grant("otkj", field, ROLE_SVAR)
        _grant("otkj", "plan", ROLE_BLANK)
        from .fields import CARD_COLUMNS

        for key, _ in CARD_COLUMNS:
            _grant("sum", key, ROLE_SVAR, "view")
        _module("sum", ROLE_SVAR)
    db.session.add(Setting(key="otkj_rights_v2", value="1"))


def departments():
    """Все строки department по порядку; профили ролей отдела (руководитель первым) — сразу после своего отдела."""
    from .models import role_profiles

    rows = Department.query.order_by(Department.sort_order, Department.name).all()
    roles = role_profiles()  # уже по порядку ролей
    by_code = {d.code: d for d in rows}
    kids = {}
    for code, (parent, is_head, _) in sorted(roles.items(), key=lambda kv: not kv[1][1]):
        if code in by_code:
            kids.setdefault(parent, []).append(by_code[code])
    out = []
    for d in rows:
        if d.code in roles:
            continue
        out.append(d)
        out.extend(kids.get(d.code, []))
    return out + [d for d in rows if d.code in roles and d not in out]  # профиль без отдела — в конце


def org_departments():
    """Отделы без профилей начальников (для выбора «Отдел» у сотрудника, страницы «Отделы»)."""
    from .models import head_parents

    parents = head_parents()
    return [d for d in departments() if d.code not in parents]


# Структура отделов (решение владельца 22.11.2026): прежние названия -> новые (меняются, только если IT не менял)
_ORG_RENAME = {ROLE_WELD: ("Слесарно-сборочная группа", "Производство"),
               ROLE_TECH: ("Технологи", "Технологический отдел"),
               ROLE_LEAD: ("Руководство производства", "Производство — начальник"),
               ROLE_TECHHEAD: ("Руководство технологического отдела", "Технологический отдел — начальник")}
BLANK_HEAD = "blank_head"


def seed_org() -> None:
    """Один раз (22.11.2026): отдел → начальник / сотрудники → подгруппы.
    * «Руководство производства» (lead) — профиль начальника отдела «Производство» (бывш. «Слесарно-сборочная
      группа», weld); «Руководство технологического отдела» (techhead) — начальник «Технологического отдела».
      Коды не меняются — логика программы и права остаются прежними.
    * «Заготовительный участок»: профиль начальника blank_head (закладки и права на колонки — копия отдела), мастер —
      начальник; подгруппы по участкам (лазер, плазма, трубный лазер, пила, ножницы, механика, вальцы, кромкогиб) со
      своей ведомостью; рабочие с личной закладкой ровно одного участка переходят в его подгруппу (личные закладки
      выключаются, записи остаются)."""
    if db.session.get(Setting, "org_v1") is not None:
        return
    from .models import STATION_LIST, DeptHead, Subgroup, SubgroupModule, User, UserModule, UserOrg

    have = {d.code: d for d in Department.query.all()}
    for code, (old, new) in _ORG_RENAME.items():
        if code in have and have[code].name == old:
            have[code].name = new
    for head, parent in ((ROLE_LEAD, ROLE_WELD), (ROLE_TECHHEAD, ROLE_TECH)):
        if head in have and parent in have and db.session.get(DeptHead, head) is None:
            db.session.add(DeptHead(code=head, parent_code=parent))
    if ROLE_BLANK in have and BLANK_HEAD not in have:
        blank = have[ROLE_BLANK]
        db.session.add(Department(code=BLANK_HEAD, name=f"{blank.name} — начальник", sort_order=blank.sort_order))
        db.session.add(DeptHead(code=BLANK_HEAD, parent_code=ROLE_BLANK))
        have_m = {a.module for a in ModuleAccess.query.filter_by(dept_code=BLANK_HEAD)}
        have_f = {(f.module, f.field) for f in FieldAccess.query.filter_by(dept_code=BLANK_HEAD)}
        for a in ModuleAccess.query.filter_by(dept_code=ROLE_BLANK).all():
            if a.module not in have_m:
                db.session.add(ModuleAccess(module=a.module, dept_code=BLANK_HEAD))
        for fa in FieldAccess.query.filter_by(dept_code=ROLE_BLANK).all():
            if (fa.module, fa.field) not in have_f:
                db.session.add(FieldAccess(module=fa.module, field=fa.field, dept_code=BLANK_HEAD, mode=fa.mode))
        db.session.flush()
        stations = [("laser", "Лазерная резка")] + list(STATION_LIST)
        groups = {}
        for i, (sid, title) in enumerate(stations, 1):
            sg = Subgroup(dept_code=ROLE_BLANK, name=title, sort_order=i * 10)
            sg.modules.append(SubgroupModule(module=sid))
            db.session.add(sg)
            groups[sid] = sg
        db.session.flush()
        for u in User.query.filter_by(role=ROLE_BLANK).all():
            org = u.org or UserOrg(user_id=u.id)
            if not u.custom_modules:
                org.is_head = True  # мастер: отдел без «своих закладок»
            else:
                own = {m.module for m in UserModule.query.filter_by(user_id=u.id)}
                if len(own) == 1 and next(iter(own)) in groups:
                    org.subgroup = groups[next(iter(own))]
                    u.profile.custom_modules = False
            u.org = org
    db.session.add(Setting(key="org_v1", value="1"))
    db.session.commit()


# названия подгрупп и отделов по списку владельца (22.11.2026); меняются, только если IT их не правил
_SG_RENAME = {"Лазерная резка": "Лазерная резка листовая", "Трубный лазер": "Лазерная резка трубная",
              "Резка плазменная": "Плазменная резка", "Механическая обработка": "Механика"}
FITTERS_GROUP = "Слесарно-сборочная группа"


def seed_org_v2() -> None:
    """Один раз (22.11.2026): в отделе может быть сколько угодно ролей (IT добавляет), у каждой свои закладки и права;
    «Руководитель» — роль с отметкой. Профили начальников (dept_head) → роли «Руководитель» (dept_role); мастер
    (user_org.is_head) → роль «Руководитель» заготовительного участка (user_role). Названия: «Отдел главного
    сварщика»; подгруппы участков — по списку владельца; в «Производстве» — подгруппа «Слесарно-сборочная группа»,
    в неё — слесари."""
    if db.session.get(Setting, "org_v2") is not None:
        return
    from .models import DeptHead, DeptRole, Subgroup, User, UserOrg, UserRole

    have = {d.code: d for d in Department.query.all()}
    for h in DeptHead.query.all():
        if db.session.get(DeptRole, h.code) is None:
            db.session.add(DeptRole(code=h.code, parent_code=h.parent_code, name="Руководитель", is_head=True))
        if h.code in have and h.parent_code in have and have[h.code].name.endswith(" — начальник"):
            have[h.code].name = f"{have[h.parent_code].name} — руководитель"
    db.session.flush()
    heads = {h.parent_code: h.code for h in DeptHead.query.all()}
    for org in UserOrg.query.filter_by(is_head=True).all():
        u = db.session.get(User, org.user_id)
        if u is not None and u.role in heads and db.session.get(UserRole, u.id) is None:
            db.session.add(UserRole(user_id=u.id, role_code=heads[u.role]))
        org.is_head = False
    for sg in Subgroup.query.filter_by(dept_code=ROLE_BLANK).all():
        sg.name = _SG_RENAME.get(sg.name, sg.name)
    if ROLE_WELD in have and not Subgroup.query.filter_by(dept_code=ROLE_WELD, name=FITTERS_GROUP).first():
        fit = Subgroup(dept_code=ROLE_WELD, name=FITTERS_GROUP, sort_order=10)
        db.session.add(fit)
        db.session.flush()
        for u in User.query.filter_by(role=ROLE_WELD).all():
            org = u.org or UserOrg(user_id=u.id)
            if org.subgroup_id is None:
                org.subgroup = fit
            u.org = org
    db.session.add(Setting(key="org_v2", value="1"))
    db.session.commit()


# ---------------------------------------------------------------- справочник работ

def parse_catalog(stream) -> list:
    """Строки группы 03 из выгрузки «Услуги и работы»: [{code, code_raw, name_en, name_ru, group}]."""
    wb = load_workbook(stream, read_only=True, data_only=True)
    try:
        rows = list(wb.worksheets[0].iter_rows(values_only=True))
    finally:
        wb.close()
    want = {k: norm(v) for k, v in (("code", "Код"), ("en", "Наименование"), ("ru", "Русское название"),
                                     ("group", "Код группы"))}
    for h_idx, row in enumerate(rows[:40]):
        names = [norm(v) for v in row]
        if all(w in names for w in want.values()):
            cols = {k: names.index(w) for k, w in want.items()}
            break
    else:
        raise ExcelFormatError("Не найдена таблица справочника: нужны колонки «Код», «Наименование», "
                               "«Русское название», «Код группы».")
    items, seen = [], set()
    for row in rows[h_idx + 1:]:
        cell = lambda k: _to_text(row[cols[k]]) if cols[k] < len(row) else ""
        if cell("group") != GROUP:  # другие группы и заголовки групп пропускаем
            continue
        raw = cell("code")
        code = norm(raw)
        if not code or code in seen:
            continue
        seen.add(code)
        items.append({"code": code, "code_raw": raw, "name_en": cell("en"), "name_ru": cell("ru"), "group": GROUP})
    if not items:
        raise ExcelFormatError(f"В файле нет строк с «Код группы» = {GROUP} (производственные операции).")
    return items


def import_catalog(items: list) -> dict:
    """Повторяемый импорт: новые коды добавляются, у существующих обновляются названия;
    коды, которых нет в файле, НЕ удаляются, а помечаются неактивными. Отделы, назначенные IT, не трогаются."""
    existing = {o.code: o for o in Operation.query.all()}
    dept_codes = {d.code for d in Department.query.all()}
    added = updated = 0
    for it in items:
        op = existing.get(it["code"])
        if op is None:
            dept = PRELIMINARY.get(it["code"])
            op = Operation(code=it["code"], dept_confirmed=False)
            op.set_depts([dept] if dept in dept_codes else [])
            db.session.add(op)
            added += 1
        else:
            updated += 1
        op.code_raw, op.name_en, op.name_ru, op.group_code = it["code_raw"], it["name_en"], it["name_ru"], it["group"]
        op.active, op.source = True, "file"
    incoming = {it["code"] for it in items}
    deactivated = 0
    for code, op in existing.items():
        if code not in incoming and op.source == "file" and op.active:
            op.active = False
            deactivated += 1
    db.session.commit()
    return {"added": added, "updated": updated, "deactivated": deactivated, "total": len(items)}

# Отделы рабочих участков, созданные 21.11.2026 утром и упразднённые в тот же день (решение владельца: один отдел
# «Заготовительный участок», рабочий различается должностью и личными закладками)
_OLD_STATION_DEPTS = {"plasma": ("plasma", "Оператор плазменной резки"), "tube": ("tube", "Оператор трубного лазера"),
                      "saw": ("saw", "Оператор пилы"), "shear": ("shear", "Оператор ножниц"),
                      "machining": ("mach", "Токарь"), "roll": ("roll", "Вальцовщик"),
                      "edge": ("edge", "Оператор кромкогиба"), ROLE_MECH: ("laser", "Оператор лазерного станка")}
# Кто отмечает работы без своей ведомости и коды ОТК (решение владельца 21.11.2026); назначается, если отдела нет
_EXTRA_DEPTS = {"С": [ROLE_WELD], "СВ": [ROLE_WELD], "СК": [ROLE_WELD], "ПК": [ROLE_STORE], "ПЗ": [ROLE_STORE],
                "ТР": [ROLE_LEAD, ROLE_BLANK], "АО": [ROLE_LEAD, ROLE_BLANK], "ОК": [ROLE_LEAD, ROLE_BLANK],
                "МПД": [ROLE_QC], "УЗК": [ROLE_QC]}


def _seed_blanks_v2():
    """Один раз (21.11.2026, решение владельца):
    * рабочие участков (и оператор лазера) — в отдел «Заготовительный участок» (blank); должность — в профиль;
      лично каждому — только его ведомость («свои закладки»); отделы участков удаляются вместе с их правами;
    * работы участков (ЛР, ПЛА, ПЛР, ТЛ, П, Н, ПТ, Т, Р, Ф, В, КГ) — отделу «Заготовительный участок»;
    * отделы для работ без ведомости (_EXTRA_DEPTS) и неразрушающего контроля ОТК (МПД, УЗК);
    * у всех пользователей без должности — должность по старому названию роли."""
    if db.session.get(Setting, "blanks_v2") is not None:
        return
    from .blanks import STATIONS
    from .models import User, UserModule, UserProfile

    for u in User.query.all():
        prof = u.profile or UserProfile(user_id=u.id)
        if u.role in _OLD_STATION_DEPTS:
            module, position = _OLD_STATION_DEPTS[u.role]
            u.role = ROLE_BLANK
            prof.custom_modules = True
            prof.position = prof.position or position
            if not UserModule.query.filter_by(user_id=u.id, module=module).first():
                db.session.add(UserModule(user_id=u.id, module=module))
        elif not prof.position and u.role in ROLE_LABELS:
            prof.position = ROLE_LABELS[u.role]
        db.session.add(prof)
    old = [d for d in _OLD_STATION_DEPTS if d != ROLE_MECH]
    Department.query.filter(Department.code.in_(old)).delete(synchronize_session=False)
    ModuleAccess.query.filter(ModuleAccess.dept_code.in_(old)).delete(synchronize_session=False)
    FieldAccess.query.filter(FieldAccess.dept_code.in_(old)).delete(synchronize_session=False)
    blank_codes = {"ЛР", *(c for s in STATIONS.values() for c in s["codes"])}
    for op in Operation.query.all():
        if op.code in blank_codes and set(op.dept_codes) <= set(old) | {ROLE_MECH, ROLE_BLANK}:
            op.set_depts([ROLE_BLANK])
        elif op.code in _EXTRA_DEPTS and not op.dept_codes:
            op.set_depts(_EXTRA_DEPTS[op.code])
    db.session.add(Setting(key="blanks_v2", value="1"))


def _seed_mech_to_hr():
    """Один раз (21.11.2026, решение владельца): отдел «Мехобработка» не нужен (лазер — заготовительный участок) —
    удаляется вместе с его правами, если в нём нет сотрудников; работы, назначенные ему, — «Заготовительному участку».
    Новый отдел HR (координатор производства) в существующей базе видит «Сводную» и «Запуск в производство»."""
    if db.session.get(Setting, "mech_to_hr") is not None:
        return
    from .models import User

    if db.session.get(Setting, "fields_seeded") is not None:  # существующая база
        if not User.query.filter_by(role=ROLE_MECH).first():
            Department.query.filter_by(code=ROLE_MECH).delete()
            ModuleAccess.query.filter_by(dept_code=ROLE_MECH).delete()
            FieldAccess.query.filter_by(dept_code=ROLE_MECH).delete()
            for op in Operation.query.all():
                if ROLE_MECH in op.dept_codes:
                    codes = [ROLE_BLANK if c == ROLE_MECH else c for c in op.dept_codes]
                    op.set_depts(list(dict.fromkeys(codes)))  # без повторов, порядок сохраняется
        for module in ("sum", "launch"):
            _module(module, ROLE_HR)
    db.session.add(Setting(key="mech_to_hr", value="1"))


# Закладки отделов по решению владельца 21.11.2026 (минимум для каждой должности). Записываются один раз;
# дальше их меняет IT в «Правах доступа».
_ROLES_V3 = {
    ROLE_TECH: ("sum", "coop", "otkj", "proj"),
    ROLE_PM: ("sum", "parch", "otkj", "coop"),
    ROLE_LEAD: ("orders",),
    ROLE_HR: ("pview",),
    ROLE_STORE: ("acc", "buy", "cust"),
    ROLE_SVAR: ("otkj",),
    ROLE_WELD: ("asm", "extra", "otkj"),
    ROLE_DESIGN: ("otkj",),
    ROLE_SUPPLY: ("sup",),
    ROLE_QC: ("qc", "otkj"),
    ROLE_MARKETING: ("orders", "parch"),
}


def _seed_roles_v3():
    """Один раз (21.11.2026): закладки отделов — по _ROLES_V3 (у мастера blank — без изменений); СК — бригаде
    (сварку выполняет бригада), ПЗ — складу; ВИК отмечает ОТК."""
    if db.session.get(Setting, "roles_v3") is not None:
        return
    if db.session.get(Setting, "fields_seeded") is not None:  # существующая база
        for dept, modules in _ROLES_V3.items():
            ModuleAccess.query.filter_by(dept_code=dept).delete()
            for m in modules:
                db.session.add(ModuleAccess(module=m, dept_code=dept))
        for code, depts in (("СК", [ROLE_WELD]), ("ПЗ", [ROLE_STORE]), ("ВИК", [ROLE_QC])):
            op = Operation.query.filter_by(code=code).first()
            if op is not None:
                op.set_depts(depts)
    db.session.add(Setting(key="roles_v3", value="1"))


def _seed_ops_v4():
    """Один раз (21.11.2026, решение владельца): МРК (если не сразу после ЛР), ИГ, УПК, Г отмечает мастер
    заготовительного участка в «Дополнительных операциях»."""
    if db.session.get(Setting, "ops_v4") is not None:
        return
    for code in ("МРК", "ИГ", "УПК", "Г"):
        op = Operation.query.filter_by(code=code).first()
        if op is not None:
            op.set_depts([ROLE_BLANK])
    db.session.add(Setting(key="ops_v4", value="1"))


def _seed_lead_plan():
    """Один раз (21.11.2026): руководитель производства может ставить плановую дату проверки ОТК (краткий вид проекта)."""
    if db.session.get(Setting, "lead_plan_v1") is not None:
        return
    if db.session.get(Setting, "fields_seeded") is not None:
        _grant("otkj", "plan", ROLE_LEAD)
    db.session.add(Setting(key="lead_plan_v1", value="1"))


def _seed_mkt_orders():
    """Один раз (21.11.2026): маркетинг видит «Заказы в работе» (бригада, срок, комментарий — просмотр) и пишет свой
    комментарий к заказу (note_marketing), его видит руководитель производства."""
    if db.session.get(Setting, "mkt_orders_v1") is not None:
        return
    if db.session.get(Setting, "fields_seeded") is not None:
        _module("orders", ROLE_MARKETING)
        for key in ("brigade", "deadline", "comment"):
            _grant("orders", key, ROLE_MARKETING, "view")
    db.session.add(Setting(key="mkt_orders_v1", value="1"))


def _seed_mkt_no_launch():
    """Один раз (21.11.2026): маркетингу «Запуск в производство» (заготовительный участок) не нужен."""
    if db.session.get(Setting, "mkt_no_launch_v1") is not None:
        return
    ModuleAccess.query.filter_by(module="launch", dept_code=ROLE_MARKETING).delete()
    FieldAccess.query.filter_by(module="launch", dept_code=ROLE_MARKETING).delete()
    db.session.add(Setting(key="mkt_no_launch_v1", value="1"))


def _seed_comp_comments():
    """Один раз (21.11.2026): комментарии к позиции изделия — технолог, РП, мастер пишут; остальные с «Сводной» видят."""
    if db.session.get(Setting, "comp_comments_v1") is not None:
        return
    if db.session.get(Setting, "fields_seeded") is not None:
        for dept in (ROLE_TECH, ROLE_PM, ROLE_BLANK):
            _grant("sum", "comments", dept)
    db.session.add(Setting(key="comp_comments_v1", value="1"))


def _seed_techhead():
    """Один раз (21.11.2026): главный технолог — отдел «Руководство технологического отдела»: «Заказы в работе»
    (просмотр), «Архив проектов», в журнале ОТК — плановая дата и добавление позиций. user24_tech_head переводится в
    этот отдел (личные закладки снимаются), временное право технологов на просмотр «Заказов» убирается."""
    if db.session.get(Setting, "techhead_v1") is not None:
        return
    from .models import User, UserModule

    if db.session.get(Setting, "fields_seeded") is not None:
        for m in ("orders", "parch"):
            _module(m, ROLE_TECHHEAD)
        for key in ("brigade", "deadline", "comment", "note_marketing"):
            _grant("orders", key, ROLE_TECHHEAD, "view")
            FieldAccess.query.filter_by(module="orders", field=key, dept_code=ROLE_TECH).delete()
        for key in ("plan", "include"):
            _grant("otkj", key, ROLE_TECHHEAD)
    u = User.query.filter_by(username="user24_tech_head").first()
    if u is not None:
        u.role = ROLE_TECHHEAD
        UserModule.query.filter_by(user_id=u.id).delete()
        if u.profile:
            u.profile.custom_modules = False
    db.session.add(Setting(key="techhead_v1", value="1"))


def _seed_techhead_pview():
    """Один раз (21.11.2026): главному технологу — «Производство: обзор»."""
    if db.session.get(Setting, "techhead_pview_v1") is not None:
        return
    if db.session.get(Setting, "fields_seeded") is not None:
        _module("pview", ROLE_TECHHEAD)
    db.session.add(Setting(key="techhead_pview_v1", value="1"))


def _seed_techhead_projects():
    """Один раз (21.11.2026): главному технологу — «Загрузка проекта», «Сводная по проектам», «Детали ВК»
    (в меню свёрнуты в «Проекты»)."""
    if db.session.get(Setting, "techhead_projects_v1") is not None:
        return
    if db.session.get(Setting, "fields_seeded") is not None:
        for m in ("proj", "sum", "coop"):
            _module(m, ROLE_TECHHEAD)
    db.session.add(Setting(key="techhead_projects_v1", value="1"))

def _seed_design_otk():
    """Один раз (21.11.2026): конструктор в журнале ОТК ставит плановую дату и добавляет позиции на проверку."""
    if db.session.get(Setting, "design_otk_v1") is not None:
        return
    if db.session.get(Setting, "fields_seeded") is not None:
        for key in ("plan", "include"):
            _grant("otkj", key, ROLE_DESIGN)
    db.session.add(Setting(key="design_otk_v1", value="1"))

def _seed_pm_present():
    """Один раз (22.11.2026): руководитель проекта тоже предъявляет позиции ОТК в журнале."""
    if db.session.get(Setting, "pm_present_v1") is not None:
        return
    if db.session.get(Setting, "fields_seeded") is not None:
        _grant("otkj", "presented", ROLE_PM)
    db.session.add(Setting(key="pm_present_v1", value="1"))

def _seed_team_split():
    """Один раз (22.11.2026): общее право «Команда проекта — назначать» (team_edit) разделено на «назначать
    руководителя проекта» (team_pm — маркетинг) и «назначать инженера по сварке» (team_svar — маркетинг и главный
    технолог); новые права записывает seed_field_access, здесь — убрать старое."""
    if db.session.get(Setting, "team_split_v1") is not None:
        return
    FieldAccess.query.filter_by(module="pcard", field="team_edit").delete()
    db.session.add(Setting(key="team_split_v1", value="1"))

def _seed_pm_launched():
    """Один раз (22.11.2026): руководителю проекта — закладка «Проекты в производстве» (команда проекта)."""
    if db.session.get(Setting, "pm_launched_v1") is not None:
        return
    if db.session.get(Setting, "fields_seeded") is not None:
        _module("plaunch", ROLE_PM)
    db.session.add(Setting(key="pm_launched_v1", value="1"))

def _seed_metal():
    """Один раз (22.11.2026): мастеру — закладка «Металл в производстве»."""
    if db.session.get(Setting, "metal_v1") is not None:
        return
    if db.session.get(Setting, "fields_seeded") is not None:
        _module("metal", ROLE_BLANK)
    db.session.add(Setting(key="metal_v1", value="1"))

def _seed_master_no_sum():
    """Один раз (22.11.2026): у мастера (отдел заготовительного участка) нет «Сводной по проектам» — меню:
    Заготовительный участок, Кооперация, ОТК. Вернуть — IT в «Правах доступа»."""
    if db.session.get(Setting, "master_no_sum_v1") is not None:
        return
    ModuleAccess.query.filter_by(module="sum", dept_code=ROLE_BLANK).delete()
    db.session.add(Setting(key="master_no_sum_v1", value="1"))

def _seed_rcard():
    """Один раз (22.11.2026): слесарям — закладка «Маршрутная карта»."""
    if db.session.get(Setting, "rcard_v1") is not None:
        return
    if db.session.get(Setting, "fields_seeded") is not None:
        _module("rcard", ROLE_WELD)
    db.session.add(Setting(key="rcard_v1", value="1"))


def _seed_techhead_card():
    """Один раз (22.11.2026): главному технологу — права технологов на колонки таблицы состава (sum.*) и
    «Ведомость отправлена» (coop.sheet): в своих проектах он работает как технолог (таблица была пустой)."""
    if db.session.get(Setting, "techhead_card_v1") is not None:
        return
    for a in FieldAccess.query.filter_by(dept_code=ROLE_TECH).filter(FieldAccess.module.in_(["sum", "coop"])).all():
        if not FieldAccess.query.filter_by(module=a.module, field=a.field, dept_code=ROLE_TECHHEAD).first():
            db.session.add(FieldAccess(module=a.module, field=a.field, dept_code=ROLE_TECHHEAD, mode=a.mode))
    db.session.add(Setting(key="techhead_card_v1", value="1"))



def _seed_svar_engineer():
    """Один раз (22.11.2026), решение владельца: должность «Инспектор по сварке» → «Инженер по сварке»
    (ФИО и должность меняются, только если там стоит прежнее название)."""
    from .models import User, UserProfile

    if db.session.get(Setting, "svar_engineer_v1") is not None:
        return
    for u in User.query.filter_by(full_name="Инспектор по сварке").all():
        u.full_name = "Инженер по сварке"
    for pr in UserProfile.query.filter_by(position="Инспектор по сварке").all():
        pr.position = "Инженер по сварке"
    db.session.add(Setting(key="svar_engineer_v1", value="1"))


def seed_load_it() -> None:
    """Один раз (22.11.2026): IT — замена координатора в «Нормах и загрузке» (модуль и право менять нормы и мощность),
    если модуль уже был записан без IT."""
    if db.session.get(Setting, "load_it_v1") is not None:
        return
    if not ModuleAccess.query.filter_by(module="load", dept_code=ROLE_IT).first():
        db.session.add(ModuleAccess(module="load", dept_code=ROLE_IT))
    for field in ("norms", "capacity"):
        _grant("load", field, ROLE_IT)
    db.session.add(Setting(key="load_it_v1", value="1"))
    db.session.commit()

def seed_load_v2() -> None:
    """Один раз (22.11.2026): «Нормы и загрузка» — руководителю заготовительного участка (нормы участка и параметры
    резки) и руководителю сварочного отдела (нормы сварки), если эти роли есть."""
    if db.session.get(Setting, "load_v2") is not None:
        return
    from .models import head_codes

    heads = head_codes()
    for dept, field in ((ROLE_BLANK, "norms_blank"), (ROLE_SVAR, "norms_weld")):
        code = heads.get(dept)
        if code is None:
            continue
        if not ModuleAccess.query.filter_by(module="load", dept_code=code).first():
            db.session.add(ModuleAccess(module="load", dept_code=code))
        _grant("load", field, code)
    db.session.add(Setting(key="load_v2", value="1"))
    db.session.commit()

def seed_lead_no_load() -> None:
    """Один раз (22.11.2026, решение владельца): у руководителя производства «Нормы и загрузка» скрыты (модуль можно
    включить в «Правах доступа»; блок «Нормы сборки» — в «Шаблонах модулей»)."""
    if db.session.get(Setting, "lead_no_load_v1") is not None:
        return
    ModuleAccess.query.filter_by(module="load", dept_code=ROLE_LEAD).delete()
    db.session.add(Setting(key="lead_no_load_v1", value="1"))
    db.session.commit()

def seed_charts_pm() -> None:
    """Один раз (22.11.2026): модуль «Диаграммы» — руководителю проекта (если права уже были записаны без него)."""
    from .models import ROLE_PM

    if db.session.get(Setting, "charts_pm_v1") is not None:
        return
    if not ModuleAccess.query.filter_by(module="charts", dept_code=ROLE_PM).first():
        db.session.add(ModuleAccess(module="charts", dept_code=ROLE_PM))
    db.session.add(Setting(key="charts_pm_v1", value="1"))
    db.session.commit()


def seed_ws_pm() -> None:
    """Один раз (22.11.2026): «Рабочее пространство» (главная, контакты, документы, расчёты) — руководителю проекта."""
    from .models import ROLE_PM

    if db.session.get(Setting, "ws_pm_v1") is not None:
        return
    for m in ("ws", "wscont", "wsdocs", "wscalc"):
        if not ModuleAccess.query.filter_by(module=m, dept_code=ROLE_PM).first():
            db.session.add(ModuleAccess(module=m, dept_code=ROLE_PM))
    db.session.add(Setting(key="ws_pm_v1", value="1"))
    db.session.commit()


def seed_risk_pm() -> None:
    """Один раз (22.11.2026): модуль «Риски» — руководителю проекта."""
    from .models import ROLE_PM

    if db.session.get(Setting, "risk_pm_v2") is not None:
        return
    for m in ("wsrisk", "wscust"):  # v2: + «Заказчики»
        if not ModuleAccess.query.filter_by(module=m, dept_code=ROLE_PM).first():
            db.session.add(ModuleAccess(module=m, dept_code=ROLE_PM))
    db.session.add(Setting(key="risk_pm_v2", value="1"))
    db.session.commit()


def seed_itp_v1() -> None:
    """Один раз (23.11.2026, ITP): роль «Руководитель» конструкторского отдела (design_head: закладки и права на колонки —
    копия отдела + назначение конструктора в ITP); подгруппа «Логистика деталей» заготовительного участка с закладкой
    «Логистика деталей» (логист выполняет задания мастера)."""
    if db.session.get(Setting, "itp_v1") is not None:
        return
    from .models import DeptRole, Subgroup, SubgroupModule

    have = {d.code: d for d in Department.query.all()}
    if ROLE_DESIGN in have and db.session.get(DeptRole, "design_head") is None:
        dept = have[ROLE_DESIGN]
        if "design_head" not in have:
            db.session.add(Department(code="design_head", name=f"{dept.name} — руководитель", sort_order=dept.sort_order))
        db.session.add(DeptRole(code="design_head", parent_code=ROLE_DESIGN, name="Руководитель", is_head=True))
        have_m = {a.module for a in ModuleAccess.query.filter_by(dept_code="design_head")}
        have_f = {(f.module, f.field) for f in FieldAccess.query.filter_by(dept_code="design_head")}
        for a in ModuleAccess.query.filter_by(dept_code=ROLE_DESIGN).all():
            if a.module not in have_m:
                db.session.add(ModuleAccess(module=a.module, dept_code="design_head"))
        for fa in FieldAccess.query.filter_by(dept_code=ROLE_DESIGN).all():
            if (fa.module, fa.field) not in have_f:
                db.session.add(FieldAccess(module=fa.module, field=fa.field, dept_code="design_head", mode=fa.mode))
    if ROLE_BLANK in have and not Subgroup.query.filter_by(dept_code=ROLE_BLANK, name="Логистика деталей").first():
        last = max((s.sort_order for s in Subgroup.query.filter_by(dept_code=ROLE_BLANK)), default=0)
        sg = Subgroup(dept_code=ROLE_BLANK, name="Логистика деталей", sort_order=last + 10)
        sg.modules.append(SubgroupModule(module="logist"))
        db.session.add(sg)
    db.session.add(Setting(key="itp_v1", value="1"))
    db.session.commit()


def seed_release_v1() -> None:
    """Один раз (23.11.2026): «Чертежи выданы в производство» — новая кнопка технолога; части проектов, загруженные
    раньше, считаются выданными (мастер и руководитель производства видят их как прежде)."""
    if db.session.get(Setting, "release_v1") is not None:
        return
    from .models import Project, ProjectRelease

    for p in Project.query.all():
        if p.release is None:
            p.release = ProjectRelease(at=p.created_at)
    db.session.add(Setting(key="release_v1", value="1"))
    db.session.commit()


def seed_hand_tech_v1() -> None:
    """Один раз (24.11.2026, решение владельца): заказы, к которым привязаны изделия технолога (привязал технолог или
    маршрутку загрузил технолог), хотя «Чертежи переданы…» никто не нажимал, — считаются переданными в
    технологический отдел (itp.take_into_tech). Ключ v2: первая версия не учитывала привязку маркетингом."""
    if db.session.get(Setting, "hand_tech_v2") is not None:
        return
    from .itp import take_into_tech
    from .models import Itp

    for i in Itp.query.filter(Itp.handed_to.in_(("", None))).all():
        for lk in i.links:
            if take_into_tech(i, lk.linked_by, lk.project):
                break
    db.session.add(Setting(key="hand_tech_v2", value="1"))
    db.session.commit()


def seed_bom_tech_v1() -> None:
    """Один раз (24.11.2026, решение владельца): технолог и главный технолог тоже загружают BOM (право bom.upload);
    BOM технолога видят выше по цепочке после «Показать»."""
    if db.session.get(Setting, "bom_tech_v1") is not None:
        return
    from .models import ROLE_TECH

    for dept in (ROLE_TECH, ROLE_TECHHEAD):
        if not FieldAccess.query.filter_by(module="bom", field="upload", dept_code=dept).first():
            db.session.add(FieldAccess(module="bom", field="upload", dept_code=dept, mode="edit"))
    from .models import ModuleAccess

    if not ModuleAccess.query.filter_by(module="bom", dept_code=ROLE_MARKETING).first():  # маркетинг — показанные BOM
        db.session.add(ModuleAccess(module="bom", dept_code=ROLE_MARKETING))
    db.session.add(Setting(key="bom_tech_v1", value="1"))
    db.session.commit()


def seed_extra_depts_v1() -> None:
    """Один раз (24.11.2026, прогон 4 заказов): «Дополнительные операции» и право отмечать — руководителю производства
    (ТР, АО, ОК, ИП, ИС по справочнику) и снабжению (ВК(…) без детали ВК). Иначе эти работы некому закрыть."""
    if db.session.get(Setting, "extra_depts_v1") is not None:
        return
    from .models import ModuleAccess

    for dept in (ROLE_LEAD, ROLE_SUPPLY):
        if not ModuleAccess.query.filter_by(module="extra", dept_code=dept).first():
            db.session.add(ModuleAccess(module="extra", dept_code=dept))
        if not FieldAccess.query.filter_by(module="extra", field="done", dept_code=dept).first():
            db.session.add(FieldAccess(module="extra", field="done", dept_code=dept, mode="edit"))
    db.session.add(Setting(key="extra_depts_v1", value="1"))
    db.session.commit()


def seed_otk_close_v1() -> None:
    """Один раз (24.11.2026): позиции журнала ОТК, уже получившие «Проверка пройдена», — их работы ОТК (ДСЦ, МПД…)
    выполнены (otk.close_otk_ops; новые заключения закрывают работы сами)."""
    if db.session.get(Setting, "otk_close_v1") is not None:
        return
    from .models import OtkEntry
    from .otk import close_otk_ops

    for e in OtkEntry.query.filter(OtkEntry.qc_at.isnot(None)).all():
        if e.verdict_kind == "pass":
            close_otk_ops(e)
    db.session.add(Setting(key="otk_close_v1", value="1"))
    db.session.commit()


def seed_itp_brigade_v2() -> None:
    """Один раз (23.11.2026, решение владельца): бригады назначает только руководитель производства — право
    itp.brigade (РП) убрано."""
    if db.session.get(Setting, "itp_brigade_v2") is not None:
        return
    FieldAccess.query.filter_by(module="itp", field="brigade").delete()
    db.session.add(Setting(key="itp_brigade_v2", value="1"))
    db.session.commit()


def seed_itp_qc_v1() -> None:
    """Один раз (23.11.2026): ОТК — модуль «Заказы» (пункты ITP, отметки выполнения; право itp.fill_qc)."""
    if db.session.get(Setting, "itp_qc_v1") is not None:
        return
    _module("itp", ROLE_QC)
    db.session.add(Setting(key="itp_qc_v1", value="1"))
    db.session.commit()



def seed_dept_kanban_v1() -> None:
    """Один раз (24.11.2026): «Канбан отдела» — главный технолог, руководитель производства, снабжение, руководители
    конструкторского и сварочного отделов, мастер."""
    if db.session.get(Setting, "dept_kanban_v1") is not None:
        return
    from .models import ROLE_LEAD, ROLE_SUPPLY, ROLE_TECHHEAD

    for code in (ROLE_TECHHEAD, ROLE_LEAD, ROLE_SUPPLY, "design_head", "svar_head", "blank_head"):
        _module("dkb", code)
    db.session.add(Setting(key="dept_kanban_v1", value="1"))
    db.session.commit()



def seed_svar_to_products_v1() -> None:
    """Один раз (24.11.2026): инженер по сварке, записанный по-старому на весь заказ, переносится на изделия заказа,
    где своего инженера ещё нет; запись на заказе удаляется (прежний путь убран)."""
    if db.session.get(Setting, "svar_to_products_v1") is not None:
        return
    from .models import ItpMember, ProjectMember

    for m in ItpMember.query.filter_by(role_key="svar").all():
        for p in m.itp.projects:
            if ProjectMember.query.filter_by(project_id=p.id, role_key="svar").first() is None:
                db.session.add(ProjectMember(project=p, role_key="svar", user=m.user, assigned_by=m.assigned_by))
        db.session.delete(m)
    db.session.add(Setting(key="svar_to_products_v1", value="1"))
    db.session.commit()
