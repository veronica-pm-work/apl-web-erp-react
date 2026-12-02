> **apl-web-erp** — ПОЛНАЯ версия WEB ERP (APL Production). Описание — `FULL.md`.
> Начата с кода `apl-web-erp-lite` (метка l1); изменения коллег из lite забираются командой `git pull lite main`.
> База `instance/app.db` и файлы в `instance/uploads/` — **тестовые** данные (макет).
> `.env` с паролями в репозиторий не кладётся — скопировать `.env.example` → `.env` и заполнить.
> Как запустить — `samples/README_перенос.txt` или ниже.

# Приёмка и входной контроль деталей с кооперации

Веб-приложение (Flask + SQLite) для учёта приёмки деталей и входного контроля. Интерфейс на русском, время — Europe/Tallinn.

## Структура

```
app/
  __init__.py        фабрика приложения, логирование, обработчики ошибок
  config.py          настройки из .env
  extensions.py      db, login_manager, csrf
  models.py          User, Project, Part, Notification (журнал писем), ImportDraft
  auth.py            вход/выход, декоратор roles_required (проверка ролей на сервере)
  excel_import.py    разбор «Контроль производства» (поиск колонок, операции ОТК)
  notifications.py   тексты писем, SMTP (SSL), журнал, «одно письмо один раз», повтор
  views.py           страницы и действия
  timeutil.py        UTC в БД ↔ Europe/Tallinn в интерфейсе
  templates/         Jinja2 + Bootstrap 5
seed.py              создание трёх стартовых пользователей
wsgi.py              точка входа для production-сервера
tests/               pytest: разбор Excel и весь рабочий процесс (SMTP подменяется)
```

## Установка и запуск

Нужен Python 3.11+.

```bash
python -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env              # Windows: copy .env.example .env
# отредактируйте .env: SECRET_KEY, BASE_URL, SMTP_PASSWORD, логины пользователей

python seed.py                    # создаёт технолога, кладовщика и ОТК
                                  # (пароль, не заданный в .env, будет запрошен)

# разработка
flask --app wsgi run --debug
# рабочий запуск
waitress-serve --listen=0.0.0.0:8000 wsgi:app
```

Откройте `http://localhost:5000` (или `:8000`). Таблицы БД создаются автоматически в `instance/app.db`, лог — в `instance/app.log`.

`python seed.py --reset` — сбросить пароли уже существующих пользователей.

Тесты: `python -m pytest`.

## Заметки по эксплуатации

* `BASE_URL` — адрес, по которому сотрудники открывают приложение; он попадает в ссылки из писем.
* При работе по HTTPS (рекомендуется, например через nginx/Caddy) поставьте `SESSION_COOKIE_SECURE=1`.
* Bootstrap подключается с CDN; для сети без интернета скачайте файлы и положите в `app/static/`.
* Резервная копия — копия файла `instance/app.db`.
