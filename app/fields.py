"""Шаблоны модулей: какие колонки есть в модуле и какой отдел их видит / изменяет.

* Встроенные колонки (BUILTIN) — то, что программа умеет сама: бригада, срок, «Сделано», «Принято»…
* Свои колонки IT (CustomField) — добавляются на странице «Шаблоны модулей», значения в CustomValue.
* Права (FieldAccess): edit — изменяет, view — видит, нет записи — колонки не видно.
  Проверяются на сервере в каждом обработчике (can_edit), шаблоны страниц только показывают.
* DEFAULT_ACCESS — начальные права встроенных колонок (как было прописано в коде по должностям);
  записываются один раз (Setting «fields_seeded»), дальше ими управляет IT.
"""
from datetime import datetime
from functools import wraps

from flask import abort, has_request_context, request
from flask_login import current_user, login_required

from .extensions import db
from .models import (ROLE_BLANK, ROLE_DESIGN, ROLE_HR, ROLE_IT, ROLE_LEAD, ROLE_MARKETING, ROLE_MECH, ROLE_PM, ROLE_QC, ROLE_STORE,
                     ROLE_SUPPLY, ROLE_SVAR, ROLE_TECH, ROLE_WELD, STATION_LIST, ROLE_TECHHEAD, OtkEntry, Component,
                     ComponentOperation, CustomField, CustomValue, FieldAccess, Part, Project, Setting)

# Таблица изделия в карточке проекта (Сводная → проект → часть): колонки как в «Маршруте по компонентам»
CARD_COLUMNS = [
    ("nr", "№ компонента"), ("code", "№ чертежа"), ("name", "Наименование"), ("material", "Материал"),
    ("blank", "Заготовка"), ("qty", "Кол-во"), ("weight", "Вес"), ("ops", "Операции (работы)"),
    ("mat_note", "Примечание тех."), ("note", "Примечание"), ("serials", "Серийные номера"), ("cert", "Сертификат"),
    ("ctype", "Тип"),
]
# Только просмотр: № компонента и № чертежа — ключ позиции (по ним склеиваются повторные загрузки),
# операции отмечаются в своих модулях (Сборка, ведомости участков, «Дополнительные операции» — не сделан)
CARD_READONLY = {"nr", "code", "ops"}
CARD_NUMBERS = {"qty", "weight"}
CARD_MASTER = {"note", "serials", "cert"}  # по умолчанию заполняет мастер заготовительного участка

# Модули, у которых есть шаблон: название, что такое «строка» модуля, встроенные колонки
TEMPLATE_MODULES = {
    "sum": {"t": "Сводная по изделиям — таблица изделия", "row": "позиция изделия", "entity": Component,
            "builtin": CARD_COLUMNS + [("comments", "Комментарии к позиции (💬)")], "readonly": CARD_READONLY},
    "laser": {"t": "Лазерная резка", "row": "деталь с операцией ЛР", "entity": ComponentOperation,
              "builtin": [("cut", "Вырезано (сколько штук)"), ("heat", "Номер плавки")]},
    "lparts": {"t": "Лазер: детали (DXF)", "row": "деталь с операцией ЛР", "entity": ComponentOperation,
               "builtin": [("upload", "Загружать DXF (смотреть и скачивать для станка может каждый, кому открыт модуль)")]},
    "orders": {"t": "Изделия в работе", "row": "часть проекта", "entity": Project,
               "builtin": [("brigade", "Бригада"), ("deadline", "Срок изготовления"),
                           ("comment", "Комментарий руководителя производства"),
                           ("note_marketing", "Комментарий маркетинга")]},
    "plan": {"t": "Плановые даты", "row": "часть проекта", "entity": Project,
             "builtin": [("dates", "Плановые даты этапов"), ("lead", "Оценка производства (руководитель производства)")]},
    "ship": {"t": "Отгрузка", "row": "часть проекта", "entity": Project,
             "builtin": [("packed", "Упаковано"), ("shipped", "Отгружено (дата, № документа)")]},
    "load": {"t": "Нормы и загрузка", "row": "код работы / участок", "entity": Project,
             "builtin": [("norms", "Все нормы и параметры расчёта"), ("norms_blank", "Нормы заготовительного участка и параметры резки"),
                         ("norms_weld", "Нормы сварки (СК, СВ)"), ("norms_asm", "Нормы сборки (СБО, С)"),
                         ("capacity", "Мощность участков (людей, часов в смене)")]},
    "asm": {"t": "Сборка", "row": "сборка (операция СБО)", "entity": ComponentOperation,
            "builtin": [("done", "Сделано")]},
    "sup": {"t": "Заказ деталей ВК (снабжение)", "row": "деталь кооперации", "entity": Part,
            "builtin": [("ordered", "Заказано (действует везде: Заказ деталей ВК, Перечень деталей ВК, карточка проекта)")]},
    "acc": {"t": "Приёмка ВК по количеству (склад)", "row": "деталь кооперации", "entity": Part,
            "builtin": [("received", "Принято (действует везде: Приёмка ВК по количеству, Перечень деталей ВК, карточка проекта)")]},
    "qc": {"t": "Контроль качества ВК (ОТК)", "row": "деталь кооперации", "entity": Part,
           "builtin": [("inspected", "Контроль пройден (действует везде: Контроль качества ВК, Перечень деталей ВК, "
                                     "карточка проекта)")]},
    "iss": {"t": "Отправка и выдача ВК", "row": "деталь кооперации, прошедшая ОТК", "entity": Part,
            "builtin": [("issued", "Отданы в бригаду (действует везде: Отправка и выдача ВК, карточка проекта)")]},
    "otkj": {"t": "Журнал предъявления ОТК (QSP 08.02.F4)", "row": "позиция в журнале", "entity": OtkEntry,
             "builtin": [("include", "Включить сборку в журнал (галочка в таблице изделия на странице проекта)"),
                         ("plan", "Плановая дата проверки ОТК"), ("presented", "Предъявил (ФИО, дата, время)"),
                         ("qty", "Количество"), ("verdict", "Заключение ОТК"),
                         ("designer", "Решение конструктора"), ("tech", "Решение технолога")]},
    "coop": {"t": "Перечень деталей ВК (ведомость в снабжение)", "row": "деталь кооперации", "entity": Part,
             "builtin": [("sheet", "Ведомость отправлена в снабжение (ставится на всю часть проекта)")]},
    "launch": {"t": "Запуск в производство", "row": "часть проекта", "entity": Project,
               "builtin": [("go", "Отправить в производство (после этого часть проекта видят рабочие участков)")]},
    # ведомости участков заготовительного цеха (app/blanks.py): «Сделано» и «Номер плавки», как в лазерной резке
    **{sid: {"t": f"Ведомость: {t}", "row": "деталь с работой участка", "entity": ComponentOperation,
             "builtin": [("cut", "Сделано (сколько штук), кнопка «В архив»"), ("heat", "Номер плавки")]}
       for sid, t in STATION_LIST},
    "buy": {"t": "Приёмка покупных (ПК)", "row": "позиция с работой ПК", "entity": ComponentOperation,
            "builtin": [("done", "Получено на склад")]},
    "cust": {"t": "Приёмка ПЗ (поставка заказчика)", "row": "позиция с работой ПЗ", "entity": ComponentOperation,
             "builtin": [("done", "Получено на склад")]},
    "ndt": {"t": "NDT — контроль швов", "row": "часть проекта", "entity": Project,
            "builtin": [("upload", "Загрузка NDT (загрузить / загрузить заново)")]},
    "extra": {"t": "Дополнительные операции", "row": "работа без своей ведомости (С, СВ, СК, ПК, ТР, АО, ОК…)",
              "entity": ComponentOperation,
              "builtin": [("done", "Выполнено (отмечает отдел, указанный у работы в «Операциях и отделах»)")]},
    # блоки страницы проекта: кому их показывать — «Видит» / «—» (своих колонок здесь нет: blocks=True)
    "pcard": {"t": "Страница проекта — блоки", "row": "часть проекта", "entity": Project, "blocks": True,
              "builtin": [("b_otk", "Проверка ОТК (плановые даты, добавить на проверку)"),
                          ("b_mat", "Материалы (итоги по материалам)"),
                          ("b_vk", "Детали внешней кооперации (краткий вид)"),
                          ("b_team", "Команда проекта (краткий вид)"),
                          ("b_notes", "Комментарии к заказу (краткий вид)"),
                          ("team_pm", "Команда проекта — назначать руководителя проекта"),
                          ("team_svar", "Команда проекта — назначать инженера по сварке"),
                          ("team_self_pm", "Команда проекта — назначить себя руководителем проекта")],
              "readonly": {"b_otk", "b_mat", "b_vk", "b_team", "b_notes"}},
    # ITP и связанные модули (23.11.2026)
    "itp": {"t": "ITP — Inspection and Test Plan (план контроля и испытаний)", "row": "ITP (заказ)", "entity": Project, "blocks": True,
            "builtin": [("edit", "Создавать ITP и составлять требования (пункты, шапка, согласование)"),
                        ("fill", "Выполнение: статус, дата, № отчёта, инициалы, Q-Docu"),
                        ("fill_qc", "ОТК: отметки выполнения пунктов ITP (закрепляются за тем, кто внёс)"),
                        ("hand", "Кнопка «Чертежи переданы в конструкторский / технологический отдел»"),
                        ("team_pm", "Назначать руководителя проекта на ITP (маркетинг)"),
                        ("team_design", "Назначать конструктора (руководитель конструкторского отдела)"),
                        ("team_tech", "Назначать технолога (главный технолог)"),
                        ("team_svar", "Записать себя инженером по сварке"),
                        ("team_svar_any", "Снимать любого инженера по сварке (руководитель сварочного отдела)"),
                        ("wps_any", "«Журнал WPS готов» за инженера по сварке"),
                        ("close", "Кнопка «Закрыть заказ» (экстренный случай — в обычной работе заказ уходит в архив сам)"),
                        ("reopen", "Кнопка «Вернуть заказ в работу»")]},
    "bom": {"t": "Загрузка проекта BOM", "row": "часть проекта", "entity": Project, "blocks": True,
            "builtin": [("upload", "Загружать BOM и «Отправить в технологический отдел» (конструктор, РП)"),
                        ("tech", "Назначать технолога BOM (главный технолог)"),
                        ("ops", "Проставлять работы позициям BOM (технолог)")]},
    "prg": {"t": "Progress report", "row": "ITP (заказ)", "entity": Project, "blocks": True,
            "builtin": [("edit", "Править отчёт: факт %, даты, комментарии, № отчёта")]},
    "wps": {"t": "Журнал WPS", "row": "часть проекта", "entity": Project, "blocks": True,
            "builtin": [("upload", "Журнал WPS: заполнять в программе и загружать Excel (.xls / .xlsx)")]},
    "logist": {"t": "Логистика деталей", "row": "задание логисту", "entity": Project, "blocks": True,
               "builtin": [("order", "Давать задание «переместить детали в бригаду» (мастер)"),
                           ("done", "Выполнять задания: «Начал», «Выполнено» (логист)")]},
}

_VIEW_ALL = (ROLE_TECH, ROLE_PM, ROLE_LEAD, ROLE_BLANK, ROLE_STORE, ROLE_QC, ROLE_SUPPLY)
_OTK_VIEW = (ROLE_TECH, ROLE_PM, ROLE_LEAD, ROLE_BLANK, ROLE_QC, ROLE_WELD, ROLE_SVAR, ROLE_DESIGN)
DEFAULT_ACCESS = {
    ("sup", "ordered"): {**{d: "view" for d in _VIEW_ALL}, ROLE_SUPPLY: "edit"},
    ("coop", "sheet"): {**{d: "view" for d in _VIEW_ALL}, ROLE_TECH: "edit", ROLE_TECHHEAD: "edit"},
    ("iss", "issued"): {**{d: "view" for d in _VIEW_ALL}, ROLE_BLANK: "edit"},
    # сборки в журнал добавляют РП и инженер по сварке; плановую дату ставят РП, инженер по сварке и мастер
    ("otkj", "include"): {**{d: "view" for d in _OTK_VIEW}, ROLE_PM: "edit", ROLE_SVAR: "edit", ROLE_TECHHEAD: "edit",
                          ROLE_DESIGN: "edit"},
    ("otkj", "plan"): {**{d: "view" for d in _OTK_VIEW}, ROLE_PM: "edit", ROLE_SVAR: "edit", ROLE_BLANK: "edit",
                       ROLE_LEAD: "edit", ROLE_TECHHEAD: "edit", ROLE_DESIGN: "edit"},  # руководители — из краткого вида
    ("otkj", "presented"): {**{d: "view" for d in _OTK_VIEW}, ROLE_BLANK: "edit", ROLE_WELD: "edit", ROLE_LEAD: "edit",
                            ROLE_SVAR: "edit", ROLE_PM: "edit"},  # предъявляют: мастер, слесарь, инспектор, РП
    ("otkj", "qty"): {**{d: "view" for d in _OTK_VIEW}, ROLE_BLANK: "edit", ROLE_WELD: "edit", ROLE_LEAD: "edit",
                      ROLE_PM: "edit"},
    ("otkj", "verdict"): {**{d: "view" for d in _OTK_VIEW}, ROLE_QC: "edit"},
    ("otkj", "designer"): {**{d: "view" for d in _OTK_VIEW}, ROLE_DESIGN: "edit"},
    ("otkj", "tech"): {**{d: "view" for d in _OTK_VIEW}, ROLE_TECH: "edit"},
    ("orders", "brigade"): {ROLE_LEAD: "edit", ROLE_PM: "view", ROLE_MARKETING: "view", ROLE_TECHHEAD: "view"},
    ("orders", "deadline"): {ROLE_LEAD: "edit", ROLE_PM: "view", ROLE_MARKETING: "view", ROLE_TECHHEAD: "view"},
    ("orders", "comment"): {ROLE_LEAD: "edit", ROLE_PM: "view", ROLE_MARKETING: "view", ROLE_TECHHEAD: "view"},
    ("orders", "note_marketing"): {ROLE_MARKETING: "edit", ROLE_LEAD: "view", ROLE_PM: "view", ROLE_TECHHEAD: "view"},
    ("laser", "cut"): {ROLE_BLANK: "edit", ROLE_LEAD: "view", ROLE_PM: "view", ROLE_TECH: "view"},
    ("laser", "heat"): {ROLE_BLANK: "edit", ROLE_LEAD: "view", ROLE_PM: "view", ROLE_TECH: "view"},
    # «Лазер: детали (DXF)» (27.11.2026): загружают технолог, главный технолог и мастер
    ("lparts", "upload"): {ROLE_TECH: "edit", ROLE_TECHHEAD: "edit", ROLE_BLANK: "edit"},
    ("launch", "go"): {ROLE_BLANK: "edit", ROLE_LEAD: "view", ROLE_PM: "view", ROLE_TECH: "view"},
    # участок: рабочие отмечают; мастер тоже (на время внедрения — по бумажным ведомостям); руководители видят
    **{(sid, key): {ROLE_BLANK: "edit", ROLE_LEAD: "view", ROLE_PM: "view"}
       for sid, _ in STATION_LIST for key in ("cut", "heat")},
    ("drill", "cut"): {ROLE_BLANK: "edit", "blank_head": "edit", ROLE_WELD: "edit", ROLE_LEAD: "view", ROLE_PM: "view"},
    ("pickle", "cut"): {ROLE_BLANK: "edit", "blank_head": "edit", ROLE_LEAD: "view", ROLE_PM: "view"},
    ("abrasive", "cut"): {ROLE_BLANK: "edit", "blank_head": "edit", ROLE_LEAD: "view", ROLE_PM: "view"},
    ("extra", "done"): {ROLE_WELD: "edit", ROLE_BLANK: "edit", ROLE_LEAD: "edit", ROLE_SUPPLY: "edit"},
    ("buy", "done"): {ROLE_STORE: "edit"},
    ("ndt", "upload"): {ROLE_SVAR: "edit", ROLE_DESIGN: "edit"},
    ("cust", "done"): {ROLE_STORE: "edit"},
    ("asm", "done"): {ROLE_WELD: "edit", ROLE_LEAD: "view", ROLE_PM: "view"},
    ("acc", "received"): {**{d: "view" for d in _VIEW_ALL}, ROLE_STORE: "edit", ROLE_TECH: "edit"},
    ("qc", "inspected"): {**{d: "view" for d in _VIEW_ALL}, ROLE_QC: "edit", ROLE_TECH: "edit"},
}
# блоки страницы проекта (решение владельца 21.11.2026: руководителю производства — без материалов и деталей ВК)
_PCARD_ALL = (ROLE_TECH, ROLE_TECHHEAD, ROLE_PM, ROLE_LEAD, ROLE_MARKETING, ROLE_SUPPLY, ROLE_BLANK, ROLE_HR, ROLE_QC,
              ROLE_STORE, ROLE_DESIGN, ROLE_SVAR, ROLE_WELD)
# плановые даты: ставят РП и маркетинг, руководство производства видит; нормы и мощность — координатор (HR)
DEFAULT_ACCESS[("plan", "dates")] = {ROLE_PM: "edit", ROLE_MARKETING: "edit", ROLE_LEAD: "view"}
DEFAULT_ACCESS[("plan", "lead")] = {ROLE_LEAD: "edit", ROLE_PM: "view", ROLE_MARKETING: "view"}
for _f in ("packed", "shipped"):  # отгрузка: склад, мастер; 25.11.2026 — и руководитель производства, руководитель проекта
    DEFAULT_ACCESS[("ship", _f)] = {ROLE_STORE: "edit", ROLE_BLANK: "edit", "blank_head": "edit", ROLE_LEAD: "edit",
                                    ROLE_PM: "edit", ROLE_MARKETING: "view"}
DEFAULT_ACCESS[("load", "norms")] = {ROLE_HR: "edit", ROLE_IT: "edit", ROLE_MARKETING: "view", ROLE_LEAD: "view"}
# нормы своего участка: заготовительный — руководитель участка (мастер); сварка — руководитель сварочного отдела;
# сборка — никому по умолчанию (IT включает, например руководителю производства)
DEFAULT_ACCESS[("load", "norms_blank")] = {"blank_head": "edit"}
DEFAULT_ACCESS[("load", "norms_weld")] = {"svar_head": "edit"}
DEFAULT_ACCESS[("load", "norms_asm")] = {}
DEFAULT_ACCESS[("load", "capacity")] = {ROLE_HR: "edit", ROLE_IT: "edit", ROLE_MARKETING: "view", ROLE_LEAD: "view"}
DEFAULT_ACCESS[("pcard", "b_mat")] = {d: "view" for d in (ROLE_TECH, ROLE_TECHHEAD, ROLE_MARKETING, ROLE_PM, ROLE_SUPPLY,
                                                          ROLE_BLANK)}
DEFAULT_ACCESS[("pcard", "b_vk")] = {d: "view" for d in _PCARD_ALL if d not in (ROLE_LEAD, ROLE_HR)}  # и координатору — нет
DEFAULT_ACCESS[("pcard", "b_team")] = {d: "view" for d in _PCARD_ALL}
# «Проверка ОТК» на странице проекта: мастеру не нужна — у него журнал предъявления (решение владельца 22.11.2026)
DEFAULT_ACCESS[("pcard", "b_otk")] = {d: "view" for d in _PCARD_ALL if d != ROLE_BLANK}
DEFAULT_ACCESS[("pcard", "b_notes")] = {d: "view" for d in _PCARD_ALL}
# команда проекта (решение владельца 22.11.2026; IT меняет): руководителя проекта назначает маркетинг,
# инженера по сварке — маркетинг и главный технолог
DEFAULT_ACCESS[("pcard", "team_pm")] = {ROLE_MARKETING: "edit"}
DEFAULT_ACCESS[("pcard", "team_svar")] = {ROLE_MARKETING: "edit", ROLE_TECHHEAD: "edit"}
DEFAULT_ACCESS[("pcard", "team_self_pm")] = {ROLE_PM: "edit"}  # руководитель проекта назначает себя сам
DEFAULT_ACCESS[("sum", "comments")] = {ROLE_TECH: "edit", ROLE_TECHHEAD: "edit", ROLE_PM: "edit", ROLE_BLANK: "edit", ROLE_LEAD: "view",
                                       ROLE_SVAR: "view"}
for _key, _ in CARD_COLUMNS:
    _modes = {ROLE_TECH: "view", ROLE_BLANK: "view", ROLE_PM: "view", ROLE_LEAD: "view", ROLE_SVAR: "view"}
    if _key not in CARD_READONLY:
        _modes[ROLE_BLANK if _key in CARD_MASTER else ROLE_TECH] = "edit"
    _modes[ROLE_TECHHEAD] = _modes[ROLE_TECH]  # главный технолог в своих проектах — как технолог
    DEFAULT_ACCESS[("sum", _key)] = _modes
# ITP (23.11.2026): ведут маркетинг и РП; конструктора назначает руководитель КО, технолога — главный технолог;
# инженер по сварке записывается сам; руководитель сварочного отдела может снять / отметить WPS за инженера
DEFAULT_ACCESS[("itp", "edit")] = {ROLE_MARKETING: "edit", ROLE_PM: "edit"}
DEFAULT_ACCESS[("itp", "fill")] = {ROLE_MARKETING: "edit", ROLE_PM: "edit"}
DEFAULT_ACCESS[("itp", "fill_qc")] = {ROLE_QC: "edit"}
DEFAULT_ACCESS[("itp", "hand")] = {ROLE_MARKETING: "edit", ROLE_PM: "edit"}
DEFAULT_ACCESS[("itp", "team_pm")] = {ROLE_MARKETING: "edit"}
DEFAULT_ACCESS[("itp", "team_design")] = {"design_head": "edit"}
DEFAULT_ACCESS[("itp", "team_tech")] = {ROLE_TECHHEAD: "edit"}
DEFAULT_ACCESS[("itp", "team_svar")] = {ROLE_SVAR: "edit", "svar_head": "edit"}
DEFAULT_ACCESS[("itp", "team_svar_any")] = {"svar_head": "edit"}
DEFAULT_ACCESS[("itp", "wps_any")] = {"svar_head": "edit"}
DEFAULT_ACCESS[("itp", "close")] = {ROLE_IT: "edit"}  # 04.12.2026: «Закрыть заказ» — только IT / суперпользователь (настраивается)
DEFAULT_ACCESS[("itp", "reopen")] = {ROLE_IT: "edit", ROLE_PM: "edit"}  # вернуть в работу — ещё и РП
DEFAULT_ACCESS[("bom", "upload")] = {ROLE_DESIGN: "edit", "design_head": "edit", ROLE_PM: "edit", ROLE_TECH: "edit",
                                     ROLE_TECHHEAD: "edit"}  # технологи — с 24.11.2026 (кнопка «Показать»)
DEFAULT_ACCESS[("bom", "tech")] = {ROLE_TECHHEAD: "edit"}
DEFAULT_ACCESS[("bom", "ops")] = {ROLE_TECH: "edit", ROLE_TECHHEAD: "edit"}
DEFAULT_ACCESS[("prg", "edit")] = {ROLE_PM: "edit", ROLE_MARKETING: "edit"}
DEFAULT_ACCESS[("wps", "upload")] = {ROLE_SVAR: "edit", "svar_head": "edit"}
DEFAULT_ACCESS[("logist", "order")] = {"blank_head": "edit"}
DEFAULT_ACCESS[("logist", "done")] = {ROLE_BLANK: "edit", "blank_head": "edit"}
MODES = {"": "—", "view": "Видит", "edit": "Изменяет"}


def seed_field_access() -> None:
    marker = db.session.get(Setting, "fields_seeded")
    if marker is None:
        marker = Setting(key="fields_seeded", value="")
        db.session.add(marker)
    seeded = set(filter(None, marker.value.split(",")))
    for (module, field), modes in DEFAULT_ACCESS.items():
        key = f"{module}.{field}"
        if key in seeded:
            continue
        for dept, mode in modes.items():
            if not FieldAccess.query.filter_by(module=module, field=field, dept_code=dept).first():
                db.session.add(FieldAccess(module=module, field=field, dept_code=dept, mode=mode))
        seeded.add(key)
    marker.value = ",".join(sorted(seeded))
    db.session.commit()


# ---------------------------------------------------------------- проверки прав (кэш на запрос)

def _my_modes(user) -> dict:
    """Права пользователя на колонки; кэш живёт один HTTP-запрос (привязан к объекту запроса)."""
    # права на колонки — отдела или профиля начальника отдела; у подгрупп своих прав на колонки нет (как у отдела)
    load = lambda: {(a.module, a.field): a.mode for a in FieldAccess.query.filter_by(dept_code=user.access_code)}
    if not has_request_context():
        return load()
    cache = request.__dict__.setdefault("_apl_field_modes", {})
    if user.id not in cache:
        cache[user.id] = load()
    return cache[user.id]


def field_mode(module: str, field: str, user=None) -> str:
    """'edit' | 'view' | '' для пользователя (по умолчанию — текущего)."""
    user = user or current_user
    if not user.is_authenticated:
        return ""
    if user.is_super:  # суперпользователь — «Изменяет» везде
        return "edit"
    mode = _my_modes(user).get((module, field), "")
    if mode == "edit":
        from .menu import user_readonly

        if module in user_readonly(user):  # IT оставил лично «только смотреть» (25.11.2026)
            return "view"
    return mode


def can_edit(module: str, field: str, user=None) -> bool:
    """Изменяет. Если IT выключил пользователю закладку лично («свои закладки»), в ней он ничего не меняет,
    даже если отделу это разрешено (рабочий в отделе мастера не получает права мастера)."""
    user = user or current_user
    if field_mode(module, field, user) != "edit":
        return False
    if getattr(user, "restricted", False):  # личные закладки или закладки подгруппы
        from .menu import can

        return can(user, module)
    return True


def can_view(module: str, field: str, user=None) -> bool:
    return field_mode(module, field, user) in ("view", "edit")


def field_required(module: str, field: str):
    """Декоратор маршрута: пускает, только если у отдела пользователя право «Изменяет» на колонку; иначе 403."""

    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if not can_edit(module, field):
                abort(403)
            return view(*args, **kwargs)

        return wrapped

    return decorator


# ---------------------------------------------------------------- свои колонки IT

def custom_fields(module: str, visible_only=True) -> list:
    """Колонки IT модуля (для текущего пользователя — только видимые)."""
    fields = CustomField.query.filter_by(module=module).order_by(CustomField.sort_order, CustomField.id).all()
    return [f for f in fields if not visible_only or can_view(module, f.key)]


def values_for(fields, entity_ids) -> dict:
    """{(field_id, entity_id): значение} одним запросом."""
    ids = [f.id for f in fields]
    if not ids or not entity_ids:
        return {}
    rows = CustomValue.query.filter(CustomValue.field_id.in_(ids), CustomValue.entity_id.in_(list(entity_ids)))
    return {(v.field_id, v.entity_id): v.value for v in rows}


def normalize(field: CustomField, raw: str):
    """Проверка значения по типу колонки. Возвращает (значение, ошибка)."""
    raw = (raw or "").strip()
    if field.ftype == "bool":
        return ("1" if raw in ("1", "on", "true", "да") else ""), None
    if not raw:
        return "", None
    if field.ftype == "number":
        try:
            return f"{float(raw.replace(',', '.').replace(' ', '')):g}", None
        except ValueError:
            return None, f"«{field.label}»: нужно число."
    if field.ftype == "date":
        try:
            return datetime.strptime(raw, "%Y-%m-%d").date().isoformat(), None
        except ValueError:
            return None, f"«{field.label}»: некорректная дата."
    return raw[:500], None


def display(field: CustomField, value: str) -> str:
    """Значение для таблиц и Excel."""
    if field.ftype == "bool":
        return "да" if value == "1" else ""
    if field.ftype == "date" and value:
        try:
            return datetime.strptime(value, "%Y-%m-%d").strftime("%d.%m.%Y")
        except ValueError:
            return value
    return value or ""


def drop_values(module: str, entity_ids) -> None:
    """Удаляет значения своих колонок модуля у удалённых строк (например, при удалении проекта)."""
    ids = list(entity_ids)
    field_ids = [f.id for f in CustomField.query.filter_by(module=module)]
    if ids and field_ids:
        CustomValue.query.filter(CustomValue.field_id.in_(field_ids), CustomValue.entity_id.in_(ids)).delete(
            synchronize_session=False)
