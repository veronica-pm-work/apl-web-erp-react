# apl-web-erp — полная версия
Своё веб-приложение для производства (WEB ERP). Полная версия: Вероника + избранные.
Урезанная версия для коллеги — `apl-web-erp-lite`.

## Модули
| Модуль | Что | Состояние |
|---|---|---|
| `incoming_control` | Приёмка и входной контроль деталей с внешней кооперации | сейчас лежит в `C:\AI\APL\incoming_control`, перенести сюда |

## Стек (из ТЗ)
Python 3.11+, Flask, Flask-Login, SQLAlchemy, SQLite, openpyxl, smtplib (SSL), Jinja2 + Bootstrap, `.env`.
Интерфейс на русском, часовой пояс Europe/Tallinn.

## Устройство «полная ↔ урезанная»
Ядро (база, вход, общие страницы) одинаковое; дополнительные модули — отдельные Flask blueprints в своих подпапках.
«Перенеси X в урезанную» = перенести подпапку модуля в `apl-web-erp-lite`.

## Онлайн
Хостинг из GitHub (кандидат — PythonAnywhere). Реальные данные APL — только с разрешения компании.

## Как работаем
Claude загружает изменения на GitHub → Вероника забирает: `cd /d D:\AI\GitHub\veronica-work\APL\apl-web-erp` → `git pull`.
Подробно — `veronica-personal/skills/README.md`.
