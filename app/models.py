"""Модели данных."""
from flask_login import UserMixin
from sqlalchemy import UniqueConstraint
from werkzeug.security import check_password_hash, generate_password_hash

from .extensions import db
from .timeutil import now_utc

ROLE_TECH = "technologist"
ROLE_STORE = "storekeeper"
ROLE_QC = "qc"
# Остальные должности из каркаса APL Production (роль = строка, схему БД менять не нужно)
ROLE_PM = "pm"            # Руководитель проекта — видит все рабочие модули
ROLE_LEAD = "lead"        # Руководитель производства
ROLE_BLANK = "blank"      # Мастер заготовительного участка
ROLE_MECH = "mech"        # был отдел «Мехобработка» (упразднён 21.11.2026: оператор лазера — в «Заготовительном участке»)
ROLE_HR = "hr"            # HR (координатор производства)
ROLE_TECHHEAD = "techhead"  # Руководство технологического отдела (главный технолог): смотрит заказы, назначает проверки ОТК
ROLE_WELD = "weld"        # Слесарь-сборщик
ROLE_SVAR = "svar"        # Инженер по сварке
ROLE_IT = "it"            # Сотрудник IT (администрирование)
ROLE_DESIGN = "design"    # Конструктор (конструкторский отдел) — выбирается технологом в изделии
ROLE_SUPPLY = "supply"    # Снабженец — заказывает детали кооперации (ОТК / ОТК(ВК)) до приёмки на складе
ROLE_MARKETING = "marketing"  # Маркетинг — видит загрузку участков и архив проектов
# Участки заготовительного цеха (модули ведомостей заготовок, app/blanks.py): id модуля, название.
# Все рабочие участков — в одном отделе «Заготовительный участок» (blank) с мастером; какую ведомость видит
# рабочий, задаёт IT личными закладками пользователя (UserProfile.custom_modules + UserModule).
# порядок — как в меню мастера (решение владельца 25.11.2026; «Лазерная резка» — первой, отдельный модуль)
STATION_LIST = (("tube", "Трубный лазер"), ("saw", "Пила"), ("shear", "Ножницы"), ("plasma", "Резка плазменная"),
                ("mach", "Механическая обработка"), ("edge", "Кромкогиб"), ("roll", "Вальцы"),
                ("drill", "Сверлильная"),  # СВ — слесари бригад и мастер (24.11.2026)
                ("pickle", "Травление"),  # ТР — мастер (25.11.2026)
                ("abrasive", "Очистка абразивом"))  # АО — мастер (25.11.2026)
ROLE_LABELS = {
    ROLE_DESIGN: "Конструктор", ROLE_SUPPLY: "Снабженец",
    ROLE_TECH: "Технолог", ROLE_STORE: "Кладовщик", ROLE_QC: "ОТК",
    ROLE_PM: "Руководитель проекта", ROLE_LEAD: "Руководитель производства",
    ROLE_BLANK: "Мастер заготовительного участка", ROLE_MECH: "Оператор лазерного станка",
    ROLE_WELD: "Слесарь-сборщик", ROLE_SVAR: "Инженер по сварке", ROLE_IT: "Сотрудник IT",
    ROLE_HR: "Координатор производства", ROLE_TECHHEAD: "Руководитель технологического отдела",
}

# Статусы проекта (вычисляются по деталям, в БД не хранятся)
ST_EMPTY, ST_SHEET, ST_ORDER, ST_RECEIPT, ST_QC, ST_DONE = ("empty", "await_sheet", "await_order", "await_receipt",
                                                             "await_qc", "done")
STATUS_LABELS = {
    ST_EMPTY: "нет деталей кооперации",
    ST_SHEET: "ведомость не отправлена в снабжение",
    ST_ORDER: "ожидает заказа (снабжение)",
    ST_RECEIPT: "ожидает приёмки",
    ST_QC: "ожидает контроля",
    ST_DONE: "детали проверены — можно в работу",
}
STATUS_BADGES = {ST_EMPTY: "secondary", ST_SHEET: "warning text-dark", ST_ORDER: "warning text-dark",
                 ST_RECEIPT: "warning text-dark", ST_QC: "info text-dark", ST_DONE: "success"}
STATUS_CHIPS = {ST_EMPTY: "s-w", ST_SHEET: "s-w", ST_ORDER: "s-w", ST_RECEIPT: "s-w", ST_QC: "s-p",
                ST_DONE: "s-d"}  # плашки каркаса

# Виды уведомлений (цепочка: технолог «Ведомость отправлена» -> снабженец -> кладовщик -> ОТК -> мастер)
KIND_SUPPLY = "supply_request"    # -> снабженцу: технолог отправил ведомость, заказать детали
KIND_DISPATCH = "dispatch_request"  # -> мастеру (после «Заказано»): отправить детали на ВК
KIND_RECEIVE = "receive_request"  # -> кладовщику (после «Отправлено на ВК» от мастера)
KIND_QC = "qc_request"            # -> ОТК
KIND_DONE = "completed"           # -> мастеру заготовительного участка
KIND_IT = "it_unknown_ops"        # -> IT: в проекте работы без справочника / без отдела
KIND_REJECT = "qc_reject"         # -> снабженцу: ОТК — деталь ВК не прошла контроль (вид: qc_reject:<id проверки>)
KIND_LABELS = {KIND_DISPATCH: "Мастеру: отправить детали на ВК", KIND_IT: "IT: работы не в справочнике или без отдела", KIND_SUPPLY: "Снабженцу: в проекте есть детали ВК, заказать", KIND_RECEIVE: "Кладовщику: принять материал",
               KIND_QC: "ОТК: требуется контроль", KIND_DONE: "Мастеру: детали проверены, можно в работу"}


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(64), unique=True, nullable=False)
    full_name = db.Column(db.String(128), default="")
    role = db.Column(db.String(32), nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)

    def set_password(self, raw: str) -> None:
        self.password_hash = generate_password_hash(raw)  # хеш с солью, пароль не хранится

    def check_password(self, raw: str) -> bool:
        return check_password_hash(self.password_hash, raw)

    profile = db.relationship("UserProfile", uselist=False, cascade="all, delete-orphan")
    own_modules = db.relationship("UserModule", cascade="all, delete-orphan")
    org = db.relationship("UserOrg", uselist=False, cascade="all, delete-orphan")
    dept_role = db.relationship("UserRole", uselist=False, cascade="all, delete-orphan")
    extra = db.relationship("UserExtra", uselist=False, cascade="all, delete-orphan")

    @property
    def bookmarks_mode(self) -> str:
        """own — «свои — только отмеченные»; extra — «индивидуальные» (отдел + отмеченные); base — как у отдела."""
        if self.custom_modules:
            return "own"
        return "extra" if self.extra is not None else "base"

    @property
    def extra_modules(self) -> set:
        """Модули, добавленные лично в режиме «Индивидуальные» (иначе пусто)."""
        return {m.module for m in self.own_modules} if self.bookmarks_mode == "extra" else set()

    @property
    def display_name(self) -> str:
        return self.full_name or self.username

    @property
    def is_super(self) -> bool:
        """Суперпользователь (отметка IT «суперпользователь», user_duty «super», 24.11.2026): видит все модули и
        администрирование, может менять всё (проверки прав module / field / role его пропускают)."""
        return any(d.duty == "super" for d in getattr(self, "duties", []) or [])

    # ---- структура отдела (22.11.2026): отдел → начальник / сотрудники → подгруппы. role остаётся кодом,
    # по которому работает логика программы; профиль начальника — отдельная строка department (dept_head).

    @property
    def dept_role_code(self):
        """Роль в отделе (код профиля роли — строка department) или None — базовая роль «Сотрудник» (сам отдел).
        role = код профиля у прежних отделов-руководителей (lead, techhead), иначе роль — в user_role."""
        roles = role_profiles()
        if self.role in roles:
            return self.role
        code = self.dept_role.role_code if self.dept_role else None
        return code if code in roles and roles[code][0] == self.role else None

    @property
    def org_dept(self) -> str:
        """Код отдела, в котором числится сотрудник (для роли с профилем — отдел, к которому профиль привязан)."""
        return role_profiles().get(self.role, (self.role,))[0]

    @property
    def is_head(self) -> bool:
        """Руководитель отдела (роль с отметкой «руководитель»)."""
        code = self.dept_role_code
        return bool(code and role_profiles()[code][1])

    @property
    def role_name(self) -> str:
        """Роль в отделе для людей: «Руководитель», «Сотрудник», «Сотрудник 2»…"""
        code = self.dept_role_code
        return role_profiles()[code][2] if code else "Сотрудник"

    @property
    def access_code(self) -> str:
        """Чьи закладки и права на колонки действуют: профиль роли в отделе (если есть), иначе код отдела.
        role при этом не меняется (на него завязана логика: мастер, слесарь, технолог…)."""
        return self.dept_role_code or self.role

    @property
    def subgroup(self):
        return self.org.subgroup if self.org and not self.is_head else None

    @property
    def subgroup_modules(self):
        """Закладки подгруппы (set) — если у подгруппы они заданы и у человека базовая роль «Сотрудник»;
        None — действуют закладки роли или отдела (роль важнее подгруппы)."""
        if self.dept_role_code is not None:
            return None
        sg = self.subgroup
        mods = {m.module for m in sg.modules} if sg is not None else set()
        return mods or None

    @property
    def restricted(self) -> bool:
        """Видит только свой набор (подгруппы или личный): в чужих модулях отдела ничего не меняет."""
        return self.custom_modules or self.subgroup_modules is not None

    @property
    def position(self) -> str:
        """Должность (необязательно) — отдельно от ФИО."""
        return self.profile.position if self.profile else ""

    @property
    def custom_modules(self) -> bool:
        """True — пользователь видит только закладки, отмеченные IT лично для него (не как весь отдел)."""
        return bool(self.profile and self.profile.custom_modules)

    @property
    def role_label(self) -> str:
        """Название отдела пользователя (для начальника — отдел, а не его профиль; список ведёт IT в «Отделах»)."""
        code = self.org_dept
        dept = Department.query.filter_by(code=code).first()
        return dept.name if dept else ROLE_LABELS.get(code, code)


class UserProfile(db.Model):
    """Должность и «свои закладки» пользователя. Отдельная таблица — миграция таблицы user не нужна."""

    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), primary_key=True)
    position = db.Column(db.String(128), default="")
    custom_modules = db.Column(db.Boolean, default=False, nullable=False)


class UserExtra(db.Model):
    """Режим «Индивидуальные» (22.11.2026): закладки отдела / роли / подгруппы ПЛЮС отмеченные лично (user_module).
    Есть строка — режим включён (если не включены «свои — только отмеченные»)."""

    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), primary_key=True)


class UserModule(db.Model):
    """Закладка (модуль), которую IT включил лично пользователю (действует при «свои» или «индивидуальные»)."""

    __table_args__ = (UniqueConstraint("user_id", "module", name="uq_user_module"),)

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    module = db.Column(db.String(32), nullable=False)


# ---------------------------------------------------------------- структура отделов (22.11.2026)

class DeptHead(db.Model):
    """УСТАРЕЛО с 22.11.2026 (заменена dept_role, данные перенесены seed_org_v2): профиль начальника отдела."""

    code = db.Column(db.String(32), primary_key=True)                           # department.code профиля
    parent_code = db.Column(db.String(32), unique=True, nullable=False)         # department.code отдела


class DeptRole(db.Model):
    """Роль в отделе со своим набором закладок и прав на колонки: отдельная строка department (код профиля),
    привязанная к отделу. Базовая роль «Сотрудник» — сам отдел (строки здесь нет). Роли добавляет IT; одна может быть
    «руководитель» (например «Производство — руководитель», код lead)."""

    code = db.Column(db.String(32), primary_key=True)               # department.code профиля роли
    parent_code = db.Column(db.String(32), nullable=False, index=True)  # department.code отдела
    name = db.Column(db.String(60), nullable=False)                 # «Руководитель», «Сотрудник 2»…
    is_head = db.Column(db.Boolean, default=False, nullable=False)
    sort_order = db.Column(db.Integer, default=0, nullable=False)


class UserRole(db.Model):
    """Роль сотрудника в отделе (если не базовая «Сотрудник» и не прежний отдел-руководитель lead / techhead)."""

    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), primary_key=True)
    role_code = db.Column(db.String(32), nullable=False)            # dept_role.code


class Subgroup(db.Model):
    """Подгруппа отдела (участок, бригада). Ведёт IT. Закладки подгруппы заменяют закладки отдела у её сотрудников."""

    id = db.Column(db.Integer, primary_key=True)
    dept_code = db.Column(db.String(32), nullable=False, index=True)
    name = db.Column(db.String(100), nullable=False)
    sort_order = db.Column(db.Integer, default=0, nullable=False)

    modules = db.relationship("SubgroupModule", cascade="all, delete-orphan", order_by="SubgroupModule.id")
    members = db.relationship("UserOrg", back_populates="subgroup")


class SubgroupModule(db.Model):
    __table_args__ = (UniqueConstraint("subgroup_id", "module", name="uq_subgroup_module"),)

    id = db.Column(db.Integer, primary_key=True)
    subgroup_id = db.Column(db.Integer, db.ForeignKey("subgroup.id"), nullable=False, index=True)
    module = db.Column(db.String(32), nullable=False)


class UserOrg(db.Model):
    """Подгруппа сотрудника (is_head — устарело с 22.11.2026: руководитель — роль, user_role / dept_role)."""

    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), primary_key=True)
    is_head = db.Column(db.Boolean, default=False, nullable=False)
    subgroup_id = db.Column(db.Integer, db.ForeignKey("subgroup.id"))

    subgroup = db.relationship("Subgroup", back_populates="members")
    user = db.relationship("User", viewonly=True)


def role_profiles() -> dict:
    """{код профиля роли: (код отдела, руководитель?, название роли)} — кэш на один HTTP-запрос
    (таблица крошечная, читается на каждой проверке прав)."""
    from flask import has_request_context, request

    load = lambda: {r.code: (r.parent_code, r.is_head, r.name)  # noqa: E731
                    for r in DeptRole.query.order_by(DeptRole.sort_order, DeptRole.name).all()}
    if not has_request_context():
        return load()
    cache = request.__dict__
    if "_apl_roles" not in cache:
        cache["_apl_roles"] = load()
    return cache["_apl_roles"]


def head_parents() -> dict:
    """{код профиля роли: код отдела} — все роли с профилем (не только руководители)."""
    return {c: v[0] for c, v in role_profiles().items()}


def head_codes() -> dict:
    """{код отдела: код профиля роли «руководитель»}."""
    return {v[0]: c for c, v in role_profiles().items() if v[1]}


class Project(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    number = db.Column(db.String(50), unique=True, nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=now_utc, nullable=False)
    created_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    # Номер «раунда» рассылки: растёт, когда в проект добавляют детали после первой рассылки
    cycle = db.Column(db.Integer, default=1, nullable=False)

    created_by = db.relationship("User")

    @property
    def launched_by(self):
        """Кто запустил проект: первым загрузил его файл (или создал проект вручную)."""
        files = sorted((f for f in self.files if f.uploaded_by), key=lambda f: f.id)
        return files[0].uploaded_by if files else self.created_by

    def launched_by_user(self, user) -> bool:
        who = self.launched_by
        return who is not None and user is not None and who.id == user.id

    parts = db.relationship("Part", back_populates="project", cascade="all, delete-orphan", order_by="Part.id")
    notifications = db.relationship(
        "Notification", back_populates="project", cascade="all, delete-orphan", order_by="Notification.id"
    )
    # Производство: изделия проекта (из загруженных Excel) и исходные файлы
    products = db.relationship("Product", back_populates="project", cascade="all, delete-orphan", order_by="Product.id")
    files = db.relationship("ProjectFile", back_populates="project", cascade="all, delete-orphan",
                            order_by="ProjectFile.id.desc()")

    def assembly_ops(self) -> list:
        """Операции СБО всех сборок проекта: [(изделие, позиция, операция СБО), ...] по № компонента."""
        result = []
        for pr in self.products:
            for c in pr.components_sorted:
                for o in c.ops:
                    if o.code == "СБО":
                        result.append((pr, c, o))
        return result

    def op_count(self, code: str) -> tuple:
        """По всем изделиям проекта: (позиций, штук) с операцией code."""
        counts = [p.op_count(code) for p in self.products]
        return sum(c[0] for c in counts), sum(c[1] for c in counts)

    @property
    def sheet_count(self) -> int:
        """Деталей, по которым технолог отправил ведомость в снабжение."""
        return sum(1 for p in self.parts if p.sheet)

    @property
    def ordered_count(self) -> int:
        return sum(1 for p in self.parts if p.order)

    @property
    def received_count(self) -> int:
        return sum(1 for p in self.parts if p.received_at)

    @property
    def inspected_count(self) -> int:
        return sum(1 for p in self.parts if p.inspected_at)

    @property
    def status(self) -> str:
        if not self.parts:
            return ST_EMPTY
        if self.sheet_count < len(self.parts):
            return ST_SHEET
        if self.ordered_count < len(self.parts):
            return ST_ORDER
        if self.received_count < len(self.parts):
            return ST_RECEIPT
        if self.inspected_count < len(self.parts):
            return ST_QC
        return ST_DONE

    @property
    def status_label(self) -> str:
        return STATUS_LABELS[self.status]

    @property
    def status_badge(self) -> str:
        return STATUS_BADGES[self.status]

    @property
    def status_chip(self) -> str:
        return STATUS_CHIPS[self.status]

    @property
    def has_notification_errors(self) -> bool:
        return any(n.status != "sent" for n in self.notifications)


def _q(v) -> float:
    """Количество без хвостов плавающей точки (0.30000000000000004 -> 0.3)."""
    return round(v or 0.0, 6)


class Part(db.Model):
    """Деталь внешней кооперации (ВК). Одна строка = чертёж + материал в части проекта (решение владельца 24.11.2026).
    Приёмка, контроль и выдача — партиями (part_receipt, part_check.qty, part_issue_lot); received_at / inspected_at /
    issue — итог «всё количество»: ставятся и снимаются сами (coop.sync_part)."""

    __table_args__ = (UniqueConstraint("project_id", "drawing_no", "material", name="uq_part_project_drawing_mat"),)

    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    drawing_no = db.Column(db.String(100), nullable=False)
    material = db.Column(db.String(200), default="", nullable=False, server_default="")
    qty_plan = db.Column(db.Float, default=0, nullable=False)
    received_at = db.Column(db.DateTime)        # всё количество на складе (принято, без брака)
    received_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    inspected_at = db.Column(db.DateTime)       # всё количество прошло входной контроль
    inspected_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))

    project = db.relationship("Project", back_populates="parts")
    received_by = db.relationship("User", foreign_keys=[received_by_id])
    inspected_by = db.relationship("User", foreign_keys=[inspected_by_id])
    sheet = db.relationship("PartSheet", uselist=False, cascade="all, delete-orphan")
    order = db.relationship("PartOrder", uselist=False, cascade="all, delete-orphan")
    dispatch = db.relationship("PartDispatch", uselist=False, cascade="all, delete-orphan")  # мастер: отправил на ВК
    issue = db.relationship("PartIssue", uselist=False, cascade="all, delete-orphan")

    @property
    def label(self) -> str:
        """Чертёж и материал (если есть) — для сообщений и писем."""
        return f"{self.drawing_no} ({self.material})" if self.material else self.drawing_no

    @property
    def last_check(self):
        return self.checks[-1] if self.checks else None

    # ---- количества по партиям (решение владельца 24.11.2026)
    @property
    def qty_received(self) -> float:
        """Всего принято складом (все партии, включая потом забракованные)."""
        return _q(sum(r.qty for r in self.receipts))

    @property
    def qty_passed(self) -> float:
        return _q(sum(c.qty_n for c in self.checks if c.verdict == "pass"))

    @property
    def qty_failed(self) -> float:
        return _q(sum(c.qty_n for c in self.checks if c.verdict == "fail"))

    @property
    def qty_wait_qc(self) -> float:
        """На складе, ждёт входного контроля."""
        return max(0.0, _q(self.qty_received - self.qty_passed - self.qty_failed))

    @property
    def fails_to_reorder(self) -> list:
        """Проверки «Не пройден», по которым снабжение ещё не заказало замену."""
        return [c for c in self.checks if c.verdict == "fail" and c.reorder is None]

    @property
    def qty_reorder_need(self) -> float:
        return _q(sum(c.qty_n for c in self.fails_to_reorder))

    @property
    def qty_to_receive(self) -> float:
        """Сколько склад ещё может принять: план минус годное и ждущее контроля, минус брак без повторного заказа."""
        if not self.order:
            return 0.0
        return max(0.0, _q(self.qty_plan - (self.qty_received - self.qty_failed) - self.qty_reorder_need))

    @property
    def qty_issued(self) -> float:
        return _q(sum(x.qty for x in self.issue_lots))

    @property
    def qty_to_issue(self) -> float:
        """Проверено ОТК, но ещё не отдано в бригаду."""
        return max(0.0, _q(self.qty_passed - self.qty_issued))

    @property
    def expected(self) -> str:
        """Ожидаемая дата прихода (гггг-мм-дд): последнего повторного заказа, иначе заказа."""
        re_ = [c.reorder for c in self.checks if c.reorder is not None and c.reorder.expected]
        if re_:
            return re_[-1].expected
        return self.order.expected if self.order else ""

    @property
    def expected_text(self) -> str:
        parts = (self.expected or "").split("-")
        return f"{parts[2]}.{parts[1]}.{parts[0]}" if len(parts) == 3 else ""

    @property
    def rejected(self):
        """Последний брак ОТК, по которому снабжение ещё не заказало замену (деталь — к поставщику)."""
        fails = self.fails_to_reorder
        return fails[-1] if fails else None

    @property
    def history(self) -> list:
        """Все события детали по времени: [(когда, что, кто, подробно)] — приёмки, проверки, повторные заказы, выдачи."""
        ev = []
        if self.order:
            ev.append((self.order.ordered_at, "Заказано", self.order.ordered_by,
                       f"ожидается {self.order.expected_text}" if self.order.expected_text else ""))
        if self.dispatch is not None:
            ev.append((self.dispatch.sent_at, "Отправлено на ВК (мастер)", self.dispatch.sent_by, ""))
        for r in self.receipts:
            ev.append((r.received_at, f"Принято складом: {r.qty:g} шт", r.received_by, ""))
        for c in self.checks:
            if c.verdict == "pass":
                ev.append((c.checked_at, f"Контроль пройден: {c.qty_n:g} шт", c.checked_by, c.note))
            else:
                ev.append((c.checked_at, f"Брак (не пройден): {c.qty_n:g} шт", c.checked_by, f"акт ОТК: {c.note}"))
            if c.reorder is not None:
                ev.append((c.reorder.ordered_at, f"Заказано повторно: {c.qty_n:g} шт", c.reorder.ordered_by,
                           f"ожидается {c.reorder.expected_text}" if c.reorder.expected_text else ""))
        for x in self.issue_lots:
            ev.append((x.issued_at, f"Отдано в бригаду: {x.qty:g} шт", x.issued_by, ""))
        return sorted(ev, key=lambda e: e[0])

    @property
    def stage(self) -> str:
        """Главный шаг детали: sheet — ведомость не отправлена, order — ждёт заказа (или повторного заказа после брака),
        qc — на складе часть ждёт контроля, send — заказано, ждёт «Отправлено на ВК» от мастера, recv — ждёт прихода,
        done — всё количество прошло контроль."""
        if self.inspected_at:
            return "done"
        if self.qty_wait_qc > 0:
            return "qc"
        if not self.order:
            return "order" if self.sheet else "sheet"
        if self.dispatch is None:  # 02.12.2026: заказано, но мастер ещё не отправил детали на ВК — склад не принимает
            return "send"
        if self.qty_reorder_need > 0 and self.qty_to_receive <= 0:
            return "order"
        return "recv"


class PartCheck(db.Model):
    """Входной контроль партии детали ВК (ОТК): «Пройден» / «Не пройден», количество (qty) и текст (при «Не пройден» —
    акт ОТК, обязательно). «Не пройден»: это количество — брак, к поставщику; снабженцу письмо; замену снабжение
    заказывает повторно (part_reorder), склад принимает заново. Запись не меняется (история проверок)."""

    PASS, FAIL = "pass", "fail"

    id = db.Column(db.Integer, primary_key=True)
    part_id = db.Column(db.Integer, db.ForeignKey("part.id"), nullable=False, index=True)
    verdict = db.Column(db.String(8), nullable=False)
    qty = db.Column(db.Float)                      # сколько штук проверено; пусто — старая запись (всё количество)
    note = db.Column(db.Text, default="")          # № протокола / акт ОТК
    checked_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    checked_at = db.Column(db.DateTime, default=now_utc, nullable=False)
    received_at = db.Column(db.DateTime)           # приёмка, которую проверяли (старые записи)
    received_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))

    part = db.relationship("Part", backref=db.backref("checks", cascade="all, delete-orphan", order_by="PartCheck.id"))
    checked_by = db.relationship("User", foreign_keys=[checked_by_id])
    received_by = db.relationship("User", foreign_keys=[received_by_id])
    reorder = db.relationship("PartReorder", uselist=False, back_populates="check", cascade="all, delete-orphan")

    @property
    def qty_n(self) -> float:
        return self.qty if self.qty is not None else (self.part.qty_plan if self.part else 0.0)

    @property
    def status_label(self) -> str:
        """«Принято», «Принято без протокола», «Принято частично», «Несоответствие» (24.11.2026)."""
        if self.verdict != self.PASS:
            return "Несоответствие"
        if self.info is not None and self.info.no_protocol:
            return "Принято без протокола"
        if self.part is not None and self.qty_n < (self.part.qty_plan or 0):
            return "Принято частично"
        return "Принято"


class PartCheckInfo(db.Model):
    """Отметки приёмщика ОТК к проверке детали ВК (24.11.2026): что проверено (количество, комплектность, маркировка,
    внешний вид), «принято без протокола» (явная пометка — протокол подрядчика PDF не прикреплён), выборочная проверка
    (сколько штук осмотрено и обязательная причина). Новая таблица — db.create_all()."""

    check_id = db.Column(db.Integer, db.ForeignKey("part_check.id"), primary_key=True)
    checklist = db.Column(db.String(200), default="")     # через запятую: qty, kit, mark, look
    no_protocol = db.Column(db.Boolean, default=False, nullable=False)
    sample_qty = db.Column(db.Float)                      # выборочно: сколько осмотрено (пусто — сплошная проверка)
    sample_reason = db.Column(db.String(500), default="")

    check = db.relationship("PartCheck", backref=db.backref("info", uselist=False, cascade="all, delete-orphan"))

    CHECKLIST = (("qty", "количество"), ("kit", "комплектность"), ("mark", "маркировка"), ("look", "внешний вид"))


class PartReceipt(db.Model):
    """Партия детали ВК, принятая складом (сколько, когда, кто). Можно принимать частями (решение владельца 24.11.2026).
    Новая таблица — db.create_all()."""

    id = db.Column(db.Integer, primary_key=True)
    part_id = db.Column(db.Integer, db.ForeignKey("part.id"), nullable=False, index=True)
    qty = db.Column(db.Float, nullable=False)
    received_at = db.Column(db.DateTime, default=now_utc, nullable=False)
    received_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))

    part = db.relationship("Part", backref=db.backref("receipts", cascade="all, delete-orphan",
                                                      order_by="PartReceipt.id"))
    received_by = db.relationship("User")


class PartReorder(db.Model):
    """Снабжение заказало замену забракованной партии (по проверке ОТК «Не пройден»), с ожидаемой датой прихода.
    Пока замена не заказана, склад это количество принять не может. Новая таблица — db.create_all()."""

    id = db.Column(db.Integer, primary_key=True)
    check_id = db.Column(db.Integer, db.ForeignKey("part_check.id"), nullable=False, unique=True)
    ordered_at = db.Column(db.DateTime, default=now_utc, nullable=False)
    ordered_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    expected = db.Column(db.String(10), default="")   # гггг-мм-дд

    check = db.relationship("PartCheck", back_populates="reorder")
    ordered_by = db.relationship("User")

    @property
    def expected_text(self) -> str:
        parts = (self.expected or "").split("-")
        return f"{parts[2]}.{parts[1]}.{parts[0]}" if len(parts) == 3 else ""


class PartExclude(db.Model):
    """Технолог убрал деталь из списка ВК (решение владельца 24.11.2026: «эту деталь проверять не надо»). Маршрутка
    не меняется. Повторная загрузка маршрутки деталь в список не добавляет; «Вернуть» — деталь снова в списке ВК.
    Новая таблица — db.create_all()."""

    __table_args__ = (UniqueConstraint("project_id", "drawing_no", "material", name="uq_part_exclude"),)

    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    drawing_no = db.Column(db.String(100), nullable=False)
    material = db.Column(db.String(200), default="", nullable=False)
    qty_plan = db.Column(db.Float, default=0, nullable=False)
    excluded_at = db.Column(db.DateTime, default=now_utc, nullable=False)
    excluded_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))

    project = db.relationship("Project", backref=db.backref("part_excludes", cascade="all, delete-orphan",
                                                            order_by="PartExclude.id"))
    excluded_by = db.relationship("User")

    @property
    def label(self) -> str:
        return f"{self.drawing_no} ({self.material})" if self.material else self.drawing_no


class PartIssueLot(db.Model):
    """Партия детали ВК, отданная мастером в бригаду (можно частями, решение владельца 24.11.2026).
    part_issue — итог «отдано всё». Новая таблица — db.create_all()."""

    id = db.Column(db.Integer, primary_key=True)
    part_id = db.Column(db.Integer, db.ForeignKey("part.id"), nullable=False, index=True)
    qty = db.Column(db.Float, nullable=False)
    issued_at = db.Column(db.DateTime, default=now_utc, nullable=False)
    issued_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))

    part = db.relationship("Part", backref=db.backref("issue_lots", cascade="all, delete-orphan",
                                                      order_by="PartIssueLot.id"))
    issued_by = db.relationship("User")


class PartIssue(db.Model):
    """Мастер заготовительного участка отдал проверенную ОТК деталь в бригаду (последний шаг цепочки кооперации).
    Отдельная таблица — миграция part не нужна."""

    part_id = db.Column(db.Integer, db.ForeignKey("part.id"), primary_key=True)
    issued_at = db.Column(db.DateTime, default=now_utc, nullable=False)
    issued_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))

    issued_by = db.relationship("User")


class PartSheet(db.Model):
    """Технолог отправил ведомость в снабжение (отметка ставится сразу на все детали части проекта).
    Только после этого деталь видна снабжению. Отдельная таблица — миграция part не нужна."""

    part_id = db.Column(db.Integer, db.ForeignKey("part.id"), primary_key=True)
    sent_at = db.Column(db.DateTime, default=now_utc, nullable=False)
    sent_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))

    sent_by = db.relationship("User")


class VkFile(db.Model):
    """PDF технолога к ведомости деталей ВК (25.11.2026): part_id пусто — ко всей ведомости части проекта, иначе — к
    детали. Видят все шаги цепочки: снабжение, склад, ОТК, выдача в бригаду. Файл — instance/uploads/vk/<uuid>.pdf."""

    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id", ondelete="CASCADE"), nullable=False, index=True)
    part_id = db.Column(db.Integer, db.ForeignKey("part.id", ondelete="CASCADE"), index=True)
    original_name = db.Column(db.String(255), nullable=False)
    stored_name = db.Column(db.String(64), unique=True, nullable=False)
    uploaded_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    uploaded_at = db.Column(db.DateTime, default=now_utc, nullable=False)

    project = db.relationship("Project", backref=db.backref("vk_files", cascade="all, delete-orphan",
                                                            order_by="VkFile.id"))
    part = db.relationship("Part", backref=db.backref("vk_files", cascade="all, delete-orphan", order_by="VkFile.id"))
    uploaded_by = db.relationship("User")


class PartDispatch(db.Model):
    """Мастер заготовительного участка отправил детали на внешнюю кооперацию (решение владельца 02.12.2026):
    цепочка ВК — снабжение «Заказано» → мастер «Отправлено на ВК» → склад «Принято» → ОТК → мастер «Отдано в бригаду».
    Нет записи = склад деталь принять не может. Новая таблица — db.create_all(), миграция не нужна."""

    part_id = db.Column(db.Integer, db.ForeignKey("part.id"), primary_key=True)
    sent_at = db.Column(db.DateTime, default=now_utc, nullable=False)
    sent_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))

    sent_by = db.relationship("User")


class PartOrder(db.Model):
    """Отметка снабженца «Заказано» по детали кооперации. Отдельная таблица — db.create_all() создаёт её сам,
    миграция таблицы part не нужна. Нет записи = ещё не заказано (склад принять не может)."""

    part_id = db.Column(db.Integer, db.ForeignKey("part.id"), primary_key=True)
    ordered_at = db.Column(db.DateTime, default=now_utc, nullable=False)
    ordered_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    expected = db.Column(db.String(10), default="")   # ожидаемая дата прихода, гггг-мм-дд (необязательно)
    note = db.Column(db.String(200), default="")

    ordered_by = db.relationship("User")

    @property
    def expected_text(self) -> str:
        parts = (self.expected or "").split("-")
        return f"{parts[2]}.{parts[1]}.{parts[0]}" if len(parts) == 3 else ""


class Notification(db.Model):
    """Лог писем. Строка на (проект, вид, раунд) — уникальность гарантирует «одно письмо один раз»."""

    __table_args__ = (UniqueConstraint("project_id", "kind", "cycle", name="uq_notification_once"),)

    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    kind = db.Column(db.String(32), nullable=False)
    cycle = db.Column(db.Integer, default=1, nullable=False)
    to_addr = db.Column(db.String(200), nullable=False)
    subject = db.Column(db.String(300), nullable=False)
    body = db.Column(db.Text, nullable=False)  # хранится, чтобы можно было повторить отправку
    status = db.Column(db.String(16), default="pending", nullable=False)  # pending | sent | error
    error = db.Column(db.Text, default="")
    attempts = db.Column(db.Integer, default=0, nullable=False)
    created_at = db.Column(db.DateTime, default=now_utc, nullable=False)
    sent_at = db.Column(db.DateTime)

    project = db.relationship("Project", back_populates="notifications")

    @property
    def kind_label(self) -> str:
        if self.kind.startswith(KIND_REJECT):
            return "Снабженцу: брак детали ВК — вернуть поставщику"
        if self.kind.startswith("qc_recv"):
            return "ОТК: детали ВК приняты на склад — проверить"
        if self.kind.startswith("qc_pass"):
            return "Мастеру: детали ВК прошли контроль — можно отдать в бригаду"
        if self.kind.startswith("receive_request"):
            return "Кладовщику: принять материал (мастер отправил детали на ВК)"
        if self.kind.startswith("reorder"):
            return "Кладовщику: заказана замена бракованных деталей ВК"
        if self.kind.startswith("q:"):
            return "Вопрос по чертежу (из «Маршрутной карты»)"
        if self.kind.startswith("aarch:"):
            return "Предупреждение: через 2 дня работы закроются сами (автоархивирование)"
        if self.kind.startswith("ship_photo"):
            return "ОТК: скоро отгрузка — сделать фотографии"
        if self.kind.startswith("plan_missing"):
            return "Не заданы плановые даты этапов (руководителю проекта / маркетингу)"
        if self.kind.startswith("move:"):
            return "Логисту деталей: переместить детали в бригаду"
        if self.kind.startswith("otk_present"):
            return "ОТК: позиция предъявлена — провести контроль"
        if self.kind.startswith("otk_remind"):
            return "ОТК: напоминание — позиция ждёт контроля 2 дня"
        if self.kind.startswith("otk_late"):
            who = {"pm": "руководителю проекта", "lead": "руководителю производства", "master": "мастеру"}
            return f"ОТК 4 дня не проверил позицию — {who.get(self.kind.rsplit(':', 1)[-1], 'руководству')}"
        return KIND_LABELS.get(self.kind, self.kind)


# ---------------------------------------------------------------- производство: изделие -> позиции -> операции

class Product(db.Model):
    """Изделие (один файл Excel = одно изделие). Шапка файла: код, наименование, партнёр, заказ, даты."""

    __table_args__ = (UniqueConstraint("project_id", "code", name="uq_product_project_code"),)

    # подпись в шапке файла -> поле
    HEADER_FIELDS = {"Код": "code", "Наименование": "name", "Количество": "qty_text", "Вес": "weight_text",
                     "Партнер": "partner", "Заказ": "order_no", "Заказ партнера": "partner_order",
                     "Дата отгрузки": "ship_date", "Партия": "batch", "Дата выпуска": "release_date"}

    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    code = db.Column(db.String(64), nullable=False, default="")
    name = db.Column(db.String(300), default="")
    qty_text = db.Column(db.String(64), default="")
    weight_text = db.Column(db.String(64), default="")
    partner = db.Column(db.String(200), default="")
    order_no = db.Column(db.String(64), default="")
    partner_order = db.Column(db.String(128), default="")
    ship_date = db.Column(db.String(20), default="")      # как в файле: дд.мм.гггг
    batch = db.Column(db.String(32), default="")
    release_date = db.Column(db.String(20), default="")
    technologist = db.Column(db.String(128), default="")  # «Исполнитель» внизу файла (показывается как «Конструктор»)
    created_at = db.Column(db.DateTime, default=now_utc, nullable=False)
    updated_at = db.Column(db.DateTime, default=now_utc, onupdate=now_utc, nullable=False)

    project = db.relationship("Project", back_populates="products")
    components = db.relationship("Component", back_populates="product", cascade="all, delete-orphan",
                                 order_by="Component.row_order")
    files = db.relationship("ProjectFile", back_populates="product", order_by="ProjectFile.id.desc()")
    designer_link = db.relationship("ProductDesigner", uselist=False, cascade="all, delete-orphan")

    @property
    def designer(self):
        """Конструктор, выбранный технологом (пользователь конструкторского отдела) или None."""
        return self.designer_link.user if self.designer_link else None

    @property
    def technologist_name(self) -> str:
        """Технолог = ФИО пользователя, который первым загрузил файл изделия в систему.
        Если загрузивший неизвестен (старые данные) — «Исполнитель» из Excel."""
        uploaders = [f.uploaded_by for f in reversed(self.files) if f.uploaded_by]
        return uploaders[0].display_name if uploaders else (self.technologist or "")

    @property
    def designer_name(self) -> str:
        """Конструктор = выбранный технологом работник конструкторского отдела.
        Пока не выбран — «Исполнитель» из Excel (если он не совпадает с технологом)."""
        if self.designer:
            return self.designer.display_name
        name = self.technologist or ""
        return "" if name == self.technologist_name else name

    @property
    def components_sorted(self):
        """Позиции по № компонента (сквозная нумерация 1, 2, 3 …); без номера — в конце, в порядке загрузки."""
        return sorted(self.components, key=lambda c: (not c.nr.isdigit(), int(c.nr) if c.nr.isdigit() else 0,
                                                      c.row_order))

    def op_count(self, code: str) -> tuple:
        """Сколько деталей идёт через операцию: (позиций, штук). code — нормализованный код (ЛР, ТЛ, П…)."""
        comps = [c for c in self.components if any(o.code == code for o in c.ops)]
        return len(comps), sum(c.qty or 0 for c in comps)


class Component(db.Model):
    """Позиция изделия: деталь, сборка или покупное. Ключ — (Nr ком., код детали)."""

    __table_args__ = (UniqueConstraint("product_id", "nr", "code", name="uq_component_product_nr_code"),)

    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey("product.id"), nullable=False, index=True)
    nr = db.Column(db.String(20), nullable=False, default="")   # Nr ком.
    code = db.Column(db.String(120), nullable=False)            # Код изд. / номер чертежа
    name = db.Column(db.String(300), default="")
    level = db.Column(db.Integer)                               # Nr уровня (есть только в «Маршруте по компонентам»)
    material = db.Column(db.String(300), default="")
    blank = db.Column(db.String(120), default="")               # заготовка: 3760.4*1990, Ø1300/Ø1200, L=380
    qty = db.Column(db.Float)
    weight = db.Column(db.Float)
    mat_note = db.Column(db.String(300), default="")
    note = db.Column(db.String(300), default="")
    serials = db.Column(db.String(200), default="")
    cert = db.Column(db.String(200), default="")
    ctype = db.Column(db.String(64), default="")                # Тип: 04 Detailid, 06 Sborka, 01 Tooraine…
    uid = db.Column(db.String(16), unique=True, index=True)       # индивидуальный номер детали (QR-наклейка; в полной версии пока не используется)
    row_order = db.Column(db.Integer, default=0, nullable=False)

    product = db.relationship("Product", back_populates="components")
    ops = db.relationship("ComponentOperation", back_populates="component", cascade="all, delete-orphan",
                          order_by="ComponentOperation.id")
    otk_entry = db.relationship("OtkEntry", back_populates="component", uselist=False, cascade="all, delete-orphan")

    @property
    def is_assembly(self) -> bool:
        """Сборка = в маршруте есть операция СБО (слесарно-сборочная)."""
        return any(o.code == "СБО" for o in self.ops)

    @property
    def ops_sorted(self):
        """Операции по порядку (если порядок известен), иначе — как загружены."""
        return sorted(self.ops, key=lambda o: (o.seq is None, o.seq or 0, o.id or 0))


class ComponentChange(db.Model):
    """Изменение позиции при повторной загрузке файла изделия (22.11.2026): поле, было → стало, когда, каким файлом.
    field: поле позиции (material, qty…), «ops» — маршрут (добавлена работа / изменён план), «__new__» — новая позиция.
    В таблице изделия изменённые ячейки подсвечиваются, у позиции — «изменено ДД.ММ»."""

    id = db.Column(db.Integer, primary_key=True)
    component_id = db.Column(db.Integer, db.ForeignKey("component.id"), nullable=False, index=True)
    field = db.Column(db.String(20), nullable=False)
    old = db.Column(db.String(300), default="")
    new = db.Column(db.String(300), default="")
    changed_at = db.Column(db.DateTime, default=now_utc, nullable=False)
    file_name = db.Column(db.String(255), default="")

    component = db.relationship("Component", backref=db.backref("changes", cascade="all, delete-orphan",
                                                                order_by="ComponentChange.id"))


class ComponentOperation(db.Model):
    """Операция (работа) по позиции. Код хранится нормализованным, исходное написание — в code_raw."""

    id = db.Column(db.Integer, primary_key=True)
    component_id = db.Column(db.Integer, db.ForeignKey("component.id"), nullable=False, index=True)
    seq = db.Column(db.Integer)                         # порядок в маршруте детали (если есть в файле)
    code = db.Column(db.String(40), nullable=False, index=True)
    code_raw = db.Column(db.String(60), nullable=False)
    qty_plan = db.Column(db.Float)
    qty_fact = db.Column(db.Float)                      # факт «из файла» (Контроль производства)
    fact_worker = db.Column(db.String(128), default="")  # работник «из файла» — не пользователь системы
    plan_date = db.Column(db.String(20), default="")
    done_at = db.Column(db.DateTime)                    # отметка пользователя системы (лазер, ведомости участков)
    done_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))

    component = db.relationship("Component", back_populates="ops")
    done_by = db.relationship("User")
    marks = db.relationship("ComponentOperationMark", cascade="all, delete-orphan",
                            order_by="ComponentOperationMark.id")

    @property
    def required_depts(self) -> list:
        """Отделы, которые должны отметить эту работу (из справочника «Операции и отделы»)."""
        op = Operation.query.filter_by(code=self.code).first()
        return op.dept_codes if op else []

    @property
    def state(self) -> str:
        """d — выполнено, p — частично, w — ожидает (классы плашек каркаса).
        Несколько отделов у операции: выполнено, когда отметили все; отметил кто-то один — частично."""
        if self.done_at or (self.qty_fact and self.qty_plan and self.qty_fact >= self.qty_plan):
            return "d"
        if self.marks:
            required = set(self.required_depts)
            return "d" if required and required <= {m.dept_code for m in self.marks} else "p"
        return "p" if self.qty_fact else "w"


class ProductDesigner(db.Model):
    """Конструктор изделия (выбирает технолог). Отдельная таблица — db.create_all() создаёт её сам,
    миграция существующей таблицы product не нужна."""

    product_id = db.Column(db.Integer, db.ForeignKey("product.id"), primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    set_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    set_at = db.Column(db.DateTime, default=now_utc, onupdate=now_utc, nullable=False)

    user = db.relationship("User", foreign_keys=[user_id])
    set_by = db.relationship("User", foreign_keys=[set_by_id])


class ProjectFile(db.Model):
    """Исходный Excel, из которого загружено изделие. Файл лежит в instance/uploads под случайным именем."""

    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    product_id = db.Column(db.Integer, db.ForeignKey("product.id"), index=True)
    original_name = db.Column(db.String(255), nullable=False)
    stored_name = db.Column(db.String(64), unique=True, nullable=False)
    size = db.Column(db.Integer, default=0)
    fmt = db.Column(db.String(16), default="")
    uploaded_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    uploaded_at = db.Column(db.DateTime, default=now_utc, nullable=False)

    project = db.relationship("Project", back_populates="files")
    product = db.relationship("Product", back_populates="files")
    uploaded_by = db.relationship("User")


# ---------------------------------------------------------------- администрирование (раздел IT)

class Department(db.Model):
    """Отдел предприятия. code совпадает с User.role: отдел пользователя определяет его меню и задачи."""

    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(32), unique=True, nullable=False)
    name = db.Column(db.String(100), nullable=False)
    sort_order = db.Column(db.Integer, default=0, nullable=False)


class ModuleAccess(db.Model):
    """Права доступа: какой отдел видит какой рабочий модуль (галочка в «Правах доступа»)."""

    __table_args__ = (UniqueConstraint("module", "dept_code", name="uq_module_access"),)

    id = db.Column(db.Integer, primary_key=True)
    module = db.Column(db.String(32), nullable=False)
    dept_code = db.Column(db.String(32), nullable=False)


class Operation(db.Model):
    """Справочник работ (из «Услуги и работы», группа 03) и отдел, который их выполняет."""

    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(40), unique=True, nullable=False)   # нормализованный: ИC -> ИС, без пробелов
    code_raw = db.Column(db.String(60), nullable=False)            # как в файле: «ВК(ЛР ТРУБ)»
    name_en = db.Column(db.String(200), default="")
    name_ru = db.Column(db.String(200), default="")
    group_code = db.Column(db.String(10), default="")
    active = db.Column(db.Boolean, default=True, nullable=False)    # нет в последнем файле — не удаляется, а неактивна
    dept_code = db.Column(db.String(32))                           # отдел; пусто — «не назначен»
    dept_confirmed = db.Column(db.Boolean, default=False, nullable=False)  # False — предварительное назначение
    source = db.Column(db.String(16), default="file")              # file | manual
    updated_at = db.Column(db.DateTime, default=now_utc, onupdate=now_utc, nullable=False)

    depts = db.relationship("OperationDept", cascade="all, delete-orphan", order_by="OperationDept.id")

    @property
    def name(self) -> str:
        return self.name_ru or self.name_en

    @property
    def dept_codes(self) -> list:
        return [d.dept_code for d in self.depts]

    def set_depts(self, codes: list) -> None:
        """Отделы операции (один или несколько). dept_code = первый отдел — для фильтров и счётчиков."""
        keep = [d for d in self.depts if d.dept_code in codes]
        have = {d.dept_code for d in keep}
        self.depts = keep + [OperationDept(dept_code=c) for c in codes if c not in have]
        self.depts.sort(key=lambda d: codes.index(d.dept_code))
        self.dept_code = codes[0] if codes else None


class OperationDept(db.Model):
    """Отдел операции. У одной операции может быть несколько отделов (например ВИК — Сварочный отдел и ОТК):
    каждый отдел отмечает своё, операция выполнена, когда отметили все."""

    __table_args__ = (UniqueConstraint("operation_id", "dept_code", name="uq_operation_dept"),)

    id = db.Column(db.Integer, primary_key=True)
    operation_id = db.Column(db.Integer, db.ForeignKey("operation.id"), nullable=False, index=True)
    dept_code = db.Column(db.String(32), nullable=False)


class OtkEntry(db.Model):
    """Строка «Журнала предъявления» ОТК (QSP 08.02.F4) — позиция изделия, которую нужно предъявить ОТК.

    source: auto — в маршруте есть работа, которую IT назначил отделу ОТК (пенетрант, магнитоскопия…);
            pm   — сборку добавил руководитель проекта галочкой.
    Колонки журнала разнесены: кто/когда предъявил, заключение ОТК, решения конструктора и технолога — у каждого
    свои ФИО (из логина), дата и время. Отдельная таблица — миграция существующих таблиц не нужна."""

    PASS, REWORK, FAIL = "Проверка пройдена", "Нуждается в доработке", "Не пройдена — доработать и предъявить повторно"
    VERDICTS = (PASS, REWORK, FAIL)  # выбирает контролёр ОТК

    id = db.Column(db.Integer, primary_key=True)
    component_id = db.Column(db.Integer, db.ForeignKey("component.id"), unique=True, nullable=False)
    source = db.Column(db.String(8), default="auto", nullable=False)
    added_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    added_at = db.Column(db.DateTime, default=now_utc, nullable=False)
    plan_date = db.Column(db.String(10), default="")          # плановая дата проверки ОТК (ставит РП), гггг-мм-дд
    qty = db.Column(db.Float)                                   # пусто — количество позиции из файла
    presented_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    presented_at = db.Column(db.DateTime)
    verdict = db.Column(db.String(20), default="")             # Принято / Не принято
    verdict_note = db.Column(db.String(500), default="")
    qc_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    qc_at = db.Column(db.DateTime)
    designer_decision = db.Column(db.String(500), default="")
    designer_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    designer_at = db.Column(db.DateTime)
    tech_decision = db.Column(db.String(500), default="")
    tech_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    tech_at = db.Column(db.DateTime)

    component = db.relationship("Component", back_populates="otk_entry")
    added_by = db.relationship("User", foreign_keys=[added_by_id])
    presented_by = db.relationship("User", foreign_keys=[presented_by_id])
    qc_by = db.relationship("User", foreign_keys=[qc_by_id])
    designer_by = db.relationship("User", foreign_keys=[designer_by_id])
    tech_by = db.relationship("User", foreign_keys=[tech_by_id])

    USER_COLUMNS = ("added_by_id", "presented_by_id", "qc_by_id", "designer_by_id", "tech_by_id")

    @property
    def qty_shown(self):
        return self.qty if self.qty is not None else self.component.qty

    @property
    def has_data(self) -> bool:
        """В строке уже что-то отмечено — убирать её из журнала автоматически нельзя."""
        return bool(self.presented_at or self.qc_at or self.designer_at or self.tech_at or self.plan_date
                    or self.qty is not None or any(c.presented_at or c.attempts or c.removed_at for c in self.checks))

    @property
    def active_checks(self) -> list:
        return [c for c in self.checks if c.removed_at is None]

    @property
    def status(self) -> str:
        """Общий статус предъявления (24.11.2026): removed — все проверки сняты; nc — несоответствие (хотя бы одна
        проверка не пройдена); done — все проверки пройдены; check — ожидает завершения контроля (что-то предъявлено
        или уже проверено); wait — ждёт предъявления (дата есть); nodate — дата не назначена."""
        act = self.active_checks
        if not act:
            return "removed" if self.checks else ("nodate" if not self.plan_date else "wait")
        kinds = [c.kind for c in act]
        if "fail" in kinds:
            return "nc"
        if all(k == "pass" for k in kinds):
            return "done"
        if any(c.presented_at for c in act) or any(kinds):
            return "check"
        return "wait" if self.plan_date else "nodate"

    STATUS_LABELS = {"nodate": "Дата не назначена", "wait": "Ждёт предъявления", "check": "Ожидает завершения контроля",
                     "done": "Проверка пройдена", "nc": "Несоответствие", "removed": "Проверки сняты"}

    @property
    def status_label(self) -> str:
        return self.STATUS_LABELS[self.status]

    @property
    def verdict_kind(self) -> str:
        """pass | rework | fail | "" (старые записи: «Принято» = pass, «Не принято» = rework)."""
        return {self.PASS: "pass", "Принято": "pass", self.REWORK: "rework", "Не принято": "rework",
                self.FAIL: "fail", "Не пройдена": "fail",
                "Не пройдена — изготовить заново": "fail"}.get(self.verdict or "", "")

    @property
    def needs_decisions(self) -> bool:
        """Решения конструктора и технолога нужны при несоответствии: хотя бы одна проверка «Нуждается в доработке» /
        «Не пройдена» (старые строки без проверок — по заключению строки)."""
        if self.checks:
            return any(c.kind == "fail" for c in self.active_checks)
        return self.verdict_kind in ("rework", "fail")

    @property
    def plan_text(self) -> str:
        parts = (self.plan_date or "").split("-")
        return f"{parts[2]}.{parts[1]}.{parts[0]}" if len(parts) == 3 else ""


class OtkAttempt(db.Model):
    """Прошлая проверка позиции журнала ОТК (до повторного предъявления после доработки): кто предъявил,
    заключение, № акта, решения. Текущая проверка — в самой строке otk_entry."""

    id = db.Column(db.Integer, primary_key=True)
    entry_id = db.Column(db.Integer, db.ForeignKey("otk_entry.id"), nullable=False, index=True)
    n = db.Column(db.Integer, nullable=False)                 # номер проверки: 1, 2, …
    presented_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    presented_at = db.Column(db.DateTime)
    verdict = db.Column(db.String(60), default="")
    verdict_note = db.Column(db.String(500), default="")
    act_no = db.Column(db.String(80), default="")
    qc_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    qc_at = db.Column(db.DateTime)
    designer_decision = db.Column(db.String(500), default="")
    designer_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    designer_at = db.Column(db.DateTime)
    tech_decision = db.Column(db.String(500), default="")
    tech_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    tech_at = db.Column(db.DateTime)

    entry = db.relationship("OtkEntry", backref=db.backref("attempts", cascade="all, delete-orphan",
                                                           order_by="OtkAttempt.n"))
    presented_by = db.relationship("User", foreign_keys=[presented_by_id])
    qc_by = db.relationship("User", foreign_keys=[qc_by_id])
    designer_by = db.relationship("User", foreign_keys=[designer_by_id])
    tech_by = db.relationship("User", foreign_keys=[tech_by_id])


class OtkAct(db.Model):
    """№ акта проверки, который ОТК пишет вместе с заключением в журнале предъявления.
    Отдельная таблица — миграция существующей таблицы otk_entry не нужна."""

    entry_id = db.Column(db.Integer, db.ForeignKey("otk_entry.id"), primary_key=True)
    act_no = db.Column(db.String(80), default="")

    entry = db.relationship("OtkEntry", backref=db.backref("act", uselist=False, cascade="all, delete-orphan"))


# ---------------------------------------------------------------- журнал QSP 08.02.F4: проверки по видам (24.11.2026)

QSP_TABS = (("vik", "Визуальный и измерительный"), ("ndt", "Неразрушающий"), ("test", "Испытания"),
            ("dim", "Размеры и прочие"))


class OpConfig(db.Model):
    """Настройки кода работы, которые IT ставит в «Операциях и отделах» (24.11.2026), — без доработки программы:
    * журнал QSP 08.02.F4: qsp_tab (пусто — не в журнале; vik / ndt / test / dim — вкладка), removable — ОТК может убрать
      проверку «не выполняем» (УЗК, МПД, ГАМ), needs_pdf — «Годно» только с PDF (габаритный контроль), closes_op —
      «Годно» закрывает саму работу маршрута (работы ОТК — да; испытания выполняет производство — нет);
    * external — работу выполняет подрядчик: деталь с ней — внешняя кооперация, идёт в приёмку ВК (ОК, ГЦ, ХЦ, ТО, Д).
    Новая таблица — db.create_all()."""

    code = db.Column(db.String(40), primary_key=True)          # нормализованный код работы
    qsp_tab = db.Column(db.String(8), default="")
    removable = db.Column(db.Boolean, default=False, nullable=False)
    needs_pdf = db.Column(db.Boolean, default=False, nullable=False)
    closes_op = db.Column(db.Boolean, default=True, nullable=False)
    external = db.Column(db.Boolean, default=False, nullable=False)


class OpReceiver(db.Model):
    """Приёмщик ОТК для работы кооперации (IT в «Операциях и отделах»; можно нескольких): у него детали с этой работой —
    во вкладке «Мои приёмки». Нет приёмщика — приёмку видят все сотрудники ОТК («Не назначен исполнитель»)."""

    __table_args__ = (UniqueConstraint("code", "user_id", name="uq_op_receiver"),)

    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(40), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)

    user = db.relationship("User")


class UserDuty(db.Model):
    """Обязанность пользователя, которую отмечает IT в карточке (24.11.2026):
    «qc:<код>» — направление специалиста ОТК (ВИК, ДСЦ, УЗК, МПД, ГАМ, ОТК — габариты, ИГ/ИП/ИС — испытания);
    «plan» — может ставить плановые даты проверок ОТК (по своим изделиям / заказам);
    «weld_ctrl» — сварочный контролёр (производственный контроль). Новая таблица — db.create_all()."""

    __table_args__ = (UniqueConstraint("user_id", "duty", name="uq_user_duty"),)

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    duty = db.Column(db.String(48), nullable=False)

    user = db.relationship("User", backref=db.backref("duties", cascade="all, delete-orphan"))


class OtkCheck(db.Model):
    """Проверка одного вида контроля внутри предъявления (строки otk_entry). Источник: route — вид есть в маршруте;
    request — по запросу (галочка «Предъявить в ОТК» с выбором вида); none — перенесено без вида («Вид не указан»,
    ОТК выбирает вид). Текущий результат — последняя действующая попытка (otk_check_attempt). Снятие — removed_*
    (УЗК / МПД / ГАМ «не выполняем» или отмена ошибочного запроса): запись остаётся."""

    id = db.Column(db.Integer, primary_key=True)
    entry_id = db.Column(db.Integer, db.ForeignKey("otk_entry.id"), nullable=False, index=True)
    code = db.Column(db.String(40), default="", nullable=False)   # нормализованный код вида; "" — вид не указан
    source = db.Column(db.String(8), default="route", nullable=False)
    requested_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    requested_at = db.Column(db.DateTime, default=now_utc, nullable=False)
    comment = db.Column(db.String(500), default="")
    assignee_id = db.Column(db.Integer, db.ForeignKey("user.id"))  # назначенный специалист (переназначение)
    presented_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    presented_at = db.Column(db.DateTime)
    removed_at = db.Column(db.DateTime)
    removed_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    removed_reason = db.Column(db.String(500), default="")

    entry = db.relationship("OtkEntry", backref=db.backref("checks", cascade="all, delete-orphan",
                                                           order_by="OtkCheck.id"))
    requested_by = db.relationship("User", foreign_keys=[requested_by_id])
    assignee = db.relationship("User", foreign_keys=[assignee_id])
    presented_by = db.relationship("User", foreign_keys=[presented_by_id])
    removed_by = db.relationship("User", foreign_keys=[removed_by_id])

    @property
    def active(self) -> bool:
        return self.removed_at is None

    @property
    def result(self):
        """Действующая (не отменённая) попытка текущего предъявления, если заключение уже есть."""
        cur = [a for a in self.attempts if a.cancelled_at is None and a.n == self.round]
        return cur[-1] if cur else None

    @property
    def round(self) -> int:
        """Номер текущей проверки этого вида (1, 2…): растёт при повторном предъявлении после несоответствия."""
        return max([a.n for a in self.attempts if a.closed] + [0]) + 1 if self.attempts else 1

    @property
    def kind(self) -> str:
        """pass | fail | "" — результат текущей проверки."""
        r = self.result
        return r.kind if r is not None else ""

    @property
    def status(self) -> str:
        """removed | nokind | wait | check | pass | fail."""
        if self.removed_at:
            return "removed"
        if self.kind:
            return self.kind
        if not self.code:
            return "nokind"
        return "check" if self.presented_at else "wait"


class OtkCheckAttempt(db.Model):
    """Заключение по проверке одного вида (история повторов: n = номер проверки). Ошибочная отметка не удаляется —
    отменяется с причиной (cancelled_*). closed — проверка завершена несоответствием и позиция предъявлена повторно."""

    id = db.Column(db.Integer, primary_key=True)
    check_id = db.Column(db.Integer, db.ForeignKey("otk_check.id"), nullable=False, index=True)
    n = db.Column(db.Integer, nullable=False, default=1)
    verdict = db.Column(db.String(60), nullable=False)          # OtkEntry.VERDICTS
    act_no = db.Column(db.String(80), default="")
    note = db.Column(db.String(500), default="")
    qc_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    qc_at = db.Column(db.DateTime, default=now_utc, nullable=False)
    presented_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    presented_at = db.Column(db.DateTime)
    closed = db.Column(db.Boolean, default=False, nullable=False)
    cancelled_at = db.Column(db.DateTime)
    cancelled_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    cancelled_reason = db.Column(db.String(500), default="")

    check = db.relationship("OtkCheck", backref=db.backref("attempts", cascade="all, delete-orphan",
                                                           order_by="OtkCheckAttempt.id"))
    qc_by = db.relationship("User", foreign_keys=[qc_by_id])
    presented_by = db.relationship("User", foreign_keys=[presented_by_id])
    cancelled_by = db.relationship("User", foreign_keys=[cancelled_by_id])

    @property
    def kind(self) -> str:
        return {OtkEntry.PASS: "pass", "Принято": "pass"}.get(self.verdict, "fail" if self.verdict else "")


class QcFile(db.Model):
    """Файл контроля (только PDF): габаритный контроль ОТК с нанесёнными размерами (kind=otk) или протокол подрядчика
    по покрытию / термообработке детали ВК (kind=coop). Один файл — к нескольким проверкам (qc_file_link).
    Хранится в instance/uploads/qc/<stored_name>. Новая таблица — db.create_all()."""

    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    kind = db.Column(db.String(8), default="otk", nullable=False)
    original_name = db.Column(db.String(255), nullable=False)
    stored_name = db.Column(db.String(64), unique=True, nullable=False)
    revision = db.Column(db.String(40), default="")              # ревизия чертежа
    uploaded_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    uploaded_at = db.Column(db.DateTime, default=now_utc, nullable=False)

    project = db.relationship("Project", backref=db.backref("qc_files", cascade="all, delete-orphan",
                                                            order_by="QcFile.id"))
    uploaded_by = db.relationship("User")


class QcFileLink(db.Model):
    """Привязка файла к проверке журнала (по номеру попытки) или к проверке детали ВК (part_check)."""

    id = db.Column(db.Integer, primary_key=True)
    file_id = db.Column(db.Integer, db.ForeignKey("qc_file.id"), nullable=False, index=True)
    check_id = db.Column(db.Integer, db.ForeignKey("otk_check.id"), index=True)
    n = db.Column(db.Integer)                                     # номер проверки вида (попытка)
    part_check_id = db.Column(db.Integer, db.ForeignKey("part_check.id"), index=True)

    file = db.relationship("QcFile", backref=db.backref("links", cascade="all, delete-orphan"))
    check = db.relationship("OtkCheck", backref=db.backref("file_links", cascade="all, delete-orphan"))
    part_check = db.relationship("PartCheck", backref=db.backref("file_links", cascade="all, delete-orphan"))


# ---------------------------------------------------------------- производственный контроль и самоконтроль (24.11.2026)

PC_LEVELS = (("", "только самоконтроль"), ("master", "контроль мастера"), ("master_opt", "мастер выборочно"),
             ("weld", "сварочный контролёр"), ("weld_opt", "сварочный контролёр выборочно"))


class PcRule(db.Model):
    """Контрольная точка кода работы (IT, «Операции и отделы»): самоконтроль исполнителя — это его отметка
    «выполнено» (подпись self_label, нажимать ничего не нужно); вторая отметка — level: master (мастер подтверждает),
    master_opt (мастер выборочно — не обязательно, задач не создаёт), weld (сварочный контролёр; alt_master — мастер
    как допустимая замена). Новая таблица — db.create_all()."""

    code = db.Column(db.String(40), primary_key=True)
    self_label = db.Column(db.String(80), default="Операция выполнена")
    level = db.Column(db.String(12), default="")
    label = db.Column(db.String(80), default="")
    alt_master = db.Column(db.Boolean, default=False, nullable=False)


class PcMark(db.Model):
    """Отметка контроля (мастера или сварочного контролёра) по работе позиции: кто, когда. Не заменяет ОТК и не
    является предъявлением в журнал QSP. Ошибочная — отменяется с причиной (запись остаётся)."""

    id = db.Column(db.Integer, primary_key=True)
    op_id = db.Column(db.Integer, db.ForeignKey("component_operation.id"), nullable=False, index=True)
    level = db.Column(db.String(12), nullable=False)          # master | weld
    label = db.Column(db.String(80), default="")
    by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    at = db.Column(db.DateTime, default=now_utc, nullable=False)
    cancelled_at = db.Column(db.DateTime)
    cancelled_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    cancelled_reason = db.Column(db.String(500), default="")

    op = db.relationship("ComponentOperation", backref=db.backref("pc_marks", cascade="all, delete-orphan",
                                                                  order_by="PcMark.id"))
    by = db.relationship("User", foreign_keys=[by_id])
    cancelled_by = db.relationship("User", foreign_keys=[cancelled_by_id])


class NcCategory(db.Model):
    """Категория несоответствия и кому письмо (IT меняет без доработки программы): recipients — ключи адресов
    «Почты уведомлений» через запятую (NOTIFY_SVAR, NOTIFY_DESIGN, NOTIFY_TECH, NOTIFY_MASTER, NOTIFY_QC…)."""

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    recipients = db.Column(db.String(300), default="")
    sort_order = db.Column(db.Integer, default=0, nullable=False)
    active = db.Column(db.Boolean, default=True, nullable=False)


class Nonconformity(db.Model):
    """«Обнаружено несоответствие» в производстве: категория, описание, есть ли фото (сами фото в базу не кладём —
    решение владельца 24.11.2026). Письмо — получателям категории. Для статистики качества."""

    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    component_id = db.Column(db.Integer, db.ForeignKey("component.id"), index=True)
    op_id = db.Column(db.Integer, db.ForeignKey("component_operation.id"))
    category_id = db.Column(db.Integer, db.ForeignKey("nc_category.id"))
    description = db.Column(db.Text, default="")
    photo = db.Column(db.Boolean, default=False, nullable=False)
    by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    at = db.Column(db.DateTime, default=now_utc, nullable=False)
    closed_at = db.Column(db.DateTime)
    closed_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    closed_note = db.Column(db.String(500), default="")

    project = db.relationship("Project")
    component = db.relationship("Component")
    op = db.relationship("ComponentOperation")
    category = db.relationship("NcCategory")
    by = db.relationship("User", foreign_keys=[by_id])
    closed_by = db.relationship("User", foreign_keys=[closed_by_id])


class HeatCheck(db.Model):
    """Инспектор качества проверил номера плавок части проекта по traceability (сертификаты) — «Плавки проверены»
    (24.11.2026). Снять отметку — удалить строку. Новая таблица — db.create_all()."""

    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), primary_key=True)
    by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    at = db.Column(db.DateTime, default=now_utc, nullable=False)
    note = db.Column(db.String(500), default="")

    project = db.relationship("Project", backref=db.backref("heat_check", uselist=False, cascade="all, delete-orphan"))
    by = db.relationship("User")


class HeatCert(db.Model):
    """Сертификат материала (3.1) к номеру плавки части проекта (02.12.2026): инспектор качества загружает PDF в
    «Плавки → Сертификаты из PDF», программа находит в имени файла и тексте PDF плавки части проекта (из ведомостей
    участков) и прикрепляет. Один PDF может подойти к нескольким плавкам — по строке на плавку. Файл —
    instance/uploads/heatcert/<проект>/<uuid>.pdf. Новая таблица — db.create_all()."""

    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id", ondelete="CASCADE"), nullable=False, index=True)
    heat_no = db.Column(db.String(60), nullable=False, index=True)
    original_name = db.Column(db.String(255), nullable=False)
    stored_name = db.Column(db.String(64), nullable=False)
    found_in = db.Column(db.String(20), default="")          # «имя файла» / «текст PDF»
    uploaded_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    uploaded_at = db.Column(db.DateTime, default=now_utc, nullable=False)

    project = db.relationship("Project", backref=db.backref("heat_certs", cascade="all, delete-orphan",
                                                            order_by="HeatCert.heat_no"))
    uploaded_by = db.relationship("User")


class EditSnapshot(db.Model):
    """Копия данных перед изменением (журнал WPS, NDT) — «↶ Отменить последнее изменение» возвращает её
    (решение владельца 24.11.2026: откат на шаг назад для сварочного отдела). Новая таблица — db.create_all()."""

    id = db.Column(db.Integer, primary_key=True)
    module = db.Column(db.String(12), nullable=False)          # wps | ndt
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    what = db.Column(db.String(200), default="")               # что было сделано (для кнопки и истории)
    data = db.Column(db.Text, nullable=False)                  # JSON состояния до изменения
    by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    at = db.Column(db.DateTime, default=now_utc, nullable=False)

    by = db.relationship("User")


class NdtSkip(db.Model):
    """«NDT не нужен» для части проекта (бывают проекты без контроля швов): отметил инженер по сварке /
    конструктор — проект не числится в «Ждут NDT». Снимается кнопкой «NDT нужен» или загрузкой NDT."""

    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), primary_key=True)
    by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    at = db.Column(db.DateTime, default=now_utc, nullable=False)

    project = db.relationship("Project", backref=db.backref("ndt_skip", uselist=False, cascade="all, delete-orphan"))
    by = db.relationship("User")


class NdtFile(db.Model):
    """Загруженный NDT (карта неразрушающего контроля сварных швов, QSP 07.04.F2) к части проекта.
    Информационный: какие проверки нужны и есть ли они в маршруте технолога. Действует последний загруженный."""

    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    original_name = db.Column(db.String(255), nullable=False)
    stored_name = db.Column(db.String(64), unique=True, nullable=False)
    uploaded_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    uploaded_at = db.Column(db.DateTime, default=now_utc, nullable=False)
    order_no = db.Column(db.String(40), default="")     # «Order No» из файла (26098.01)
    meta = db.Column(db.Text, default="")                # JSON: клиент, конструктор, стандарты, дата…

    project = db.relationship("Project", backref=db.backref("ndt_files", cascade="all, delete-orphan",
                                                            order_by="NdtFile.id.desc()"))
    uploaded_by = db.relationship("User")
    welds = db.relationship("NdtWeld", cascade="all, delete-orphan", order_by="NdtWeld.id")


class NdtWeld(db.Model):
    """Строка NDT: сварной шов, чертёж, описание, объём контроля (PT/MT, RT/UT — как в файле)."""

    id = db.Column(db.Integer, primary_key=True)
    ndt_file_id = db.Column(db.Integer, db.ForeignKey("ndt_file.id"), nullable=False, index=True)
    weld_no = db.Column(db.String(20), default="")
    drawing = db.Column(db.String(120), default="")
    description = db.Column(db.String(300), default="")
    pt_mt = db.Column(db.String(20), default="")
    rt_ut = db.Column(db.String(20), default="")
    remarks = db.Column(db.String(300), default="")


class MaterialFile(db.Model):
    """«Итоги по материалам» (выгрузка учётной системы, .xlsx) к изделию части проекта — загружает технолог.
    Информационно: сколько материала уйдёт на проект. Действует последний файл по изделию (Код из шапки);
    прежние сохраняются. Позже сюда же — разбор PDF-ведомостей (QSP 04.01.F1) в те же строки."""

    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    product_code = db.Column(db.String(64), default="")   # «Код:» из шапки файла (изделие)
    source = db.Column(db.String(8), default="xlsx", nullable=False)  # xlsx | pdf (позже)
    original_name = db.Column(db.String(255), nullable=False)
    stored_name = db.Column(db.String(64), unique=True, nullable=False)
    uploaded_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    uploaded_at = db.Column(db.DateTime, default=now_utc, nullable=False)
    header = db.Column(db.Text, default="")               # JSON: шапка файла (Код, Наименование, Проект…)

    project = db.relationship("Project", backref=db.backref("material_files", cascade="all, delete-orphan",
                                                            order_by="MaterialFile.id.desc()"))
    uploaded_by = db.relationship("User")
    lines = db.relationship("MaterialLine", cascade="all, delete-orphan", order_by="MaterialLine.id")


class GoodsItem(db.Model):
    """Справочник товаров учётной системы («Кодировка товаров», ~18 тыс. позиций): код, наименование, ед., код группы,
    тип, вес нетто. Загружает IT («Администрирование → Справочник товаров»). По нему материалы проекта получают группу
    и сверяются коды. Нет в новом файле — не удаляется, а помечается неактивным."""

    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(80), unique=True, nullable=False, index=True)
    name = db.Column(db.String(300), default="")
    unit = db.Column(db.String(12), default="")
    group_code = db.Column(db.String(10), default="", index=True)  # «Код группы»: 0105, 2901…
    gtype = db.Column(db.String(60), default="")    # «Тип»: 01 Tooraine ja materjalid, 07 Postavka zakazchika…
    weight = db.Column(db.Float)                    # «Вес нетто»
    active = db.Column(db.Boolean, default=True, nullable=False)
    updated_at = db.Column(db.DateTime, default=now_utc, onupdate=now_utc, nullable=False)


class MaterialLine(db.Model):
    """Строка «Итогов по материалам»: материал, количество (и второе количество — м² у листа), группа по коду."""

    id = db.Column(db.Integer, primary_key=True)
    file_id = db.Column(db.Integer, db.ForeignKey("material_file.id"), nullable=False, index=True)
    code = db.Column(db.String(80), default="")
    name = db.Column(db.String(300), default="")
    qty = db.Column(db.Float)
    unit = db.Column(db.String(12), default="")     # как в файле: tk, m, kg, m2
    qty2 = db.Column(db.Float)
    unit2 = db.Column(db.String(12), default="")
    in_prod = db.Column(db.Float)                   # колонка «В произв.» (значение не установлено, не показывается)
    attr = db.Column(db.String(300), default="")    # «Атрибут»
    grp = db.Column(db.String(40), default="")      # группа: Лист, Трубы и профиль, Крепёж… (по коду)


class ProjectMember(db.Model):
    """Назначенный в команду части проекта (руководитель проекта, инженер по сварке) — из сотрудников отдела.
    Назначает тот, у кого право «Изменяет» на «Команда проекта — назначать» (шаблон pcard)."""

    __table_args__ = (UniqueConstraint("project_id", "role_key", "user_id", name="uq_project_member"),)

    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    role_key = db.Column(db.String(16), nullable=False)   # pm | svar
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    assigned_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    assigned_at = db.Column(db.DateTime, default=now_utc, nullable=False)

    project = db.relationship("Project", backref=db.backref("members", cascade="all, delete-orphan",
                                                            order_by="ProjectMember.id"))
    user = db.relationship("User", foreign_keys=[user_id])
    assigned_by = db.relationship("User", foreign_keys=[assigned_by_id])


class ProjectClosed(db.Model):
    """IT закрыл часть проекта целиком (все работы считаются выполненными) — проект уходит в «Архив проектов».
    Отметки работ не меняются; «Вернуть в работу» удаляет запись."""

    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), primary_key=True)
    closed_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    closed_at = db.Column(db.DateTime, default=now_utc, nullable=False)
    note = db.Column(db.String(300), default="")

    project = db.relationship("Project", backref=db.backref("closed", uselist=False, cascade="all, delete-orphan"))
    closed_by = db.relationship("User")


class ProjectLaunch(db.Model):
    """«Отправлен в производство»: мастер заготовительного участка запускает часть проекта — после этого
    её видят рабочие в ведомостях заготовок (лазер, трубный лазер, пила…)."""

    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), primary_key=True)
    launched_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    launched_at = db.Column(db.DateTime, default=now_utc, nullable=False)

    project = db.relationship("Project", backref=db.backref("launch", uselist=False, cascade="all, delete-orphan"))
    launched_by = db.relationship("User")


class StationArchive(db.Model):
    """Часть проекта убрана в архив ведомости участка (кнопка «В архив», когда всё сделано).
    station — id модуля участка: laser, tube, saw…"""

    __table_args__ = (UniqueConstraint("project_id", "station", name="uq_station_archive"),)

    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    station = db.Column(db.String(32), nullable=False)
    archived_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    archived_at = db.Column(db.DateTime, default=now_utc, nullable=False)

    project = db.relationship("Project", backref=db.backref("station_archives", cascade="all, delete-orphan"))
    archived_by = db.relationship("User")


class ComponentOperationMark(db.Model):
    """Отметка отдела о выполнении работы по позиции (кто и когда). Для операции с несколькими отделами —
    по отметке от каждого отдела."""

    __table_args__ = (UniqueConstraint("component_operation_id", "dept_code", name="uq_cop_mark_dept"),)

    id = db.Column(db.Integer, primary_key=True)
    component_operation_id = db.Column(db.Integer, db.ForeignKey("component_operation.id"), nullable=False, index=True)
    dept_code = db.Column(db.String(32), nullable=False)
    done_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    done_at = db.Column(db.DateTime, default=now_utc, nullable=False)

    done_by = db.relationship("User")


# ---------------------------------------------------------------- производство: заказы в работе, бригады

class WorkOrder(db.Model):
    """«Заказы в работе»: срок изготовления части проекта (задаёт руководитель производства)."""

    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), unique=True, nullable=False)
    deadline = db.Column(db.Date)
    updated_at = db.Column(db.DateTime, default=now_utc, onupdate=now_utc, nullable=False)

    project = db.relationship("Project", backref=db.backref("work_order", uselist=False, cascade="all, delete-orphan"))


class ProjectPlan(db.Model):
    """Плановая дата этапа (вехи) части проекта — ставят руководитель проекта и маркетинг («Плановые даты»).
    Вехи — planning.MILESTONES; фактические даты считаются по отметкам (в таблице не хранятся)."""

    __table_args__ = (UniqueConstraint("project_id", "milestone", name="uq_project_plan"),)

    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    milestone = db.Column(db.String(16), nullable=False)
    plan_date = db.Column(db.Date, nullable=False)
    set_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    set_at = db.Column(db.DateTime, default=now_utc, onupdate=now_utc, nullable=False)

    project = db.relationship("Project", backref=db.backref("plans", cascade="all, delete-orphan"))
    set_by = db.relationship("User")


class OpNorm(db.Model):
    """Норма времени на код работы: минут на 1 штуку (примерно; уточняется со временем) — «Нормы и загрузка»."""

    code = db.Column(db.String(40), primary_key=True)          # нормализованный код работы (ЛР, ТЛ, СБО…)
    minutes = db.Column(db.Float, nullable=False)
    updated_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    updated_at = db.Column(db.DateTime, default=now_utc, onupdate=now_utc, nullable=False)

    updated_by = db.relationship("User")


class NormBasis(db.Model):
    """Как считается норма кода работы: piece — минут на 1 шт; kg — минут на 1 кг; sheet — по резу листа (толщина,
    размер заготовки, таблица скоростей); saw — по площади среза (пила); tube — по сечению (трубный лазер).
    Нет строки — по умолчанию из loadplan.DEFAULT_BASIS."""

    code = db.Column(db.String(40), primary_key=True)
    basis = db.Column(db.String(8), nullable=False)


class NormParam(db.Model):
    """Параметры расчёта норм (ориентиры — уточнить по паспорту станка): скорость реза по толщине, время врезки,
    скорость пиления, время на установку… Ключи — loadplan.PARAMS."""

    key = db.Column(db.String(40), primary_key=True)
    value = db.Column(db.Float, nullable=False)
    updated_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    updated_at = db.Column(db.DateTime, default=now_utc, onupdate=now_utc, nullable=False)


class ProjectShipment(db.Model):
    """Отгрузка части проекта (модуль «Отгрузка»: склад, мастер): упаковано и отгружено — кто, когда, № документа."""

    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), primary_key=True)
    packed_at = db.Column(db.DateTime)
    packed_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    shipped_on = db.Column(db.Date)
    shipped_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    doc_no = db.Column(db.String(80), default="")      # накладная / CMR
    note = db.Column(db.String(300), default="")

    project = db.relationship("Project", backref=db.backref("shipment", uselist=False, cascade="all, delete-orphan"))
    packed_by = db.relationship("User", foreign_keys=[packed_by_id])
    shipped_by = db.relationship("User", foreign_keys=[shipped_by_id])


class StationCapacity(db.Model):
    """Мощность участка: сколько людей и часов в смене на человека (для «Нормы и загрузка»). Нет строки —
    люди считаются по подгруппе участка, 8 часов."""

    unit = db.Column(db.String(32), primary_key=True)          # laser, tube, saw… , asm
    people = db.Column(db.Integer)
    hours = db.Column(db.Float)
    updated_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    updated_at = db.Column(db.DateTime, default=now_utc, onupdate=now_utc, nullable=False)


class OpRecord(db.Model):
    """Данные, которые вносит исполнитель по работе позиции (например, номер плавки в лазерной резке)."""

    id = db.Column(db.Integer, primary_key=True)
    component_operation_id = db.Column(db.Integer, db.ForeignKey("component_operation.id"), unique=True, nullable=False)
    heat_no = db.Column(db.String(60), default="")
    comment = db.Column(db.String(300), nullable=False, default="", server_default="")  # комментарий при отметке (механика)
    updated_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    updated_at = db.Column(db.DateTime, default=now_utc, onupdate=now_utc, nullable=False)

    op = db.relationship("ComponentOperation", backref=db.backref("record", uselist=False, cascade="all, delete-orphan"))
    updated_by = db.relationship("User")


class ComponentDxf(db.Model):
    """DXF детали для «Лазерной резки» (27.11.2026): файл (instance/uploads/dxf/<проект>/<позиция>.dxf) и что из него
    посчитано — длина реза, пробивки (замкнутые контуры), габариты, картинка SVG. Загружает технолог / мастер,
    оператор скачивает ZIP для станка (app/dxf_view.py)."""

    id = db.Column(db.Integer, primary_key=True)
    component_id = db.Column(db.Integer, db.ForeignKey("component.id"), unique=True, nullable=False)
    filename = db.Column(db.String(200), default="")      # имя файла, как загрузили
    cut_len = db.Column(db.Float)                          # длина реза, мм
    pierces = db.Column(db.Integer)                        # пробивок = контуров
    bbox_w = db.Column(db.Float)                           # габарит X, мм
    bbox_h = db.Column(db.Float)                           # габарит Y, мм
    svg = db.Column(db.Text, default="")                   # картинка контура
    error = db.Column(db.String(300), default="")          # не удалось прочитать
    uploaded_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    uploaded_at = db.Column(db.DateTime, default=now_utc, onupdate=now_utc, nullable=False)

    component = db.relationship("Component", backref=db.backref("dxf", uselist=False, cascade="all, delete-orphan"))
    uploaded_by = db.relationship("User")


class ShapeCatalog(db.Model):
    """«Каталог фигур» калькулятора технолога (27.11.2026, app/shape_catalog.py): типовые фигуры — что уже считает
    калькулятор (calc_key) и что можно добавить; «нужно APL» и примечание правит технолог."""

    __tablename__ = "shape_catalog"
    id = db.Column(db.Integer, primary_key=True)
    lib = db.Column(db.String(20), nullable=False)  # библиотека-источник списка: Standard / AirSel / PipeSel / ...
    code = db.Column(db.String(40), nullable=False)  # код аналога в Asper (только для поиска; файлы не копируются)
    name = db.Column(db.String(160), nullable=False)
    category = db.Column(db.String(80), default="", nullable=False)
    calc_key = db.Column(db.String(30), default="", nullable=False)  # фигура калькулятора, если уже есть
    need = db.Column(db.Boolean, default=False, nullable=False)  # «нужно APL» — в очередь на реализацию
    note = db.Column(db.String(300), default="", nullable=False)
    sort = db.Column(db.Integer, default=0, nullable=False)
    updated_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    updated_at = db.Column(db.DateTime, default=now_utc, onupdate=now_utc)


class DxfDownload(db.Model):
    """Кто и когда скачал DXF части проекта для станка (сколько файлов)."""

    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    count = db.Column(db.Integer, default=0, nullable=False)
    at = db.Column(db.DateTime, default=now_utc, nullable=False)

    project = db.relationship("Project", backref=db.backref("dxf_downloads", cascade="all, delete-orphan"))
    user = db.relationship("User")


class OrderComment(db.Model):
    """Комментарий руководителя производства к заказу в работе."""

    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), unique=True, nullable=False)
    text = db.Column(db.String(1000), default="")
    updated_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    updated_at = db.Column(db.DateTime, default=now_utc, onupdate=now_utc, nullable=False)

    project = db.relationship("Project", backref=db.backref("order_comment", uselist=False,
                                                            cascade="all, delete-orphan"))
    updated_by = db.relationship("User")


class ComponentComment(db.Model):
    """Комментарий к позиции изделия (кто, когда). Пишут те, у кого право «Изменяет» колонку «comments» шаблона sum."""

    id = db.Column(db.Integer, primary_key=True)
    component_id = db.Column(db.Integer, db.ForeignKey("component.id"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    text = db.Column(db.String(1000), nullable=False)
    created_at = db.Column(db.DateTime, default=now_utc, nullable=False)

    component = db.relationship("Component", backref=db.backref("comments", cascade="all, delete-orphan",
                                                                order_by="ComponentComment.id"))
    user = db.relationship("User")


class ProjectNote(db.Model):
    """Комментарий отдела к части проекта (например маркетинга) — виден руководителю производства в «Заказах в работе»
    и на странице проекта. Один на отдел; кто и когда — последний, кто менял."""

    __table_args__ = (UniqueConstraint("project_id", "dept_code", name="uq_project_note"),)

    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    dept_code = db.Column(db.String(32), nullable=False)
    text = db.Column(db.String(1000), default="")
    updated_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    updated_at = db.Column(db.DateTime, default=now_utc, onupdate=now_utc, nullable=False)

    project = db.relationship("Project", backref=db.backref("notes", cascade="all, delete-orphan"))
    updated_by = db.relationship("User")


class Assignment(db.Model):
    """Бригада: слесари-сборщики, назначенные на часть проекта."""

    __table_args__ = (UniqueConstraint("project_id", "user_id", name="uq_assignment"),)

    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)

    project = db.relationship("Project", backref=db.backref("assignments", cascade="all, delete-orphan"))
    user = db.relationship("User")


# ---------------------------------------------------------------- шаблоны модулей (права на колонки)

class FieldAccess(db.Model):
    """Право отдела на колонку модуля: view — видит, edit — изменяет; нет строки — колонку не видит."""

    __table_args__ = (UniqueConstraint("module", "field", "dept_code", name="uq_field_access"),)

    id = db.Column(db.Integer, primary_key=True)
    module = db.Column(db.String(32), nullable=False)
    field = db.Column(db.String(32), nullable=False)      # встроенная: «brigade»; своя колонка IT: «c12»
    dept_code = db.Column(db.String(32), nullable=False)
    mode = db.Column(db.String(8), nullable=False)        # view | edit


class CustomField(db.Model):
    """Колонка, которую IT добавил в модуль сам (без программиста)."""

    TYPES = {"text": "Текст", "number": "Число", "date": "Дата", "bool": "Да / нет"}

    id = db.Column(db.Integer, primary_key=True)
    module = db.Column(db.String(32), nullable=False, index=True)
    label = db.Column(db.String(80), nullable=False)
    ftype = db.Column(db.String(8), nullable=False, default="text")
    sort_order = db.Column(db.Integer, default=0, nullable=False)
    created_at = db.Column(db.DateTime, default=now_utc, nullable=False)

    values = db.relationship("CustomValue", cascade="all, delete-orphan", back_populates="field")

    @property
    def key(self) -> str:
        return f"c{self.id}"


class CustomValue(db.Model):
    """Значение своей колонки для строки модуля (entity_id — id проекта / детали / операции, по модулю)."""

    __table_args__ = (UniqueConstraint("field_id", "entity_id", name="uq_custom_value"),)

    id = db.Column(db.Integer, primary_key=True)
    field_id = db.Column(db.Integer, db.ForeignKey("custom_field.id"), nullable=False, index=True)
    entity_id = db.Column(db.Integer, nullable=False, index=True)
    value = db.Column(db.String(500), default="")
    updated_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    updated_at = db.Column(db.DateTime, default=now_utc, onupdate=now_utc, nullable=False)

    field = db.relationship("CustomField", back_populates="values")
    updated_by = db.relationship("User")


class Setting(db.Model):
    """Служебные настройки «ключ — значение» (например, для каких модулей уже записаны права по умолчанию)."""

    key = db.Column(db.String(64), primary_key=True)
    value = db.Column(db.Text, default="")


class ImportDraft(db.Model):
    """Результат разбора Excel между предпросмотром и подтверждением."""

    token = db.Column(db.String(32), primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    project_number = db.Column(db.String(50), nullable=False)
    payload = db.Column(db.Text, nullable=False)  # JSON: детали, предупреждения
    created_at = db.Column(db.DateTime, default=now_utc, nullable=False)


# ============================================================ «Рабочее пространство» (22.11.2026) — руководитель проекта
# Личные данные пользователя (owner_id): задачи (канбан / список дел / календарь), контакты, документы, расчёты.
# Только новые таблицы (db.create_all), существующие не меняются.

TASK_STATUSES = [("inbox", "Входящие"), ("next", "Следующие"), ("doing", "В работе"), ("wait", "Ожидание"),
                 ("done", "Готово")]


class WsTask(db.Model):
    """Задача (GTD): статус = колонка канбана; срок — в календаре; напоминание — письмо на личный e-mail."""

    id = db.Column(db.Integer, primary_key=True)
    owner_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    title = db.Column(db.String(300), nullable=False)
    notes = db.Column(db.Text, default="")
    status = db.Column(db.String(16), default="inbox", nullable=False)
    priority = db.Column(db.Integer, default=0, nullable=False)        # 0 — обычная, 1 — важная
    due = db.Column(db.Date)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), index=True)
    remind = db.Column(db.Boolean, default=True, nullable=False)
    mail_due_at = db.Column(db.DateTime)                               # письмо «срок сегодня» отправлено / попытка
    mail_late_at = db.Column(db.DateTime)                              # письмо «срок прошёл»
    mail_error = db.Column(db.Text, default="")
    sort = db.Column(db.Integer, default=0, nullable=False)
    created_at = db.Column(db.DateTime, default=now_utc, nullable=False)
    done_at = db.Column(db.DateTime)

    project = db.relationship("Project")

    @property
    def status_label(self) -> str:
        return dict(TASK_STATUSES).get(self.status, self.status)


class WsContact(db.Model):
    """Контакт (своя база руководителя проекта)."""

    id = db.Column(db.Integer, primary_key=True)
    owner_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    name = db.Column(db.String(200), nullable=False)
    company = db.Column(db.String(200), default="")
    role = db.Column(db.String(200), default="")
    email = db.Column(db.String(200), default="")
    phone = db.Column(db.String(80), default="")
    lang = db.Column(db.String(60), default="")
    notes = db.Column(db.Text, default="")
    projects = db.Column(db.String(300), default="")                   # номера проектов через запятую
    linkedin = db.Column(db.String(300), default="")
    site = db.Column(db.String(300), default="")
    created_at = db.Column(db.DateTime, default=now_utc, nullable=False)


class WsDocument(db.Model):
    """Документ по проекту: ссылка (Google Drive и т. п.) и/или загруженный файл."""

    id = db.Column(db.Integer, primary_key=True)
    owner_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    name = db.Column(db.String(300), nullable=False)
    doc_type = db.Column(db.String(100), default="")
    category = db.Column(db.String(100), default="")
    lang = db.Column(db.String(60), default="")
    number = db.Column(db.String(100), default="")
    description = db.Column(db.Text, default="")
    link = db.Column(db.String(500), default="")
    gdrive = db.Column(db.String(500), default="")
    projects = db.Column(db.String(300), default="")
    received = db.Column(db.Date)
    status = db.Column(db.String(60), default="")
    stored_name = db.Column(db.String(200), default="")               # instance/uploads/ws/<uuid><ext>
    orig_name = db.Column(db.String(300), default="")
    created_at = db.Column(db.DateTime, default=now_utc, nullable=False)


class WsCalc(db.Model):
    """Расчёт (стоимость / время по изделию): план и факт, ссылки на Excel и Google Drive."""

    id = db.Column(db.Integer, primary_key=True)
    owner_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    name = db.Column(db.String(300), nullable=False)
    calc_type = db.Column(db.String(100), default="")
    client = db.Column(db.String(200), default="")
    product = db.Column(db.String(300), default="")
    material = db.Column(db.String(300), default="")
    plan_cost = db.Column(db.Float)
    fact_cost = db.Column(db.Float)
    plan_hours = db.Column(db.Float)
    fact_hours = db.Column(db.Float)
    excel_link = db.Column(db.String(500), default="")
    gdrive = db.Column(db.String(500), default="")
    projects = db.Column(db.String(300), default="")
    on_date = db.Column(db.Date)
    notes = db.Column(db.Text, default="")
    status = db.Column(db.String(60), default="")
    created_at = db.Column(db.DateTime, default=now_utc, nullable=False)


class UserContact(db.Model):
    """Личные каналы связи пользователя для напоминаний (e-mail; Telegram — позже)."""

    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), primary_key=True)
    email = db.Column(db.String(200), default="")
    telegram = db.Column(db.String(100), default="")


# «Риски» (Risk Register, 22.11.2026): общий реестр рисков проектов (видят все, у кого модуль `wsrisk`).
RISK_CATEGORIES = ["Материалы", "Сроки", "Качество", "Чертежи и согласование", "Поставщик", "Ресурсы", "Заказчик",
                   "Безопасность"]
RISK_STATUSES = [("assess", "Оценить"), ("found", "Выявлен"), ("watch", "Мониторинг"), ("acting", "Меры выполняются"),
                 ("happened", "Реализовался"), ("closed", "Закрыт")]
# уровень по оценке = вероятность × влияние (1…25), матрица 5×5
RISK_LEVELS = [(15, "crit", "Критический"), (10, "high", "Высокий"), (5, "mid", "Средний"), (1, "low", "Низкий")]


class WsRisk(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(300), nullable=False)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), index=True)
    stage = db.Column(db.String(16), default="")                      # веха planning.MILESTONES (необязательно)
    category = db.Column(db.String(60), default="")
    probability = db.Column(db.Integer, default=3, nullable=False)     # 1…5
    impact = db.Column(db.Integer, default=3, nullable=False)          # 1…5
    mitigation = db.Column(db.Text, default="")                       # меры по снижению
    response = db.Column(db.Text, default="")                         # план реагирования
    owner_user_id = db.Column(db.Integer, db.ForeignKey("user.id"))    # ответственный
    due = db.Column(db.Date)                                           # срок мер
    status = db.Column(db.String(16), default="found", nullable=False)
    created_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    created_at = db.Column(db.DateTime, default=now_utc, nullable=False)   # дата выявления
    updated_at = db.Column(db.DateTime, default=now_utc, onupdate=now_utc, nullable=False)

    project = db.relationship("Project")
    owner = db.relationship("User", foreign_keys=[owner_user_id])
    created_by = db.relationship("User", foreign_keys=[created_by_id])

    @property
    def order(self):
        """Заказ риска: явная привязка или — по изделию."""
        if self.order_ref is not None:
            return self.order_ref.itp
        return self.project.itp_link.itp if self.project is not None and self.project.itp_link is not None else None

    @property
    def score(self) -> int:
        return (self.probability or 0) * (self.impact or 0)

    @property
    def level(self) -> tuple:
        """(код, название): crit ≥ 15, high 10–14, mid 5–9, low 1–4."""
        return next(((c, t) for lim, c, t in RISK_LEVELS if self.score >= lim), ("low", "Низкий"))

    @property
    def is_open(self) -> bool:
        return self.status not in ("closed",)

    @property
    def status_label(self) -> str:
        return dict(RISK_STATUSES).get(self.status, self.status)


class WsRiskAuto(db.Model):
    """Риск, заведённый программой автоматически по данным базы (22.11.2026): ключ правила — без дублей; причина ушла —
    риск закрывается сам, появилась снова — открывается."""

    risk_id = db.Column(db.Integer, db.ForeignKey("ws_risk.id", ondelete="CASCADE"), primary_key=True)
    key = db.Column(db.String(80), unique=True, nullable=False)   # coop:<id> | late:<id>:<веха> | pace:<id> | otk:<id>

    risk = db.relationship("WsRisk", backref=db.backref("auto", uselist=False, cascade="all, delete-orphan"))


LOG_KINDS = ["Звонок", "Письмо", "Встреча", "Сообщение", "Видеозвонок"]


class WsLog(db.Model):
    """Журнал общения (22.11.2026): запись о звонке / письме / встрече с заказчиком по проекту. Общий (видят все, у кого
    модуль «Заказчики»); изменяет — автор."""

    id = db.Column(db.Integer, primary_key=True)
    owner_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    customer = db.Column(db.String(200), default="", index=True)       # заказчик (Product.partner)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), index=True)
    contact_id = db.Column(db.Integer, db.ForeignKey("ws_contact.id"))
    on_date = db.Column(db.Date, nullable=False)
    kind = db.Column(db.String(30), default="Звонок")
    text = db.Column(db.Text, default="")
    next_step = db.Column(db.String(300), default="")
    next_date = db.Column(db.Date)
    created_at = db.Column(db.DateTime, default=now_utc, nullable=False)

    owner = db.relationship("User")
    project = db.relationship("Project")
    contact = db.relationship("WsContact")


TASK_REPEATS = [("", "не повторять"), ("daily", "каждый день"), ("weekdays", "по будням"), ("weekly", "каждую неделю"),
                ("biweekly", "каждые 2 недели"), ("monthly", "каждый месяц")]


class WsTaskRepeat(db.Model):
    """Повторяющаяся задача: при отметке «Готово» создаётся следующая с новым сроком (правило переходит к ней)."""

    task_id = db.Column(db.Integer, db.ForeignKey("ws_task.id", ondelete="CASCADE"), primary_key=True)
    rule = db.Column(db.String(16), nullable=False)

    task = db.relationship("WsTask", backref=db.backref("repeat", uselist=False, cascade="all, delete-orphan"))


# ============================================================ ITP, WPS, Progress report, логистика деталей (23.11.2026)
# Только новые таблицы (db.create_all), существующие не меняются.

ITP_CUSTOMERS = [("andritz", "ANDRITZ"), ("valmet", "VALMET"), ("generic", "Другой заказчик")]


class Itp(db.Model):
    """ITP (Inspection & Test Plan) — план контроля и испытаний заказа. Создаёт маркетинг (или руководитель проекта)
    ДО загрузки маршрутных карт; к нему потом привязываются части проекта (26120-01, 26120-02, 26120-2.2…).
    data — JSON как в образце ITP_template_blank: proj (поля шапки), sections (разделы и пункты контроля),
    q (Q-Docu), appr (согласование), insp (инспекторы), rev (ревизии)."""

    id = db.Column(db.Integer, primary_key=True)
    number = db.Column(db.String(50), unique=True, nullable=False, index=True)   # № проекта / заказа: 26120
    title = db.Column(db.String(300), default="")                                 # оборудование / изделие
    customer = db.Column(db.String(200), default="")                              # заказчик (текст)
    cust_kind = db.Column(db.String(10), default="generic", nullable=False)       # andritz | valmet | generic
    data = db.Column(db.Text, default="")
    created_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    created_at = db.Column(db.DateTime, default=now_utc, nullable=False)
    updated_at = db.Column(db.DateTime, default=now_utc, onupdate=now_utc, nullable=False)
    updated_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    # маршрут чертежей: design — через конструкторский отдел, tech — сразу в технологический
    handed_to = db.Column(db.String(8), default="")
    handed_at = db.Column(db.DateTime)
    handed_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    design_done_at = db.Column(db.DateTime)          # конструктор: «Чертежи проработаны, отданы в технологический отдел»
    design_done_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    closed_at = db.Column(db.DateTime)               # ITP закрыт (в архив)

    created_by = db.relationship("User", foreign_keys=[created_by_id])
    updated_by = db.relationship("User", foreign_keys=[updated_by_id])
    handed_by = db.relationship("User", foreign_keys=[handed_by_id])
    design_done_by = db.relationship("User", foreign_keys=[design_done_by_id])
    members = db.relationship("ItpMember", cascade="all, delete-orphan", order_by="ItpMember.id",
                              back_populates="itp")
    links = db.relationship("ItpLink", cascade="all, delete-orphan", back_populates="itp")
    mails = db.relationship("ItpMail", cascade="all, delete-orphan", order_by="ItpMail.id", back_populates="itp")

    def member(self, role_key):
        return next((m for m in self.members if m.role_key == role_key), None)

    @property
    def projects(self):
        """Части проекта (маршрутные карты), привязанные к ITP, по номеру."""
        return sorted((lk.project for lk in self.links), key=lambda p: p.number)

    @property
    def tech_open(self) -> bool:
        """Чертежи уже в технологическом отделе: переданы сразу туда или конструктор закончил."""
        return self.handed_to == "tech" or self.design_done_at is not None


class ItpMember(db.Model):
    """Команда ITP: design — конструктор (назначает руководитель КО), tech — технолог (назначает главный технолог),
    svar — инженер по сварке (записывается сам; один на ITP)."""

    __table_args__ = (UniqueConstraint("itp_id", "role_key", name="uq_itp_member_role"),)

    id = db.Column(db.Integer, primary_key=True)
    itp_id = db.Column(db.Integer, db.ForeignKey("itp.id"), nullable=False, index=True)
    role_key = db.Column(db.String(8), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    assigned_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    assigned_at = db.Column(db.DateTime, default=now_utc, nullable=False)

    itp = db.relationship("Itp", back_populates="members")
    user = db.relationship("User", foreign_keys=[user_id])
    assigned_by = db.relationship("User", foreign_keys=[assigned_by_id])


class ItpLink(db.Model):
    """Маршрутная карта (часть проекта) привязана к ITP — технолог выбирает ITP при загрузке."""

    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), primary_key=True)
    itp_id = db.Column(db.Integer, db.ForeignKey("itp.id"), nullable=False, index=True)
    linked_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    linked_at = db.Column(db.DateTime, default=now_utc, nullable=False)

    itp = db.relationship("Itp", back_populates="links")
    project = db.relationship("Project", backref=db.backref("itp_link", uselist=False, cascade="all, delete-orphan"))
    linked_by = db.relationship("User")


class ItpMail(db.Model):
    """Журнал писем цепочки ITP (письма до загрузки маршрутки к проекту не привязать). Строка на (ITP, вид) —
    «одно письмо один раз»."""

    __table_args__ = (UniqueConstraint("itp_id", "kind", name="uq_itp_mail_once"),)

    id = db.Column(db.Integer, primary_key=True)
    itp_id = db.Column(db.Integer, db.ForeignKey("itp.id"), nullable=False, index=True)
    kind = db.Column(db.String(60), nullable=False)
    to_addr = db.Column(db.String(300), nullable=False, default="")
    subject = db.Column(db.String(300), nullable=False)
    body = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(16), default="pending", nullable=False)  # pending | sent | error
    error = db.Column(db.Text, default="")
    attempts = db.Column(db.Integer, default=0, nullable=False)
    created_at = db.Column(db.DateTime, default=now_utc, nullable=False)
    sent_at = db.Column(db.DateTime)

    itp = db.relationship("Itp", back_populates="mails")


class WpsReady(db.Model):
    """Инженер по сварке нажал «Журнал WPS готов» по части проекта — только после этого бригада видит сборки."""

    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), primary_key=True)
    by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    at = db.Column(db.DateTime, default=now_utc, nullable=False)

    project = db.relationship("Project", backref=db.backref("wps_ready", uselist=False, cascade="all, delete-orphan"))
    by = db.relationship("User")


class WpsFile(db.Model):
    """Загруженный журнал WPS (Excel) к части проекта. Действует последний; строки — как в файле (rows, JSON)."""

    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    original_name = db.Column(db.String(255), nullable=False)
    stored_name = db.Column(db.String(64), unique=True, nullable=False)
    uploaded_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    uploaded_at = db.Column(db.DateTime, default=now_utc, nullable=False)
    columns = db.Column(db.Text, default="")   # JSON: заголовки колонок
    rows = db.Column(db.Text, default="")      # JSON: строки (списки значений)

    project = db.relationship("Project", backref=db.backref("wps_files", cascade="all, delete-orphan",
                                                            order_by="WpsFile.id.desc()"))
    uploaded_by = db.relationship("User")


class WpsJournal(db.Model):
    """Журнал WPS части проекта по образцу «List of used WPS's» (files/Pic/26114.01 List of used WPS's.xls, 24.11.2026):
    шапка — по умолчанию из программы (wps.defaults), здесь — только то, что поправили вручную или взяли из Excel;
    строки швов — WpsWeld (заполняют в программе или загружают из Excel)."""

    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), primary_key=True)
    serial = db.Column(db.String(80), default="")        # Serial #
    order_no = db.Column(db.String(50), default="")      # Order number
    dwg = db.Column(db.String(120), default="")          # DWG
    title = db.Column(db.String(200), default="")        # наименование изделия
    designer = db.Column(db.String(120), default="")     # Designer
    coordinator = db.Column(db.String(120), default="")  # Welding coordinator
    customer = db.Column(db.String(200), default="")     # Customer
    inspector = db.Column(db.String(120), default="")    # Quality inspector name
    accepted = db.Column(db.String(40), default="")      # Date of acceptance of the construction
    updated_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    updated_at = db.Column(db.DateTime, default=now_utc, onupdate=now_utc)

    project = db.relationship("Project", backref=db.backref("wps_journal", uselist=False, cascade="all, delete-orphan"))
    updated_by = db.relationship("User")
    welds = db.relationship("WpsWeld", cascade="all, delete-orphan", order_by="WpsWeld.sort, WpsWeld.id",
                            back_populates="journal")


class WpsWeld(db.Model):
    """Строка журнала WPS: шов — WPS №, толщина, наружный диаметр, клеймо сварщика, плавка присадки, дата сварки,
    VT 100% EN 5817 C / дополнительная информация (в образце — чертёж)."""

    id = db.Column(db.Integer, primary_key=True)
    journal_id = db.Column(db.Integer, db.ForeignKey("wps_journal.project_id"), nullable=False, index=True)
    sort = db.Column(db.Integer, default=0)
    weld_no = db.Column(db.String(20), default="")
    wps_no = db.Column(db.String(80), default="")
    thickness = db.Column(db.String(40), default="")
    diameter = db.Column(db.String(40), default="")
    stamp = db.Column(db.String(40), default="")
    heat_no = db.Column(db.String(80), default="")
    weld_date = db.Column(db.String(20), default="")
    info = db.Column(db.String(200), default="")

    journal = db.relationship("WpsJournal", back_populates="welds")


class ProgressReport(db.Model):
    """Progress report по ITP (заказу): что пользователь поправил поверх данных из базы — JSON:
    setup (№ отчёта, PO, отсечка, периодичность…), steps {позиция|шаг: {act, bs, bf, ff, note}}, comments по языкам."""

    itp_id = db.Column(db.Integer, db.ForeignKey("itp.id"), primary_key=True)
    data = db.Column(db.Text, default="")
    updated_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    updated_at = db.Column(db.DateTime, default=now_utc, onupdate=now_utc, nullable=False)

    itp = db.relationship("Itp", backref=db.backref("progress", uselist=False, cascade="all, delete-orphan"))
    updated_by = db.relationship("User")


class MoveTask(db.Model):
    """Задание логисту деталей (решение владельца 23.11.2026): мастер говорит «перемести такие-то детали проекта
    с участка в бригаду»; логисту — письмо (и Telegram, если настроен бот); логист «Начал» → «Выполнено»."""

    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    created_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    created_at = db.Column(db.DateTime, default=now_utc, nullable=False)
    assignee_id = db.Column(db.Integer, db.ForeignKey("user.id"), index=True)    # логист (пусто — любой логист)
    target = db.Column(db.String(200), default="")      # куда: бригада (ФИО слесарей) или участок
    note = db.Column(db.String(500), default="")
    started_at = db.Column(db.DateTime)
    done_at = db.Column(db.DateTime)
    done_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))

    project = db.relationship("Project", backref=db.backref("move_tasks", cascade="all, delete-orphan"))
    created_by = db.relationship("User", foreign_keys=[created_by_id])
    assignee = db.relationship("User", foreign_keys=[assignee_id])
    done_by = db.relationship("User", foreign_keys=[done_by_id])
    items = db.relationship("MoveTaskItem", cascade="all, delete-orphan", order_by="MoveTaskItem.id")


class MoveTaskItem(db.Model):
    """Деталь (позиция) в задании логисту и откуда её взять (участок последней выполненной работы)."""

    id = db.Column(db.Integer, primary_key=True)
    task_id = db.Column(db.Integer, db.ForeignKey("move_task.id"), nullable=False, index=True)
    component_id = db.Column(db.Integer, db.ForeignKey("component.id"), nullable=False, index=True)
    source = db.Column(db.String(60), default="")

    component = db.relationship("Component")


# ---- 23.11.2026, вечер: пустой ITP, запуск маршрутки технологом, BOM, «бригада забрала сама»

class ItpEmpty(db.Model):
    """ITP создан пустым при загрузке маршрутки / BOM «без ITP» (технолог / конструктор не нашёл ITP). Пока данных нет —
    маркетингу письмо (сразу, если загрузил руководитель ТО; иначе через сутки, если руководитель ТО не нажал «ITP не
    нужен»). not_needed_at — «ITP не нужен»: из цепочки выпадают РП, КО, сварщики, ограничение WPS для бригады."""

    itp_id = db.Column(db.Integer, db.ForeignKey("itp.id"), primary_key=True)
    by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    by_head = db.Column(db.Boolean, default=False, nullable=False)   # создал руководитель ТО — письмо сразу
    at = db.Column(db.DateTime, default=now_utc, nullable=False)
    not_needed_at = db.Column(db.DateTime)
    not_needed_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))

    itp = db.relationship("Itp", backref=db.backref("empty", uselist=False, cascade="all, delete-orphan"))
    by = db.relationship("User", foreign_keys=[by_id])
    not_needed_by = db.relationship("User", foreign_keys=[not_needed_by_id])


class ProjectRelease(db.Model):
    """Технолог «Запустить в производство» после загрузки маршрутки (решение владельца 23.11.2026): до этого часть
    проекта не видят мастер и руководитель производства. «Снять с производства» — пока мастер не нажал свою кнопку
    «Отправить в производство». Старые части проектов отмечены запущенными один раз (seed release_v1)."""

    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), primary_key=True)
    by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    at = db.Column(db.DateTime, default=now_utc, nullable=False)

    project = db.relationship("Project", backref=db.backref("release", uselist=False, cascade="all, delete-orphan"))
    by = db.relationship("User")


class BomInfo(db.Model):
    """BOM — список деталей без работ (загружает конструктор). «Отправить в технологический отдел» → главный технолог
    назначает технолога → технолог проставляет работы → «Запустить в производство» (когда у всех позиций есть работа)."""

    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), primary_key=True)
    uploaded_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    uploaded_at = db.Column(db.DateTime, default=now_utc, nullable=False)
    sent_at = db.Column(db.DateTime)
    sent_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    tech_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    tech_set_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))

    project = db.relationship("Project", backref=db.backref("bom", uselist=False, cascade="all, delete-orphan"))
    uploaded_by = db.relationship("User", foreign_keys=[uploaded_by_id])
    sent_by = db.relationship("User", foreign_keys=[sent_by_id])
    tech = db.relationship("User", foreign_keys=[tech_id])


class BomShown(db.Model):
    """«Показать» BOM, загруженный технологом или главным технологом (решение владельца 24.11.2026): до этого BOM видят
    только загрузивший, его технолог и главный технолог; после — ещё маркетинг, руководители проектов, руководитель КО."""

    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), primary_key=True)
    by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    at = db.Column(db.DateTime, default=now_utc, nullable=False)

    project = db.relationship("Project", backref=db.backref("bom_shown", uselist=False, cascade="all, delete-orphan"))
    by = db.relationship("User")


class MoveItemTaken(db.Model):
    """«Бригада забрала сама»: бригадир (слесарь проекта) отметил, что деталь из задания логисту забрали сами."""

    item_id = db.Column(db.Integer, db.ForeignKey("move_task_item.id"), primary_key=True)
    by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    at = db.Column(db.DateTime, default=now_utc, nullable=False)

    item = db.relationship("MoveTaskItem", backref=db.backref("taken", uselist=False, cascade="all, delete-orphan"))
    by = db.relationship("User")


class OrderAdd(db.Model):
    """«Добавить в заказ» (25.11.2026, решение владельца): изделие, которое пришло не по цепочке задач — BOM (конструктор
    или технолог отправил руководителю проекта) или маршрутка «в обход» (заказ не передавали в ТО / создан шаблон заказа),
    — ждёт одобрения. Одобряет руководитель проекта заказа, нет его — маркетинг; через N дней (IT, Setting
    order_add.days, по умолчанию 2) — ещё главный технолог (одно напоминание). Пока ждёт или отклонено — «Чертежи выданы
    в производство» нельзя. decision: add | reject."""

    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), primary_key=True)
    kind = db.Column(db.String(8), nullable=False, default="route")        # bom | route
    requested_at = db.Column(db.DateTime, default=now_utc, nullable=False)
    requested_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    reminded_at = db.Column(db.DateTime)
    decided_at = db.Column(db.DateTime)
    decided_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    decision = db.Column(db.String(8), default="")
    note = db.Column(db.String(300), default="")

    project = db.relationship("Project", backref=db.backref("order_add", uselist=False, cascade="all, delete-orphan"))
    requested_by = db.relationship("User", foreign_keys=[requested_by_id])
    decided_by = db.relationship("User", foreign_keys=[decided_by_id])

    @property
    def pending(self) -> bool:
        return self.decided_at is None


class OtkSkip(db.Model):
    """«Приёмка ОТК не нужна» у изделия (25.11.2026, решение владельца; например транспортные ложементы): все проверки
    журнала QSP изделия закрываются «Проверка пройдена» с пометкой (кто решил и почему), работы ОТК в маршруте
    закрываются; новые проверки — тоже сами. Ставит руководитель проекта изделия / заказа или руководитель ТО."""

    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), primary_key=True)
    by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    at = db.Column(db.DateTime, default=now_utc, nullable=False)
    reason = db.Column(db.String(300), nullable=False, default="")

    project = db.relationship("Project", backref=db.backref("otk_skip", uselist=False, cascade="all, delete-orphan"))
    by = db.relationship("User")


class ShipSkip(db.Model):
    """«Упаковка и отгрузка не нужны» у заказа (25.11.2026, решение владельца; ставит руководитель проекта): изделие,
    у которого все работы выполнены, само получает «Упаковано» / «Отгружено» (№ документа «не нужна») и уходит в архив."""

    itp_id = db.Column(db.Integer, db.ForeignKey("itp.id"), primary_key=True)
    by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    at = db.Column(db.DateTime, default=now_utc, nullable=False)

    itp = db.relationship("Itp", backref=db.backref("ship_skip", uselist=False, cascade="all, delete-orphan"))
    by = db.relationship("User")


class VtSkip(db.Model):
    """«Контроль сварки (VT) не нужен» у изделия (25.11.2026, решение владельца): работы с обязательной проверкой
    сварочного контролёра («Производственный контроль», уровень weld — СК) считаются проверенными; задач у контролёра
    нет. Ставят те же, кто «Приёмка ОТК не нужна» (otk_skip.may_skip), причина обязательна."""

    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), primary_key=True)
    by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    at = db.Column(db.DateTime, default=now_utc, nullable=False)
    reason = db.Column(db.String(300), nullable=False, default="")

    project = db.relationship("Project", backref=db.backref("vt_skip", uselist=False, cascade="all, delete-orphan"))
    by = db.relationship("User")


class BomDone(db.Model):
    """«Сделано» по BOM (25.11.2026): технолог проставил работы; система проверила — у каждой позиции хотя бы одна
    работа; BOM стал изделием (ещё не выданным в производство)."""

    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), primary_key=True)
    by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    at = db.Column(db.DateTime, default=now_utc, nullable=False)

    project = db.relationship("Project", backref=db.backref("bom_done", uselist=False, cascade="all, delete-orphan"))
    by = db.relationship("User")


class BomArchive(db.Model):
    """BOM в архиве (вместо «Отправить в технологический отдел»): видит только тот, кто загрузил (конструктор / РП)."""

    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), primary_key=True)
    by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    at = db.Column(db.DateTime, default=now_utc, nullable=False)

    project = db.relationship("Project", backref=db.backref("bom_archive", uselist=False, cascade="all, delete-orphan"))
    by = db.relationship("User")


class ItpAutoTask(db.Model):
    """Задача руководителю проекта, созданная сама: Progress report ITP в статусе RED (отставание). Отчёт в норме —
    задача закрывается сама; снова RED — открывается снова."""

    itp_id = db.Column(db.Integer, db.ForeignKey("itp.id"), primary_key=True)
    task_id = db.Column(db.Integer, db.ForeignKey("ws_task.id", ondelete="CASCADE"), nullable=False)

    itp = db.relationship("Itp", backref=db.backref("auto_task", uselist=False, cascade="all, delete-orphan"))
    task = db.relationship("WsTask")


class OrderCard(db.Model):
    """Карточка заказа (23.11.2026, решение владельца): маркетинг открывает заказ при заключении договора. Заказ и его ITP —
    одна запись itp (номер заказа = номер ITP, заказчик, оборудование, лист Progress report); здесь — данные договора.
    К заказу привязываются ITP, команда, изделия (маршрутки, BOM), плановые даты, Progress report."""

    itp_id = db.Column(db.Integer, db.ForeignKey("itp.id"), primary_key=True)
    po = db.Column(db.String(80), default="")              # № заказа покупателя (PO)
    contract_no = db.Column(db.String(80), default="")     # № договора
    contract_date = db.Column(db.Date)                     # поставка по договору
    note = db.Column(db.String(500), default="")
    updated_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    updated_at = db.Column(db.DateTime, default=now_utc, onupdate=now_utc, nullable=False)

    itp = db.relationship("Itp", backref=db.backref("order", uselist=False, cascade="all, delete-orphan"))
    updated_by = db.relationship("User")


class ItpSkip(db.Model):
    """«ITP не нужен» у заказа, открытого маркетингом (у пустого ITP — itp_empty.not_needed_at)."""

    itp_id = db.Column(db.Integer, db.ForeignKey("itp.id"), primary_key=True)
    by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    at = db.Column(db.DateTime, default=now_utc, nullable=False)

    itp = db.relationship("Itp", backref=db.backref("skip", uselist=False, cascade="all, delete-orphan"))
    by = db.relationship("User")


class OrderAutoTask(db.Model):
    """Задача руководителю проекта из карточки заказа, созданная сама (ключ: «fill:<itp>» — заполнить ITP,
    «dates:<проект>» — поставить плановые даты). Причина ушла — задача закрывается сама."""

    key = db.Column(db.String(40), primary_key=True)
    task_id = db.Column(db.Integer, db.ForeignKey("ws_task.id", ondelete="CASCADE"), nullable=False)

    task = db.relationship("WsTask")


class OrderFinish(db.Model):
    """Отделка по договору заказа (своей покраски нет — сторонние организации): покраска, горячее цинкование. Если да —
    этапы появляются в плановых датах изделий заказа."""

    itp_id = db.Column(db.Integer, db.ForeignKey("itp.id"), primary_key=True)
    paint = db.Column(db.Boolean, default=False, nullable=False)
    galv = db.Column(db.Boolean, default=False, nullable=False)

    itp = db.relationship("Itp", backref=db.backref("finish", uselist=False, cascade="all, delete-orphan"))


class ItpWpsSkip(db.Model):
    """«WPS не нужен» у заказа (исключительный путь через технологический отдел): бригада видит сборки без инженера
    по сварке и журнала WPS. Ставит руководитель технологического отдела."""

    itp_id = db.Column(db.Integer, db.ForeignKey("itp.id"), primary_key=True)
    by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    at = db.Column(db.DateTime, default=now_utc, nullable=False)

    itp = db.relationship("Itp", backref=db.backref("wps_skip", uselist=False, cascade="all, delete-orphan"))
    by = db.relationship("User")


class ItpLinkInfo(db.Model):
    """Как изделие привязано к заказу (для вкладки «Изделия»): how — upload (автоматически по № заказа при загрузке
    маршрутки), template (создан шаблон заказа), bom (при загрузке BOM), manual (вручную: «Привязать / сменить
    заказ»), merge (перенос из шаблона заказа), relink (заказ удалён — перепривязка). Кто и когда — itp_link."""

    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), primary_key=True)
    how = db.Column(db.String(12), nullable=False, default="upload")

    project = db.relationship("Project", backref=db.backref("link_info", uselist=False, cascade="all, delete-orphan"))


class StageDone(db.Model):
    """Факт этапа, который программа не видит сама (покраска, горячее цинкование у сторонних организаций): отмечает
    руководитель проекта или мастер кнопкой «выполнено»."""

    __table_args__ = (UniqueConstraint("project_id", "milestone", name="uq_stage_done"),)

    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    milestone = db.Column(db.String(16), nullable=False)
    done_on = db.Column(db.Date, nullable=False)
    by_id = db.Column(db.Integer, db.ForeignKey("user.id"))

    project = db.relationship("Project", backref=db.backref("stages_done", cascade="all, delete-orphan"))
    by = db.relationship("User")


class ItpMode(db.Model):
    """Режим ITP заказа (решение владельца 24.11.2026): общий ITP на весь заказ (нет строки / per_product=0) или
    у каждого изделия свой (per_product=1) — выбирает руководитель проекта."""

    itp_id = db.Column(db.Integer, db.ForeignKey("itp.id"), primary_key=True)
    per_product = db.Column(db.Boolean, nullable=False, default=False)
    by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    at = db.Column(db.DateTime, nullable=False, default=now_utc)

    itp = db.relationship("Itp", backref=db.backref("mode", uselist=False, cascade="all, delete-orphan"))
    by = db.relationship("User")


class ProductItp(db.Model):
    """ITP изделия (режим «у каждого изделия свой»): данные в формате ITP заказа; при первом открытии — копия ITP
    заказа как шаблон."""

    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), primary_key=True)
    data = db.Column(db.Text, nullable=False, default="")
    updated_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    updated_at = db.Column(db.DateTime, nullable=False, default=now_utc, onupdate=now_utc)

    project = db.relationship("Project", backref=db.backref("own_itp", uselist=False, cascade="all, delete-orphan"))
    updated_by = db.relationship("User")


class WsRiskOrder(db.Model):
    """Риск привязан к заказу (решение владельца 24.11.2026); изделие (project_id риска) — необязательно, когда риск про
    конкретную дробь. Шаблон рисков создаётся при открытии заказа (статус «Оценить»)."""

    risk_id = db.Column(db.Integer, db.ForeignKey("ws_risk.id", ondelete="CASCADE"), primary_key=True)
    itp_id = db.Column(db.Integer, db.ForeignKey("itp.id"), nullable=False, index=True)

    risk = db.relationship("WsRisk", backref=db.backref("order_ref", uselist=False, cascade="all, delete-orphan"))
    itp = db.relationship("Itp", backref=db.backref("risk_refs", cascade="all, delete-orphan"))


class WsTaskImport(db.Model):
    """Задача, загруженная из файла календаря .ics (Google Календарь → экспорт, 24.11.2026): UID события — без дублей
    при повторной загрузке."""

    __table_args__ = (UniqueConstraint("owner_id", "uid", name="uq_ws_task_import"),)

    task_id = db.Column(db.Integer, db.ForeignKey("ws_task.id", ondelete="CASCADE"), primary_key=True)
    owner_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    uid = db.Column(db.String(300), nullable=False)

    task = db.relationship("WsTask", backref=db.backref("ics_import", uselist=False, cascade="all, delete-orphan"))


class WsTaskDelegate(db.Model):
    """Делегированная задача (24.11.2026): task_id — задача у исполнителя, from_task_id — исходная у поручившего
    (у него она в «Ожидании»); исполнитель отметил «Готово» — исходная закрывается сама."""

    task_id = db.Column(db.Integer, db.ForeignKey("ws_task.id", ondelete="CASCADE"), primary_key=True)
    from_task_id = db.Column(db.Integer, db.ForeignKey("ws_task.id", ondelete="SET NULL"), index=True)
    by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    at = db.Column(db.DateTime, nullable=False, default=now_utc)

    task = db.relationship("WsTask", foreign_keys=[task_id],
                           backref=db.backref("delegated_from", uselist=False, cascade="all, delete-orphan"))
    from_task = db.relationship("WsTask", foreign_keys=[from_task_id],
                                backref=db.backref("delegated_to", uselist=False))
    by = db.relationship("User")



class ItpVersion(db.Model):
    """История ITP (24.11.2026): снимок данных плана после сохранения — кто и когда. Правки одного человека подряд
    (в пределах 10 минут) — одна версия. project_id — ITP изделия (режим «по изделиям»), пусто — ITP заказа.
    Номер последней версии — защита от одновременной правки (второй получает предупреждение, а не тихую перезапись)."""

    id = db.Column(db.Integer, primary_key=True)
    itp_id = db.Column(db.Integer, db.ForeignKey("itp.id"), nullable=False, index=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), index=True)
    data = db.Column(db.Text, nullable=False, default="")
    by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    at = db.Column(db.DateTime, nullable=False, default=now_utc)

    itp = db.relationship("Itp", backref=db.backref("versions", cascade="all, delete-orphan",
                                                     order_by="ItpVersion.id"))
    by = db.relationship("User")



class ProjectRename(db.Model):
    """Переименование изделия (24.11.2026: исправили № заказа или дробь). Старый номер помнится: маршрутка, загруженная
    со старым номером, дозагружается в это изделие, а не создаёт новое; ссылки в реестрах обновляются."""

    id = db.Column(db.Integer, primary_key=True)
    old_number = db.Column(db.String(50), nullable=False, index=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id", ondelete="CASCADE"), nullable=False, index=True)
    by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    at = db.Column(db.DateTime, nullable=False, default=now_utc)

    project = db.relationship("Project", backref=db.backref("renames", cascade="all, delete-orphan"))
    by = db.relationship("User")


# ---------------------------------------------------------------- автоархивирование (IT, 25.11.2026, app/autoarch.py)

class AutoRule(db.Model):
    """Общее правило автоархивирования действия (laser, roll, asm, ndt, ship…): «Да / Нет» и через сколько дней
    после «Отправить в производство» открытые работы действия закрываются сами. Нет строки — выключено."""

    key = db.Column(db.String(32), primary_key=True)
    on = db.Column(db.Boolean, default=False, nullable=False)
    days = db.Column(db.Integer, nullable=False)
    updated_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    updated_at = db.Column(db.DateTime, default=now_utc, onupdate=now_utc, nullable=False)


class AutoRuleProject(db.Model):
    """Своё правило у части проекта (перекрывает общее): «Нет» или другое число дней."""

    project_id = db.Column(db.Integer, db.ForeignKey("project.id", ondelete="CASCADE"), primary_key=True)
    key = db.Column(db.String(32), primary_key=True)
    on = db.Column(db.Boolean, default=False, nullable=False)
    days = db.Column(db.Integer, nullable=False)
    updated_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    updated_at = db.Column(db.DateTime, default=now_utc, onupdate=now_utc, nullable=False)

    project = db.relationship("Project", backref=db.backref("auto_rules", cascade="all, delete-orphan"))


class AutoWarn(db.Model):
    """Предупреждение «через 2 дня закроется само» показано / отправлено. Закрытие — не раньше чем через
    autoarch.WARN_DAYS после этой записи (включённое правило никогда не закрывает работы мгновенно)."""

    project_id = db.Column(db.Integer, db.ForeignKey("project.id", ondelete="CASCADE"), primary_key=True)
    key = db.Column(db.String(32), primary_key=True)
    at = db.Column(db.DateTime, default=now_utc, nullable=False)

    project = db.relationship("Project", backref=db.backref("auto_warns", cascade="all, delete-orphan"))


class AutoClosed(db.Model):
    """Журнал автоархивирования: что закрыто автоматически (для пометки «авто» и кнопки «Вернуть»).
    data — JSON: ops (id работ, которым поставлено done_at), sa (создан архив участка), packed (поставлено «Упаковано»)."""

    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id", ondelete="CASCADE"), nullable=False, index=True)
    key = db.Column(db.String(32), nullable=False)
    at = db.Column(db.DateTime, default=now_utc, nullable=False)
    count = db.Column(db.Integer, default=0, nullable=False)
    data = db.Column(db.Text, default="{}", nullable=False)

    project = db.relationship("Project", backref=db.backref("auto_closed", cascade="all, delete-orphan",
                                                            order_by="AutoClosed.id"))


class UserSubstitute(db.Model):
    """Замещение на время отсутствия (04.12.2026, IT, «Люди и права → Замещение»): заместитель под СВОИМ логином получает
    роль отсутствующего (role, роль в отделе, подгруппа, закладки, обязанности) на срок starts_on…ends_on включительно;
    своя роль заместителя сохранена в saved (JSON) и возвращается сама. Отметки пишутся на имя заместителя.
    state: plan — ещё не началось, active — действует, done — закончено. Новая таблица — db.create_all()."""

    id = db.Column(db.Integer, primary_key=True)
    absent_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    deputy_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    starts_on = db.Column(db.Date, nullable=False)
    ends_on = db.Column(db.Date, nullable=False)
    state = db.Column(db.String(8), default="plan", nullable=False)
    saved = db.Column(db.Text, default="{}", nullable=False)
    note = db.Column(db.String(200), default="")
    created_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    created_at = db.Column(db.DateTime, default=now_utc, nullable=False)
    ended_at = db.Column(db.DateTime)

    absent = db.relationship("User", foreign_keys=[absent_id])
    deputy = db.relationship("User", foreign_keys=[deputy_id])
    created_by = db.relationship("User", foreign_keys=[created_by_id])


class OrderExpect(db.Model):
    """Сколько изделий в заказе (04.12.2026): знает маркетинг / руководитель проекта, не технолог (изделия грузят разные
    технологи). Заказ закрывается сам, только когда загружено не меньше этого числа и все изделия отгружены или
    помечены «отгрузка не нужна». Не указано — сам не закрывается. Новая таблица — db.create_all()."""

    itp_id = db.Column(db.Integer, db.ForeignKey("itp.id", ondelete="CASCADE"), primary_key=True)
    n_products = db.Column(db.Integer, nullable=False)
    set_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    set_at = db.Column(db.DateTime, default=now_utc, onupdate=now_utc, nullable=False)

    itp = db.relationship("Itp", backref=db.backref("expect", uselist=False, cascade="all, delete-orphan"))
    set_by = db.relationship("User")


class OpCorrection(db.Model):
    """Правка отметки «сделано» в ведомости (04.12.2026): рабочий после отметки сам количество не меняет — он отправляет
    запрос мастеру (kind=request) или отмечает брак (defect: списывается сразу, мастер подтверждает или возвращает);
    fix — автозапись, когда мастер / руководитель уменьшил или снял отметку. state: open — ждёт решения, applied — брак
    списан, ждёт подтверждения мастера, approved / rejected — решено, auto — автозапись. Новая таблица — db.create_all()."""

    __tablename__ = "op_correction"

    id = db.Column(db.Integer, primary_key=True)
    op_id = db.Column(db.Integer, db.ForeignKey("component_operation.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = db.Column(db.String(8), nullable=False)
    qty = db.Column(db.Float)           # request: «должно быть»; defect: сколько штук брак; fix: новое значение
    old_qty = db.Column(db.Float)       # было на момент действия
    note = db.Column(db.String(300), default="")
    state = db.Column(db.String(8), default="open", nullable=False, index=True)
    by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    at = db.Column(db.DateTime, default=now_utc, nullable=False)
    decided_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    decided_at = db.Column(db.DateTime)
    decision_note = db.Column(db.String(300), default="")

    op = db.relationship("ComponentOperation", backref=db.backref("corrections", cascade="all, delete-orphan", order_by="OpCorrection.id"))
    by = db.relationship("User", foreign_keys=[by_id])
    decided_by = db.relationship("User", foreign_keys=[decided_by_id])
