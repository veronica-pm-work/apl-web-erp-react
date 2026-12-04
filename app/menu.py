"""Меню APL Production и права доступа (как MODULES и RIGHTS в каркасе).

* Рабочие модули: кто их видит, задаёт IT галочками в «Правах доступа» (таблица ModuleAccess,
  отдел = User.role). DEFAULT_ACCESS — начальные галочки при первом запуске.
* Модули администрирования (admin=True) видит только отдел IT — как в каркасе.
* Права проверяются на сервере декоратором module_required(...) у каждого маршрута, меню только показывает.
* Действия внутри модулей (загрузить Excel, принять, проверить) по-прежнему разрешены по роли
  (технолог / кладовщик / ОТК) — см. roles_required в views.py.
"""
from functools import wraps

from flask import abort, request, url_for
from flask_login import current_user, login_required

from .models import (ROLE_BLANK, ROLE_DESIGN, ROLE_HR, ROLE_TECHHEAD, ROLE_IT, ROLE_LEAD, ROLE_MECH, ROLE_PM, ROLE_QC, ROLE_STORE, ROLE_SUPPLY,
                     ROLE_MARKETING, ROLE_SVAR, ROLE_TECH, ROLE_WELD, STATION_LIST, Assignment, ModuleAccess, Operation, Part,
                     Project, UserModule)

STATION_TITLES = list(STATION_LIST)
VK_SEC = "Входной контроль ВК"  # раздел меню цепочки деталей внешней кооперации (бывш. «Кооперация», 24.11.2026)

MODULES = [
    # «Рабочее пространство» (22.11.2026) — первая группа руководителя проекта: календарь, задачи (канбан, список дел),
    # свои реестры с выгрузкой в Excel. Данные личные.
    {"id": "ws", "sec": "Рабочее пространство", "t": "Главная", "endpoint": "ws.home"},
    # «Канбан отдела» (24.11.2026): та же «Главная» для руководителей отделов, снабжения, мастера, руководителя
    # производства — задачи, календарь с событиями своего отдела, «Поручения моим людям»
    {"id": "dkb", "sec": "Рабочее пространство", "t": "Канбан отдела", "endpoint": "ws.dept",
     "counter": "dkb"},
    # карточка заказчика: проекты, сроки и надёжность, контакты, документы, риски, журнал общения
    {"id": "wscust", "sec": "Рабочее пространство", "t": "Заказчики", "endpoint": "ws.customers", "also": ("ws.customer",)},
    {"id": "wscont", "sec": "Рабочее пространство", "t": "Контакты", "endpoint": "ws.reg_list",
     "args": {"key": "contacts"}},
    {"id": "wsdocs", "sec": "Рабочее пространство", "t": "Документы", "endpoint": "ws.reg_list",
     "args": {"key": "documents"}},
    {"id": "wscalc", "sec": "Рабочее пространство", "t": "Расчёты", "endpoint": "ws.reg_list",
     "args": {"key": "calcs"}},
    # реестр рисков проектов (общий): оценка вероятность × влияние, меры, ответственный, матрица 5×5, доска
    {"id": "wsrisk", "sec": "Рабочее пространство", "t": "Риски", "endpoint": "ws.risks"},
    # руководитель проекта: запущенные проекты коротко и «Команда» у каждого (назначить себя)
    # ITP — план контроля и испытаний заказа (23.11.2026): создаёт маркетинг / РП до загрузки маршруток; цепочка
    # «чертежи → конструктор → технолог → маршрутные карты → WPS»; Progress report заказчику — по ITP
    {"id": "itp", "sec": "Заказы", "t": "Управление заказами", "endpoint": "itp.index", "also": ("itp.view", "ord.card"),
     "counter": "itp"},
    # планирование и отчёты заказчику (23.11.2026): «Плановые даты» и Progress report — рядом
    {"id": "plan", "sec": "Планирование", "t": "Плановые даты", "endpoint": "plan.index"},
    {"id": "prg", "sec": "Планирование", "t": "Progress report", "endpoint": "prg.index", "also": ("prg.view",)},
    {"id": "plaunch", "sec": "Обзор", "t": "Изделия в производстве", "endpoint": "main.launched_projects"},
    # плановые даты этапов части проекта (руководитель проекта, маркетинг); нет дат — письмо-напоминание
    # руководитель проекта: Ганта, готовность по этапам, отклонения от плана, темп и прогноз (только просмотр)
    {"id": "charts", "sec": "Обзор", "t": "Диаграммы", "endpoint": "charts.index"},
    {"id": "sum", "sec": "Обзор", "t": "Сводная по изделиям", "endpoint": "main.index"},
    # руководитель проекта (25.11.2026): где всё, где горит, отчёт по выбранным изделиям — app/pboard.py
    {"id": "pboard", "sec": "Обзор", "t": "Общая картина изделий", "endpoint": "pb.index", "also": ("pb.export",)},
    # Заготовительный участок: мастер запускает части проектов, рабочие участков отмечают свои ведомости.
    # Подпункты участка — запущенные части проектов, где на участке ещё не всё сделано (как в каркасе)
    {"id": "launch", "sec": "Заготовительный участок", "t": "Запуск в производство", "endpoint": "blk.launch",
     "counter": "launch"},
    # ведомости участков (group): у кого их несколько (мастер) — сворачиваются в одну закладку меню
    {"id": "laser", "sec": "Заготовительный участок", "t": "Лазерная резка", "endpoint": "prod.laser",
     "counter": "laser", "kids": "laser", "group": "Ведомости участков"},
    # отдельный модуль (27.11.2026): детали лазера с картинкой из DXF, длина реза, выгрузка DXF для станка
    {"id": "lparts", "sec": "Заготовительный участок", "t": "Лазер: детали (DXF)", "endpoint": "prod.laser_parts"},
    *({"id": sid, "sec": "Заготовительный участок", "t": t, "endpoint": "blk.station_page", "args": {"sid": sid},
       "counter": sid, "kids": sid, "group": "Ведомости участков"} for sid, t in STATION_TITLES),
    # (после ведомостей участков) лист, трубы и профиль, пруток запущенных проектов: сколько осталось
    {"id": "metal", "sec": "Заготовительный участок", "t": "Металл в производстве", "endpoint": "mat.metal"},
    # логист деталей: задания мастера «перемести детали с участка в бригаду» → «Выполнено» (23.11.2026)
    {"id": "logist", "sec": "Заготовительный участок", "t": "Логистика деталей", "endpoint": "lg.index",
     "counter": "logist"},
    # не пункт меню, а разрешение: видеть архив ведомостей участков (ссылка «Архив» на странице участка)
    {"id": "blkarch", "sec": "Заготовительный участок", "t": "Архив ведомостей участков (видеть)", "hidden": True},
    {"id": "orders", "sec": "Производство", "t": "Изделия в работе", "endpoint": "prod.orders"},
    {"id": "asm", "sec": "Производство", "t": "Сборка", "endpoint": "prod.assembly", "counter": "asm"},
    # слесарь: весь состав проекта (как маршрутка), поиск детали, где она сейчас, повторяющиеся сборки
    {"id": "rcard", "sec": "Производство", "t": "Маршрутная карта", "endpoint": "prod.route_card"},
    # работы без своей ведомости: С, СВ (слесарь), СК (сварка), ПК (склад), ТР, АО, ОК (руководство, мастер)…
    # производственный контроль и самоконтроль (24.11.2026): самоконтроль — отметка «выполнено»; здесь — контроль другим
    # человеком, несоответствия, история
    {"id": "pc", "sec": "Производство", "t": "Производственный контроль", "endpoint": "pc.index"},
    {"id": "extra", "sec": "Производство", "t": "Дополнительные операции", "endpoint": "ext.extra",
     "counter": "extra"},
    # завершённые части проектов — отдельно от «Сводной». Стоит после «Производства»: у маркетинга сначала «Заказы
    # в работе», под ними архив; у руководителя проекта сливается с «Обзором» (между ними у него ничего нет)
    # короткий обзор: загрузка участков и бригад, что запущено (координатор, главный технолог). Стоит после
    # «Производства»: у главного технолога — «Заказы в работе» → обзор → архив
    {"id": "pview", "sec": "Обзор", "t": "Производство: обзор", "endpoint": "main.production_overview"},
    # нормы времени по кодам работ и загрузка участков в часах (координатор производства; маркетинг — смотрит)
    {"id": "load", "sec": "Обзор", "t": "Нормы и загрузка", "endpoint": "load.index"},
    # что показывают накопленные отметки: качество данных, выработка, циклы ВК и ОТК, сроки (по умолчанию — IT)
    {"id": "analytics", "sec": "Обзор", "t": "Аналитика", "endpoint": "an.index"},
    {"id": "parch", "sec": "Обзор", "t": "Архив проектов", "endpoint": "main.project_archive"},
    {"id": "stall", "sec": "Обзор", "t": "Зависшие", "endpoint": "stall.index", "counter": "stall"},  # 04.12.2026: шаги, которые никто не сделал
    # Входной контроль продукции внешней кооперации (названия — решение владельца 24.11.2026, ≤ 24 символов в меню):
    # перечень (технолог) → заказ (снабжение) → количественная приёмка (склад) → контроль качества и оформление
    # результатов (ОТК) → выдача в бригаду (мастер)
    {"id": "coop", "sec": VK_SEC, "t": "Перечень деталей ВК", "endpoint": "main.coop", "counter": "coop"},
    {"id": "sup", "sec": VK_SEC, "t": "Заказ деталей ВК", "endpoint": "main.sup", "counter": "sup"},
    {"id": "acc", "sec": VK_SEC, "t": "Приёмка ВК по количеству", "endpoint": "main.acc", "counter": "acc"},
    {"id": "qc", "sec": VK_SEC, "t": "Контроль качества ВК", "endpoint": "main.qc", "counter": "qc"},
    {"id": "qcres", "sec": VK_SEC, "t": "Результаты контроля ВК", "endpoint": "main.qc_results"},
    {"id": "iss", "sec": VK_SEC, "t": "Отправка и выдача ВК", "endpoint": "main.iss", "counter": "iss"},
    # склад: покупные (ПК) и поставка заказчика (ПЗ) — «получено на склад»
    {"id": "buy", "sec": "Склад", "t": "Приёмка покупных (ПК)", "endpoint": "ext.receipt", "args": {"kind": "buy"},
     "counter": "buy"},
    {"id": "cust", "sec": "Склад", "t": "Приёмка ПЗ", "endpoint": "ext.receipt",
     "args": {"kind": "cust"}, "counter": "cust"},
    # отгрузка частей проектов: «Упаковано», «Отгружено» (склад, мастер); за 5 дней до плановой — письмо ОТК о фото
    {"id": "ship", "sec": "Склад", "t": "Отгрузка", "endpoint": "ship.index"},
    {"id": "otkj", "sec": "Качество и сварка", "t": "Журнал предъявления", "endpoint": "otk.journal", "counter": "otkj"},
    # инспектор качества: номера плавок по traceability (24.11.2026; закладку даёт IT лично)
    {"id": "heats", "sec": "Качество и сварка", "t": "Плавки", "endpoint": "heatinsp.index"},
    # NDT (карта неразрушающего контроля): одинаковый модуль у инженера по сварке и конструктора
    {"id": "ndt", "sec": "Качество и сварка", "t": "Контроль швов NDT", "endpoint": "ndt.index", "also": ("ndt.view",)},
    # журнал WPS к маршрутной карте (сварочный отдел): загрузка Excel, «Журнал WPS готов» — бригада видит сборки
    {"id": "wps", "sec": "Качество и сварка", "t": "Журнал WPS", "endpoint": "wps.index", "also": ("wps.view",)},
    # BOM — список деталей без работ: конструктор / РП загружает, технолог проставляет работы (23.11.2026)
    {"id": "bom", "sec": "Проекты", "t": "Загрузка проекта BOM", "endpoint": "bom.index", "also": ("bom.view",)},
    # «Калькулятор технолога» (27.11.2026): развёртки по формулам Гаврилова; отделам НЕ дан — IT включает лично
    {"id": "calc", "sec": "Проекты", "t": "Калькулятор технолога", "endpoint": "calc.index",
     "also": ("calc.shape_page",)},
    {"id": "proj", "sec": "Проекты", "t": "Загрузка проекта TRL", "endpoint": "main.projects",
     # страницы внутри раздела: пункт меню подсвечивается и на них
     "also": ("main.project", "main.import_upload", "main.import_preview")},
    # ---- администрирование: только отдел IT (разделы «Справочники», «Люди и права», «Система»)
    # порядок (владелец, 22.11.2026): справочник товаров → отделы → операции и отделы
    {"id": "goods", "sec": "Справочники", "t": "Справочник товаров", "endpoint": "admin.goods", "admin": True},
    {"id": "depts", "sec": "Справочники", "t": "Отделы", "endpoint": "admin.departments", "admin": True},
    {"id": "ops", "sec": "Справочники", "t": "Операции и отделы", "endpoint": "admin.operations",
     "admin": True, "counter": "ops"},
    {"id": "users", "sec": "Люди и права", "t": "Пользователи и пароли", "endpoint": "admin.users",
     "admin": True, "also": ("admin.user_edit",)},
    {"id": "rights", "sec": "Люди и права", "t": "Права доступа", "endpoint": "admin.rights", "admin": True},
    {"id": "subst", "sec": "Люди и права", "t": "Замещение", "endpoint": "subst.index", "admin": True},
    {"id": "tpl", "sec": "Люди и права", "t": "Шаблоны модулей", "endpoint": "admin.templates", "admin": True},
    {"id": "mail", "sec": "Система", "t": "Почта уведомлений", "endpoint": "admin.mail", "admin": True},
    {"id": "mailing", "sec": "Система", "t": "Рассылка", "endpoint": "admin.mailing", "admin": True},
    {"id": "backup", "sec": "Система", "t": "Резервные копии", "endpoint": "admin.backup", "admin": True},
    {"id": "pclose", "sec": "Система", "t": "Закрытие проектов", "endpoint": "admin.projects_close",
     "admin": True},
    {"id": "docs", "sec": "Система", "t": "Документация", "endpoint": "admin.docs", "admin": True,
     "also": ("admin.doc",)},
]
_BY_ID = {m["id"]: m for m in MODULES}
WORK_MODULES = [m for m in MODULES if not m.get("admin")]

# Начальные права (как было до раздела IT); дальше их меняет IT
DEFAULT_ACCESS = {
    "calc": (),  # никому: «Индивидуальные» модули человека (решение владельца 27.11.2026 — пока один технолог)
    "dkb": (ROLE_TECHHEAD, ROLE_LEAD, ROLE_SUPPLY, "design_head", "svar_head", "blank_head"),
    # Решение владельца 21.11.2026: каждому — минимум закладок своей работы (меньше сопротивления при внедрении)
    "plaunch": (ROLE_PM,),              # руководитель проекта: проекты в производстве и команда
    "sum": (ROLE_TECH, ROLE_PM, ROLE_TECHHEAD),  # мастеру «Сводная» не нужна (решение владельца 22.11.2026)
    "pview": (ROLE_HR, ROLE_TECHHEAD),
    # главный технолог иногда сам загружает небольшие проекты (закладка «Проекты» свёрнута)  # координатор производства, главный технолог
    "coop": (ROLE_TECH, ROLE_PM, ROLE_TECHHEAD),      # технолог отправляет детали ВК в снабжение; РП — сводка по ВК
    "sup": (ROLE_SUPPLY,),             # снабженец заказывает детали ВК («Заказ деталей ВК»)
    "qcres": (ROLE_QC,),               # «Результаты контроля ВК» — реестр проверок ОТК (24.11.2026)
    # «Производственный контроль» (24.11.2026): мастер, руководитель производства, бригада, сварочный отдел, технолог
    # (ОТК и РП — галочкой IT: у ОТК свой набор закладок)
    "pc": (ROLE_BLANK, "blank_head", ROLE_LEAD, ROLE_WELD, ROLE_SVAR, "svar_head", ROLE_TECH, ROLE_TECHHEAD),
    "acc": (ROLE_STORE,),
    "buy": (ROLE_STORE,),
    "cust": (ROLE_STORE,),
    "iss": (ROLE_BLANK,),
    # журнал предъявления ОТК (QSP 08.02.F4): ОТК, мастер и слесари (предъявляют), инженер по сварке (добавляет
    # сборки), РП (плановые даты), технолог и конструктор (решения)
    "otkj": (ROLE_QC, ROLE_PM, ROLE_TECH, ROLE_BLANK, ROLE_WELD, ROLE_SVAR, ROLE_DESIGN),
    "qc": (ROLE_QC,),
    "proj": (ROLE_TECH, ROLE_TECHHEAD),
    "orders": (ROLE_LEAD, ROLE_MARKETING, ROLE_TECHHEAD),  # руководитель производства — бригады и сроки; маркетинг — смотрит, свой комментарий
    "asm": (ROLE_WELD,),               # слесарь-сборщик отмечает готовые сборки
    "rcard": (ROLE_WELD,),             # слесарь: электронная маршрутная карта проекта
    "laser": (ROLE_BLANK,),            # заготовительный участок (мастер; оператору лазера — лично)
    "lparts": (ROLE_BLANK, ROLE_TECH, ROLE_TECHHEAD),  # детали лазера с картинкой DXF (27.11.2026); лично — галочкой IT
    "launch": (ROLE_BLANK,),           # мастер запускает части проектов в производство
    "metal": (ROLE_BLANK,),            # мастер: металл в производстве
    **{sid: (ROLE_BLANK,) for sid, _ in STATION_TITLES},  # рабочему IT оставляет лично только его ведомость
    "drill": (ROLE_BLANK, "blank_head", ROLE_WELD),  # сверлильная — слесари бригад и мастер (24.11.2026)
    "pickle": (ROLE_BLANK, "blank_head"),  # травление — мастер (25.11.2026)
    "abrasive": (ROLE_BLANK, "blank_head"),  # очистка абразивом — мастер (25.11.2026)
    "blkarch": (ROLE_BLANK,),
    "extra": (ROLE_WELD, ROLE_BLANK, ROLE_LEAD, ROLE_SUPPLY),  # С, СВ, СК — бригада; ТР, АО, ОК — мастер и руководитель производства; ВК(…) без детали ВК — снабжение
    "parch": (ROLE_PM, ROLE_MARKETING, ROLE_TECHHEAD),
    "stall": (ROLE_LEAD, ROLE_PM, "blank_head", ROLE_IT),
    "plan": (ROLE_PM, ROLE_MARKETING, ROLE_LEAD),   # даты ставят РП и маркетинг, руководство производства смотрит
    "load": (ROLE_HR, ROLE_MARKETING, ROLE_LEAD),
    "analytics": (ROLE_IT,),  # IT открывает другим в «Правах доступа»
    "charts": (ROLE_PM,),     # диаграммы сроков — руководитель проекта (другим — галочкой IT)
    "pboard": (ROLE_PM,),     # «Общая картина изделий» — руководитель проекта (другим — галочкой IT, 25.11.2026)
    **{k: (ROLE_PM,) for k in ("ws", "wscust", "wscont", "wsdocs", "wscalc", "wsrisk")},  # рабочее пространство — РП
    "ship": (ROLE_STORE, ROLE_BLANK, "blank_head", ROLE_LEAD, ROLE_PM, ROLE_MARKETING),  # отмечают склад и мастер   # нормы вводит координатор (HR), маркетинг и руководство смотрят
    "ndt": (ROLE_SVAR, ROLE_DESIGN),
    # ITP (23.11.2026): маркетинг и РП ведут; конструкторы, технологи, сварочный отдел, мастер, руководитель
    # производства — видят свои / дошедшие до них ITP (itp.visible)
    "itp": (ROLE_MARKETING, ROLE_PM, ROLE_DESIGN, "design_head", ROLE_TECH, ROLE_TECHHEAD, ROLE_SVAR, "svar_head",
            "blank_head", ROLE_LEAD, ROLE_QC),
    "prg": (ROLE_PM, ROLE_MARKETING),
    "bom": (ROLE_DESIGN, "design_head", ROLE_PM, ROLE_TECH, ROLE_TECHHEAD, ROLE_MARKETING),  # маркетинг — просмотр показанных
    "wps": (ROLE_SVAR, "svar_head"),
    "logist": ("blank_head",),  # мастер даёт задания; логисту — закладка подгруппы «Логистика деталей»
}


def allowed_modules(user) -> set:
    """id модулей, которые видит пользователь: закладки его отдела или — если IT включил «свои закладки» —
    только отмеченные лично для него. Администрирование — только отдел IT."""
    if user.is_super:  # суперпользователь — все рабочие модули; раздел IT у него не виден (решение владельца 25.11.2026)
        return set(_WORK_IDS) - outsourced_stations()
    allowed = {m["id"] for m in MODULES if m.get("admin")} if user.role == ROLE_IT else set()
    if user.custom_modules:  # личные закладки — исключение, важнее подгруппы
        allowed |= {m.module for m in UserModule.query.filter_by(user_id=user.id)} & _WORK_IDS
    elif user.subgroup_modules is not None:  # закладки подгруппы (участок, бригада)
        allowed |= user.subgroup_modules & _WORK_IDS
    else:  # отдел или роль в отделе
        allowed |= {a.module for a in ModuleAccess.query.filter_by(dept_code=user.access_code)}
    if not user.custom_modules:  # «Индивидуальные»: плюс отмеченные лично
        allowed |= user.extra_modules & _WORK_IDS
    return allowed - user_hidden(user) - outsourced_stations()  # IT скрыл лично; работы ведомости — у подрядчика


_WORK_IDS = {m["id"] for m in WORK_MODULES}


def outsourced_stations() -> set:
    """Ведомости участков, все работы которых IT отметил «Выполняет подрядчик» (внешняя кооперация, «Операции и
    отделы» → «Журнал QSP и кооперация»): ведомость не показывается, детали идут через «Входной контроль ВК».
    Галочку сняли — ведомость снова видна (25.11.2026; например «Очистка абразивом» АО)."""
    from .blanks import STATIONS
    from .excel_import import external_codes

    ext = external_codes()
    return {sid for sid, st in STATIONS.items() if ext and all(c in ext for c in st["codes"])}


def _per_user(prefix: str, store_key: str, user) -> set:
    """Модули, отмеченные IT лично у пользователя (Setting <prefix><модуль> — id через запятую). Кэш на запрос."""
    from flask import has_request_context

    from .extensions import db
    from .models import Setting

    def load():
        out = {}
        for s in db.session.query(Setting).filter(Setting.key.like(prefix + "%")):
            for x in (s.value or "").split(","):
                if x.strip().isdigit():
                    out.setdefault(int(x), set()).add(s.key[len(prefix):])
        return out

    if has_request_context():
        store = request.__dict__
        if store_key not in store:
            store[store_key] = load()
        return store[store_key].get(user.id, set())
    return load().get(user.id, set())


def user_hidden(user) -> set:
    """Модули, которые IT скрыл этому пользователю лично (карточка пользователя → «Скрытые модули»; Setting
    mod.off.<модуль>). Отдел и остальные сотрудники не меняются (24.11.2026)."""
    return _per_user("mod.off.", "_apl_hidden", user)


def user_readonly(user) -> set:
    """Модули, в которых IT оставил пользователю лично «только смотреть» (карточка пользователя; Setting
    mod.ro.<модуль>): «Изменяет» отдела у него — «Видит» (25.11.2026; например журнал WPS у сварочного контролёра)."""
    return _per_user("mod.ro.", "_apl_ro", user)


def user_off(module_id: str) -> set:
    """Пользователи, которым IT выключил модуль лично, хотя по роли он положен (24.11.2026; сейчас — «Канбан отдела»):
    Setting mod.off.<модуль> — id через запятую."""
    from .extensions import db
    from .models import Setting

    s = db.session.get(Setting, f"mod.off.{module_id}")
    return {int(x) for x in (s.value if s else "").split(",") if x.strip().isdigit()}


def can(user, module_id: str) -> bool:
    if user.is_super:
        return not _BY_ID[module_id].get("admin") and module_id not in outsourced_stations()
    if _BY_ID[module_id].get("admin"):
        return user.role == ROLE_IT
    if module_id in user_hidden(user) or module_id in outsourced_stations():  # IT скрыл лично / у подрядчика
        return False
    if user.custom_modules:
        return UserModule.query.filter_by(user_id=user.id, module=module_id).first() is not None
    if module_id in user.extra_modules:  # «Индивидуальные»: добавлен лично
        return True
    sg = user.subgroup_modules
    if sg is not None:
        return module_id in sg
    return ModuleAccess.query.filter_by(module=module_id, dept_code=user.access_code).first() is not None


def module_required(module_id: str):
    """Пускает, если модуль разрешён отделу пользователя; иначе 403. Проверка при каждом запросе."""

    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if not can(current_user, module_id):
                abort(403)
            return view(*args, **kwargs)

        return wrapped

    return decorator


def visible_modules(user):
    """Пункты меню пользователя (без разрешений-«невидимок», например blkarch)."""
    allowed = allowed_modules(user)
    return [m for m in MODULES if m["id"] in allowed and not m.get("hidden")]


def can_export(user) -> bool:
    """Выгрузка в Excel — тем, кто видит «Сводную по проектам» (как в каркасе)."""
    return can(user, "sum")


def _counter_dkb():
    """«Канбан отдела»: просроченные и сегодняшние задачи + открытые события отдела."""
    from .workspace import dept_counter

    return dept_counter()


def _counter(kind):
    """Число в кружке у пункта меню (сколько задач ждёт)."""
    if kind == "dkb":
        return _counter_dkb()
    if kind == "stall":  # шаги цепочки, которые уже висят дольше первого срока (04.12.2026)
        from .stall import stalled_count

        return stalled_count()
    if kind == "coop":  # ещё не прошли входной контроль (технолог — только в своих проектах)
        parts = Part.query.filter(Part.inspected_at.is_(None)).all()
        if current_user.role in (ROLE_TECH, ROLE_TECHHEAD):
            parts = [x for x in parts if x.project.launched_by is None or x.project.launched_by_user(current_user)]
        return len(parts)
    if kind == "sup":   # ведомость отправлена, но ещё не заказаны
        return Part.query.filter(Part.sheet.has(), ~Part.order.has(), Part.project.has(Project.release.has())).count()
    if kind == "acc":   # заказаны, мастер отправил на ВК, но ещё не приняты
        return Part.query.filter(Part.order.has(), Part.dispatch.has(), Part.received_at.is_(None),
                                 Part.project.has(Project.release.has())).count()
    if kind == "qc":    # приняты, но не проверены
        return Part.query.filter(Part.received_at.isnot(None), Part.inspected_at.is_(None), Part.project.has(Project.release.has())).count()
    if kind == "iss":   # заказаны, но не отправлены на ВК; прошли ОТК, но ещё не отданы в бригаду
        rel = Part.project.has(Project.release.has())
        return (Part.query.filter(Part.inspected_at.isnot(None), ~Part.issue.has(), rel).count()
                + Part.query.filter(Part.order.has(), ~Part.dispatch.has(), rel).count())
    if kind == "otkj":  # предъявлено, но ОТК ещё не дал заключение
        from .models import OtkEntry

        from .otk import awaiting_count

        return awaiting_count()
    if kind == "ops":   # операции без отдела
        return Operation.query.filter(Operation.active.is_(True), Operation.dept_code.is_(None)).count()
    if kind == "asm":   # несобранные сборки в проектах, на которые назначен пользователь
        from .production import my_open_assemblies

        return my_open_assemblies(current_user)
    if kind == "laser":  # невырезанные детали (работа ЛР не выполнена) в запущенных частях проектов
        from .production import laser_open_by_project

        return sum(laser_open_by_project().values())
    if kind == "launch":  # части проектов с изделиями, ещё не отправленные в производство
        from .blanks import launched_ids
        from .models import Product

        from .models import ProjectRelease

        released = {r.project_id for r in ProjectRelease.query.all()}
        return len(({pid for (pid,) in Product.query.with_entities(Product.project_id)} & released) - launched_ids())
    if kind in ("buy", "cust"):  # покупные / поставка заказчика ещё не получены на склад
        from .extra import receipt_open_count

        return receipt_open_count(kind)
    if kind == "extra":  # дополнительные операции, которые может отметить отдел пользователя
        from .extra import my_open_count

        return my_open_count(current_user)
    if kind == "itp":  # ITP, где нужно действие пользователя
        from .itp import _my_todo, visible

        return sum(1 for i in visible(current_user) if not i.closed_at and _my_todo(i))
    if kind == "logist":  # невыполненные задания логисту (у логиста — свои и общие)
        from .models import MoveTask

        q = MoveTask.query.filter(MoveTask.done_at.is_(None))
        if current_user.role == ROLE_BLANK and not current_user.is_head:
            q = q.filter((MoveTask.assignee_id == current_user.id) | (MoveTask.assignee_id.is_(None)))
        from .summary import project_stats

        st = project_stats()  # отгружено / закрыто — не считаем
        return sum(1 for t in q.all() if not st[t.project_id].completed)
    if kind in _STATION_IDS:  # несделанные работы участка в запущенных частях проектов
        return sum(_station_open(kind).values())
    return 0


_STATION_IDS = {sid for sid, _ in STATION_TITLES}


def _station_open(sid) -> dict:
    """{id проекта: несделано} для участка; кэш на запрос (счётчик и подпункты меню считают одно и то же)."""
    cache = request.__dict__.setdefault("_apl_station_open", {})
    if sid not in cache:
        if sid == "laser":
            from .production import laser_open_by_project

            cache[sid] = laser_open_by_project()
        else:
            from .blanks import STATIONS, open_by_project

            cache[sid] = open_by_project(sid, STATIONS[sid]["codes"])
    return cache[sid]


def _kids(kind):
    """Подпункты меню (как kids() в каркасе): запущенные части проектов, где на участке не всё сделано."""
    if kind != "laser" and kind not in _STATION_IDS:
        return []
    from .models import Project

    open_ = _station_open(kind)
    if current_user.role == ROLE_WELD and not current_user.is_super:  # слесарь (сверлильная) — своя бригада
        mine = {a.project_id for a in Assignment.query.filter_by(user_id=current_user.id)}
        open_ = {pid: n for pid, n in open_.items() if pid in mine}
    projects = {p.id: p for p in Project.query.filter(Project.id.in_(list(open_)))} if open_ else {}
    if kind == "laser":
        endpoint, args = "prod.laser", {}
    else:
        endpoint, args = "blk.station_page", {"sid": kind}
    here = request.endpoint == endpoint and (request.view_args or {}).get("sid") == args.get("sid")
    current = request.args.get("project", type=int) if here else None
    return [{"t": projects[pid].number, "n": n, "url": url_for(endpoint, project=pid, **args), "on": pid == current}
            for pid, n in sorted(open_.items(), key=lambda x: projects[x[0]].number) if n]


# отдел -> (название, закладки): редко нужные закладки сворачиваются в одну в конце меню
FOLDS = {ROLE_TECHHEAD: ("Загрузка проекта TRL", ("proj", "sum", "coop"), "main.start_order")}
# отдел -> модули, которые идут ПОСЛЕ свёрнутой закладки (главный технолог: «Архив проектов» — в самом низу, 25.11.2026)
FOLD_TAIL = {ROLE_TECHHEAD: ("parch",)}


# отдел -> {раздел меню: в какой раздел показать}: у мастера «Производство» (Дополнительные операции) — внутри
# «Заготовительного участка» (решение владельца 22.11.2026); у остальных отделов разделы как есть
SEC_MERGE = {ROLE_BLANK: {"Производство": "Заготовительный участок"},
             # руководитель проекта (22.11.2026, меню компактнее): «Обзор», «Кооперация», «Склад», «ОТК» — один раздел
             ROLE_PM: {"Обзор": "Проекты", VK_SEC: "Проекты", "Склад": "Проекты", "Качество и сварка": "Проекты"}}

# отдел -> {модуль: группа}: пункты одной группы сворачиваются в одну закладку (как «Ведомости участков» у мастера)
ROLE_GROUPS = {ROLE_PM: {m: "Заказчики и документы" for m in ("wscust", "wscont", "wsdocs", "wscalc")}}

# отдел -> [(раздел, [модули по порядку])] (решение владельца 24.11.2026): меню по смыслу работы. Модули, которых
# в раскладке нет, но которые IT открыл отделу, — в конце в своих разделах; «-id» — не показывать в меню
# (доступ по ссылке остаётся). «@stations» — все ведомости участков.
ROLE_LAYOUT = {
    # руководитель проекта (25.11.2026): без заголовков разделов; «Плановые даты» — вкладкой в заказе (даты ставятся
    # там), «Журнал предъявления» — блоком в заказе, «Архив заказов» — вкладка «выполнено (архив)» в «Заказах»
    ROLE_PM: [
        ("", ["ws"]),
        # 25.11.2026: «Сводная по изделиям» и «Перечень деталей ВК» убраны — их заменяет «Общая картина изделий»
        ("", ["itp", "pboard", "-sum"]),
        ("", ["-plan", "-prg", "-charts"]),  # Progress report и Диаграммы — вкладками в заказе (25.11.2026)
        ("", ["plaunch", "bom", "proj", "-coop", "-ship", "-orders"]),  # «Отгрузка» — вкладкой в заказе
        ("", ["-otkj", "ndt", "wps"]),
        ("", ["stall", "-parch"]),  # «Зависшие» — шаги, которые никто не сделал (04.12.2026)
        # «Риски запущенных заказов», ниже — сворачиваемая группа «Заказчики и документы» (ROLE_GROUPS, 25.11.2026);
        # реестры остаются: в них и записи без заказа
        ("", ["wsrisk", "wscust", "wscont", "wsdocs", "wscalc"]),
    ],
    ROLE_BLANK: [  # мастер (решение владельца 25.11.2026): участок → контроль качества → ВК → заказы → склад
        ("Рабочее пространство", ["dkb"]),
        ("Заготовительный участок", ["launch", "laser", "lparts", "@stations", "metal", "logist"]),
        ("Контроль качества", ["-otkj", "-pc"]),  # 25.11.2026: у мастера — блоком в карточке заказа
        (VK_SEC, ["iss", "coop", "acc"]),
        ("Заказы", ["itp", "sum", "plaunch"]),
        ("Склад", ["buy", "cust", "-ship"]),  # «Отгрузка» — кнопкой в карточке заказа (25.11.2026)
        ("Производство", ["orders", "asm", "rcard", "extra"]),
        ("Качество и сварка", ["ndt", "wps"]),
        ("Планирование и загрузка", ["plan", "load", "pview"]),
        ("Архив", ["parch"]),
    ],
}
ROLE_LAYOUT.update({
    # сварочный отдел (руководитель, инженер, сварочный контролёр) — решение владельца 24.11.2026
    ROLE_SVAR: [  # 25.11.2026: заказы → сварка → контроль качества
        ("Заказы", ["itp", "sum"]),
        ("Сварка", ["ndt", "wps"]),
        ("Контроль качества", ["otkj", "pc"]),
    ],
    # конструкторы (25.11.2026): журнал и NDT — блоком «Контроль качества» в карточке заказа (по ссылкам открываются)
    ROLE_DESIGN: [
        ("Заказы", ["itp"]),
        ("Проекты", ["bom"]),
        ("Качество и сварка", ["-otkj", "-ndt"]),
    ],
    # главный технолог (25.11.2026): журнал и производственный контроль — блоком в карточке заказа, «Отгрузка» —
    # вкладкой там же; «Загрузка проекта TRL» (сводная, проекты, детали ВК) — как была, одной закладкой в конце
    ROLE_TECHHEAD: [  # без заголовков разделов (решение владельца 25.11.2026); «Архив проектов» — в самом низу
        ("", ["itp", "orders", "pview", "parch"]),
        ("Контроль качества", ["-otkj", "-pc"]),
        ("Склад", ["-ship"]),
    ],
    # технологи (25.11.2026): без заголовков разделов; журнал и производственный контроль — блоком в карточке заказа
    ROLE_TECH: [
        ("", ["itp", "sum", "coop", "bom", "proj"]),
        ("Заготовительный участок", ["lparts"]),  # DXF деталей лазера (27.11.2026)
        ("Контроль качества", ["-otkj", "-pc"]),
    ],
    # маркетинг (25.11.2026): «Отгрузка» — вкладкой в карточке заказа
    ROLE_MARKETING: [
        ("Заказы", ["itp"]),
        ("Обзор", ["parch"]),
        ("Склад", ["-ship"]),
    ],
    # руководитель производства (25.11.2026)
    ROLE_LEAD: [
        ("Заказы", ["itp", "sum", "stall"]),
        ("Контроль качества", ["-pc", "-otkj"]),  # 25.11.2026: блоком в карточке заказа (по ссылкам открываются)
        ("Склад", ["-ship"]),  # «Отгрузка» — вкладкой в карточке заказа, как у мастера (25.11.2026)
    ],
    # слесари бригад
    ROLE_WELD: [  # 25.11.2026: маршрутная карта → сборка → сверлильная
        ("Производство", ["rcard", "asm", "drill"]),
        ("Контроль качества", ["-otkj", "-pc"]),  # 25.11.2026: в меню не видно — ОТК в строке сборки
    ],
})
ROLE_TITLES = {ROLE_PM: {"parch": "Архив заказов", "ws": "Рабочее пространство",  # «Главная» → 25.11.2026
                         "wsrisk": "Риски запущенных заказов"}}


def _layout(role, modules):
    """Раскладка меню отдела: [(раздел, модуль)] по ROLE_LAYOUT; без раскладки — как в MODULES."""
    lay = ROLE_LAYOUT.get(role)
    if not lay:
        return [(m["sec"], m) for m in modules]
    hide = {i[1:] for _, ids in lay for i in ids if i.startswith("-")}
    pos = {i: (si, ii, sec) for si, (sec, ids) in enumerate(lay) for ii, i in enumerate(ids)}
    key = lambda m: m["id"] if m["id"] in pos else (  # noqa: E731
        "@stations" if m.get("group") == "Ведомости участков" else m["id"])
    placed = [(pos[key(m)], n, m) for n, m in enumerate(modules) if key(m) in pos]
    rest = [m for m in modules if key(m) not in pos and m["id"] not in hide]
    placed.sort(key=lambda x: (x[0][0], x[0][1], x[1]))
    return [(p[2], m) for p, _, m in placed] + [(m["sec"], m) for m in rest]


def menu_context():
    """Передаёт в шаблоны меню по правам отдела и данные полосы «Проект / Выгрузить»."""
    if not current_user.is_authenticated:
        return {}
    sections = []
    titles = ROLE_TITLES.get(current_user.role, {})
    for lay_sec, m in _layout(current_user.role, visible_modules(current_user)):
        if m["id"] in titles:
            m = dict(m, t=titles[m["id"]])
        args = m.get("args", {})
        on = (request.endpoint == m["endpoint"] and all((request.view_args or {}).get(k) == v for k, v in args.items())
              ) or request.endpoint in m.get("also", ())
        item = dict(m, n=_counter(m.get("counter")), on=on, kids=_kids(m.get("kids")),
                    url=url_for(m["endpoint"], **args))
        sec = lay_sec if current_user.role in ROLE_LAYOUT else SEC_MERGE.get(current_user.role, {}).get(m["sec"], m["sec"])
        if not sections or sections[-1][0] != sec:
            sections.append((sec, []))
        sections[-1][1].append(item)
    # группы, сворачиваемые в одну закладку (раскрывается щелчком): ведомости участков (мастер) и группы отдела
    # (ROLE_GROUPS — руководитель проекта); группа из одного пункта не сворачивается
    role_groups = ROLE_GROUPS.get(current_user.role, {})
    for _, items in sections:
        for i in items:
            if i.get("id") in role_groups:
                i["group"], i["plain"] = role_groups[i["id"]], True
        names = []
        for i in items:
            if i.get("group") and i["group"] not in names:
                names.append(i["group"])
        for name in names:
            grouped = [i for i in items if i.get("group") == name]
            if len(grouped) > 1:
                pos = items.index(grouped[0])
                for i in grouped:
                    items.remove(i)
                items.insert(pos, {"group_of": grouped, "t": name, "n": sum(i["n"] or 0 for i in grouped),
                                   "on": any(i["on"] for i in grouped), "plain": grouped[0].get("plain", False)})
    # редкие закладки отдела — одна закладка-страница в конце меню (главный технолог: «Загрузка проекта TRL»
    # = загрузка проекта, сводная, детали ВК на одной странице сворачиваемыми блоками)
    fold = FOLDS.get(current_user.role)
    if fold:
        title, ids, endpoint = fold
        found = {i["id"]: i for _, items in sections for i in items if i.get("id") in ids}
        if found:
            for _, items in sections:
                items[:] = [i for i in items if i.get("id") not in found]
            sections = [s for s in sections if s[1]]
            on = request.endpoint == endpoint or any(i["on"] for i in found.values())
            sections.append(("", [{"id": "fold", "t": title, "url": url_for(endpoint), "n": 0, "kids": [], "on": on}]))
        tail_ids = FOLD_TAIL.get(current_user.role, ())
        tail = [i for _, items in sections for i in items if i.get("id") in tail_ids]
        if tail:
            for _, items in sections:
                items[:] = [i for i in items if i.get("id") not in tail_ids]
            sections = [s for s in sections if s[1]] + [("", tail)]
    # «Мои задачи» (поручения, 24.11.2026): у сотрудника без «Рабочего пространства», когда ему передали задачу
    if not can(current_user, "ws"):
        from .workspace import my_tasks_open

        n_t = my_tasks_open(current_user)
        if n_t or request.endpoint == "ws.my_tasks":
            sections.insert(0, ("Задачи", [{"id": "mytasks", "t": "Мои задачи", "url": url_for("ws.my_tasks"),
                                             "n": n_t, "kids": [], "on": request.endpoint == "ws.my_tasks"}]))
    ctx = {"apl_menu": sections, "export_projects": None}
    if can_export(current_user):
        from .models import Project
        from .summary import project_stats

        stats = project_stats()
        from .itp import pm_sees

        ctx["export_projects"] = [p for p in Project.query.order_by(Project.number) if not stats[p.id].completed
                                  and pm_sees(current_user, p)]  # РП — свои и ничьи
        if current_user.role == ROLE_TECH:  # технолог — только свои проекты (как в «Сводной»)
            ctx["export_projects"] = [p for p in ctx["export_projects"]
                                      if p.launched_by is None or p.launched_by_user(current_user)]
        ctx["export_selected"] = (request.view_args or {}).get("project_id") or request.args.get("project", type=int)
    return ctx
