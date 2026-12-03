# 01. Архитектура системы (Software Architecture Document)

> Дата последнего анализа: **22.11.2026**.

## 1. Архитектурный стиль

Монолитное веб-приложение Flask с **рендерингом страниц на сервере**:

* браузер получает готовый HTML (Jinja2), действия пользователя — обычные HTML-формы `POST` с CSRF-токеном;
  после действия сервер делает перенаправление (Post/Redirect/Get) и показывает flash-сообщение;
* **JSON/REST API нет** — все «эндпоинты» возвращают HTML, файл (xlsx/pdf) или перенаправление;
* один процесс, одна база SQLite, файлы — в папке `instance/uploads`;
* **фоновых задач и очередей нет**: письма отправляются синхронно внутри запроса (страница ждёт ответа
  SMTP), пересчёт журнала ОТК (`sync_journal`) — при открытии страницы. Единственная периодическая задача —
  CLI `flask send-reminders` (напоминания ОТК), её запускает планировщик Windows раз в день (настраивает IT).

Источник: `app/__init__.py`, `app/views.py`, `app/notifications.py`, `app/otk.py`.

## 2. Компоненты

| Компонент | Файл | Назначение |
|---|---|---|
| Фабрика приложения | `app/__init__.py` | Конфигурация, расширения, регистрация 15 blueprints (`auth`, `main`, `admin`, `prod`, `otk`, `blk`, `ndt`, `ext`, `mat`, `plan`, `load`, `ship`, `an`, `charts`, `ws`); фильтры Jinja (`dt`, `qty`); обработчики 403/404/413; `db.create_all()`; начальные данные (однократные `seed_*`, в т. ч. права руководителя проекта на «Диаграммы», «Рабочее пространство», «Риски», «Заказчики»); CLI `import-operations`, `import-goods`, `send-reminders`, `backup`; напоминания и автоматические риски — раз в час из обычных запросов; лог `instance/app.log` (ротация 1 МБ × 5) |
| Конфигурация | `app/config.py` | Чтение `.env`: `SECRET_KEY`, `DATABASE_URL`, `BASE_URL`, SMTP, адресаты, cookie; лимит загрузки 200 МБ (`MAX_UPLOAD_MB`) |
| Расширения | `app/extensions.py` | `db` (SQLAlchemy), `login_manager`, `csrf` |
| Модели | `app/models.py` | 67 таблиц, константы ролей, статусов, видов писем, статусов задач и рисков |
| Аутентификация | `app/auth.py` | `/login`, `/logout`, `load_user`, `roles_required`, `_is_safe_next` |
| Меню и права на модули | `app/menu.py` | `MODULES`, `DEFAULT_ACCESS`, `can`, `module_required`, счётчики меню, контекст меню для шаблонов |
| Права на колонки | `app/fields.py` | `TEMPLATE_MODULES`, `DEFAULT_ACCESS`, `can_view`/`can_edit`, `field_required`, свои колонки IT |
| Основные страницы | `app/views.py` (blueprint `main`) | Сводная, экраны кооперации, проекты, карточка проекта, детали, цепочка кооперации, импорт, письма, выгрузка |
| Производство | `app/production.py` (blueprint `prod`) | Изделия в работе, лазерная резка, сборка, маршрутная карта, их выгрузки |
| Журнал ОТК | `app/otk.py` (blueprint `otk`) | Журнал предъявления QSP 08.02.F4 |
| Заготовительный участок | `app/blanks.py` (blueprint `blk`) | Запуск в производство, ведомости участков, архив участка, блокировка чужой отметки |
| Дополнительные операции | `app/extra.py` (blueprint `ext`) | Работы без своей ведомости; автозакрытие С и работ кооперации |
| NDT | `app/ndt.py` (blueprint `ndt`) | Карта контроля швов, сверка с маршрутом |
| Материалы | `app/materials.py` (blueprint `mat`) | «Итоги по материалам», справочник товаров, «Металл в производстве» |
| Профиль и пруток | `app/profiles.py` | Трубный лазер или пила (зажим Ø220) для «▦ Материал» |
| Архив проекта | `app/archive_xlsx.py` | «Рабочий проект» / «Архив проекта» в Excel |
| Диаграммы | `app/charts.py` (blueprint `charts`) | Ганта, готовность по этапам, отклонения, темп и прогноз — HTML и SVG на сервере, без библиотек |
| Рабочее пространство | `app/workspace.py` (blueprint `ws`) | Календарь и .ics, задачи (канбан, список, повтор, напоминания), реестры (контакты, документы, расчёты), риски и автоматические риски, заказчики и журнал общения, светофор, отчёт заказчику |
| Отчёты Excel | `app/xlreport.py` | Общий бланк отчётов: шапка, блоки «подпись — значение», таблицы, полосы выполнения, печать A4 |
| Просмотр документации | `app/mdview.py` | Markdown → HTML для «Администрирование → Документация» |
| Администрирование | `app/admin.py` (blueprint `admin`, `/admin`) | Почта, операции, справочник товаров, отделы, права, шаблоны модулей, пользователи, закрытие проектов, документация |
| Справочники и начальные данные | `app/catalog.py` | Отделы по умолчанию, однократные переходы данных, импорт справочника работ |
| Импорт | `app/production_import.py`, `app/pdf_import.py`, `app/excel_import.py` | Разбор файлов в общую структуру `ProductionData` |
| Запись импорта | `app/production_store.py` | Слияние изделия с БД, хранение исходных файлов |
| Сводка | `app/summary.py` | `project_stats()` — агрегирующие запросы |
| Уведомления | `app/notifications.py` | Тексты писем, отправка SMTP, журнал, «одно письмо один раз» |
| Выгрузка | `app/export_xlsx.py` | Книга Excel по проектам |
| Время | `app/timeutil.py` | UTC в БД ↔ Europe/Tallinn в интерфейсе |
| Интерфейс | `app/templates/*.html`, `app/static/css/apl.css` | `layout.html` (верх + меню), страницы модулей; `base.html` не используется |
| Стартовые пользователи | `seed.py` | Создание пользователей из `.env` |

## 3. Диаграмма компонентов

```mermaid
flowchart LR
  B[Браузер<br/>HTML-формы + CSRF] -->|HTTP GET/POST| F[Flask app<br/>app/__init__.py]
  F --> AUTH[auth<br/>вход/выход]
  F --> MAIN[main<br/>views.py]
  F --> PROD[prod<br/>production.py]
  F --> OTK[otk<br/>otk.py]
  F --> ADM[admin<br/>admin.py]
  F --> BLK[blk · ext · ndt · mat<br/>участки, доп. операции, NDT, материалы]
  MAIN & PROD & OTK & ADM & BLK --> PERM[Права<br/>menu.py · fields.py · auth.roles_required]
  MAIN --> IMP[Импорт<br/>production_import · pdf_import · excel_import]
  IMP --> STORE[production_store]
  MAIN --> NOTIF[notifications]
  MAIN & PROD --> SUM[summary]
  MAIN --> EXP[export_xlsx]
  ADM --> CAT[catalog]
  STORE & MAIN & PROD & OTK & ADM & BLK & NOTIF & SUM & CAT --> DB[(SQLite<br/>instance/app.db)]
  STORE --> FS[(instance/uploads<br/>исходные файлы)]
  NOTIF -->|SMTP SSL| SMTP[(Почтовый сервер<br/>SMTP_HOST)]
  F --> LOG[(instance/app.log)]
```

## 4. Взаимодействие frontend и backend

* Каждая страница наследует `layout.html`; меню, счётчики и полоса «Проект / Выгрузить» передаются через
  `menu_context()` (`app/menu.py`).
* Права текущего пользователя на колонки доступны шаблонам через глобальные функции `can_view`, `can_edit`,
  `field_mode`, `field_display` (`app/__init__.py`). Шаблоны **только скрывают** элементы, решения принимает сервер
  (см. `04_users_roles_permissions.md`, раздел 7).
* Формы передают `csrf_token` и, как правило, `next` — адрес возврата; сервер принимает только внутренний путь
  (`auth._is_safe_next`).
* JavaScript встроен в шаблоны: автоотправка форм при изменении (`onchange="this.form.submit()"`), переключение
  «Все позиции / Только сборки», «Режим правки» таблицы изделия, подтверждения удаления, показ пароля.
* Даты и время вводятся через `<input type="datetime-local">` / `type="date"` в местном времени (Europe/Tallinn),
  на сервере переводятся в UTC (`timeutil.parse_input`).

## 5. Взаимодействие с базой данных

* ORM SQLAlchemy, сессия на запрос; коммиты выполняют обработчики.
* Схема создаётся `db.create_all()` при каждом старте: **создаются только отсутствующие таблицы**, колонки в
  существующие таблицы не добавляются. Поэтому новые данные кладутся в новые таблицы (`part_sheet`, `part_order`,
  `part_issue`, `product_designer`, `otk_entry` …) — см. комментарии в `models.py`.
* Начальные данные (`catalog.seed_defaults`, `fields.seed_field_access`) пишутся один раз; факт записи хранится в
  `setting` (метки `access_seeded`, `fields_seeded`, `dept_*_seeded`, `part_*_seeded*`).
* Каскадное удаление задаётся на уровне ORM (`cascade="all, delete-orphan"`). `PRAGMA foreign_keys` в коде
  не включается — SQLite внешние ключи **не проверяет** (см. `DOCUMENTATION_AUDIT.md`).
* Сводные цифры считаются группирующими SQL-запросами (`summary.project_stats`), не перебором в Python.

## 6. Внешние сервисы

| Сервис | Как | Подробно |
|---|---|---|
| SMTP-сервер (по умолчанию `smtppro.zoho.eu:465`, SSL) | `smtplib.SMTP_SSL` | `09_integrations.md` |
| Учётная система предприятия | **Нет прямой связи** — пользователь загружает выгрузки .xlsx вручную | `09_integrations.md` |
| PDF «Traceability List» | Загрузка файла вручную | `09_integrations.md` |

## 7. Потоки данных

### 7.1. Загрузка изделия

```mermaid
flowchart TD
  U[Технолог: файл .xlsx/.pdf] --> UP[POST /import]
  UP -->|xlsx| PX[production_import.parse_production<br/>определение формата по заголовкам]
  UP -->|pdf| PP[pdf_import.parse_traceability_pdf]
  PX & PP --> PD[ProductionData:<br/>шапка, позиции, операции, детали ОТК]
  PD --> DR[(import_draft — JSON)]
  UP --> PEND[(uploads/pending/token.xlsx)]
  DR --> PV[GET /import/token — предпросмотр]
  PV --> CF[POST /import/token/confirm]
  CF --> ST[production_store.store_production<br/>product · component · component_operation · project_file]
  CF --> PARTS[part — детали с ОТК/ОТК ВК]
  CF --> N[notifications.notify_parts_added / evaluate]
```

### 7.2. Цепочка кооперации и письма

```mermaid
flowchart LR
  A[Загрузка<br/>part] --> S[Технолог: Ведомость отправлена<br/>part_sheet] -->|письмо NOTIFY_SUPPLY| O[Снабженец: Заказано<br/>part_order]
  O -->|все заказаны → письмо NOTIFY_STOREKEEPER| R[Кладовщик: Принято<br/>part.received_at]
  R -->|все приняты → письмо NOTIFY_QC| Q[ОТК: Контроль пройден<br/>part.inspected_at]
  Q -->|все проверены → письмо NOTIFY_MASTER| I[Мастер: Отданы в бригаду<br/>part_issue]
```

### 7.3. Производство и ОТК

```mermaid
flowchart LR
  CO[component_operation<br/>из импорта] --> L[Лазерная резка<br/>qty_fact, done_at, op_record]
  CO --> ASM[Сборка: отметка отдела<br/>component_operation_mark]
  P[project] --> WO[Изделия в работе<br/>assignment · work_order · order_comment]
  WO --> ASM
  OP[operation + operation_dept<br/>работы отдела ОТК] --> J[sync_journal]
  C[component] --> J
  J --> OE[otk_entry<br/>предъявил → заключение → решения]
```

## 8. Развёртывание

* Сейчас: `flask --app wsgi run --host 127.0.0.1 --port 5000` на рабочем компьютере (Windows), только локально
  (`CLAUDE.md`). SQLite без режима WAL и без `busy_timeout`, резервного копирования в программе нет
  (см. `02_database_schema.md`, раздел «Сильные и слабые стороны»).
* План: `waitress-serve`, HTTPS через обратный прокси, `SESSION_COOKIE_SECURE=1` — **не реализовано**.
* Переносимые данные: `instance/app.db`, `instance/uploads/`, `.env` (секреты).


## Миграции схемы (24.11.2026)

`app/extensions.py` — `Migrate`; папка `migrations/` (Alembic, `render_as_batch` для SQLite). Таблицы создаёт
`db.create_all()`; новые колонки существующих таблиц — только миграцией. При запуске `app._migrate_db`: база без
`alembic_version` отмечается базовой версией `base0001`, затем `upgrade`. В тестах (TESTING) миграции не запускаются.
Команды: `flask --app wsgi db revision -m "..."`, `db upgrade`, `db check` (сверка моделей и базы).
Перенос на другой компьютер — папка `../перенос_*` с `УСТАНОВИТЬ.bat` / `ЗАПУСТИТЬ.bat`.
