# 03. Словарь данных (Data Dictionary)

> Дата последнего анализа: **22.11.2026** (дописаны 12 таблиц, которых не было в словаре: `part_check` …
> `goods_item`; теперь описаны все 44 таблицы). Источник — `app/models.py` и код, который пишет и читает поля.
> «Обязательное» = `NOT NULL` в схеме. В примечании: допустимые значения, откуда приходят данные, где используются,
> ограничения. «Кто/когда» поля (`*_by_id`, `*_at`) всегда заполняются сервером по текущему пользователю
> и текущему времени, если не сказано иначе. Время — UTC.

## user

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| user | id | integer | Да | Уникальный ID пользователя | PK. Используется во всех полях `*_by_id`, в сессии Flask-Login (`auth.load_user`) |
| user | username | varchar(64) | Да | Логин для входа | UNIQUE. Задаёт IT (`admin.user_create/user_edit`) или `seed.py` из `.env`. Формат проверяется при создании в интерфейсе: `^[A-Za-z0-9_.-]{3,64}$` (`admin.LOGIN_RE`) |
| user | full_name | varchar(128) | Нет | ФИО | Показывается вместо логина (`User.display_name`) во всех отметках «кто», в письмах не используется. До 128 символов. `seed.py` записывает сюда название должности |
| user | role | varchar(32) | Да | Код отдела пользователя | = `department.code` (логическая ссылка, FK нет). Определяет меню (`module_access`), права на колонки (`field_access`), жёстко заданные действия (`roles_required`). Значения: коды из `04_users_roles_permissions.md` или `dept_xxxxxxxx`. В интерфейсе выбирается только существующий отдел |
| user | password_hash | varchar(256) | Да | Хеш пароля | `werkzeug.generate_password_hash` (с солью). Пароль в открытом виде не хранится. Минимальная длина пароля — 8 (`admin.MIN_PASSWORD`, `seed.MIN_PASSWORD`) |

## department

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| department | id | integer | Да | ID отдела | PK. Используется в адресах `/admin/departments/<id>/…` |
| department | code | varchar(32) | Да | Код отдела | UNIQUE. Совпадает с `user.role`. Встроенные — из `catalog.DEFAULT_DEPARTMENTS`; новые, созданные IT, — `dept_` + 8 hex-символов. Изменить через интерфейс нельзя |
| department | name | varchar(100) | Да | Название отдела | Показывается в меню профиля (`User.role_label`), правах, справочнике работ. IT может переименовать. Уникальность имени проверяется только при добавлении (без учёта регистра) |
| department | sort_order | integer | Да | Порядок в списках | По умолчанию 10, 20, 30…; новый — максимум + 10 |

## module_access

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| module_access | id | integer | Да | ID записи | PK |
| module_access | module | varchar(32) | Да | id рабочего модуля | Значения — `id` из `menu.MODULES` без `admin=True`: `sum, orders, laser, asm, coop, sup, acc, qc, iss, otkj, proj`. Начальные значения — `menu.DEFAULT_ACCESS` (пишутся один раз на модуль) |
| module_access | dept_code | varchar(32) | Да | Код отдела | Логически → `department.code`. Строка есть = отдел видит модуль. Пересохраняется целиком страницей «Права доступа» (кроме строк отдела IT). Удаляются при удалении отдела |

## field_access

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| field_access | id | integer | Да | ID записи | PK |
| field_access | module | varchar(32) | Да | id модуля с шаблоном | Ключи `fields.TEMPLATE_MODULES`: `sum, laser, orders, asm, sup, acc, qc, iss, otkj, coop` |
| field_access | field | varchar(32) | Да | Колонка модуля | Встроенная (`brigade`, `received`, `verdict`, …) или своя колонка IT `c<id>` (`CustomField.key`) |
| field_access | dept_code | varchar(32) | Да | Код отдела | Логически → `department.code` |
| field_access | mode | varchar(8) | Да | Право | `view` — видит, `edit` — изменяет; нет строки — не видит. Для колонок «только просмотр» (`sum`: `nr`, `code`, `ops`) сервер понижает `edit` до `view`. Проверка — `fields.can_view/can_edit/field_required` |

## custom_field

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| custom_field | id | integer | Да | ID колонки | PK; ключ колонки в правах — `c<id>` |
| custom_field | module | varchar(32) | Да | Модуль, куда добавлена | Ключ `TEMPLATE_MODULES`. Определяет, к какой таблице относится `custom_value.entity_id` (`TEMPLATE_MODULES[module]["entity"]`) |
| custom_field | label | varchar(80) | Да | Заголовок колонки | До 80 символов, задаёт IT |
| custom_field | ftype | varchar(8) | Да | Тип значения | `text`, `number`, `date`, `bool` (`CustomField.TYPES`). Изменить после создания через интерфейс нельзя |
| custom_field | sort_order | integer | Да | Порядок колонок | Новая — максимум по модулю + 10 |
| custom_field | created_at | datetime | Да | Когда создана | |

## custom_value

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| custom_value | id | integer | Да | ID значения | PK |
| custom_value | field_id | integer | Да | Колонка | FK → `custom_field.id`; UNIQUE с `entity_id` |
| custom_value | entity_id | integer | Да | Строка модуля | Полиморфно: `project.id` (orders), `part.id` (sup, acc, qc, iss, coop), `component.id` (sum), `component_operation.id` (laser, asm), `otk_entry.id` (otkj). FK нет |
| custom_value | value | varchar(500) | Нет | Значение | Нормализуется по типу (`fields.normalize`): число — `%g`; дата — `гггг-мм-дд`; да/нет — `"1"` или `""`; текст — до 500 символов |
| custom_value | updated_by_id | integer | Нет | Кто изменил | FK → `user.id` |
| custom_value | updated_at | datetime | Да | Когда изменено | |

## operation

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| operation | id | integer | Да | ID операции | PK |
| operation | code | varchar(40) | Да | Нормализованный код работы | UNIQUE. `excel_import.norm()`: верхний регистр, Ё→Е, латинские двойники → кириллица, без пробелов/точек/дефисов/подчёркиваний. Сопоставляется с `component_operation.code` |
| operation | code_raw | varchar(60) | Да | Код как в файле | Например «ВК(ЛР ТРУБ)». Показывается в интерфейсе |
| operation | name_en | varchar(200) | Нет | Название (англ./эст.) | Из колонки «Наименование» справочника |
| operation | name_ru | varchar(200) | Нет | Русское название | Из «Русское название» или вручную. `Operation.name` = name_ru или name_en |
| operation | group_code | varchar(10) | Нет | Код группы | Импортируется только группа `03` (TOOTMINE — производственные операции) |
| operation | active | boolean | Да | Активна | При повторном импорте коды из файла, которых больше нет, получают False (не удаляются). Ручные (`source=manual`) не деактивируются |
| operation | dept_code | varchar(32) | Нет | Первый отдел операции | Дубль первого элемента `operation_dept` (`Operation.set_depts`) — для фильтров и счётчика меню «операции без отдела» |
| operation | dept_confirmed | boolean | Да | Назначение подтверждено IT | False — «предварительно» (из `catalog.PRELIMINARY`: ЛР→mech, С/СБО→weld, СК→svar, ОТК(ВК)→qc) |
| operation | source | varchar(16) | Нет | Происхождение | `file` (импорт справочника) / `manual` (добавлена IT) |
| operation | updated_at | datetime | Да | Когда изменена | |

## operation_dept

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| operation_dept | id | integer | Да | ID | PK |
| operation_dept | operation_id | integer | Да | Операция | FK → `operation.id` |
| operation_dept | dept_code | varchar(32) | Да | Отдел, отмечающий работу | Логически → `department.code`. Операция выполнена, когда отметили **все** её отделы (`ComponentOperation.state`, `summary.project_stats`). Работы отдела `qc` (кроме ОТК/ОТК(ВК)) попадают в журнал ОТК (`otk.otk_codes`) |

## setting

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| setting | key | varchar(64) | Да | Ключ | PK. Используемые ключи: `access_seeded` (модули с записанными правами по умолчанию, через запятую), `fields_seeded` (`модуль.колонка` с записанными правами), `dept_design_seeded`, `dept_supply_seeded`, `part_orders_seeded2`, `part_sheets_seeded` (однократные переходы данных), `mail.NOTIFY_SUPPLY`, `mail.NOTIFY_STOREKEEPER`, `mail.NOTIFY_QC`, `mail.NOTIFY_MASTER` (адреса писем). В базе есть также `part_orders_seeded` — в текущем коде не используется |
| setting | value | text | Нет | Значение | Для `mail.*` — адреса через запятую; пусто → адрес из `.env` |

## import_draft

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| import_draft | token | varchar(32) | Да | Токен черновика | PK, `uuid4().hex`. Им же назван отложенный файл `uploads/pending/<token>.xlsx` |
| import_draft | user_id | integer | Да | Кто загрузил | FK → `user.id`. Предпросмотр и подтверждение доступны только ему |
| import_draft | project_number | varchar(50) | Да | Номер проекта из шапки файла | «Проект: …» (Excel) или «Order №» (PDF) |
| import_draft | payload | text | Да | Результат разбора | JSON `ProductionData.to_dict()` + `filename` |
| import_draft | created_at | datetime | Да | Когда создан | Черновики старше 1 суток (`views.DRAFT_TTL`) удаляются при следующей загрузке |

## project

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| project | id | integer | Да | ID части проекта | PK |
| project | number | varchar(50) | Да | Номер части проекта | UNIQUE. Например `26121/02`. Из шапки файла при импорте или вручную (`/projects/new`). Заказ = часть до «/» (`summary.order_of`) — по нему группируются «Сводная» и журнал ОТК |
| project | created_at | datetime | Да | Когда создан | |
| project | created_by_id | integer | Нет | Кто создал | FK → `user.id` |
| project | cycle | integer | Да | Раунд рассылки | Растёт на 1, когда в проект добавляют детали кооперации после письма снабженцу/кладовщику этого раунда (`notifications.notify_parts_added`); входит в уникальность письма |

## part

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| part | id | integer | Да | ID детали кооперации | PK |
| part | project_id | integer | Да | Часть проекта | FK → `project.id` |
| part | drawing_no | varchar(100) | Да | Номер чертежа (код позиции) | UNIQUE в проекте вместе с `material`. Из импорта — позиции с любой работой ВК (ВК, ВК(…), ОТК(ВК); не ВКО и не простой ОТК); вручную — технолог |
| part | material | varchar(200) | Да | Материал | 24.11.2026. Из файла (пробелы схлопнуты); пусто — нет в файле. Один чертёж с разными материалами — разные детали |
| part | qty_plan | float | Да | Количество | Из файла (позиции с тем же чертежом и материалом суммируются); при импорте «replace» обновляется. Вручную — > 0 |
| part | received_at | datetime | Нет | Всё количество принято складом | Итог: ставится сам, когда принято (без брака) ≥ плана; время последней партии (`part_receipt`) |
| part | received_by_id | integer | Нет | Кто принял | FK → `user.id` |
| part | inspected_at | datetime | Нет | Всё количество прошло контроль | Итог: ставится сам, когда прошло ≥ плана (`part_check`); тогда закрываются работы ВК позиции |
| part | inspected_by_id | integer | Нет | Кто проверил | FK → `user.id` |

## part_sheet / part_order / part_issue

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| part_sheet | part_id | integer | Да | Деталь | PK/FK → `part.id`. Строка есть = технолог отметил «Ведомость отправлена» (ставится на все детали проекта сразу) |
| part_sheet | sent_at | datetime | Да | Когда | Время сервера; для старых данных — время заказа (`part_sheets_seeded`) |
| part_sheet | sent_by_id | integer | Нет | Кто | FK → `user.id`; NULL у перенесённых старых данных |
| part_order | part_id | integer | Да | Деталь | PK/FK. Строка есть = «Заказано» снабжением; только при наличии `part_sheet` |
| part_order | ordered_at | datetime | Да | Время заказа | Вводит снабженец (не в будущем) |
| part_order | ordered_by_id | integer | Нет | Кто | FK → `user.id` |
| part_order | expected | varchar(10) | Нет | Ожидаемая дата прихода | `гггг-мм-дд` или пусто; попадает в письмо кладовщику |
| part_order | note | varchar(200) | Нет | Примечание | В интерфейсе не вводится; пишется переходом данных: «принято до введения снабжения» |
| part_issue | part_id | integer | Да | Деталь | PK/FK. Строка есть = «Отданы в бригаду» мастером; только после входного контроля |
| part_issue | issued_at | datetime | Да | Когда отдано | Вводит мастер; не раньше `inspected_at` |
| part_issue | issued_by_id | integer | Нет | Кто | FK → `user.id` |

## notification

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| notification | id | integer | Да | ID письма | PK |
| notification | project_id | integer | Да | Проект | FK → `project.id` |
| notification | kind | varchar(32) | Да | Вид письма | `supply_request` (снабженцу), `receive_request` (кладовщику), `qc_request` (ОТК), `completed` (мастеру) — `models.KIND_*` |
| notification | cycle | integer | Да | Раунд | = `project.cycle` на момент письма. UNIQUE(project_id, kind, cycle) — «одно письмо один раз» |
| notification | to_addr | varchar(200) | Да | Адрес(а) | Из `setting mail.*` или `.env`; может быть пустой строкой (тогда ошибка отправки) |
| notification | subject | varchar(300) | Да | Тема | Формируется `notifications._body_*` |
| notification | body | text | Да | Текст | Хранится для повторной отправки |
| notification | status | varchar(16) | Да | Статус | `pending` → `sent` или `error` |
| notification | error | text | Нет | Текст ошибки | До 500 символов, показывается технологу |
| notification | attempts | integer | Да | Число попыток | +1 при каждой отправке и повторе |
| notification | created_at | datetime | Да | Создано | |
| notification | sent_at | datetime | Нет | Отправлено | При успехе |

## product

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| product | id | integer | Да | ID изделия | PK |
| product | project_id | integer | Да | Часть проекта | FK → `project.id` |
| product | code | varchar(64) | Да | Код изделия | «Код» из шапки (Excel) / «Drawing №» (PDF). UNIQUE в проекте — по нему повторная загрузка дополняет изделие |
| product | name | varchar(300) | Нет | Наименование | «Наименование» / «Product» |
| product | qty_text | varchar(64) | Нет | Количество (текст) | «Количество» / «Quantity», например «1tk / 1kg»; в «Заказах в работе» берётся часть до «/» |
| product | weight_text | varchar(64) | Нет | Вес (текст) | «Вес» |
| product | partner | varchar(200) | Нет | Заказчик | «Партнер» / «Customer» |
| product | order_no | varchar(64) | Нет | Заказ | «Заказ» |
| product | partner_order | varchar(128) | Нет | Заказ партнёра | «Заказ партнера» / «Contract №» |
| product | ship_date | varchar(20) | Нет | Дата отгрузки | Текст как в файле |
| product | batch | varchar(32) | Нет | Партия | «Партия» |
| product | release_date | varchar(20) | Нет | Дата выпуска | «Дата выпуска» |
| product | technologist | varchar(128) | Нет | «Исполнитель» из файла | Excel — строка «Исполнитель» внизу; PDF — «Designer». Используется как запасное ФИО технолога/конструктора |
| product | created_at | datetime | Да | Создано | |
| product | updated_at | datetime | Да | Последняя загрузка | Обновляется при каждой загрузке файла изделия |

## product_designer

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| product_designer | product_id | integer | Да | Изделие | PK/FK → `product.id` |
| product_designer | user_id | integer | Да | Конструктор | FK → `user.id`; сервер допускает только пользователя отдела `design` |
| product_designer | set_by_id | integer | Нет | Кто назначил | Технолог |
| product_designer | set_at | datetime | Да | Когда | |

## project_file

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| project_file | id | integer | Да | ID файла | PK; адрес `/files/<id>/open|download` |
| project_file | project_id | integer | Да | Проект | FK |
| project_file | product_id | integer | Нет | Изделие | FK |
| project_file | original_name | varchar(255) | Да | Имя файла пользователя | Очищено от пути и служебных символов (`views.secure_name`) |
| project_file | stored_name | varchar(64) | Да | Имя на диске | UNIQUE, `<uuid4>.xlsx` или `.pdf` в `instance/uploads` |
| project_file | size | integer | Нет | Размер, байт | |
| project_file | fmt | varchar(16) | Нет | Формат | `control`, `components`, `route`, `trace` |
| project_file | uploaded_by_id | integer | Нет | Кто загрузил | Первый загрузивший = технолог изделия (`Product.technologist_name`) |
| project_file | uploaded_at | datetime | Да | Когда | |

## component

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| component | id | integer | Да | ID позиции | PK |
| component | product_id | integer | Да | Изделие | FK |
| component | nr | varchar(20) | Да | № компонента («Nr ком.») | Часть ключа позиции; в PDF — «№». Только просмотр в интерфейсе |
| component | code | varchar(120) | Да | № чертежа / код | Часть ключа. PDF: деталь — «<чертёж> поз.<POS>», сборка — её чертёж. Только просмотр |
| component | name | varchar(300) | Нет | Наименование | Правка — по праву `sum.name` |
| component | level | integer | Нет | Уровень в дереве | Только «Маршрут по компонентам» («Nr уровня»); уровень 0 (само изделие) не сохраняется |
| component | material | varchar(300) | Нет | Материал | Разбирается «Лазерной резкой» на стандарт, марку, толщину (`production.parse_material`) |
| component | blank | varchar(120) | Нет | Заготовка | `3760.4*1990`, `Ø1300/Ø1200`, `L=380`; разбирается на длину/ширину (`parse_blank`) |
| component | qty | float | Нет | Количество | Правка — `sum.qty` (число) |
| component | weight | float | Нет | Вес | Правка — `sum.weight` (число) |
| component | mat_note | varchar(300) | Нет | Примечание материала | В PDF — REMARKS; в ЛР — «Примечание» |
| component | note | varchar(300) | Нет | Примечание | По умолчанию правит мастер (`CARD_MASTER`). PDF — CHANGED |
| component | serials | varchar(200) | Нет | Серийные номера | По умолчанию правит мастер |
| component | cert | varchar(200) | Нет | Сертификат | По умолчанию правит мастер. PDF — HEAT № |
| component | ctype | varchar(64) | Нет | Тип | «04 Detailid», «06 Sborka», «01 Tooraine»…; PDF — «Сборка». Строки `06…` выделяются в таблице |
| component | row_order | integer | Да | Порядок строк | «Маршрут по компонентам» — порядок дерева; иначе — порядок добавления |

## component_operation

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| component_operation | id | integer | Да | ID работы позиции | PK |
| component_operation | component_id | integer | Да | Позиция | FK |
| component_operation | seq | integer | Нет | Порядок в маршруте | Есть в «Контроле производства», «Маршруте по компонентам», PDF; в «Маршруте по операциям» нет. Используется для «следующей операции» в ЛР |
| component_operation | code | varchar(40) | Да | Нормализованный код | `norm(code_raw)`; связь со справочником `operation.code`. Особые коды: `ЛР` (лазерная резка), `СБО` (сборка), `ОТК`/`ОТК(ВК)` (кооперация) |
| component_operation | code_raw | varchar(60) | Да | Код как в файле | Показывается в маршруте |
| component_operation | qty_plan | float | Нет | План, шт | Из файла |
| component_operation | qty_fact | float | Нет | Факт, шт | Из «Контроля производства» или «Вырезано» в ЛР |
| component_operation | fact_worker | varchar(128) | Нет | Работник из файла | Не пользователь системы; очищается при отметке в ЛР |
| component_operation | plan_date | varchar(20) | Нет | Плановая дата | Из файла, текстом |
| component_operation | done_at | datetime | Нет | Выполнено (отметка пользователя) | ЛР: ставится, когда вырезано всё |
| component_operation | done_by_id | integer | Нет | Кто отметил | FK → `user.id` |

## component_operation_mark

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| component_operation_mark | id | integer | Да | ID отметки | PK |
| component_operation_mark | component_operation_id | integer | Да | Работа позиции | FK; UNIQUE с `dept_code` — одна отметка от отдела |
| component_operation_mark | dept_code | varchar(32) | Да | Отдел, отметивший | Отдел пользователя на момент отметки. Сейчас пишется только модулем «Сборка» (СБО) |
| component_operation_mark | done_by_id | integer | Нет | Кто | FK |
| component_operation_mark | done_at | datetime | Да | Когда | Время сервера |

## op_record

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| op_record | id | integer | Да | ID | PK |
| op_record | component_operation_id | integer | Да | Работа ЛР | FK, UNIQUE |
| op_record | heat_no | varchar(60) | Нет | Номер плавки | Вводит рабочий участка или мастер: лазер (право `laser.heat`), ведомости участков (право `<участок>.heat`) |
| op_record | updated_by_id | integer | Нет | Кто | FK |
| op_record | updated_at | datetime | Да | Когда | |

## work_order / order_comment / assignment

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| work_order | id | integer | Да | ID | PK |
| work_order | project_id | integer | Да | Часть проекта | FK, UNIQUE |
| work_order | deadline | date | Нет | Срок изготовления | Вводит руководитель производства (право `orders.deadline`); сортировка «Заказов в работе» и «Сборки» |
| work_order | updated_at | datetime | Да | Когда изменено | |
| order_comment | id | integer | Да | ID | PK |
| order_comment | project_id | integer | Да | Часть проекта | FK, UNIQUE |
| order_comment | text | varchar(1000) | Нет | Комментарий | Право `orders.comment`; до 1000 символов |
| order_comment | updated_by_id | integer | Нет | Кто | FK |
| order_comment | updated_at | datetime | Да | Когда | |
| assignment | id | integer | Да | ID | PK |
| assignment | project_id | integer | Да | Часть проекта | FK |
| assignment | user_id | integer | Да | Слесарь | FK; сервер допускает только отдел `weld` (`production.FITTER_ROLE`). Даёт слесарю доступ к сборкам проекта в «Сборке» |

## otk_entry

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| otk_entry | id | integer | Да | ID строки журнала | PK; якорь `#j-<id>` |
| otk_entry | component_id | integer | Да | Позиция | FK, UNIQUE |
| otk_entry | source | varchar(8) | Да | Откуда в журнале | `auto` — в маршруте есть работа отдела ОТК (кроме ОТК/ОТК(ВК)); `pm` — сборку добавил РП галочкой. `sync_journal` переводит `pm` в `auto`, если работа появилась |
| otk_entry | added_by_id | integer | Нет | Кто добавил | Только для `pm` |
| otk_entry | added_at | datetime | Да | Когда добавлено | |
| otk_entry | plan_date | varchar(10) | Нет | Плановая дата проверки ОТК | `гггг-мм-дд`; право `otkj.plan` (РП, инженер по сварке, мастер) |
| otk_entry | qty | float | Нет | Предъявляемое количество | NULL = количество позиции (`component.qty`); право `otkj.qty`; ≥ 0; меняется до заключения ОТК |
| otk_entry | presented_by_id | integer | Нет | Кто предъявил | Право `otkj.presented` |
| otk_entry | presented_at | datetime | Нет | Когда предъявлено | Время сервера. Отменить можно до заключения ОТК |
| otk_entry | verdict | varchar(20) | Нет | Заключение ОТК | `Принято` / `Не принято` (`OtkEntry.VERDICTS`); только после предъявления |
| otk_entry | verdict_note | varchar(500) | Нет | Комментарий ОТК | Поле «Комментарий» в форме заключения |
| otk_entry | qc_by_id | integer | Нет | Кто из ОТК | Право `otkj.verdict` |
| otk_entry | qc_at | datetime | Нет | Когда заключение | |
| otk_entry | designer_decision | varchar(500) | Нет | Решение конструктора | Обязательный текст; после заключения ОТК; право `otkj.designer` |
| otk_entry | designer_by_id | integer | Нет | Кто | |
| otk_entry | designer_at | datetime | Нет | Когда | |
| otk_entry | tech_decision | varchar(500) | Нет | Решение технолога | Обязательный текст; после заключения ОТК; право `otkj.tech` |
| otk_entry | tech_by_id | integer | Нет | Кто | |
| otk_entry | tech_at | datetime | Нет | Когда | |

## otk_act

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| otk_act | entry_id | integer | Да | Строка журнала ОТК | PK, FK |
| otk_act | act_no | varchar(80) | Нет | № акта проверки | Вводит ОТК вместе с заключением (право `otkj.verdict`); пусто — запись не создаётся |

## project_launch

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| project_launch | project_id | integer | Да | Часть проекта | PK, FK. Есть запись — часть проекта видна рабочим участков и в «Лазерной резке» |
| project_launch | launched_by_id | integer | Нет | Кто отправил в производство | Право `launch.go` (мастер заготовительного участка) |
| project_launch | launched_at | datetime | Да | Когда | Время сервера. «Отменить запуск» удаляет запись |

## station_archive

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| station_archive | id | integer | Да | ID | PK |
| station_archive | project_id | integer | Да | Часть проекта | FK |
| station_archive | station | varchar(32) | Да | Участок | id модуля участка; вместе с project_id — UNIQUE |
| station_archive | archived_by_id | integer | Нет | Кто убрал в архив | Право `<участок>.cut`; только когда на участке всё сделано |
| station_archive | archived_at | datetime | Да | Когда | Архив «сам» (7 дней после последней отметки) записи не создаёт — вычисляется |

## user_profile / user_module

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| user_profile | user_id | integer | Да | Пользователь | PK, FK |
| user_profile | position | varchar(128) | Нет | Должность | Необязательно; вводит IT в «Пользователях и паролях» отдельно от ФИО; видна в меню слева |
| user_profile | custom_modules | boolean | Да | «Свои закладки» | Ложь — закладки отдела (`module_access`); истина — только `user_module` (ни одной — ничего не видит). В выключенной лично закладке пользователь ничего не меняет, даже если отделу разрешено (`fields.can_edit`) |
| user_module | id | integer | Да | ID | PK |
| user_module | user_id | integer | Да | Пользователь | FK |
| user_module | module | varchar(32) | Да | Закладка | id модуля из `menu.MODULES` (рабочие, включая `blkarch`) |

## part_check

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| part_check | id | integer | Да | Ключ | PK |
| part_check | part_id | integer | Да | Деталь ВК | FK `part.id`, индекс |
| part_check | verdict | string(8) | Да | Результат входного контроля | `pass` «Пройден» / `fail` «Не пройден» |
| part_check | qty | float | Нет | Сколько штук проверено | 24.11.2026; 0 < qty ≤ ждёт контроля. Пусто — старая запись (всё количество) |
| part_check | note | text | Нет | Протокол / акт ОТК | При «Не пройден» — акт ОТК (обязателен), до 2000 символов |
| part_check | checked_by_id | integer | Нет | Контролёр ОТК | FK `user.id` |
| part_check | checked_at | datetime | Да | Когда | UTC |
| part_check | received_at | datetime | Нет | Приёмка, которую проверяли | Только старые записи (до 24.11.2026); теперь приёмки — `part_receipt` |
| part_check | received_by_id | integer | Нет | Кто принимал | FK `user.id`. Запись не меняется — история проверок |

## part_receipt / part_reorder / part_issue_lot / part_exclude (24.11.2026)

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| part_receipt | part_id, qty | integer, float | Да | Партия, принятая складом | 0 < qty ≤ «можно принять» (план − принятое годное − брак без повторного заказа); только после заказа |
| part_receipt | received_at, received_by_id | datetime, integer | Да / Нет | Дата приёмки, кладовщик | Дата обязательна: в строке экрана — момент нажатия, на странице проекта — поле формы |
| part_reorder | check_id | integer | Да | Проверка «не пройден», по которой заказана замена | UNIQUE. Пока строки нет — склад брак не перепринимает |
| part_reorder | ordered_at, ordered_by_id, expected | datetime, integer, varchar(10) | Да / Нет / Нет | Когда, кто, ожидаемая дата прихода замены | Дата необязательна |
| part_issue_lot | part_id, qty, issued_at, issued_by_id | integer, float, datetime, integer | Да | Партия, отданная мастером в бригаду | 0 < qty ≤ прошло контроль − отдано |
| part_exclude | project_id, drawing_no, material, qty_plan | — | Да | Деталь, убранная технологом из списка ВК | Только пока не заказана и ничего не принято; «Вернуть» — удаляет строку и возвращает деталь |
| part_exclude | excluded_at, excluded_by_id | datetime, integer | Да / Нет | Когда и кто убрал | |

## component_comment

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| component_comment | id | integer | Да | Ключ | PK |
| component_comment | component_id | integer | Да | Позиция | FK `component.id`, индекс |
| component_comment | user_id | integer | Нет | Автор | FK `user.id` |
| component_comment | text | string(1000) | Да | Текст | Право — «Изменяет» колонку `comments` шаблона `sum`; сюда же — вопросы из «Маршрутной карты» |
| component_comment | created_at | datetime | Да | Когда | UTC |

## project_note

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| project_note | id | integer | Да | Ключ | PK |
| project_note | project_id | integer | Да | Часть проекта | FK, индекс; UNIQUE (project_id, dept_code) |
| project_note | dept_code | string(32) | Да | Отдел-автор | Например `marketing` |
| project_note | text | string(1000) | Нет | Комментарий отдела к заказу | Виден в «Заказах в работе» и на странице проекта |
| project_note | updated_by_id / updated_at | integer / datetime | Нет / Да | Кто и когда менял последним | Прежний текст не сохраняется |

## project_member

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| project_member | id | integer | Да | Ключ | PK |
| project_member | project_id | integer | Да | Часть проекта | FK, индекс; UNIQUE (project_id, role_key, user_id) |
| project_member | role_key | string(16) | Да | Роль в команде | `pm` — руководитель проекта, `svar` — инженер по сварке |
| project_member | user_id | integer | Да | Сотрудник | FK `user.id` |
| project_member | assigned_by_id / assigned_at | integer / datetime | Нет / Да | Кто и когда назначил | Право — шаблон `pcard` («Команда проекта — назначать …») |

## project_closed

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| project_closed | project_id | integer | Да | Часть проекта | PK, FK. Есть запись — проект считается завершённым (в «Архиве проектов») |
| project_closed | closed_by_id / closed_at | integer / datetime | Нет / Да | Кто (IT) и когда закрыл | «Вернуть в работу» удаляет запись; отметки работ не меняются |
| project_closed | note | string(300) | Нет | Причина | |

## otk_attempt

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| otk_attempt | id | integer | Да | Ключ | PK |
| otk_attempt | entry_id | integer | Да | Строка журнала ОТК | FK `otk_entry.id`, индекс |
| otk_attempt | n | integer | Да | Номер проверки | 1, 2, … — прошлые проверки до повторного предъявления |
| otk_attempt | presented_by_id / presented_at | integer / datetime | Нет | Кто и когда предъявил | |
| otk_attempt | verdict / verdict_note / act_no | string | Нет | Заключение, замечания, № акта | Как в `otk_entry` / `otk_act` на момент проверки |
| otk_attempt | qc_by_id / qc_at | integer / datetime | Нет | Контролёр, когда | |
| otk_attempt | designer_decision / designer_by_id / designer_at | string / integer / datetime | Нет | Решение конструктора | |
| otk_attempt | tech_decision / tech_by_id / tech_at | string / integer / datetime | Нет | Решение технолога | Текущая проверка — в самой строке `otk_entry` |

## ndt_file

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| ndt_file | id | integer | Да | Ключ | PK |
| ndt_file | project_id | integer | Да | Часть проекта | FK, индекс. Действует последний загруженный |
| ndt_file | original_name / stored_name | string | Да | Имя файла / имя на диске | Файл — `instance/uploads/ndt/` |
| ndt_file | uploaded_by_id / uploaded_at | integer / datetime | Нет / Да | Кто и когда загрузил | Право `ndt.upload` |
| ndt_file | order_no | string(40) | Нет | «Order No» из файла | Например 26098.01 |
| ndt_file | meta | text | Нет | JSON шапки | Клиент, конструктор, стандарты, дата |

## ndt_weld

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| ndt_weld | id | integer | Да | Ключ | PK |
| ndt_weld | ndt_file_id | integer | Да | Файл NDT | FK, индекс |
| ndt_weld | weld_no / drawing / description | string | Нет | № шва, № чертежа, описание | По чертежу сверяется с маршрутом технолога |
| ndt_weld | pt_mt / rt_ut | string(20) | Нет | Объём контроля | Как в файле (например 10 %, 100 %) |
| ndt_weld | remarks | string(300) | Нет | Примечание | |

## ndt_skip

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| ndt_skip | project_id | integer | Да | Часть проекта | PK, FK. Есть запись — «NDT не нужен», проект не в «Ждут NDT» |
| ndt_skip | by_id / at | integer / datetime | Нет / Да | Кто и когда отметил | Снимается «NDT нужен» или загрузкой NDT |

## material_file

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| material_file | id | integer | Да | Ключ | PK |
| material_file | project_id | integer | Да | Часть проекта | FK, индекс |
| material_file | product_code | string(64) | Нет | Код изделия из шапки | Действует последний файл по коду |
| material_file | source | string(8) | Да | Формат | `xlsx` (PDF — позже) |
| material_file | original_name / stored_name | string | Да | Имя файла / на диске | `instance/uploads/materials/` |
| material_file | uploaded_by_id / uploaded_at | integer / datetime | Нет / Да | Кто, когда | Технолог / главный технолог |
| material_file | header | text | Нет | JSON шапки файла | |

## material_line

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| material_line | id | integer | Да | Ключ | PK |
| material_line | file_id | integer | Да | Файл | FK `material_file.id`, индекс |
| material_line | code / name | string | Нет | Код и наименование материала | |
| material_line | qty / unit | float / string(12) | Нет | Количество и единица | Как в файле: tk, m, kg, m2 (показ — шт, м, кг, м²) |
| material_line | qty2 / unit2 | float / string(12) | Нет | Второе количество | Например м² у листа |
| material_line | in_prod | float | Нет | «В произв.» | Значение не установлено, не показывается |
| material_line | attr | string(300) | Нет | «Атрибут» | |
| material_line | grp | string(40) | Нет | Группа | Лист, Трубы и профиль, Пруток, Крепёж… — по справочнику товаров или по коду |

## goods_item

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| goods_item | id | integer | Да | Ключ | PK |
| goods_item | code | string(80) | Да | Код товара учётной системы | UNIQUE, индекс |
| goods_item | name / unit | string | Нет | Наименование, единица | |
| goods_item | group_code | string(10) | Нет | «Код группы» | Индекс; первые две цифры → группа материала |
| goods_item | gtype | string(60) | Нет | «Тип» | `07…` — поставка заказчика |
| goods_item | weight | float | Нет | «Вес нетто» | |
| goods_item | active | boolean | Да | Есть в последнем файле | Нет в новом файле — не удаляется, а неактивен |
| goods_item | updated_at | datetime | Да | Когда обновлён | |

## dept_head / subgroup / subgroup_module / user_org (структура отделов, 22.11.2026)

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| dept_head | code | string(32) | Да | Профиль начальника отдела | PK = `department.code` профиля; свои `module_access` / `field_access` |
| dept_head | parent_code | string(32) | Да | Отдел | UNIQUE — один профиль на отдел |
| subgroup | id | integer | Да | Ключ | PK |
| subgroup | dept_code | string(32) | Да | Отдел подгруппы | Ведёт IT («Отделы») |
| subgroup | name / sort_order | string(100) / integer | Да | Название, порядок | Например «Лазерная резка», «Бригада 1» |
| subgroup_module | subgroup_id / module | integer / string(32) | Да | Закладка подгруппы | Заменяет закладки отдела у её сотрудников; нет строк — закладки отдела |
| user_org | user_id | integer | Да | Сотрудник | PK, FK `user.id` |
| user_org | is_head | boolean | Да | Начальник отдела | Для отделов, где role начальника = код отдела (мастер — `blank`) |
| user_org | subgroup_id | integer | Нет | Подгруппа | Только подгруппа своего отдела; у начальника — пусто |

## dept_role / user_role (роли в отделе, 22.11.2026 — заменили dept_head и user_org.is_head)

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| dept_role | code | string(32) | Да | Роль = профиль (строка `department`) | PK; свои закладки и права на колонки; создаётся копией прав отдела |
| dept_role | parent_code | string(32) | Да | Отдел | |
| dept_role | name | string(60) | Да | Название роли | «Руководитель», «Сотрудник 2»; базовая «Сотрудник» — сам отдел |
| dept_role | is_head | boolean | Да | Руководитель | Одна на отдел; у руководителя нет подгруппы, отметки на участках не блокируются |
| dept_role | sort_order | integer | Да | Порядок | |
| user_role | user_id | integer | Да | Сотрудник | PK, FK `user.id` |
| user_role | role_code | string(32) | Да | Роль | Только роль своего отдела; нет строки — «Сотрудник»; для `lead` / `techhead` роль хранится в `user.role` |

## user_extra (22.11.2026)

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| user_extra | user_id | integer | Да | Сотрудник с закладками «Индивидуальные» | PK, FK. Видит закладки отдела / роли / подгруппы + свои `user_module`; при «свои — только отмеченные» не действует |

## project_plan / op_norm / station_capacity (22.11.2026)

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| project_plan | project_id, milestone | integer, string(16) | Да | Часть проекта и этап | Этапы: запуск, заготовка, детали ВК, сборка, приёмка ОТК, отгрузка; UNIQUE |
| project_plan | plan_date | date | Да | Плановая дата этапа | Ставят руководитель проекта и маркетинг (`plan.dates`); факт считается по отметкам |
| project_plan | set_by_id / set_at | integer / datetime | Нет / Да | Кто и когда поставил | |
| op_norm | code | string(40) | Да | Код работы | PK |
| op_norm | minutes | float | Да | Минут на 1 шт | Вводит координатор производства (`load.norms`); информационно |
| station_capacity | unit | string(32) | Да | Участок | `laser`, `plasma`, `tube`, `saw`, `shear`, `mach`, `roll`, `edge`, `asm` |
| station_capacity | people / hours | integer / float | Нет | Людей, часов в смене | Пусто — люди подгруппы участка / отдела «Производство», 8 ч |

## project_shipment / norm_basis / norm_param (22.11.2026)

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| project_shipment | packed_at, packed_by_id | datetime, integer | Нет | Упаковано | Склад, мастер (`ship.packed`) |
| project_shipment | shipped_on, shipped_by_id | date, integer | Нет | Отгружено | `ship.shipped`; факт этапа «Отгрузка» в «Плановых датах» |
| project_shipment | doc_no, note | string | Нет | № накладной / CMR, примечание | |
| norm_basis | code, basis | string | Да | Как считать время работы кода | piece — мин/шт; kg — мин/кг; sheet — резка листа по толщине и размеру; saw — площадь среза; tube — сечение |
| norm_param | key, value | string, float | Да | Параметр расчёта | Ориентиры (скорость реза по толщине и др.) — уточнить по паспорту станка; нет строки — по умолчанию |

## component_change (22.11.2026)

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| component_change | component_id | integer | Да | Позиция | FK, индекс |
| component_change | field | string(20) | Да | Что изменилось | Поле позиции; `ops` — маршрут (новая работа, план); `__new__` — новая позиция в уже загруженном изделии |
| component_change | old, new | string(300) | Нет | Было, стало | |
| component_change | changed_at, file_name | datetime, string | Да / Нет | Когда и каким файлом | Пишет `production_store.store_production` при повторной загрузке |

## Рабочее пространство: ws_task / ws_task_repeat / ws_contact / ws_document / ws_calc / user_contact (22.11.2026)

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| ws_task | owner_id | integer | Да | Владелец задачи | FK `user`; задачи личные |
| ws_task | title, notes | string(300), text | Да / Нет | Что сделать, заметки | |
| ws_task | status | string(16) | Да | Колонка канбана | `inbox` Входящие, `next` Следующие, `doing` В работе, `wait` Ожидание, `done` Готово |
| ws_task | priority | integer | Да | Важная | 0 / 1; матрица «Срочно / важно» |
| ws_task | due | date | Нет | Срок | В календаре; срочно — не позже послезавтра |
| ws_task | project_id | integer | Нет | Часть проекта | FK `project` |
| ws_task | remind, mail_due_at, mail_late_at, mail_error | bool, datetime, datetime, text | Да / Нет | Напоминание на почту | Письмо в день срока и один раз после; ошибка отправки |
| ws_task | sort, created_at, done_at | integer, datetime, datetime | — | Порядок, создана, выполнена | |
| ws_task_repeat | task_id, rule | integer, string(16) | Да | Повтор | `daily`, `weekdays`, `weekly`, `biweekly`, `monthly`; при «Готово» — новая задача, правило переходит к ней |
| ws_contact | owner_id, name | integer, string(200) | Да | Владелец, имя | Личные контакты |
| ws_contact | company, role, email, phone, lang, notes, projects, linkedin, site | string / text | Нет | Данные контакта | `projects` — номера частей проектов через запятую |
| ws_document | owner_id, name | integer, string(300) | Да | Кто добавил, название | Общие: видят все с модулем «Документы», меняет автор |
| ws_document | projects | string(300) | Да (в форме) | Части проектов | Выбор из списка; документ виден в карточке проекта и в «Документах на отгрузку» |
| ws_document | doc_type, category, lang, number, description, link, gdrive, received, status | string / text / date | Нет | Данные документа | Тип «Сертификат материала 3.1», номер плавки в номере / названии — сертификат к плавке |
| ws_document | stored_name, orig_name | string | Нет | Файл | `instance/uploads/ws/<uuid>` |
| ws_calc | owner_id, name | integer, string(300) | Да | Владелец, название | Личные; черновик создаётся сам, когда пользователя назначают РП проекта |
| ws_calc | calc_type, client, product, material, projects, on_date, status, notes, excel_link, gdrive | string / date / text | Нет | Данные расчёта | |
| ws_calc | plan_cost, fact_cost, plan_hours, fact_hours | float | Нет | Стоимость, €; время, ч | Рядом в таблице — часы по нормам («Нормы и загрузка») и «План − нормы» |
| user_contact | user_id, email, telegram | integer, string | Да / Нет | Личные каналы для напоминаний | Telegram — на будущее |

## Риски и журнал общения: ws_risk / ws_risk_auto / ws_log (22.11.2026)

| Таблица | Поле | Тип | Обязательное | Описание | Примечание |
|---|---|---|---|---|---|
| ws_risk | title | string(300) | Да | Риск | Общий реестр |
| ws_risk | project_id, stage, category | integer, string | Нет | Проект, этап (веха), категория | Категории: материалы, сроки, качество, чертежи и согласование, поставщик, ресурсы, заказчик, безопасность |
| ws_risk | probability, impact | integer | Да | 1–5 | Оценка = вероятность × влияние (вычисляется); уровень: 1–4 низкий, 5–9 средний, 10–14 высокий, 15–25 критический |
| ws_risk | mitigation, response | text | Нет | Меры по снижению, план реагирования | |
| ws_risk | owner_user_id, due | integer, date | Нет | Ответственный, срок мер | Срок мер — в календаре ответственного |
| ws_risk | status | string(16) | Да | Статус | `found` Выявлен, `watch` Мониторинг, `acting` Меры выполняются, `happened` Реализовался, `closed` Закрыт |
| ws_risk | created_by_id, created_at, updated_at | integer, datetime | — | Кто и когда выявил | |
| ws_risk_auto | risk_id, key | integer, string(80) | Да | Автоматический риск | Ключ правила: `coop:`, `late:`, `pace:`, `otk:` + проект; закрывается сам, когда причина ушла |
| ws_log | owner_id, customer, project_id, contact_id | integer, string, integer, integer | Да / Нет | Автор, заказчик, проект, контакт | Общий журнал (модуль «Заказчики»); удаляет автор |
| ws_log | on_date, kind, text | date, string(30), text | Да | Когда, вид (звонок, письмо, встреча…), о чём | |
| ws_log | next_step, next_date | string(300), date | Нет | Следующий шаг | Можно сразу задачей в свой список |

Настройки в `setting`: `ws.cal.<user_id>` — что показывать в календаре (`kinds=…;scope=all|mine`); `ws.calc.auto.<user_id>` —
проекты, по которым черновик расчёта уже создавался.

## ITP и связанные модули (23.11.2026)
* **ITP** — Inspection & Test Plan, план контроля и испытаний заказа; номер = номер заказа без дроби (26120).
* **Часть проекта / маршрутная карта ITP** — `project`, привязанный через `itp_link` (26120/01, 26120-02, 26120-2.2).
* **Коды точек** H (hold), W (witness), R (review), SP (spot check), N/A; статусы пункта: Открыто, В работе, Принято, NCR, Н/П.
* **Q-Docu** — пункт входит в итоговую документацию по качеству; получение отмечается в чек-листе.
* **WPS готов** — `wps_ready`; без него бригада не видит сборки части проекта, привязанной к ITP.
* **AUTO** в Progress report — процент шага посчитан из базы; «вручную» — поправка в `progress_report.data.steps`.


## Новые таблицы 23–24.11.2026 (кратко; подробно — `02`, `05` разделы 23–26)

| Таблица | Поля | Назначение |
|---|---|---|
| `stage_done` | project_id, milestone (paint/galv), done_on, by_id | «выполнено» покраски / цинкования |
| `itp_mode` | itp_id, per_product, by_id, at | ITP один на заказ или по изделиям |
| `product_itp` | project_id, data (JSON), updated_by_id, updated_at | ITP изделия |
| `itp_version` | itp_id, project_id?, data (JSON), by_id, at | история ITP, защита от перезаписи |
| `ws_risk_order` | risk_id, itp_id | риск ↔ заказ |
| `ws_task_import` | task_id, owner_id, uid | задачи из Google Календаря (.ics) без дублей |
| `ws_task_delegate` | task_id, from_task_id, by_id, at | переданная задача ↔ исходная |
| `project_rename` | old_number, project_id, by_id, at | старые номера изделий |
| `alembic_version` | version_num | версия схемы (миграции) |

Setting: `vis.pm_own` (видимость РП), `order.ui.off` (скрытое в карточке заказа), `dept_kanban_v1`,
`svar_to_products_v1` (разовые шаги). Статус риска `assess` — «Оценить».

## wps_journal / wps_weld (24.11.2026)
| Поле | Тип | Значение |
|---|---|---|
| wps_journal.project_id | int PK | часть проекта |
| serial, order_no, dwg, title, designer, coordinator, customer, inspector, accepted | строки | шапка журнала по образцу «List of used WPS's»; пусто — значение из программы |
| updated_by_id, updated_at | int, datetime | кто и когда менял |
| wps_weld.id, journal_id, sort | int | строка журнала, порядок |
| weld_no, wps_no, thickness, diameter, stamp, heat_no, weld_date, info | строки | шов, WPS №, толщина, наружный диаметр, клеймо сварщика, плавка присадки, дата сварки, VT / доп. информация |

## bom_shown (24.11.2026)
| Поле | Тип | Значение |
|---|---|---|
| project_id | int PK | часть проекта (BOM технолога) |
| by_id, at | int, datetime | кто и когда нажал «Показать» (строка удаляется кнопкой «Скрыть») |

## Журнал QSP по видам контроля и приёмка ВК ОТК (24.11.2026, новые таблицы — `db.create_all`)

| Таблица | Назначение | Ключевые поля |
|---|---|---|
| `op_config` | Настройки кода работы (IT, «Операции и отделы» → «Журнал QSP и кооперация») | `code` PK; `qsp_tab` (пусто — не в журнале; vik / ndt / test / dim); `removable`; `needs_pdf`; `closes_op`; `external` (выполняет подрядчик) |
| `op_receiver` | Приёмщики ОТК по коду работы кооперации | `code`, `user_id`; UNIQUE (code, user_id) |
| `user_duty` | Обязанности пользователя (IT, карточка) | `user_id`, `duty`: `plan`, `weld_ctrl`, `qc:<код>`; UNIQUE (user_id, duty) |
| `otk_check` | Проверка одного вида внутри предъявления (`otk_entry`) | `entry_id`, `code` ("" — вид не указан), `source` (route / request / none), `requested_*`, `comment`, `assignee_id`, `presented_*`, `removed_*` (снята, причина) |
| `otk_check_attempt` | Заключение по проверке (история повторов) | `check_id`, `n`, `verdict`, `act_no`, `note`, `qc_by_id`, `qc_at`, `presented_*`, `closed`, `cancelled_*` (отмена с причиной) |
| `qc_file` | PDF контроля: габаритный контроль ОТК (`kind=otk`) или протокол подрядчика (`kind=coop`) | `project_id`, `original_name`, `stored_name` (`instance/uploads/qc/`), `revision`, `uploaded_*` |
| `qc_file_link` | Привязка файла: к проверке журнала (`check_id`, `n` — попытка) или к проверке детали ВК (`part_check_id`) | один файл — к нескольким позициям |
| `part_check_info` | Отметки приёмщика к проверке детали ВК | `check_id` PK; `checklist` (qty, kit, mark, look); `no_protocol`; `sample_qty`, `sample_reason` |

`otk_entry.verdict / qc_at / qc_by / act / verdict_note / presented_*` — итог предъявления, пишется сам из проверок
(`otk.sync_entry`).

## Изменения 25.11.2026 (поля)

* `order_add.kind` — bom (BOM руководителю проекта) | route (маршрутка «в обход»); `decision` — add | reject; пусто и
  `decided_at` пусто — ждёт; `note` — причина отказа.
* `otk_skip.reason`, `vt_skip.reason` — причина (обязательна), видна в карточке заказа и в пометке проверки ОТК.
* `ship_skip` — флаг заказа; изделие с выполненными работами получает `project_shipment.shipped_on` = сегодня,
  `doc_no` = «отгрузка не нужна».
* `setting.order_add.days` — целое 0…60 (0 — руководитель ТО решает сразу).
* `setting.mod.ro.<модуль>` — «Только смотреть»: «Изменяет» отдела у человека становится «Видит» (`fields.field_mode`).
