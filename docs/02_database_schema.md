# 02. Структура базы данных (Database Schema Documentation)

> Дата последнего анализа: **22.11.2026**. Источники: `app/models.py` и фактическая схема `instance/app.db`
> (прочитана в режиме только чтения; расхождений с моделями нет). СУБД — SQLite. Всего **67 таблиц** (рабочее пространство 22.11.2026: `ws_task`, `ws_task_repeat`, `ws_contact`, `ws_document`, `ws_calc`, `ws_risk`, `ws_risk_auto`, `ws_log`, `user_contact`; `component_change` — изменения позиций при повторной загрузке; `norm_basis`, `norm_param` — способ и параметры расчёта норм; `project_shipment` — отгрузка; `user_extra` — режим «Индивидуальные»; `project_plan`, `op_norm`, `station_capacity` — плановые даты, нормы и загрузка) (сверено с `instance/app.db` 22.11.2026; 22.11.2026 — структура отделов: `dept_role`, `user_role`, `subgroup`, `subgroup_module`, `user_org`, устаревшая `dept_head`; — `ndt_skip`, `project_member`; 21.11.2026 добавлены `part_check`, `goods_item`, `material_file`, `material_line`, `component_comment`, `project_note`, `ndt_file`, `ndt_weld`,
> `otk_act`, `project_launch`, `station_archive`, `user_profile`, `user_module`, `project_closed`, `otk_attempt`).

## Общие правила

* Схема создаётся `db.create_all()` (`app/__init__.py`). **Миграций нет**: новые колонки в существующие таблицы
  автоматически не добавляются — поэтому дополнительные данные вынесены в отдельные таблицы 1:1
  (`part_sheet`, `part_order`, `part_issue`, `product_designer`, `otk_entry`, `op_record`, `work_order`, `order_comment`,
  `otk_act`, `project_launch`, `user_profile`).
* Даты-время (`DATETIME`) хранятся в **UTC без часового пояса** (`timeutil.now_utc`), показываются в Europe/Tallinn.
* Некоторые даты хранятся строкой: `гггг-мм-дд` (`part_order.expected`, `otk_entry.plan_date`) или как в файле
  `дд.мм.гггг` (`product.ship_date`, `product.release_date`, `component_operation.plan_date`).
* Значения по умолчанию в таблице ниже — **на уровне ORM** (Python); в DDL SQLite они не записаны.
* Внешние ключи объявлены в DDL, но SQLite их не проверяет: `PRAGMA foreign_keys=ON` в коде не включается.
  Каскадное удаление выполняет ORM (`cascade="all, delete-orphan"`).
* **Логические связи без внешнего ключа** (по строковому коду):
  `user.role`, `module_access.dept_code`, `field_access.dept_code`, `operation.dept_code`, `operation_dept.dept_code`,
  `component_operation_mark.dept_code` → `department.code`;
  `component_operation.code` → `operation.code`;
  `custom_value.entity_id` → id строки модуля (`project`, `part`, `component`, `component_operation` или `otk_entry` — по `custom_field.module`);
  `module_access.module`, `field_access.module`, `custom_field.module` → `id` модуля из `app/menu.py` / `app/fields.py`.

## ER-диаграмма

```mermaid
erDiagram
  user ||--o{ project : "created_by"
  project ||--o{ part : "parts"
  project ||--o{ notification : "notifications"
  project ||--o{ product : "products"
  project ||--o{ project_file : "files"
  project ||--o| work_order : ""
  project ||--o| order_comment : ""
  project ||--o{ assignment : "бригада"
  user ||--o{ assignment : ""
  part ||--o| part_sheet : "ведомость"
  part ||--o| part_order : "заказ"
  part ||--o| part_issue : "выдача"
  user ||--o{ part : "received_by / inspected_by"
  product ||--o{ component : "components"
  product ||--o{ project_file : "files"
  product ||--o| product_designer : "конструктор"
  user ||--o{ product_designer : "user / set_by"
  component ||--o{ component_operation : "ops"
  component ||--o| otk_entry : "журнал ОТК"
  component_operation ||--o{ component_operation_mark : "отметки отделов"
  component_operation ||--o| op_record : "номер плавки"
  otk_entry ||--o| otk_act : "№ акта"
  user ||--o| user_profile : "должность, свои закладки"
  user ||--o{ user_module : "личные закладки"
  project ||--o| project_launch : "в производстве"
  project ||--o{ station_archive : "архив участков"
  operation ||--o{ operation_dept : "отделы"
  custom_field ||--o{ custom_value : "values"
  user ||--o{ import_draft : ""
  department ||..o{ user : "code = role (логическая)"
  department ||..o{ module_access : "code (логическая)"
  department ||..o{ field_access : "code (логическая)"
  department ||..o{ operation_dept : "code (логическая)"
  operation ||..o{ component_operation : "code (логическая)"
```

Связи `user` с полями «кто отметил» в `otk_entry`, `part_sheet`, `part_order`, `part_issue`, `component_operation`,
`component_operation_mark`, `op_record`, `order_comment`, `custom_value`, `project_file` на диаграмме не показаны
для читаемости — они перечислены в таблицах ниже.

---

## Группа «Пользователи и администрирование»

### `user` — пользователи
Учётные записи. Отдел пользователя = `role`.

| Поле | Тип | NULL | По умолчанию | Ключи / ограничения |
|---|---|---|---|---|
| id | INTEGER | нет | авто | PK |
| username | VARCHAR(64) | нет | — | UNIQUE |
| full_name | VARCHAR(128) | да | `""` | |
| role | VARCHAR(32) | нет | — | логически → `department.code` |
| password_hash | VARCHAR(256) | нет | — | хеш werkzeug |

### `user_profile` — должность и «свои закладки» (1:1 с `user`)
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| user_id | INTEGER | нет | — | PK, FK → `user.id` |
| position | VARCHAR(128) | да | `""` | |
| custom_modules | BOOLEAN | нет | false | true — меню только из `user_module` |

### `user_module` — закладки, включённые IT лично пользователю
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| id | INTEGER | нет | авто | PK |
| user_id | INTEGER | нет | — | FK → `user.id`; индекс |
| module | VARCHAR(32) | нет | — | id модуля; UNIQUE (`user_id`, `module`) |

### `department` — отделы
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| id | INTEGER | нет | авто | PK |
| code | VARCHAR(32) | нет | — | UNIQUE |
| name | VARCHAR(100) | нет | — | |
| sort_order | INTEGER | нет | 0 | |

### `module_access` — права отдела на модуль
| Поле | Тип | NULL | Ключи |
|---|---|---|---|
| id | INTEGER | нет | PK |
| module | VARCHAR(32) | нет | UNIQUE(module, dept_code) `uq_module_access` |
| dept_code | VARCHAR(32) | нет | логически → `department.code` |

### `field_access` — права отдела на колонку модуля
| Поле | Тип | NULL | Ключи |
|---|---|---|---|
| id | INTEGER | нет | PK |
| module | VARCHAR(32) | нет | UNIQUE(module, field, dept_code) `uq_field_access` |
| field | VARCHAR(32) | нет | |
| dept_code | VARCHAR(32) | нет | |
| mode | VARCHAR(8) | нет | `view` \| `edit` |

### `custom_field` — свои колонки IT
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| id | INTEGER | нет | авто | PK |
| module | VARCHAR(32) | нет | — | INDEX `ix_custom_field_module` |
| label | VARCHAR(80) | нет | — | |
| ftype | VARCHAR(8) | нет | `text` | `text`/`number`/`date`/`bool` |
| sort_order | INTEGER | нет | 0 | |
| created_at | DATETIME | нет | now_utc | |

### `custom_value` — значения своих колонок
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| id | INTEGER | нет | авто | PK |
| field_id | INTEGER | нет | — | FK → `custom_field.id`; INDEX; UNIQUE(field_id, entity_id) `uq_custom_value` |
| entity_id | INTEGER | нет | — | INDEX; полиморфная ссылка |
| value | VARCHAR(500) | да | `""` | |
| updated_by_id | INTEGER | да | — | FK → `user.id` |
| updated_at | DATETIME | нет | now_utc, при изменении — now_utc | |

Удаление `custom_field` удаляет его значения (ORM cascade).

### `operation` — справочник работ
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| id | INTEGER | нет | авто | PK |
| code | VARCHAR(40) | нет | — | UNIQUE (нормализованный код) |
| code_raw | VARCHAR(60) | нет | — | |
| name_en | VARCHAR(200) | да | `""` | |
| name_ru | VARCHAR(200) | да | `""` | |
| group_code | VARCHAR(10) | да | `""` | |
| active | BOOLEAN | нет | True | |
| dept_code | VARCHAR(32) | да | — | первый отдел (дубль для фильтров) |
| dept_confirmed | BOOLEAN | нет | False | |
| source | VARCHAR(16) | да | `file` | `file` \| `manual` |
| updated_at | DATETIME | нет | now_utc / onupdate | |

### `operation_dept` — отделы операции (многие-ко-многим через код)
| Поле | Тип | NULL | Ключи |
|---|---|---|---|
| id | INTEGER | нет | PK |
| operation_id | INTEGER | нет | FK → `operation.id`; INDEX; UNIQUE(operation_id, dept_code) `uq_operation_dept` |
| dept_code | VARCHAR(32) | нет | логически → `department.code` |

### `setting` — служебные настройки
| Поле | Тип | NULL | Ключи |
|---|---|---|---|
| key | VARCHAR(64) | нет | PK |
| value | TEXT | да | |

### `import_draft` — черновик импорта
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| token | VARCHAR(32) | нет | uuid4.hex | PK |
| user_id | INTEGER | нет | — | FK → `user.id` |
| project_number | VARCHAR(50) | нет | — | |
| payload | TEXT | нет | — | JSON |
| created_at | DATETIME | нет | now_utc | |

---

## Группа «Проекты и кооперация»

### `project` — часть проекта (например `26121/02`)
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| id | INTEGER | нет | авто | PK |
| number | VARCHAR(50) | нет | — | UNIQUE INDEX `ix_project_number` |
| created_at | DATETIME | нет | now_utc | |
| created_by_id | INTEGER | да | — | FK → `user.id` |
| cycle | INTEGER | нет | 1 | |

Удаление проекта удаляет (ORM): `part`, `notification`, `product` (и далее позиции, операции, отметки, журнал ОТК),
`project_file`, `work_order`, `order_comment`, `assignment`.

### `part` — деталь внешней кооперации
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| id | INTEGER | нет | авто | PK |
| project_id | INTEGER | нет | — | FK → `project.id`; INDEX; UNIQUE(project_id, drawing_no, material) `uq_part_project_drawing_mat` (миграция `vk0002`, 24.11.2026; было — по чертежу) |
| drawing_no | VARCHAR(100) | нет | — | |
| material | VARCHAR(200) | нет | `""` | материал позиции (24.11.2026, миграция `vk0002`) |
| qty_plan | FLOAT | нет | 0 | |
| received_at | DATETIME | да | — | итог: всё количество на складе без брака (ставится сам по `part_receipt`) |
| received_by_id | INTEGER | да | — | FK → `user.id` |
| inspected_at | DATETIME | да | — | итог: всё количество прошло контроль (по `part_check`) |
| inspected_by_id | INTEGER | да | — | FK → `user.id` |

Удаление детали удаляет её `part_sheet`, `part_order`, `part_issue`, `part_receipt`, `part_check`, `part_issue_lot`.

### `part_receipt` — партия, принятая складом (24.11.2026, `db.create_all`)
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| id | INTEGER | нет | авто | PK |
| part_id | INTEGER | нет | — | FK → `part.id`; индекс |
| qty | FLOAT | нет | — | сколько принято |
| received_at | DATETIME | нет | now_utc | дата приёмки партии |
| received_by_id | INTEGER | да | — | FK → `user.id` |

### `part_reorder` — повторный заказ замены брака (24.11.2026, `db.create_all`)
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| id | INTEGER | нет | авто | PK |
| check_id | INTEGER | нет | — | FK → `part_check.id`; UNIQUE (одна на проверку «не пройден») |
| ordered_at | DATETIME | нет | now_utc | |
| ordered_by_id | INTEGER | да | — | FK → `user.id` |
| expected | VARCHAR(10) | да | `""` | ожидаемая дата прихода замены, `гггг-мм-дд` |

### `part_issue_lot` — партия, отданная в бригаду (24.11.2026, `db.create_all`)
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| id | INTEGER | нет | авто | PK |
| part_id | INTEGER | нет | — | FK → `part.id`; индекс |
| qty | FLOAT | нет | — | |
| issued_at | DATETIME | нет | now_utc | |
| issued_by_id | INTEGER | да | — | FK → `user.id` |

### `part_exclude` — деталь убрана технологом из списка ВК (24.11.2026, `db.create_all`)
Маршрутка не меняется; повторная загрузка деталь не добавляет; «Вернуть» — строка удаляется, деталь снова в `part`.
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| id | INTEGER | нет | авто | PK |
| project_id | INTEGER | нет | — | FK → `project.id`; индекс; UNIQUE(project_id, drawing_no, material) `uq_part_exclude` |
| drawing_no | VARCHAR(100) | нет | — | |
| material | VARCHAR(200) | нет | `""` | |
| qty_plan | FLOAT | нет | 0 | количество на момент исключения (для «Вернуть») |
| excluded_at | DATETIME | нет | now_utc | |
| excluded_by_id | INTEGER | да | — | FK → `user.id` |

### `part_sheet` — «Ведомость отправлена в снабжение» (1:1 с `part`)
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| part_id | INTEGER | нет | — | PK, FK → `part.id` |
| sent_at | DATETIME | нет | now_utc | |
| sent_by_id | INTEGER | да | — | FK → `user.id` |

### `part_order` — «Заказано» снабжением (1:1 с `part`)
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| part_id | INTEGER | нет | — | PK, FK → `part.id` |
| ordered_at | DATETIME | нет | now_utc | |
| ordered_by_id | INTEGER | да | — | FK → `user.id` |
| expected | VARCHAR(10) | да | `""` | |
| note | VARCHAR(200) | да | `""` | |

### `part_dispatch` — «Отправлено на ВК» мастером (1:1 с `part`; 02.12.2026)
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| part_id | INTEGER | нет | — | PK, FK → `part.id` |
| sent_at | DATETIME | нет | now_utc | |
| sent_by_id | INTEGER | да | — | FK → `user.id` |

Нет строки — склад деталь принять не может. У деталей, заказанных до 02.12.2026, строка создана один раз при запуске
(Setting `part_dispatch_seeded`, дата = дате заказа).

### `heat_cert` — сертификат 3.1 к номеру плавки части проекта (02.12.2026)
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| id | INTEGER | нет | авто | PK |
| project_id | INTEGER | нет | — | FK → `project.id` ON DELETE CASCADE; INDEX |
| heat_no | VARCHAR(60) | нет | — | INDEX |
| original_name | VARCHAR(255) | нет | — | имя файла при загрузке |
| stored_name | VARCHAR(64) | нет | — | `instance/uploads/heatcert/<проект>/<uuid>.pdf` |
| found_in | VARCHAR(20) | да | `""` | «имя файла» / «текст PDF» |
| uploaded_by_id | INTEGER | да | — | FK → `user.id` |
| uploaded_at | DATETIME | нет | now_utc | |

Один PDF может подойти к нескольким плавкам — строка на плавку, файл общий (удаляется с последней привязкой).

### `part_issue` — «Отданы в бригаду» всё количество (1:1 с `part`; с 24.11.2026 — итог по `part_issue_lot`, ставится сам)
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| part_id | INTEGER | нет | — | PK, FK → `part.id` |
| issued_at | DATETIME | нет | now_utc | |
| issued_by_id | INTEGER | да | — | FK → `user.id` |

### `notification` — журнал писем
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| id | INTEGER | нет | авто | PK |
| project_id | INTEGER | нет | — | FK → `project.id`; INDEX; UNIQUE(project_id, kind, cycle) `uq_notification_once` |
| kind | VARCHAR(32) | нет | — | |
| cycle | INTEGER | нет | 1 | |
| to_addr | VARCHAR(200) | нет | — | |
| subject | VARCHAR(300) | нет | — | |
| body | TEXT | нет | — | |
| status | VARCHAR(16) | нет | `pending` | `pending`/`sent`/`error` |
| error | TEXT | да | `""` | |
| attempts | INTEGER | нет | 0 | |
| created_at | DATETIME | нет | now_utc | |
| sent_at | DATETIME | да | — | |

---

## Группа «Изделия и производство»

### `product` — изделие (один загруженный файл = одно изделие)
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| id | INTEGER | нет | авто | PK |
| project_id | INTEGER | нет | — | FK → `project.id`; INDEX; UNIQUE(project_id, code) `uq_product_project_code` |
| code | VARCHAR(64) | нет | `""` | |
| name | VARCHAR(300) | да | `""` | |
| qty_text | VARCHAR(64) | да | `""` | |
| weight_text | VARCHAR(64) | да | `""` | |
| partner | VARCHAR(200) | да | `""` | |
| order_no | VARCHAR(64) | да | `""` | |
| partner_order | VARCHAR(128) | да | `""` | |
| ship_date | VARCHAR(20) | да | `""` | |
| batch | VARCHAR(32) | да | `""` | |
| release_date | VARCHAR(20) | да | `""` | |
| technologist | VARCHAR(128) | да | `""` | |
| created_at | DATETIME | нет | now_utc | |
| updated_at | DATETIME | нет | now_utc / onupdate | |

### `product_designer` — конструктор изделия (1:1 с `product`)
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| product_id | INTEGER | нет | — | PK, FK → `product.id` |
| user_id | INTEGER | нет | — | FK → `user.id` |
| set_by_id | INTEGER | да | — | FK → `user.id` |
| set_at | DATETIME | нет | now_utc / onupdate | |

### `project_file` — исходный файл импорта
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| id | INTEGER | нет | авто | PK |
| project_id | INTEGER | нет | — | FK → `project.id`; INDEX |
| product_id | INTEGER | да | — | FK → `product.id`; INDEX |
| original_name | VARCHAR(255) | нет | — | |
| stored_name | VARCHAR(64) | нет | — | UNIQUE |
| size | INTEGER | да | 0 | |
| fmt | VARCHAR(16) | да | `""` | |
| uploaded_by_id | INTEGER | да | — | FK → `user.id` |
| uploaded_at | DATETIME | нет | now_utc | |

### `component` — позиция изделия
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| id | INTEGER | нет | авто | PK |
| product_id | INTEGER | нет | — | FK → `product.id`; INDEX; UNIQUE(product_id, nr, code) `uq_component_product_nr_code` |
| nr | VARCHAR(20) | нет | `""` | |
| code | VARCHAR(120) | нет | — | |
| name | VARCHAR(300) | да | `""` | |
| level | INTEGER | да | — | |
| material | VARCHAR(300) | да | `""` | |
| blank | VARCHAR(120) | да | `""` | |
| qty | FLOAT | да | — | |
| weight | FLOAT | да | — | |
| mat_note | VARCHAR(300) | да | `""` | |
| note | VARCHAR(300) | да | `""` | |
| serials | VARCHAR(200) | да | `""` | |
| cert | VARCHAR(200) | да | `""` | |
| ctype | VARCHAR(64) | да | `""` | |
| row_order | INTEGER | нет | 0 | |

Удаление позиции удаляет её операции и строку журнала ОТК.

### `component_operation` — работа (операция) по позиции
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| id | INTEGER | нет | авто | PK |
| component_id | INTEGER | нет | — | FK → `component.id`; INDEX |
| seq | INTEGER | да | — | |
| code | VARCHAR(40) | нет | — | INDEX `ix_component_operation_code`; логически → `operation.code` |
| code_raw | VARCHAR(60) | нет | — | |
| qty_plan | FLOAT | да | — | |
| qty_fact | FLOAT | да | — | |
| fact_worker | VARCHAR(128) | да | `""` | |
| plan_date | VARCHAR(20) | да | `""` | |
| done_at | DATETIME | да | — | |
| done_by_id | INTEGER | да | — | FK → `user.id` |

Удаление операции удаляет её отметки (`component_operation_mark`) и `op_record`.

### `component_operation_mark` — отметка отдела о выполнении работы
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| id | INTEGER | нет | авто | PK |
| component_operation_id | INTEGER | нет | — | FK → `component_operation.id`; INDEX; UNIQUE(component_operation_id, dept_code) `uq_cop_mark_dept` |
| dept_code | VARCHAR(32) | нет | — | |
| done_by_id | INTEGER | да | — | FK → `user.id` |
| done_at | DATETIME | нет | now_utc | |

### `op_record` — данные исполнителя по работе (номер плавки)
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| id | INTEGER | нет | авто | PK |
| component_operation_id | INTEGER | нет | — | FK → `component_operation.id`; UNIQUE |
| heat_no | VARCHAR(60) | да | `""` | |
| comment | VARCHAR(300) | нет | `""` | комментарий работника при отметке (механика; миграция `mach0003`, 02.12.2026) |
| updated_by_id | INTEGER | да | — | FK → `user.id` |
| updated_at | DATETIME | нет | now_utc / onupdate | |

### `work_order` — срок изготовления части проекта
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| id | INTEGER | нет | авто | PK |
| project_id | INTEGER | нет | — | FK → `project.id`; UNIQUE |
| deadline | DATE | да | — | |
| updated_at | DATETIME | нет | now_utc / onupdate | |

### `order_comment` — комментарий к заказу в работе
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| id | INTEGER | нет | авто | PK |
| project_id | INTEGER | нет | — | FK → `project.id`; UNIQUE |
| text | VARCHAR(1000) | да | `""` | |
| updated_by_id | INTEGER | да | — | FK → `user.id` |
| updated_at | DATETIME | нет | now_utc / onupdate | |

### `assignment` — бригада (слесари на часть проекта)
| Поле | Тип | NULL | Ключи |
|---|---|---|---|
| id | INTEGER | нет | PK |
| project_id | INTEGER | нет | FK → `project.id`; INDEX; UNIQUE(project_id, user_id) `uq_assignment` |
| user_id | INTEGER | нет | FK → `user.id`; INDEX |

### `otk_entry` — строка журнала предъявления ОТК (1:1 с `component`)
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| id | INTEGER | нет | авто | PK |
| component_id | INTEGER | нет | — | FK → `component.id`; UNIQUE |
| source | VARCHAR(8) | нет | `auto` | `auto` \| `pm` |
| added_by_id | INTEGER | да | — | FK → `user.id` |
| added_at | DATETIME | нет | now_utc | |
| plan_date | VARCHAR(10) | да | `""` | |
| qty | FLOAT | да | — | |
| presented_by_id | INTEGER | да | — | FK → `user.id` |
| presented_at | DATETIME | да | — | |
| verdict | VARCHAR(20) | да | `""` | `Принято` \| `Не принято` |
| verdict_note | VARCHAR(500) | да | `""` | |
| qc_by_id | INTEGER | да | — | FK → `user.id` |
| qc_at | DATETIME | да | — | |
| designer_decision | VARCHAR(500) | да | `""` | |
| designer_by_id | INTEGER | да | — | FK → `user.id` |
| designer_at | DATETIME | да | — | |
| tech_decision | VARCHAR(500) | да | `""` | |
| tech_by_id | INTEGER | да | — | FK → `user.id` |
| tech_at | DATETIME | да | — | |

### `otk_attempt` — прежние проверки позиции журнала ОТК (до повторного предъявления)
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| id | INTEGER | нет | авто | PK |
| entry_id | INTEGER | нет | — | FK → `otk_entry.id`; индекс |
| n | INTEGER | нет | — | номер проверки 1, 2, … |
| presented_by_id, qc_by_id, designer_by_id, tech_by_id | INTEGER | да | — | FK → `user.id` |
| presented_at, qc_at, designer_at, tech_at | DATETIME | да | — | |
| verdict | VARCHAR(60) | да | `""` | |
| verdict_note, designer_decision, tech_decision | VARCHAR(500) | да | `""` | |
| act_no | VARCHAR(80) | да | `""` | |

### `otk_act` — № акта проверки ОТК (1:1 с `otk_entry`)
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| entry_id | INTEGER | нет | — | PK, FK → `otk_entry.id` |
| act_no | VARCHAR(80) | да | `""` | |

### `component_comment` — комментарий к позиции изделия
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| id | INTEGER | нет | авто | PK |
| component_id | INTEGER | нет | — | FK → `component.id`; индекс |
| user_id | INTEGER | да | — | FK → `user.id` |
| text | VARCHAR(1000) | нет | — | |
| created_at | DATETIME | нет | now_utc | |

### `project_note` — комментарий отдела к части проекта
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| id | INTEGER | нет | авто | PK |
| project_id | INTEGER | нет | — | FK → `project.id`; индекс |
| dept_code | VARCHAR(32) | нет | — | отдел (marketing…); UNIQUE (project_id, dept_code) |
| text | VARCHAR(1000) | да | `""` | |
| updated_by_id | INTEGER | да | — | FK → `user.id` |
| updated_at | DATETIME | нет | now_utc | |

### `ndt_file` — загруженный NDT к части проекта

| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| id | INTEGER | нет | авто | PK |
| project_id | INTEGER | нет | — | FK → `project.id`; индекс |
| original_name | VARCHAR(255) | нет | — | |
| stored_name | VARCHAR(64) | нет | — | UNIQUE; файл в `instance/uploads/ndt/` |
| uploaded_by_id | INTEGER | да | — | FK → `user.id` |
| uploaded_at | DATETIME | нет | now_utc | |
| order_no | VARCHAR(40) | да | `""` | заказ из файла |
| meta | TEXT | да | `""` | JSON шапки |

### `ndt_weld` — шов из NDT
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| id | INTEGER | нет | авто | PK |
| ndt_file_id | INTEGER | нет | — | FK → `ndt_file.id`; индекс |
| weld_no | VARCHAR(20) | да | `""` | |
| drawing | VARCHAR(120) | да | `""` | № чертежа (сверка с кодом позиции) |
| description | VARCHAR(300) | да | `""` | |
| pt_mt, rt_ut | VARCHAR(20) | да | `""` | объём контроля как в файле |
| remarks | VARCHAR(300) | да | `""` | |

### `material_file` — «Итоги по материалам» к части проекта (21.11.2026)
Загружает технолог (`app/materials.py`). Действует последний файл по изделию (`product_code`), прежние хранятся.
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| id | INTEGER | нет | авто | PK |
| project_id | INTEGER | нет | — | FK → `project.id`; индекс |
| product_code | VARCHAR(64) | да | `""` | «Код:» из шапки файла (изделие) |
| source | VARCHAR(8) | нет | `xlsx` | `xlsx`; `pdf` — зарезервировано (разбор PDF-ведомостей позже) |
| original_name | VARCHAR(255) | нет | — | |
| stored_name | VARCHAR(64) | нет | — | UNIQUE; файл в `instance/uploads/materials/` |
| uploaded_by_id | INTEGER | да | — | FK → `user.id` |
| uploaded_at | DATETIME | нет | now_utc | |
| header | TEXT | да | `""` | JSON шапки файла |

### `project_member` — команда части проекта (22.11.2026)
Руководитель проекта (`pm`) и инженер по сварке (`svar`), назначенные к части проекта из сотрудников отдела.
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| id | INTEGER | нет | авто | PK |
| project_id | INTEGER | нет | — | FK → `project.id`; индекс |
| role_key | VARCHAR(16) | нет | — | `pm` / `svar` |
| user_id | INTEGER | нет | — | FK → `user.id` |
| assigned_by_id | INTEGER | да | — | FK → `user.id` |
| assigned_at | DATETIME | нет | now_utc | |
UNIQUE (`project_id`, `role_key`, `user_id`).

### `part_check` — входной контроль партии детали ВК (ОТК), 21.11.2026; партии — 24.11.2026
Запись не меняется (история). «Не пройден» — это количество брак (к поставщику); снабженцу — письмо `qc_reject:<id>`;
замену снабжение заказывает повторно (`part_reorder`), склад принимает заново.
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| id | INTEGER | нет | авто | PK |
| part_id | INTEGER | нет | — | FK → `part.id`; индекс |
| verdict | VARCHAR(8) | нет | — | `pass` / `fail` |
| qty | FLOAT | да | — | сколько штук проверено (миграция `vk0002`); пусто у старых записей — всё количество |
| note | TEXT | да | `""` | № протокола; при `fail` — акт ОТК (обязателен). Было VARCHAR(500), `vk0002` |
| checked_by_id | INTEGER | да | — | FK → `user.id` |
| checked_at | DATETIME | нет | now_utc | |
| received_at | DATETIME | да | — | приёмка, которую проверяли |
| received_by_id | INTEGER | да | — | FK → `user.id` |

### `goods_item` — справочник товаров учётной системы («Кодировка товаров», 21.11.2026)
Загружает IT («Администрирование → Справочник товаров») или `flask --app wsgi import-goods <файл.xlsx>`. Нет в новом
файле — `active = 0` (не удаляется). Загружено 21.11.2026: 18 325 товаров.
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| id | INTEGER | нет | авто | PK |
| code | VARCHAR(80) | нет | — | UNIQUE, индекс («Код») |
| name | VARCHAR(300) | да | `""` | «Наименование» |
| unit | VARCHAR(12) | да | `""` | «Ед.» (tk, m, kg, m2, kompl…) |
| group_code | VARCHAR(10) | да | `""` | индекс; «Код группы» (0105, 2901…; названий групп в файле нет) |
| gtype | VARCHAR(60) | да | `""` | «Тип»: 01 Tooraine ja materjalid, 05 Tooted, 07 Postavka zakazchika… |
| weight | FLOAT | да | — | «Вес нетто» |
| active | BOOLEAN | нет | 1 | |
| updated_at | DATETIME | нет | now_utc | |

### `material_line` — строка материалов
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| id | INTEGER | нет | авто | PK |
| file_id | INTEGER | нет | — | FK → `material_file.id`; индекс |
| code | VARCHAR(80) | да | `""` | код материала (PLP*1.4301*10) |
| name | VARCHAR(300) | да | `""` | |
| qty, unit | FLOAT, VARCHAR(12) | да | — | «Кол.мат.», «Ед.» (kg, m, tk) |
| qty2, unit2 | FLOAT, VARCHAR(12) | да | — | «Кол.2», «Ед.2» (м² у листа) |
| in_prod | FLOAT | да | — | «В произв.» — смысл Не установлено, не показывается |
| attr | VARCHAR(300) | да | `""` | «Атрибут» |
| grp | VARCHAR(40) | да | `""` | группа по коду: Лист, Трубы и профиль, Пруток, Фланцы/фитинги, Крепёж, Уплотнения/изоляция, Прочее |

### `project_closed` — часть проекта закрыта IT целиком (1:1 с `project`)
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| project_id | INTEGER | нет | — | PK, FK → `project.id` |
| closed_by_id | INTEGER | да | — | FK → `user.id` |
| closed_at | DATETIME | нет | now_utc | |
| note | VARCHAR(300) | да | `""` | причина |

### `project_launch` — часть проекта отправлена в производство (1:1 с `project`)
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| project_id | INTEGER | нет | — | PK, FK → `project.id` |
| launched_by_id | INTEGER | да | — | FK → `user.id` |
| launched_at | DATETIME | нет | now_utc | |

### `station_archive` — часть проекта убрана в архив ведомости участка
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| id | INTEGER | нет | авто | PK |
| project_id | INTEGER | нет | — | FK → `project.id`; индекс |
| station | VARCHAR(32) | нет | — | id участка: `laser`, `plasma`, `tube`, `saw`, `shear`, `mach`, `roll`, `edge` |
| archived_by_id | INTEGER | да | — | FK → `user.id` |
| archived_at | DATETIME | нет | now_utc | |

UNIQUE (`project_id`, `station`).

---

### `dept_role` — роль в отделе (22.11.2026)
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| code | VARCHAR(32) | нет | — | PK; код строки `department` профиля роли (свои `module_access` / `field_access`) |
| parent_code | VARCHAR(32) | нет | — | код отдела; индекс |
| name | VARCHAR(60) | нет | — | «Руководитель», «Сотрудник 2»… (базовая «Сотрудник» = сам отдел, строки нет) |
| is_head | BOOLEAN | нет | 0 | руководитель (одна такая роль на отдел — проверка в `admin.role_add`) |
| sort_order | INTEGER | нет | 0 | |

### `user_role` — роль сотрудника (1:1 с `user`)
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| user_id | INTEGER | нет | — | PK, FK → `user.id` |
| role_code | VARCHAR(32) | нет | — | `dept_role.code`. Нет строки — базовая роль. У `lead` / `techhead` роль = `user.role` |

### `user_extra` — закладки «Индивидуальные» (1:1 с `user`, 22.11.2026)
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| user_id | INTEGER | нет | — | PK, FK → `user.id`. Есть строка — закладки отдела / роли / подгруппы + личные `user_module` |

### `dept_head` — УСТАРЕЛА (данные перенесены в `dept_role`, `catalog.seed_org_v2`)
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| code | VARCHAR(32) | нет | — | PK; код строки `department` профиля начальника (`lead`, `techhead`, `blank_head`, `<отдел>_head`) |
| parent_code | VARCHAR(32) | нет | — | UNIQUE; код отдела (`weld`, `technologist`, `blank`…) — один профиль на отдел |

### `subgroup` — подгруппа отдела (участок, бригада), 22.11.2026
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| id | INTEGER | нет | авто | PK |
| dept_code | VARCHAR(32) | нет | — | код отдела; индекс |
| name | VARCHAR(100) | нет | — | |
| sort_order | INTEGER | нет | 0 | |

### `subgroup_module` — закладки подгруппы
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| id | INTEGER | нет | авто | PK |
| subgroup_id | INTEGER | нет | — | FK → `subgroup.id`; индекс; UNIQUE (subgroup_id, module) |
| module | VARCHAR(32) | нет | — | id модуля (`menu.MODULES`) |

### `user_org` — место сотрудника в отделе (1:1 с `user`)
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| user_id | INTEGER | нет | — | PK, FK → `user.id` |
| is_head | BOOLEAN | нет | 0 | устарело (перенесено в `user_role`), всегда 0 |
| subgroup_id | INTEGER | да | — | FK → `subgroup.id`; у начальника — пусто |
### `project_plan` — плановая дата этапа части проекта (22.11.2026)
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| id | INTEGER | нет | авто | PK |
| project_id | INTEGER | нет | — | FK → `project.id`; индекс; UNIQUE (project_id, milestone); удаляется с проектом |
| milestone | VARCHAR(16) | нет | — | `launch`, `blanks`, `coop`, `assembly`, `otk`, `ship` (`planning.MILESTONES`) |
| plan_date | DATE | нет | — | |
| set_by_id | INTEGER | да | — | FK → `user.id` |
| set_at | DATETIME | нет | now_utc | |

### `op_norm` — норма времени на код работы (22.11.2026)
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| code | VARCHAR(40) | нет | — | PK; нормализованный код работы |
| minutes | FLOAT | нет | — | минут на 1 штуку |
| updated_by_id | INTEGER | да | — | FK → `user.id` |
| updated_at | DATETIME | нет | now_utc | |

### `station_capacity` — мощность участка (22.11.2026)
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| unit | VARCHAR(32) | нет | — | PK; участок (`laser`, `tube`… , `asm` — сборка и сварка) |
| people | INTEGER | да | — | людей; пусто — по подгруппе участка / отделу «Производство» |
| hours | FLOAT | да | — | часов в смене на человека; пусто — 8 |
| updated_by_id | INTEGER | да | — | FK → `user.id` |
| updated_at | DATETIME | нет | now_utc | |
### `project_shipment` — отгрузка части проекта (1:1 с `project`, 22.11.2026)
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| project_id | INTEGER | нет | — | PK, FK → `project.id`; удаляется с проектом |
| packed_at / packed_by_id | DATETIME / INTEGER | да | — | «Упаковано»: когда, кто (FK → `user.id`) |
| shipped_on / shipped_by_id | DATE / INTEGER | да | — | «Отгружено»: дата, кто — факт этапа «Отгрузка» |
| doc_no | VARCHAR(80) | да | `""` | № накладной / CMR |
| note | VARCHAR(300) | да | `""` | |

### `norm_basis` — способ расчёта нормы кода работы (22.11.2026)
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| code | VARCHAR(40) | нет | — | PK; код работы |
| basis | VARCHAR(8) | нет | — | `piece`, `kg`, `sheet`, `saw`, `tube`; нет строки — `loadplan.DEFAULT_BASIS` |

### `norm_param` — параметры расчёта норм (22.11.2026)
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| key | VARCHAR(40) | нет | — | PK; `loadplan.PARAMS` (скорость реза по толщине `v1`…`v30`, `contour`, `pierces`, `pierce_s`, `handle`, `plasma_k`, `saw_ss`, `saw_cs`, `saw_setup`, `tube_cuts`, `tube_handle`) |
| value | FLOAT | нет | — | нет строки — значение по умолчанию |
| updated_by_id / updated_at | INTEGER / DATETIME | да / нет | — / now_utc | |
### `component_change` — изменение позиции при повторной загрузке (22.11.2026)
| Поле | Тип | NULL | По умолчанию | Ключи |
|---|---|---|---|---|
| id | INTEGER | нет | авто | PK |
| component_id | INTEGER | нет | — | FK → `component.id`; индекс; удаляется с позицией |
| field | VARCHAR(20) | нет | — | поле позиции (`material`, `qty`…), `ops` — маршрут, `__new__` — новая позиция |
| old / new | VARCHAR(300) | да | `""` | было / стало |
| changed_at | DATETIME | нет | now_utc | |
| file_name | VARCHAR(255) | да | `""` | имя загруженного файла |

### «Рабочее пространство» (22.11.2026) — личные данные пользователя
Пять новых таблиц (`app/models.py`, создаются `db.create_all`). Во всех, кроме `user_contact`, `owner_id` →
`user.id` (индекс): запись видит и меняет только владелец.

| Таблица | Назначение | Поля |
|---|---|---|
| `ws_task` | задача (канбан GTD, список дел, календарь) | title, notes, status (`inbox` / `next` / `doing` / `wait` / `done`), priority (0/1), due (DATE), project_id (FK → `project.id`, NULL), remind (BOOL), mail_due_at / mail_late_at (DATETIME — письмо «срок сегодня» / «срок прошёл» отправлено или была попытка), mail_error, sort, created_at, done_at |
| `ws_contact` | контакт | name, company, role, email, phone, lang, notes, projects (номера через запятую), linkedin, site, created_at |
| `ws_document` | документ по проекту | name, doc_type, category, lang, number, description, link, gdrive, projects, received (DATE), status, stored_name (файл в `instance/uploads/ws/`), orig_name, created_at |
| `ws_calc` | расчёт стоимости / времени | name, calc_type, client, product, material, plan_cost / fact_cost / plan_hours / fact_hours (FLOAT), excel_link, gdrive, projects, on_date (DATE), notes, status, created_at |
| `user_contact` | личные каналы для напоминаний | user_id (PK, FK → `user.id`), email, telegram (на будущее) |
| `ws_risk` | риск проекта (общий реестр, без owner_id) | title, project_id (FK, NULL), stage (веха), category, probability / impact (1–5), mitigation, response, owner_user_id (ответственный, FK → `user.id`), due (срок мер), status (`found` / `watch` / `acting` / `happened` / `closed`), created_by_id, created_at (дата выявления), updated_at; оценка и уровень — вычисляются |
| `ws_risk_auto` | автоматический риск | risk_id (PK, FK → `ws_risk.id`), key (уникальный: `coop:<проект>`, `late:<проект>:<веха>`, `pace:<проект>`, `otk:<проект>`) |

| `ws_log` | журнал общения (общий) | owner_id, customer (заказчик), project_id, contact_id (FK → `ws_contact`), on_date, kind (звонок / письмо / встреча…), text, next_step, next_date, created_at |
| `ws_task_repeat` | правило повтора задачи | task_id (PK, FK → `ws_task.id`), rule (`daily` / `weekdays` / `weekly` / `biweekly` / `monthly`) |

Черновики расчётов: `setting` `ws.calc.auto.<user_id>` — id частей проектов, по которым черновик уже создавался.
Документы (`ws_document`) — общие, привязка к частям проектов — номера в `projects` (выбор из списка). Настройка календаря пользователя — `setting` `ws.cal.<user_id>` (`kinds=…;scope=all|mine`).

## Индексы (фактические, `instance/app.db`)

Кроме первичных ключей и UNIQUE-ограничений, перечисленных выше:

| Индекс | Таблица (поле) |
|---|---|
| ix_assignment_project_id / ix_assignment_user_id | assignment(project_id) / (user_id) |
| ix_component_product_id | component(product_id) |
| ix_component_operation_code / ix_component_operation_component_id | component_operation(code) / (component_id) |
| ix_component_operation_mark_component_operation_id | component_operation_mark(component_operation_id) |
| ix_custom_field_module | custom_field(module) |
| ix_custom_value_entity_id / ix_custom_value_field_id | custom_value(entity_id) / (field_id) |
| ix_notification_project_id | notification(project_id) |
| ix_operation_dept_operation_id | operation_dept(operation_id) |
| ix_part_project_id | part(project_id) |
| ix_product_project_id | product(project_id) |
| ix_project_file_product_id / ix_project_file_project_id | project_file(product_id) / (project_id) |
| ix_project_number (UNIQUE) | project(number) |

## Вычисляемые значения (в БД не хранятся)

| Где | Значение | Правило |
|---|---|---|
| `Project.status` | `empty` / `await_sheet` / `await_order` / `await_receipt` / `await_qc` / `done` | по деталям: нет деталей → `empty`; не у всех ведомость → `await_sheet`; не все заказаны → `await_order`; не все приняты → `await_receipt`; не все проверены → `await_qc`; иначе `done` |
| `Part.stage` | `sheet` / `order` / `recv` / `qc` / `done` | по наличию `inspected_at`, `received_at`, `order`, `sheet` |
| `ComponentOperation.state` | `w` ожидает / `p` частично / `d` выполнено | `d`: есть `done_at`, или `qty_fact ≥ qty_plan`, или отметили все отделы операции; `p`: есть отметка части отделов или `qty_fact` |
| `Component.is_assembly` | bool | в маршруте есть операция `СБО` |
| `Product.technologist_name` | ФИО | кто первым загрузил файл изделия, иначе `product.technologist` |
| `Product.designer_name` | ФИО | `product_designer`, иначе «Исполнитель» из файла (если не совпадает с технологом) |
| `OtkEntry.has_data` | bool | есть любая отметка, плановая дата или изменённое количество |
| `Stats.completed` (`summary.py`) | bool | все работы выполнены и все детали кооперации приняты и проверены |

### ndt_skip
«NDT не нужен» для части проекта (проекты без контроля швов): проект не числится в «Ждут NDT».

| Колонка | Тип | NULL | По умолчанию | Описание |
|---|---|---|---|---|
| project_id | INTEGER | нет | — | PK, FK → `project.id` (удаляется вместе с проектом) |
| by_id | INTEGER | да | — | FK → `user.id`, кто отметил |
| at | DATETIME | нет | сейчас (UTC) | когда отметил |

---

## Данные и взаимодействие отделов: как устроено, сильные и слабые стороны (анализ 22.11.2026)

> Для разработчика и аналитика. Простая версия для IT и руководства — `11_manual.md`, раздел 12. Предложения по
> доработке — `11_manual.md`, раздел 11 (номера пунктов указаны в скобках). Состояние данных — по `instance/app.db`
> на 22.11.2026 (2 части проектов, 621 позиция, 1270 работ).

### 1. Скелет данных — четыре уровня и две параллельные цепочки

```mermaid
flowchart TD
  PR[project — часть заказа<br/>26098/01] --> PD[product — изделие<br/>шапка файла: заказчик, срок отгрузки]
  PD --> CO[component — позиция<br/>чертёж, материал, заготовка, кол-во, вес]
  CO --> OP[component_operation — работа маршрута<br/>код, порядок seq, план, факт]
  OP --> MK[отметка: done_at/done_by · qty_fact · component_operation_mark · op_record]
  OPD[operation + operation_dept<br/>справочник: работа → отдел] -. по коду .-> OP
  PR --> PT[part — деталь ВК] --> CH[part_sheet → part_order → received_at → part_check / inspected_at → part_issue]
  CO --> OE[otk_entry → otk_attempt / otk_act — журнал ОТК]
  PR --> SUP[project_launch · work_order · assignment · project_member · ndt_* · material_* · project_closed]
```

* **Главная ось** — `component_operation`: всё «производство» — это отметки по работам маршрута. Участок, ведомость,
  отдел, который отмечает, — определяются **кодом работы** (ЛР, ТЛ, П, СБО…), а не отдельной ссылкой:
  `blanks.STATIONS` (код → ведомость участка) и справочник `operation` / `operation_dept` (код → отдел).
* **Цепочка деталей кооперации** (`part` и 1:1-таблицы) идёт параллельно маршруту и сшивается с ним по
  ОТК / ОТК(ВК) / ВК(…) («Контроль пройден» закрывает эти работы — `extra.py`).
* **Журнал ОТК** — своя таблица на позицию (`otk_entry`), заполняется автоматически по работам отдела ОТК и вручную.
* «Состояние» нигде не хранится — вычисляется: `ComponentOperation.state`, `Part.stage`, `Project.status`,
  `summary.Stats` (раздел «Вычисляемые значения» выше).

### 2. Кто что вносит и на что это влияет

| Отдел (роль) | Что вносит | Таблицы | От этого зависит |
|---|---|---|---|
| Технолог / главный технолог | файл изделия (маршрут), конструктор, «Ведомость отправлена», «Итоги по материалам», детали ВК | `product`, `component`, `component_operation`, `project_file`, `part`, `part_sheet`, `material_*` | **всё остальное**: какие работы и на каких участках появятся |
| IT | отдел у каждой работы, права, пользователи, личные закладки | `operation_dept`, `module_access`, `field_access`, `user*` | кто вообще может отметить работу; работа без отдела — «ничья» |
| Снабжение | «Заказано», ожидаемая дата | `part_order` | склад может принять; срок прихода ВК |
| Склад | «Принято» (ВК, ПК, ПЗ) | `part.received_at`, отметки ПК/ПЗ | ОТК может проверять |
| ОТК | входной контроль ВК (пройден / брак), заключения журнала | `part_check`, `part.inspected_at`, `otk_entry`, `otk_attempt`, `otk_act` | мастер может отдать детали; приёмка сборок |
| Мастер заготовки | «Отправить в производство», выдача ВК в бригаду, отметки за рабочих | `project_launch`, `part_issue`, `component_operation` | **без запуска рабочие проект не видят** |
| Рабочие участков | «сделано» (кол-во), номер плавки | `component_operation.qty_fact/done_at/done_by`, `op_record` | готовность, «Можно изготавливать» у следующей работы |
| Руководитель производства | бригада, внутренний срок, комментарий | `assignment`, `work_order`, `order_comment` | слесарь видит заказ; срок для светофора |
| Слесарь, сварка, доп. операции | «Сделано» у СБО, С, СВ, СК… | `component_operation_mark` | готовность сборок, проекта |
| Конструктор, инженер по сварке | NDT, решения по журналу ОТК | `ndt_*`, `otk_entry` | полнота контроля, закрытие замечаний |
| Маркетинг | руководитель проекта в команде, комментарий к заказу | `project_member`, `project_note` | «Мои проекты» РП (будущее) |

Ключевая зависимость: **данные одного отдела открывают работу следующему** (ведомость → заказ → приёмка →
контроль → выдача; запуск → ведомости участков; предыдущая работа маршрута → «Можно изготавливать»). Если звено
не отметили в системе, следующий отдел «не видит» работу, а сводные цифры отстают от реальности.

### 3. Сильные стороны

1. **Один источник правды о маршруте** — состав и маршрут приходят из учётной системы (Excel/PDF) и не набираются
   вручную; повторная загрузка дополняет, ничего не удаляя.
2. **Состояние вычисляется, а не хранится** — нет рассинхрона «статус в одной таблице, отметки в другой».
3. **Каждая отметка — кто и когда** (`done_by`, `*_by_id`, `*_at`) — основа для истории, отчётов и прослеживаемости.
4. **Права — данными, без программиста**: модули (`module_access`), колонки (`field_access`), личные закладки,
   свои колонки IT (`custom_field`). Сервер проверяет права, шаблон только скрывает.
5. **Порядок работ учитывается** (`seq`): «Ждёт: <код>», нельзя отметить деталь, которой ещё нет.
6. **Цепочка кооперации с письмами «одно письмо один раз»** (`notification` UNIQUE) и историей проверок брака.
7. **Журнал ОТК с историей попыток** (`otk_attempt`) и запретом перезаписи заключения.
8. **Блокировка чужой отметки** (22.11.2026) — рабочий не затрёт отметку коллеги.
9. **Просто развернуть и перенести** — один файл БД + папка файлов; время в UTC, показ — Europe/Tallinn.

### 4. Слабые стороны (по коду и данным) и чем их усилить

| № | Слабое место | Почему важно | Как усилить (пункт идей) |
|---|---|---|---|
| W1 | **Затирание значений**: `qty_fact`, `done_by`, `done_at`, `op_record.heat_no`, `work_order.deadline` перезаписываются, прежнее значение теряется | нельзя разобрать спор, восстановить ошибку, показать историю сроков; ISO / EN 1090 требуют прослеживаемости | журнал изменений (11.9 п.1) |
| W2 | **Одна отметка на работу** — несколько рабочих на позиции не различимы | нет вклада по людям, нет основы для распределения | отметки по людям (11.9 п.2, 11.2 п.3) |
| W3 | **Нет плана — только факт**: `component_operation.plan_date` пусто у всех 1270 работ, `work_order.deadline` не задан ни у одного проекта, `part_order.expected` пусто, плановых дат вех нет | нельзя сказать «опаздываем» до того, как опоздали | вехи и плановые даты (11.8 Б), обязательные поля (11.9 п.10) |
| W4 | **Нет мощности**: нет норм времени, людей и станков по подразделениям, смен | «загрузка» = только очередь штук, а не часы против доступных часов | нормы (11.2 п.8), подразделения (11.2 п.4), путь к загрузке — раздел 5 |
| W5 | **Нет «начато»** — только «сделано» (и частично по кол-ву) | не видно, что сейчас в работе на станке; не измерить время цикла | отметка «Начал» (11.10) |
| W6 | **% по числу работ** — 397 из 1270 работ — «С» (мелкие) | процент обманчив для заказчика и руководства | готовность по весу / нормо-часам (11.8 В) |
| W7 | **Даты — строки** (`product.ship_date`, `release_date`, `part_order.expected`, `otk_entry.plan_date`) | сортировка, календарь, светофор требуют разбора, возможны ошибки | даты как даты (11.9 п.3) |
| W8 | **Нет истории состояния** — прошлый % готовности не восстановить | нет графиков динамики, прогноза, «неделю назад было» | ежедневный снимок (11.9 п.4) |
| W9 | **Связь работа → участок и отдел только через код** в тексте маршрутки | опечатка или новый код — работа «ничья» (не видна ни на одном участке) | проверка данных при загрузке (11.9 п.6, п.10) |
| W10 | **Разбор материала из текста при каждом показе** (`parse_material`, `profiles.classify`) | медленнее, разные места могут понять по-разному, ошибки видны поздно | разбирать при загрузке (11.9 п.6) |
| W11 | **Номер плавки — строка у работы**, сертификат не хранится | трассировка «плавка → детали» и пакет документов собираются вручную | справочник плавок и сертификатов EN 10204 3.1 (11.9 п.7) |
| W12 | **Нет причин** простоя, брака, переноса (только текст) | нельзя посчитать, что чаще всего мешает | коды причин (11.10) |
| W13 | **Нет факта отгрузки** — проект «готов», когда всё отмечено | нет даты «отгружено» для заказчика и статистики сроков | веха «отгружено» (11.8 Б) |
| W14 | **SQLite без WAL и `busy_timeout`**, внешние ключи не проверяются (`PRAGMA foreign_keys` выкл.), резервного копирования нет | при одновременной записи нескольких пользователей возможны «database is locked»; «осиротевшие» ссылки; поломка диска = потеря данных | WAL + `busy_timeout` + `foreign_keys=ON` (11.10), ночной бэкап (11.9 п.13), PostgreSQL при росте (11.9 п.12) |
| W15 | **Нет миграций** — новые поля добавляются 1:1-таблицами (`part_sheet`, `part_order`, `part_issue`, `otk_act`, `user_profile`, `product_designer`, `ndt_skip`…) | схема разрастается, запросов больше | Flask-Migrate (11.9 п.11) |
| W16 | **Каскадное удаление** проекта / детали — сразу и навсегда | случайное удаление стирает все отметки | корзина (11.9 п.9) |
| W17 | **Повторные запросы**: `ComponentOperation.required_depts` читает справочник на каждую работу; журнал ОТК пересчитывается при открытии страницы | при сотнях проектов страницы замедлятся | кэш справочника, индексы (11.9 п.14) |
| W18 | **Письма отправляются внутри запроса** | медленный SMTP = долго открывается страница после нажатия | очередь отправки / фоновая задача (11.10) |
| W19 | **Заказчик — текст** (`product.partner`), контактов нет | один заказчик под разными написаниями; отчёт заказчику некуда адресовать | справочник заказчиков (11.9 п.5) |
| W20 | ~~Ревизии не видны~~ — **исправлено 22.11.2026**: изменения записываются (`component_change`) и подсвечиваются | — | — |

### 5. Путь к полной картине загрузки производства

По практике MES (ISA-95, уровень 3: выдача работ, отслеживание, анализ производительности) и планирования по
ограничениям (Drum-Buffer-Rope) картина загрузки строится ступенями. Что есть сейчас и что добавить:

| Ступень | Что видно | Сейчас | Что нужно |
|---|---|---|---|
| 1. Очередь | сколько позиций / штук ждёт каждый участок | **есть** (`blanks.station_totals`: всего, сделано, «можно делать») | — |
| 2. Трудоёмкость | сколько **часов** работы в очереди | нет | нормы времени на работу (из маршрутки или справочника) |
| 3. Мощность | сколько часов участок может дать в неделю | нет | подразделения: люди × смены × станки, отпуска |
| 4. Загрузка | % = часы очереди / доступные часы по неделям | нет | 2 + 3 + плановые даты |
| 5. Узкое место | самый загруженный участок («барабан»), запас перед ним | частично (по штукам) | 4; правило запуска новых проектов по загрузке «барабана» |
| 6. Прогноз сроков | когда проект будет готов при текущей загрузке | нет | 4 + темп по снимкам (W8) |

Для отслеживания конкретного проекта: вехи с плановыми и фактическими датами, готовность по весу (как «заработанные
тонны» в металлоконструкциях: готовые тонны / все тонны), ежедневный снимок, лента событий, список препятствий
(`11_manual` 11.8).

### 6. Источники (внешние, 22.11.2026)

* MES — функции уровня 3 ISA-95 (выдача работ, отслеживание, анализ): [Wikipedia: Manufacturing execution system](https://www.wikipedia.org/wiki/Manufacturing_execution_system), [Infor: What is MES](https://www.infor.com/blog/what-is-a-manufacturing-execution-system-mes).
* Отметки у станка, «ворота» по маршруту, обязательный сбор данных перед переходом: [Cetec ERP: Shop floor MES](https://cetecerp.com/features/shop-floor-mes/), [The Fabricator: software tracks truth on the shop floor](https://www.thefabricator.com/thefabricator/article/shopmanagement/software-tracks-truth-on-the-manufacturing-shop-floor), [MES для металлообработки](https://www.hitechdigital.com/blog/mes-guide-for-architectural-millworkers-metal-fabricators).
* Планирование по ограничению (DBR) в металлообработке: [The Fabricator: scheduling by constraint](https://www.thefabricator.com/thefabricator/article/shopmanagement/scheduling-by-constraint-in-metal-fabrication), [ERP Focus: Drum-Buffer-Rope](https://www.erpfocus.com/drum-buffer-rope-scheduling-manufacturing.html), [Quality Digest: бесконечная мощность в ERP](https://www.qualitydigest.com/node/33226/).
* Прогресс по тоннажу и освоенный объём: [KFUPM: Progress measurement](https://faculty.kfupm.edu.sa/CEM/alkhalil/PDF%20Files_CEM_510/Project%20Control%202%20-%20Progress%20Measurment.pdf), [Procore: Earned value](https://www.procore.com/en-au/library/earned-value-in-construction).
* Трассировка плавок и сертификаты EN 10204 3.1: [projectmaterials: heat number traceability](https://blog.projectmaterials.com/quick-answers/epc/heat-number-traceability-mtc/), [IIW: certificates, traceability](https://open-exam-prep.com/study-guides/iiw-iwi-standard/qa-exam-strategy/certificates-traceability-control).
* SQLite в работе с несколькими пользователями (WAL, `busy_timeout`, когда PostgreSQL): [oneuptime: when SQLite has outgrown](https://oneuptime.com/blog/post/2026-09-08-decide-when-sqlite-outgrown-web-application/view), [WAL mode and live backups](https://botmonster.com/coding/run-sqlite-in-production-with-wal-mode-and-live-backups/).

## Группа «ITP, WPS, Progress report, логистика деталей» (23.11.2026)

Только новые таблицы (`db.create_all`), существующие не менялись.

| Таблица | Назначение | Ключевые поля |
|---|---|---|
| `itp` | ITP заказа (план контроля и испытаний), создаётся ДО маршруток | `number` (уник., «26120»), `title`, `customer`, `cust_kind` (andritz / valmet / generic), `data` (JSON редактора: proj, sections, q, appr, insp, rev), `handed_to` (design / tech), `handed_at/by`, `design_done_at/by`, `closed_at`, `created_by_id` |
| `itp_member` | Команда ITP: `role_key` pm / design / tech / svar, один на роль (уник. `itp_id+role_key`) | `user_id`, `assigned_by_id`, `assigned_at` |
| `itp_link` | Маршрутная карта (часть проекта) привязана к ITP | PK `project_id`, `itp_id`, `linked_by_id`, `linked_at` |
| `itp_mail` | Журнал писем цепочки ITP (уник. `itp_id+kind` — одно письмо один раз) | `kind`, `to_addr`, `subject`, `body`, `status`, `error`, `attempts` |
| `wps_ready` | «Журнал WPS готов» по части проекта — бригада видит сборки | PK `project_id`, `by_id`, `at` |
| `wps_file` | Загруженный журнал WPS (Excel), действует последний | `project_id`, `original_name`, `stored_name` (`instance/uploads/wps`), `columns`, `rows` (JSON) |
| `progress_report` | Поправки Progress report поверх данных из базы | PK `itp_id`, `data` (JSON: setup, items, steps «<проект>|<шаг>», text по языкам, hist) |
| `move_task` | Задание мастера логисту: переместить детали в бригаду | `project_id`, `created_by_id`, `assignee_id` (пусто — любой логист), `target`, `note`, `started_at`, `done_at`, `done_by_id` |
| `move_task_item` | Деталь в задании | `task_id`, `component_id`, `source` (участок последней работы) |

Настройки (`setting`): `mail.tg.<KEY>` — Telegram chat id адресата «Почты уведомлений»; `itp_v1` — метка разового сида.
`user_contact` (уже была) теперь заполняется IT в карточке пользователя: личный e-mail и Telegram.

### Дополнение 23.11.2026 (вечер)
| Таблица | Назначение |
|---|---|
| `itp_empty` | Пустой ITP, созданный при загрузке «ITP нет»: `by_id`, `by_head` (создал руководитель — письмо маркетингу сразу), `at`, `not_needed_at/by` («ITP не нужен») |
| `project_release` | «Чертежи выданы в производство» (технолог): без строки часть проекта не видят мастер и руководитель производства; старые части отмечены разово (`release_v1`) |
| `bom_info` | BOM: `uploaded_by_id`, `sent_at/by` («Отправить в технологический отдел»), `tech_id` (назначенный технолог), `tech_set_by_id` |
| `bom_archive` | BOM в архиве — видит только загрузивший |
| `move_item_taken` | «Бригада забрала сама» по детали задания логисту |
BOM хранится как часть проекта: изделие с кодом «BOM», позиции без работ (`component`), размеры: `blank` (L*B или L=…), толщина — `note` «S=…», тип/стандарт — `mat_note`.

| `itp_auto_task` | Автозадача РП «ITP …: отставание» (Progress report RED): `itp_id`, `task_id` (ws_task) |

### Карточка заказа (23.11.2026, поздно)
| Таблица | Назначение |
|---|---|
| `order_card` | Данные договора заказа: `itp_id` (PK — заказ и его ITP одна запись `itp`), `po`, `contract_no`, `contract_date`, `note` |
| `itp_skip` | «ITP не нужен» у заказа маркетинга (у шаблона заказа — `itp_empty.not_needed_at`) |
| `order_auto_task` | Автозадачи РП из карточки заказа: ключ `fill:<itp>` (заполнить ITP), `dates:<проект>` (поставить плановые даты) → `ws_task` |


### Таблицы 24.11.2026
`stage_done` (project_id, milestone paint|galv, done_on, by_id) · `itp_mode` (itp_id PK, per_product) · `product_itp`
(project_id PK, data JSON ITP изделия) · `ws_risk_order` (risk_id PK, itp_id) · `ws_task_import` (task_id PK, owner_id, uid)
· `ws_task_delegate` (task_id PK, from_task_id, by_id, at). Статус риска `assess` («Оценить»). Подробно — `05` раздел 25.

`itp_version` (id, itp_id, project_id?, data JSON, by_id, at) — история ITP · `project_rename` (old_number, project_id, by_id,
at) · `alembic_version` — версия схемы (миграции, папка `migrations/`). Подробно — `05` раздел 26.

### Таблицы 24.11.2026 (день) — журнал WPS по образцу
`wps_journal` (project_id PK → project; serial, order_no, dwg, title, designer, coordinator, customer, inspector, accepted —
только поправленное вручную / из Excel, пусто = из программы; updated_by_id, updated_at) · `wps_weld` (id, journal_id →
wps_journal.project_id, sort, weld_no, wps_no, thickness, diameter, stamp, heat_no, weld_date, info). Создаются
`db.create_all()` (новые таблицы); удаляются вместе с частью проекта. Колонок у старых таблиц не добавлено.
Данные: Setting `hand_tech_v2` — разовое исправление заказов (`05` раздел 27). Подробно — `05` раздел 27.

### Таблицы 24.11.2026 (вечер)
`bom_shown` (project_id PK → project, by_id, at) — «Показать» BOM технолога. Setting: `bom.see_all.depts`,
`bom.see_all.users` (IT: кто видит все BOM), разовые `bom_tech_v1`, `extra_depts_v1`, `otk_close_v1`. Подробно — `05` раздел 28.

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

## Изменения 25.11.2026

Новые таблицы (создаются `db.create_all()` при запуске, миграция не нужна):

| Таблица | Поля | Назначение |
|---|---|---|
| `order_add` | project_id (PK, FK project), kind (bom / route), requested_at, requested_by_id, reminded_at, decided_at, decided_by_id, decision (add / reject), note | «Добавить в заказ» — изделие не по цепочке ждёт одобрения (`app/order_add.py`) |
| `bom_done` | project_id (PK), by_id, at | BOM «Сделано» — у каждой позиции хотя бы одна работа, BOM стал изделием |
| `otk_skip` | project_id (PK), by_id, at, reason | «Приёмка ОТК не нужна» у изделия (`app/otk_skip.py`) |
| `vt_skip` | project_id (PK), by_id, at, reason | «Контроль сварки (VT) не нужен» у изделия |
| `ship_skip` | itp_id (PK, FK itp), by_id, at | «Упаковка и отгрузка не нужны» у заказа (`shipping.ship_skip_apply`) |
| `auto_rule` | key (PK), on, days, updated_by_id, updated_at | Автоархивирование: общее правило действия (`app/autoarch.py`) |
| `auto_rule_project` | project_id + key (PK), on, days, updated_by_id, updated_at | Своё правило у части проекта |
| `auto_warn` | project_id + key (PK), at | Предупреждение «закроется через 2 дня» дано |
| `auto_closed` | id, project_id, key, at, count, data (JSON: ops, sa, packed) | Журнал автозакрытий (для «авто» и «вернуть») |
| `vk_file` | id, project_id, part_id (пусто — вся ведомость), original_name, stored_name, uploaded_by_id, uploaded_at | PDF технолога к ведомости ВК; файлы `instance/uploads/vk` |

`project_member.role_key` (25.11.2026): добавлено значение `svarc` — координатор сварки изделия (необязательно).

Новые ключи `setting`: `order_add.days` (дни до права главного технолога, сейчас 0), `ops.ignore` (коды «Игнорировать»),
`mod.off.<модуль>` и `mod.ro.<модуль>` (скрыть / только смотреть лично — id пользователей через запятую), `pc_v2` (СК —
100 % ВИК сварки), `tests_close_v1` (испытания закрывает журнал). Ключи `order_auto_task` «ch:…» — задачи цепочки заказа
(`app/chain.py`). Пометки в `component_operation.fact_worker`: «авто: вместе со СБО», «авто: работы до С сделаны»,
«авто: вместе с предыдущей работой», «авто: при «Упаковано»», «авто: не работа (IT — игнорировать)», «закрыто
мастером: <кто>». В `otk_check_attempt.act_no` — «не нужна» (закрыто «Приёмка ОТК не нужна»).

## Таблицы 27.11.2026 — DXF деталей в «Лазерной резке» (`db.create_all`, миграция не нужна)

| Таблица | Поля | Назначение |
|---|---|---|
| `component_dxf` | id, component_id (FK component, unique), filename, cut_len (мм), pierces, bbox_w, bbox_h (мм), svg (текст), error, uploaded_by_id, uploaded_at | DXF позиции и расчёт; файл — `instance/uploads/dxf/<проект>/<позиция>.dxf`; удаляется вместе с позицией |
| `dxf_download` | id, project_id (FK project), user_id, count, at | Кто и когда скачал ZIP «DXF для станка» |

### shape_catalog (27.11.2026) — «Каталог фигур» калькулятора технолога
id · lib (Standard / AirSel / PipeSel / SolidSel / DomeSel) · code (код аналога Asper) · name · category · calc_key
(фигура калькулятора, если есть) · need (нужно APL) · note · sort · updated_by_id · updated_at. Создаётся
`db.create_all()`, заполняется `shape_catalog.seed()` при первом открытии `/calc/catalog`.
