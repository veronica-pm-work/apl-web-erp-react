# 08. API Documentation

> Дата последнего анализа: **22.11.2026** (сверено с `app.url_map`, повторно — после «Рабочего пространства»). Всего
> **161 маршрут** в 15 blueprints (`an` 1, `auth` 2, `main` 40, `admin` 43, `plan` 3, `load` 4, `ship` 3, `prod` 14, `otk` 10,
> `blk` 8, `ndt` 5, `ext` 6, `mat` 2, `charts` 1, `ws` 19) + статика `/static/…` + 4 команды CLI.
> 22 маршрута, которых раньше не было в документе, — в разделе «Дополнительно (22.11.2026)» перед CLI.

## Общие правила

* **JSON API нет.** Все маршруты — HTML-страницы, файлы или перенаправления (302) для браузера.
* Входные данные — `application/x-www-form-urlencoded` или `multipart/form-data` (загрузка файла), параметры GET — в строке запроса.
* Все POST требуют поле `csrf_token` (Flask-WTF); без него — 400.
* Все маршруты, кроме `/login`, требуют вход (`login_required`); без входа — 302 на `/login?next=…`.
* `next` (в формах) — адрес возврата после действия, принимается только внутренний путь.
* Ответы на действия: 302 + flash-сообщение (успех/ошибка показываются на следующей странице).
* Ошибки: 400 (неверные данные формы), 403 (нет прав — `error.html` «Недостаточно прав для этого действия.»),
  404 (нет записи / страницы), 413 (файл > 10 МБ).
* Обозначения прав: **M:x** — модуль `x` (`module_required`), **F:x.y** — право «Изменяет» на колонку
  (`field_required`), **R:…** — роль в коде (`roles_required`), **L** — только вход.

## auth (`app/auth.py`)

| Метод | URL | Назначение | Параметры | Права | Ответ | Таблицы |
|---|---|---|---|---|---|---|
| GET, POST | `/login` | Вход | form: `username`, `password`; query: `next` | — | страница / 302 | user |
| POST | `/logout` | Выход | — | L | 302 `/login` | — |

## main (`app/views.py`)

### Обзор и кооперация

| Метод | URL | Назначение | Параметры | Права | Ответ | Таблицы |
|---|---|---|---|---|---|---|
| GET | `/` | Сводная по изделиям или переход в первый модуль | `done=1` — показать завершённые | L | HTML / 302 | project, part*, product, component, component_operation, … |
| GET | `/coop` | Приёмка с кооперации | `f` (work, sheet, ord, recv, qc, done, all), `project` | M:coop | HTML | part, part_sheet, part_order, part_issue, custom_* |
| GET | `/sup` | Снабжение | `f` (ord, nodate — без даты прихода, late — приход просрочен, ordd, all), `project` | M:sup | HTML | то же |
| GET | `/acc` | Приёмка | `f` (recv, rcvd, all), `project` | M:acc | HTML | то же |
| GET | `/qc` | Входной контроль ВК | `f` (qc, recv, done, all), `project` | M:qc | HTML | то же |
| GET | `/iss` | Выдача в бригаду ВК | `f` (wait, given, all), `project` | M:iss | HTML | part, part_issue |
| POST | `/field/<field_id>/<entity_id>` | Значение своей колонки IT | `value`, `next` | L + модуль колонки + «Изменяет» на колонку; в `asm` слесарь — свой проект | 302; 403; 404 | custom_value |

### Проекты

| Метод | URL | Назначение | Параметры | Права | Ответ | Таблицы |
|---|---|---|---|---|---|---|
| GET | `/projects` | Загрузка проектов (форма + список) | `done=1` | M:proj | HTML | project |
| GET | `/export` | Выгрузка в Excel | `project` (id) — один проект, иначе все незавершённые | L + видит `sum` | .xlsx; 403; 404 | project, product, component, component_operation, part, custom_* |
| POST | `/projects/new` | Создать проект вручную | `number` (≤ 50) | R:technologist | 302 | project |
| GET | `/projects/<project_id>` | Карточка проекта | — | L (содержимое — по правам) | HTML; 404 | все проектные; вызывает `sync_journal` → otk_entry |
| POST | `/products/<product_id>/designer` | Конструктор изделия | `designer_id` (пусто — снять) | R:technologist | 302 | product_designer |
| POST | `/products/<product_id>/components` | Сохранить «Режим правки» | поля `c-<component_id>-<колонка>` | M:sum + F:sum.<колонка> для каждой | 302; 400; 403 | component |
| POST | `/projects/<project_id>/delete` | Удалить проект | — | R:technologist | 302 | project и каскад, custom_value, файлы |
| GET | `/files/<file_id>/open` и `/download` | Исходный файл | — | R:technologist, pm | файл; 404 | project_file |
| POST | `/projects/<project_id>/parts/add` | Добавить деталь кооперации | `drawing_no` (≤ 100), `qty_plan` (> 0) | R:technologist | 302 | part |
| POST | `/parts/<part_id>/delete` | Удалить деталь | — | R:technologist | 302 | part, part_* ; письма |

### Цепочка кооперации

| Метод | URL | Назначение | Параметры | Права | Ответ | Таблицы |
|---|---|---|---|---|---|---|
| POST | `/projects/<project_id>/sheet` | Ведомость отправлена (вся часть) | `next` | F:coop.sheet | 302 | part_sheet, notification |
| POST | `/projects/<project_id>/order` | Заказано | `part_ids` (много) или `all=1`; `at` (datetime-local); `expected` (date) | F:sup.ordered | 302 | part_order, notification |
| POST | `/parts/<part_id>/expected` | Ожидаемая дата прихода заказанной детали ВК (пусто — снять) | `expected` (гггг-мм-дд), `next` | F:sup.ordered | 302 | part_order |
| POST | `/parts/<part_id>/unorder` | Снять «Заказано» | — | F:sup.ordered | 302 | part_order |
| POST | `/projects/<project_id>/receive` | Принято | `part_ids`, `at` | F:acc.received | 302 | part, notification |
| POST | `/parts/<part_id>/unreceive` | Снять приёмку | — | F:acc.received | 302 | part |
| POST | `/projects/<project_id>/inspect` | Контроль пройден | `part_ids`, `at` | F:qc.inspected | 302 | part, notification |
| POST | `/parts/<part_id>/uninspect` | Снять контроль | — | F:qc.inspected | 302 | part |
| POST | `/projects/<project_id>/issue` | Отданы в бригаду | `part_ids` или `all=1`, `at` | F:iss.issued | 302 | part_issue |
| POST | `/parts/<part_id>/unissue` | Снять выдачу | — | F:iss.issued | 302 | part_issue |
| POST | `/notifications/<notification_id>/retry` | Повторить письмо | — | R:technologist | 302 | notification |

### Импорт

| Метод | URL | Назначение | Параметры | Права | Ответ | Таблицы |
|---|---|---|---|---|---|---|
| GET | `/import` | То же, что `/projects` | — | R:technologist | HTML | — |
| POST | `/import` | Загрузить файл | multipart `file` (.xlsx / .pdf, ≤ 10 МБ) | R:technologist | 302 → `/import/<token>`; HTML с ошибкой; 413 | import_draft, uploads/pending |
| GET | `/import/<token>` | Предпросмотр | — | R:technologist + автор черновика | HTML / 302 | import_draft, project, product, user |
| POST | `/import/<token>/confirm` | Подтвердить | `mode` (`add` \| `replace`, иначе 400), `designer_id` | R:technologist + автор | 302 | project, product, component, component_operation, project_file, part, product_designer, notification |

## prod (`app/production.py`)

| Метод | URL | Назначение | Параметры | Права | Ответ | Таблицы |
|---|---|---|---|---|---|---|
| GET | `/orders` | Изделия в работе | — | M:orders | HTML | project, assignment, work_order, order_comment |
| POST | `/orders/<project_id>` | Сохранить строку | `fitters` (много) / `brigade_all=1`; `add_fitter`; `remove`; `deadline` (date); `comment` | M:orders + хотя бы одно из F:orders.brigade/deadline/comment | 302; 403 | assignment, work_order, order_comment |
| GET | `/orders/export` | Выгрузка | — | M:orders | .xlsx | то же |
| GET | `/laser` | Лазерная резка: список запущенных частей или ведомость; `view=mat` — список листов проекта | `project`, `archive=1`, `view=mat` | M:laser | HTML; 302, если часть не запущена | component_operation, op_record, project_launch, station_archive |
| POST | `/laser/<op_id>/cut` | Вырезано | `qty` | F:laser.cut + M:laser + запуск + отдел ЛР или мастер | 302; 400; 403 | component_operation |
| POST | `/laser/<op_id>/heat` | Номер плавки | `heat` (≤ 60) | F:laser.heat + M:laser + запуск + отдел ЛР или мастер | 302; 400; 403 | op_record |
| POST | `/laser/project/<project_id>/archive` | В архив / вернуть | `undo=1` — вернуть | M:laser + F:laser.cut; в архив — только всё вырезано | 302 | station_archive |
| GET | `/laser/export` | Ведомость заготовок | `project` (обязателен, иначе 404) | M:laser | .xlsx | component_operation, op_record |
| GET | `/assembly` | Сборка | — | M:asm | HTML | assignment, component_operation, component_operation_mark |
| POST | `/assembly/<op_id>` | Сделано | `done` (`1` — поставить, иначе снять) | F:asm.done + M:asm + свой проект + отдел СБО | 302; 403 | component_operation_mark |

## blk (`app/blanks.py`)

`<sid>` — участок: `plasma`, `tube`, `saw`, `shear`, `mach`, `roll`, `edge` (неизвестный → 404). M:`<sid>` — модуль участка.

| Метод | URL | Назначение | Параметры | Права | Ответ | Таблицы |
|---|---|---|---|---|---|---|
| GET | `/blanks` | Запуск в производство, ход по участкам, загрузка участков | `done=1` — и завершённые | M:launch | HTML | project, project_launch, component_operation, work_order |
| POST | `/blanks/launch/<project_id>` | Отправить в производство / отменить | `undo=1` — отменить | M:launch + F:launch.go | 302; 403 | project_launch |
| GET | `/blanks/<sid>` | Ведомость участка: список частей или ведомость; `view=mat` (только tube, saw) — профиль / прутки проекта | `project`, `f` (ready, wait, p, d), `archive=1`, `view=mat` | M:`<sid>` | HTML; 302, если часть не запущена | component_operation, op_record, station_archive |
| POST | `/blanks/<sid>/<op_id>/done` | Сколько сделано | `qty`, `f` | M:`<sid>` + F:`<sid>`.cut + запуск | 302; 400; 403 | component_operation |
| POST | `/blanks/<sid>/<op_id>/heat` | Номер плавки | `heat` (≤ 60), `f` | M:`<sid>` + F:`<sid>`.heat + запуск | 302; 400; 403 | op_record |
| POST | `/blanks/<sid>/project/<project_id>/archive` | В архив / вернуть | `undo=1` — вернуть | M:`<sid>` + F:`<sid>`.cut; в архив — только всё сделано | 302; 403 | station_archive |
| GET | `/blanks/<sid>/export` | Ведомость участка в Excel | `project` (обязателен) | M:`<sid>` | .xlsx | component_operation, op_record |

## ext (`app/extra.py`)

| Метод | URL | Назначение | Параметры | Права | Ответ | Таблицы |
|---|---|---|---|---|---|---|
| GET | `/extra` | Дополнительные операции | `f` (`all`), `code` | M:extra | HTML | component_operation, operation, assignment |
| POST | `/extra/<op_id>` | Выполнено / снять | `done` (`1`/`0`), `code`, `f` | M:extra + F:extra.done + отдел у работы (+ бригада для слесаря) | 302; 403 | component_operation |
| POST | `/extra/project/<project_id>/all` | Отметить все работы кода по части проекта | `code_raw`, `code`, `f` | M:extra + те же проверки по каждой работе | 302 | component_operation |

| GET | `/store/<kind>` | Приёмка ПК (`buy`) / ПЗ (`cust`) | `f` (`all`) | M:`<kind>` | HTML | component_operation |
| POST | `/store/<kind>/<op_id>` | Получено / снять | `done`, `f` | M + F:`<kind>`.done | 302; 400; 403 | component_operation |
| POST | `/store/<kind>/project/<project_id>` | Получено всё по части проекта | `f` | M + F:`<kind>`.done | 302; 403 | component_operation |

| POST | `/blanks/<sid>/project/<project_id>/all` | Всё сделано и в архив участка | — | M:`<sid>` + F:`<sid>`.cut + запуск | 302; 403 | component_operation, station_archive |
| POST | `/laser/project/<project_id>/all` | Всё вырезано и в архив | — | M:laser + F:laser.cut + запуск | 302; 403 | component_operation, station_archive |

В `admin` (IT): GET `/admin/docs` — список документов; GET `/admin/docs/<файл>` — просмотр (`raw=1` — скачать .md);
открываются только файлы из списка `admin.DOCS`.
В `otk`: GET `/otk/journal/export` (`project`) — журнал в Excel. В `admin` (IT): GET `/admin/projects`, POST
`/admin/projects/<id>/close` (`note`, `undo=1`) — закрыть / вернуть часть проекта.
В `main`: GET `/go` (`project`) — переход к части проекта или к «Сводной» (полоса «Проект / Открыть»). GET `/overview` — «Производство: обзор» (M:pview). В `otk`: POST `/otk/add` (`component_id`, F:otkj.include) —
добавить сборку в журнал. В `main` добавлен GET `/archive` — «Архив проектов» (`q` — поиск), M:parch. Карточка `/projects/<id>` — только при одной
из закладок `views.CARD_MODULES` (иначе 403). В `admin` форма пользователя принимает `position`, `custom` (`1`/`0`),
`modules` (много).

## otk (`app/otk.py`)

| Метод | URL | Назначение | Параметры | Права | Ответ | Таблицы |
|---|---|---|---|---|---|---|
| GET | `/otk/journal` | Журнал предъявления | `f` (work, wait, check, decide, done, all), `project` | M:otkj | HTML | otk_entry (sync), component, operation, operation_dept |
| POST | `/components/<component_id>/otk` | Включить / убрать позицию | `on` (`1`/`0`), `next` | F:otkj.include | 302 | otk_entry |
| POST | `/otk/<entry_id>/plan` | Плановая дата | `plan_date` (date или пусто) | F:otkj.plan | 302 | otk_entry |
| POST | `/otk/<entry_id>/qty` | Количество | `qty` (≥ 0 или пусто) | F:otkj.qty | 302 | otk_entry |
| POST | `/otk/<entry_id>/present` | Предъявить / отменить | `qty` (необяз.), `undo=1` — отмена | F:otkj.presented | 302 | otk_entry |
| POST | `/otk/<entry_id>/verdict` | Заключение ОТК (один раз) | `verdict` (`Принято`/`Не принято`), `act` (№ акта, ≤ 80), `note` | F:otkj.verdict | 302 | otk_entry, otk_act |
| POST | `/otk/<entry_id>/designer` | Решение конструктора | `decision` (обязателен) | F:otkj.designer | 302 | otk_entry |
| POST | `/otk/<entry_id>/tech` | Решение технолога | `decision` (обязателен) | F:otkj.tech | 302 | otk_entry |

## admin (`app/admin.py`, префикс `/admin`, все — только отдел IT)

| Метод | URL | Назначение | Параметры | Права | Таблицы |
|---|---|---|---|---|---|
| GET, POST | `/admin/mail` | Адреса уведомлений | `NOTIFY_SUPPLY`, `NOTIFY_STOREKEEPER`, `NOTIFY_QC`, `NOTIFY_MASTER` | M:mail | setting |
| GET | `/admin/operations` | Справочник работ | `applied` | M:ops | operation, operation_dept, component_operation |
| POST | `/admin/operations/save` | Применить все | `present_<id>`, `depts_<id>` (много) | M:ops | operation, operation_dept |
| POST | `/admin/operations/<op_id>/dept` | Применить в строке | `depts_<id>` | M:ops | то же |
| POST | `/admin/operations/import` | Загрузить справочник | multipart `file` (.xlsx) | M:ops | operation, operation_dept |
| POST | `/admin/operations/add` | Добавить операцию | `code`, `name_ru`, `dept` | M:ops | operation, operation_dept |
| GET | `/admin/departments` | Отделы | — | M:depts | department, user, operation_dept |
| POST | `/admin/departments/add` | Добавить отдел | `name` | M:depts | department |
| POST | `/admin/departments/<dept_id>/save` | Изменить | `name`, `sort_order` | M:depts | department |
| POST | `/admin/departments/<dept_id>/delete` | Удалить | — | M:depts | department, module_access |
| GET | `/admin/rights` | Права на модули | — | M:rights | module_access |
| POST | `/admin/rights` | Сохранить | `acc` (много, `модуль:отдел`) | M:rights | module_access |
| GET | `/admin/templates` | Шаблон модуля | `module` (иначе первый; неизвестный → 404) | M:tpl | field_access, custom_field, module_access |
| POST | `/admin/templates/<module>` | Сохранить права колонок | `m_<колонка>_<отдел>` = `''`/`view`/`edit` | M:tpl | field_access |
| POST | `/admin/templates/<module>/add` | Своя колонка | `label`, `ftype` | M:tpl | custom_field, field_access |
| POST | `/admin/templates/field/<field_id>/save` | Изменить колонку | `label`, `sort_order` | M:tpl | custom_field |
| POST | `/admin/templates/field/<field_id>/delete` | Удалить колонку | — | M:tpl | custom_field, custom_value, field_access |
| GET | `/admin/users` | Пользователи | — | M:users | user, department |
| POST | `/admin/users` | Создать | `username`, `full_name`, `role` (отдел), `dept_role` (код роли; пусто — «Сотрудник»), `subgroup`, `position`, `password` | M:users | user |
| GET, POST | `/admin/users/<user_id>` | Изменить | те же (`password` — необяз.) | M:users | user |
| POST | `/admin/users/<user_id>/delete` | Удалить | — | M:users | user, import_draft |

## Дополнительно (22.11.2026) — маршруты, которых не было в документе

### main (`app/views.py`)

| Метод | Адрес | Назначение | Параметры | Права | Ответ | Таблицы |
|---|---|---|---|---|---|---|
| GET | `/home` | Куда попасть после входа: с модулем «Изделия в работе» — туда, иначе `/` | — | L | 302 | — |
| GET | `/start` | «Загрузка проекта TRL» (главный технолог): загрузка, сводная своих проектов, детали ВК | — | M:proj | HTML | project, part |
| GET | `/launched` | «Изделия в производстве» (руководитель проекта): ход и «Команда» | — | M:plaunch | HTML | project, project_launch, project_member |
| POST | `/projects/<project_id>/team` | Назначить / снять в команде (РП, инженер по сварке), «назначить себя» | `role_key` (pm, svar) + `user_id`; `self=1` — назначить себя (РП); `remove=<id записи>` — снять; `next` | L + шаблон `pcard` (`team_*`) | 302 | project_member |
| POST | `/components/<component_id>/comment` | Комментарий к позиции | `text` (≤ 1000), `next` | M:sum + F:sum.comments | 302 | component_comment |
| GET | `/files/<file_id>/<open\|download>` | Исходный файл изделия (открыть / скачать) | — | R: роли просмотра производства (`PRODUCTION_VIEW_ROLES`) | файл; 404 | project_file |
| POST | `/parts/<part_id>/check` | Входной контроль детали ВК: «Пройден» / «Не пройден» + комментарий (при браке — № протокола) | `verdict` (pass, fail), `note` | F:qc.inspected | 302; брак — письмо снабженцу | part_check, part, notification |

### prod (`app/production.py`)

| Метод | Адрес | Назначение | Параметры | Права | Ответ | Таблицы |
|---|---|---|---|---|---|---|
| POST | `/orders/<project_id>/note/<dept>` | Комментарий отдела к заказу (маркетинг…) | `text` (≤ 1000) | M:orders + F:orders.note_<отдел> | 302; 403 | project_note |
| GET | `/routecard` | «Маршрутная карта» (слесарь): состав, где позиция, «можно собирать»; поиск по № чертежа / компонента — в браузере | `project` | M:rcard (слесарь — только свои проекты) | HTML | component, component_operation, assignment |
| POST | `/routecard/<comp_id>/question` | «? вопрос» конструктору или технологу по позиции | `who` (design, tech), `text` | M:rcard; слесарь — только по своим проектам | 302; письмо | component_comment, notification |

### ndt (`app/ndt.py`)

| Метод | Адрес | Назначение | Параметры | Права | Ответ | Таблицы |
|---|---|---|---|---|---|---|
| GET | `/ndt` | NDT — контроль швов: части проектов, «Ждут NDT», расхождения с маршрутом | `done=1` | M:ndt | HTML | project, ndt_file, ndt_weld, ndt_skip |
| GET | `/ndt/<project_id>` | NDT части проекта: швы по чертежам, чего нет в маршруте | — | M:ndt | HTML | ndt_*, component_operation |
| POST | `/ndt/<project_id>/upload` | Загрузить NDT (.xlsx) | multipart `file` | M:ndt + F:ndt.upload | 302 | ndt_file, ndt_weld, ndt_skip |
| POST | `/ndt/<project_id>/skip` | «NDT не нужен» / «NDT нужен» (`undo`) | `undo` | M:ndt + F:ndt.upload | 302 | ndt_skip |
| GET | `/ndt/file/<file_id>` | Скачать загруженный NDT | — | M:ndt | файл | ndt_file |

### mat (`app/materials.py`)

| Метод | Адрес | Назначение | Параметры | Права | Ответ | Таблицы |
|---|---|---|---|---|---|---|
| POST | `/projects/<project_id>/materials` | Загрузить «Итоги по материалам» (.xlsx) | multipart `file` | R:technologist, techhead (главный технолог — только свои проекты) | 302 | material_file, material_line, goods_item |
| GET | `/blanks/metal` | «Металл в производстве»: лист, трубы, пруток запущенных проектов — сколько осталось | — | модуль `metal` (`can`) | HTML; 403 | material_*, component, component_operation |

### admin (`app/admin.py`)

| Метод | Адрес | Назначение | Параметры | Права | Таблицы |
|---|---|---|---|---|---|
| GET | `/admin/goods` | Справочник товаров: сколько загружено, поиск | `q` | M:goods | goods_item |
| POST | `/admin/goods/import` | Загрузить «Кодировку товаров» (.xlsx); перегруппировать материалы | multipart `file` | M:goods | goods_item, material_line |
| POST | `/admin/rights/<dept>` | Сохранить закладки одного отдела (вид «По отделу») | `mod` (много) | M:rights | module_access |
| POST | `/admin/projects/<project_id>/close` | Закрыть часть проекта / «Вернуть в работу» (`undo=1`) | `note`, `undo` | M:pclose | project_closed |
| GET | `/admin/docs/<name>` | Показать документ из списка `admin.DOCS` | — | M:docs | — (файлы `docs/`) |
| POST | `/admin/departments/<code>/roles/add` | Добавить роль в отдел (закладки и права — копия отдела); `head=1` — руководитель (один на отдел) | `name` (≤ 60), `head` | M:depts | department, dept_role, module_access, field_access |
| POST | `/admin/departments/<dept_id>/move` | Порядок отдела: выше / ниже соседнего | `dir` (up, down) | M:depts | department |
| POST | `/admin/roles/<code>/save` | Переименовать роль | `name` | M:depts | dept_role, department |
| POST | `/admin/roles/<code>/delete` | Удалить роль без людей и операций (не `lead`, `techhead`) | — | M:depts | dept_role, department, module_access, field_access |
| POST | `/admin/departments/<code>/subgroups/add` | Добавить подгруппу отдела | `name` (≤ 100) | M:depts | subgroup |
| POST | `/admin/subgroups/<sg_id>/save` | Переименовать, порядок | `name`, `sort_order` | M:depts | subgroup |
| POST | `/admin/subgroups/<sg_id>/delete` | Удалить пустую подгруппу | — | M:depts | subgroup, subgroup_module |
| POST | `/admin/rights/sg/<sg_id>` | Закладки подгруппы | `mod` (много) | M:rights | subgroup_module |
### plan (`app/planning.py`) — «Плановые даты», 22.11.2026

| Метод | Адрес | Назначение | Параметры | Права | Ответ | Таблицы |
|---|---|---|---|---|---|---|
| GET | `/plan` | Части проектов в работе: план и факт по этапам | `f` (missing, late) | M:plan | HTML | project, project_plan + данные этапов |
| POST | `/plan/<project_id>/lead` | Оценка руководителя производства: дата готовности и комментарий | `lead` (дата), `note` (≤ 1000), `f` | M:plan + F:plan.lead | 302; 403 | project_plan (веха lead), project_note (plan_lead) |
| POST | `/plan/<project_id>` | Плановые даты этапов (пусто — снять) | `launch`, `blanks`, `coop`, `assembly`, `otk`, `ship` (гггг-мм-дд), `f` | M:plan + F:plan.dates | 302; 403 | project_plan |

### load (`app/loadplan.py`) — «Нормы и загрузка», 22.11.2026

| Метод | Адрес | Назначение | Параметры | Права | Ответ | Таблицы |
|---|---|---|---|---|---|---|
| GET | `/load` | Загрузка участков в часах и днях, «Заполнить сегодня», мощность, все нормы | — | M:load | HTML | op_norm, station_capacity, component_operation |
| POST | `/load/norms` | Нормы и способ расчёта по коду (поля чужого участка пропускаются) | `norm_<код>`, `clear_<код>`, `basis_<код>` (piece, kg, sheet, saw, tube), `back` | M:load + F:load.norms или нормы участка (`norms_blank`, `norms_weld`, `norms_asm`) | 302; 403 | op_norm, norm_basis |
| POST | `/load/params` | Параметры расчёта (скорости реза по толщине, пиления…; пусто — по умолчанию) | `p_<ключ>` | M:load + F:load.norms или load.norms_blank | 302; 403 | norm_param |
| POST | `/load/capacity` | Мощность участков (пусто — по умолчанию) | `people_<участок>`, `hours_<участок>` | M:load + F:load.capacity | 302; 403 | station_capacity |

### an (`app/analytics.py`) — «Аналитика», 22.11.2026

| Метод | Адрес | Назначение | Параметры | Права | Ответ | Таблицы |
|---|---|---|---|---|---|---|
| GET | `/analytics` | Качество данных, выработка участков, циклы ВК и ОТК, сроки, узкие места | `d` (30, 90, 365) | M:analytics | HTML | component_operation, component_operation_mark, part, part_*, otk_entry, project_plan, project_shipment |
### ship (`app/shipping.py`) — «Отгрузка», 22.11.2026

| Метод | Адрес | Назначение | Параметры | Права | Ответ | Таблицы |
|---|---|---|---|---|---|---|
| GET | `/ship` | К отгрузке / отгружено | `v=done` | M:ship | HTML | project_shipment, project_plan |
| POST | `/ship/<project_id>/pack` | «Упаковано» / снять (`undo=1`) | `undo` | M:ship + F:ship.packed | 302; 403 | project_shipment |
| POST | `/ship/<project_id>/ship` | «Отгружено»: дата, № накладной / CMR; снять (`undo=1`) | `on`, `doc_no` (≤ 80), `note`, `undo` | M:ship + F:ship.shipped | 302; 403 | project_shipment |
### admin — «Резервные копии», 22.11.2026

| Метод | Адрес | Назначение | Параметры | Права | Таблицы |
|---|---|---|---|---|---|
| GET | `/admin/backup` | Состояние базы, список копий | — | M:backup | setting (`backup.last`); файлы `instance/backups` |
| POST | `/admin/backup/run` | Сделать копию базы (и архив файлов) | `files=1` | M:backup | — |
| GET | `/admin/backup/file/<name>` | Скачать копию (только имена из списка) | — | M:backup | — |
| POST | `/admin/backup/file/<name>/delete` | Удалить копию | — | M:backup | — |
| POST | `/admin/backup/wal` | Включить режим журнала WAL | — | M:backup | — |
| GET | `/admin/mailing` | «Рассылка»: все письма — модуль, когда, кому (адрес), отправлено, изменён ли шаблон | — | M:mailing | notification, setting |
| GET, POST | `/admin/mailing/<lid>` | Шаблон письма: тема и текст с подстановками, пример, последние; сохранить / «Вернуть стандартный» (`reset=1`) | `subject` (≤ 300), `body` (≤ 8000), `reset` | M:mailing | setting (`mailtpl.<id>.subject/body`), notification |
### charts (`app/charts.py`) — «Диаграммы», 22.11.2026

| Метод | Адрес | Назначение | Параметры | Права | Ответ | Таблицы |
|---|---|---|---|---|---|---|
| GET | `/charts` | Ганта, готовность по этапам, отклонения от плана, темп и прогноз | `v` (gantt, stages, slip, pace), `who` (mine, all), `g=partner` — дорожки по заказчику | M:charts | HTML | project_plan, component_operation(_mark), part, otk_entry, project_member, ws_risk |

### ws (`app/workspace.py`) — «Рабочее пространство», 22.11.2026

Данные задач, контактов и расчётов — личные (`owner_id` = текущий пользователь; чужая запись — 404); документы, риски и
журнал общения — общие (видят все с модулем; изменяет автор).

| Метод | Адрес | Назначение | Параметры | Права | Ответ | Таблицы |
|---|---|---|---|---|---|---|
| GET | `/ws` | «Главная»: календарь, канбан, «Срочно / важно», список дел; светофор проектов | `v` (cal, kanban, matrix, todo), `m` (гггг-м), `due` | M:ws | HTML | ws_task, ws_task_repeat, project_plan, otk_entry, part_order, ws_risk, setting |
| POST | `/ws/task` | Новая задача | `title` (≤ 300), `due`, `project_id`, `status`, `priority`, `remind`, `repeat` | M:ws | 302 | ws_task, ws_task_repeat |
| POST | `/ws/task/<tid>` | Изменить / удалить (`delete=1`) свою задачу | те же поля, `notes` | M:ws; чужая — 404 | 302 | ws_task |
| POST | `/ws/task/<tid>/status` | Перенос по колонкам / «готово» (повторяющаяся — создаётся следующая) | `status`; заголовок `X-Requested-With: fetch` → JSON | M:ws | 302 / JSON | ws_task, ws_task_repeat |
| POST | `/ws/email` | Личный e-mail для напоминаний | `email` | M:ws | 302 | user_contact |
| GET, POST | `/ws/calendar-settings` | Что показывать в календаре: виды событий, «все / мои» проекты | `k_<вид>`, `scope` | M:ws | HTML / 302 | setting (`ws.cal.<user_id>`) |
| GET | `/ws/calendar.ics` | Файл календаря iCalendar (−30 … +365 дней, по настройке) | — | M:ws | text/calendar | как `/ws` |
| GET | `/ws/report/<project_id>` | Отчёт заказчику о статусе проекта (Excel) | `lang=en` | M:ws | xlsx; 404 | project_plan, component_operation, part, otk_entry |
| GET | `/ws/r/<key>` | Реестр: `contacts`, `documents`, `calcs` — таблица, поиск, форма, Excel; у расчётов — часы по нормам, черновики по проектам РП | `q`, `project`, `new`, `edit`, `xlsx=1`, предзаполнение полей | M:wscont / wsdocs / wscalc | HTML / xlsx | ws_contact, ws_document, ws_calc, setting (`ws.calc.auto.<id>`) |
| POST | `/ws/r/<key>`, `/ws/r/<key>/<oid>` | Сохранить / удалить (`delete=1`) запись; документ — проект обязателен, файл | поля реестра, `file`, `drop_file` | то же; чужая — 404 | 302 | то же; файлы `instance/uploads/ws` |
| GET | `/ws/r/documents/<oid>/file` | Скачать файл документа | — | M:wsdocs | файл; 404 | ws_document |
| GET | `/ws/risks` | Реестр рисков: реестр / матрица 5×5 / доска; пересчёт автоматических | `v` (list, matrix, board), `f` (open, crit, mine, closed, all), `project`, `new`, `edit`, `xlsx=1` | M:wsrisk | HTML / xlsx | ws_risk, ws_risk_auto |
| POST | `/ws/risks`, `/ws/risks/<rid>` | Сохранить / удалить риск; `status_only=1` — только статус (доска) | поля риска | M:wsrisk | 302 | ws_risk |
| GET | `/ws/customers` | Заказчики: части проектов, отгружено вовремя | — | M:wscust | HTML | project, product, project_plan, project_shipment |
| GET | `/ws/customers/<имя>` | Карточка заказчика: проекты (светофор), журнал общения, контакты, риски, документы | — | M:wscust | HTML; 404 | + ws_log, ws_contact, ws_document, ws_risk |
| POST | `/ws/log`, `/ws/log/<lid>` | Запись журнала общения; «задачей в мой список»; удалить (`delete=1`, только автор) | `customer`, `project_id`, `contact_id`, `on_date`, `kind`, `text`, `next_step`, `next_date`, `make_task`, `back` | M:wscust | 302 | ws_log, ws_task |
## CLI

| Команда | Назначение | Таблицы |
|---|---|---|
| `flask --app wsgi import-operations <файл.xlsx>` | Загрузить справочник работ (группа 03) | operation, operation_dept |
| `flask --app wsgi import-goods <файл.xlsx>` | Загрузить справочник товаров учётной системы | goods_item, material_line |
| `flask --app wsgi send-reminders` | Напоминания: журнал ОТК (2 дня; 4 дня — РП, руководству, мастеру); «нет плановых дат» (РП и маркетингу; руководителю производства — просьба об оценке; раз в неделю на проект); ОТК — фото за 5 дней до плановой отгрузки; задачи «Рабочего пространства» — на личный e-mail (в день срока и после); раз в день планировщиком Windows. Те же напоминания и пересчёт автоматических рисков — раз в час при обычных запросах | otk_entry, project_plan, notification, ws_task, user_contact, ws_risk, ws_risk_auto |
| `flask --app wsgi backup [--files]` | Резервная копия базы (и архив файлов) в `instance/backups`; хранятся последние `BACKUP_KEEP` (14) автоматических; для Планировщика заданий Windows | setting |
| `python seed.py [--reset]` | Создать стартовых пользователей из `.env` / сбросить пароли | user |

## itp, prg, wps, lg (23.11.2026)

| Метод | Путь | Доступ | Что делает |
|---|---|---|---|
| GET | `/itp` | модуль itp | список видимых ITP (`?f=work|todo|closed`) |
| POST | `/itp/new` | itp.edit | создать ITP (number, title, customer, cust_kind) |
| GET | `/itp/<id>` | видимый ITP | вкладки `?tab=main|plan|team|routes|mail` |
| POST | `/itp/<id>/data` | can_manage edit / fill | автосохранение редактора (JSON, заголовок X-CSRFToken) |
| POST | `/itp/<id>/head` | can_manage edit | название, заказчик, лист Progress report |
| POST | `/itp/<id>/hand` | can_manage hand | `to=design|tech` — чертежи переданы |
| POST | `/itp/<id>/design-done` | конструктор ITP | чертежи проработаны → ТО |
| POST | `/itp/<id>/team` | itp.team_* | `role_key=pm|design|tech|svar`, `user_id` / `remove=1` |
| POST | `/itp/<id>/wps/<project_id>` | инженер по сварке ITP / wps_any | «Журнал WPS готов» (`undo=1` — снять) |
| POST | `/itp/<id>/brigade/<project_id>` | can_manage brigade / orders.brigade | `add` / `remove` слесаря |
| POST | `/itp/<id>/close` | can_manage edit | закрыть / вернуть (`undo=1`) |
| POST | `/itp/<id>/mail/<mail_id>/retry` | видимый ITP | повторить письмо |
| GET | `/itp/<id>/xlsx` | видимый ITP | Excel по образцу |
| GET | `/progress`, `/progress/<itp_id>` | модуль prg | список, отчёт (`?lang=en|ru|et`, `&edit=1`) |
| POST | `/progress/<itp_id>` | prg.edit | поправки (`it-<pid>-<поле>`, `st-<pid>-<шаг>-<поле>`, `txt-*`, `hist=1`) |
| GET | `/progress/<itp_id>/xlsx` | модуль prg | Excel по образцу |
| GET | `/wps`, `/wps/<project_id>` | модуль wps | список, просмотр журнала |
| POST | `/wps/<project_id>/upload` | wps.upload | загрузка .xlsx |
| GET | `/wps/file/<id>` | модуль wps | скачать исходный файл |
| GET | `/logist` | модуль logist | задания; мастеру — «Дать задание» |
| POST | `/logist/task` | logist.order | `project_id`, `comp` (несколько), `assignee_id`, `note` |
| POST | `/logist/task/<id>` | logist.done / order | `step=start|done|cancel` |

Изменены: `POST /import/<token>/confirm` — поле `itp_id` (обязательно, если есть видимые открытые ITP);
`POST /products/<id>/components` — поле `c-<id>-ops` (технолог); `/admin/mail` — `tg.<KEY>`, `tg_token`, `tg_clear`;
`/admin/users/<id>` — `contact_email`, `contact_tg`.

### Дополнение 23.11.2026 (вечер)
| Метод | Путь | Что делает |
|---|---|---|
| POST | `/projects/<id>/release` | «Чертежи выданы в производство» (`undo=1` — снять, пока мастер не запустил) |
| GET | `/projects/<id>/route-heats` | Маршрутка с номерами плавок (.xlsx) — только когда заполнены все плавки (24.11.2026) |
| GET | `/qc/results`, `/qc/results/export` | «Результаты контроля ВК» (модуль `qcres`): реестр проверок ОТК деталей ВК и Excel |
| POST | `/parts/<id>/reorder` | Снабжение: «Заказано повторно» после брака ОТК |
| POST | `/parts/excluded/<id>/restore` | Технолог: вернуть деталь в список ВК |
| POST | `/itp/<id>/not-needed` | «ITP не нужен» у пустого ITP (`undo=1`) |
| POST | `/itp/<id>/merge` | `target_id` — перенести маршрутки пустого ITP и удалить его |
| GET/POST | `/bom`, `/bom/upload`, `/bom/<id>` (`?tab=list|mat|cut|team`) | BOM: список (`?f=arch` — мой архив), загрузка (`file`, `number`, `itp_id`), страница |
| POST | `/bom/<id>/send`, `/bom/<id>/archive`, `/bom/<id>/tech`, `/bom/<id>/ops` | в ТО; в архив (`undo=1`); технолог (`user_id`); работы (`ops-<позиция>`, `bought=1`) |
| GET | `/bom/<id>/xlsx` | Excel: сводная ведомость и раскрой (`kerf`) |
| POST | `/logist/task/<id>/taken` | бригада забрала сама (`item` — несколько; пусто — все) |
`/import/<token>/confirm`: `itp_id=none` — «ITP нет»; пустое значение — отказ; поля нет — как «ITP нет».
| POST | `/bom/<id>/link` | привязать / сменить ITP (`itp_id` или `none`) |
| POST | `/itp/<id>/request-fill` | пустой ITP: «Заполнить ITP» — письмо маркетингу |
| POST | `/itp/<id>/delete` | удалить ITP (только создавший); маршрутки → ITP с тем же номером или пустой |
| GET | `/order/<номер>` | карточка заказа: есть заказ — переход на `/itp/<id>`, иначе сводка изделий (старые проекты) |
| POST | `/itp/new` | открыть заказ: + `po`, `contract_no`, `contract_date`, `itp_needed` |


## Адреса 24.11.2026

| Метод | Адрес | Что делает | Кто |
|---|---|---|---|
| POST | `/itp/<id>/attach` | привязать изделие к заказу | маркетинг, РП, главный технолог |
| POST | `/projects/<id>/order-no` | № заказа + дробь изделия, перепривязка | маркетинг, РП, главный технолог |
| POST | `/itp/<id>/itp-mode` | ITP общий / по изделиям | РП, маркетинг |
| POST | `/itp/<id>/data?p=<project>` | сохранить ITP (заголовок `X-Itp-Rev`; 409 — чужая правка) | itp.edit / fill |
| GET | `/itp/<id>/version/<vid>` | версия ITP и отличия | кто видит заказ |
| POST | `/plan/<id>/done/<paint\|galv>` | «выполнено» покраски / цинкования | РП, мастер |
| GET | `/dept` | «Канбан отдела» | модуль `dkb` |
| GET | `/tasks`, POST `/tasks/<id>/done` | «Мои задачи» (поручения) | любой вошедший |
| POST | `/ws/task/<id>/delegate` | передать задачу | `ws` или `dkb` |
| POST | `/ws/calendar-import` | загрузить .ics / .zip из Google Календаря | `ws` или `dkb` |
| POST | `/admin/rights/visibility` | РП видит только свои заказы — вкл/выкл | IT |
| POST | `/admin/rights/order-ui` | что показывать в карточке заказа | IT |

## Адреса 24.11.2026 (день)
| Метод | Адрес | Кто | Что |
|---|---|---|---|
| POST | `/itp/<id>/design-need` (`need=1` / `0`) | маркетинг, РП своего заказа, главный технолог | «Нужна проработка конструктора» / «Без проработки конструктора» |
| POST | `/wps/<project_id>/head` | право `wps.upload` | шапка журнала WPS |
| POST | `/wps/<project_id>/rows` | право `wps.upload` | строки швов (id[], поля[], drop[]) |
| POST | `/wps/<project_id>/upload` (`mode=append|replace`) | право `wps.upload` | Excel по образцу, .xls / .xlsx |
| GET | `/wps/<project_id>/export` | модуль `wps` | новый .xlsx по образцу «List of used WPS's» |
Журнал предъявления, NDT, доп. операции: изделие, которое пользователь не видит (`itp.sees_project`) — 403.

## Адреса 24.11.2026 (вечер)
| Метод | Адрес | Кто | Что |
|---|---|---|---|
| POST | `/bom/<id>/show` (`undo=1` — «Скрыть») | загрузивший технолог, главный технолог | «Показать» BOM технолога |
| POST | `/admin/rights/bom` (`dept[]`, `user[]`) | IT | «BOM — кто видит все BOM» |
| GET | `/charts?done=1` | модуль `charts` | «Диаграммы» — выполненные изделия |

| POST | `/admin/rights/dkb` (`role[]`, `shown[]`, `on[]`) | IT | «Канбан отдела»: роли и выключатель у людей |

| GET | `/progress?f=closed` | модуль `prg` | Progress report — закрытые заказы (архив) |

| POST | `/admin/rights/done-months` (`months`) | IT | сколько месяцев показывать выполненное |
| GET | `/ws/r/<key>?arch=1`, `/wps?done=1` | — | архив реестра; журнал WPS с завершёнными |

## Новые адреса 25.11.2026

| Метод и адрес | Что делает | Кто |
|---|---|---|
| GET `/board`, GET `/board/xlsx` | «Общая картина изделий» и отчёт Excel с диаграммами (`?who=free`, `?t=prep`, `id=…`) | модуль pboard (РП) |
| POST `/order-add/<изделие>` | «Добавить в заказ» / «отклонить» (+ itp_skip, wps_skip, pm_self, design) | `order_add.may_approve` |
| POST `/bom/<id>/request`, `/bom/<id>/done`, `/bom/<id>/delete` | BOM: руководителю проекта, «Сделано», удалить | загрузивший, технолог, РП |
| POST `/admin/rights/order-add-days` | срок «Добавить в заказ» | IT |
| GET `/itp/<id>/archive.zip` | «⬇ Выгрузить заказ» | модуль itp |
| GET `/itp/<id>?tab=ship|ndt|charts` | вкладки «Отгрузка», «NDT», «Диаграммы» в карточке заказа | по модулям |
| POST `/itp/<id>/ship-skip` | «Упаковка и отгрузка не нужны» (undo=1) | РП заказа |
| POST `/otk-skip/<изделие>`, `/vt-skip/<изделие>` | «Приёмка ОТК не нужна», «Контроль сварки (VT) не нужен» (reason, undo) | `otk_skip.may_skip` |
| POST `/ndt/<изделие>/skip` | «NDT не нужен» (без модуля NDT; next) | `ndt.may_skip` |
| POST `/projects/<id>/close-ops` | «✓ Закрыть отмеченные» (cid…, undo) | мастер, руководитель производства |
| POST `/archive/<id>/delete` | удалить архивный проект (confirm = номер) | суперпользователь, IT |
| GET `/blanks/drill`, `/blanks/pickle`, `/blanks/abrasive` | ведомости «Сверлильная», «Травление», «Очистка абразивом» | слесари (своя бригада), мастер |
| POST `/tasks/<id>/done`, `/ws/task/<id>/status` | «Готово» — для задач цепочки с проверкой (`chain.check_done`) | владелец задачи |
| POST `/blanks/saw/xls` | «Ведомость пилы (Excel)» — загрузка .xlsx → предпросмотр (`file`) | модуль `saw` + `saw.heat` «Изменяет» |
| POST `/blanks/saw/xls/<token>` | записать плавки проверенных строк | модуль `saw` + `saw.heat` «Изменяет» |
| GET `/calc`, `/calc/<фигура>` | «Калькулятор технолога»: cone, rect_round, pipe_cut, pipe_branch; размеры — в адресе | модуль `calc` (лично) |
| GET `/calc/<фигура>.dxf` | DXF развёртки (слои CUT, MARK) | модуль `calc` |

## Новые адреса 27.11.2026 — модуль «Лазер: детали (DXF)»

| Метод | Адрес | Что | Параметры | Права | Ответ | Таблицы |
|---|---|---|---|---|---|---|
| GET | `/laser/parts` | Список частей / детали с картинкой | `project` | M:lparts + запуск | 200; 403 | component_dxf, dxf_download |
| POST | `/laser/project/<project_id>/dxf` | Загрузить DXF / ZIP | `file` (несколько) | M:lparts + F:lparts.upload (И) + запуск | 302; 403 | component_dxf |
| GET | `/laser/dxf/<comp_id>` | Скачать один DXF | — | M:lparts + запуск | .dxf; 404 | component_dxf |
| POST | `/laser/project/<project_id>/dxf.zip` | ZIP «DXF для станка» | `op` (id операций ЛР, несколько), `scope` = open / all | M:lparts + запуск | .zip; 302 если нет DXF | component_dxf, dxf_download |
| GET / POST `/calc/dxf` | «Проверка DXF» технолога: загрузка .dxf / .zip (`file`, `s`, `dens`) → таблица с весом | модуль `calc` |
| GET / POST `/calc/price` | «Цена деталей»: загрузка DXF / ZIP → таблица с ценой | модуль `calc` |
| POST `/calc/price/<token>.xlsx` | Excel: «Предложение» (+ «Расчёт» при `internal=1`); параметры — поля формы, `q<i>` — кол-во | модуль `calc` |
| GET `/calc/catalog` | «Каталог фигур» (`lib`, `f` = done / need) | модуль `calc` |
| POST `/calc/catalog/<id>` | «нужно APL» (`need`), примечание (`note`) | модуль `calc` |
| GET / POST `/calc/nest` | «Раскладка»: `m=sheet` (DXF / ZIP, `size`, `sw`, `sh`, `gap`, `rot`, `precise`) / `m=bar` (`stock`, `kerf`, `trim`, `lines` или `project`) | модуль `calc` |
| GET `/calc/nest/<token>.dxf` | DXF раскладки листов (SHEET, CUT) | модуль `calc` |
