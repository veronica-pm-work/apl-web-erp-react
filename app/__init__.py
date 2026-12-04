"""Фабрика приложения Flask."""
import logging
import os
from logging.handlers import RotatingFileHandler

import click
from flask import Flask, render_template

from . import timeutil
from .config import Config
from .extensions import csrf, db, login_manager, migrate
from .models import ROLE_LABELS


def _migrate_db(app) -> None:
    """Схема базы (24.11.2026): таблицы создаёт db.create_all(), новые КОЛОНКИ в существующих таблицах — миграции
    Alembic (папка migrations/). База без отметки версии (создана create_all или до миграций) отмечается базовой
    версией, затем применяются более новые миграции. Ошибка миграции — в журнал, приложение не падает."""
    from flask_migrate import stamp, upgrade
    from sqlalchemy import inspect

    if not os.path.isdir(app.extensions["migrate"].directory):
        return
    try:
        if "alembic_version" not in inspect(db.engine).get_table_names():
            stamp(revision="base0001")  # текущая схема = базовая версия
        upgrade()
    except Exception:  # noqa: BLE001
        app.logger.exception("Миграция базы не выполнена")


def create_app(overrides: dict | None = None) -> Flask:
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object(Config)
    if overrides:
        app.config.update(overrides)

    if not app.config["SECRET_KEY"] or app.config["SECRET_KEY"] == "change-me":
        raise RuntimeError("Задайте SECRET_KEY в файле .env (см. .env.example).")

    os.makedirs(app.instance_path, exist_ok=True)
    _setup_logging(app)

    db.init_app(app)
    from .extra import install_fitting_rule

    install_fitting_rule()  # С закрывается сама, когда остальные работы позиции сделаны (24.11.2026)
    migrate.init_app(app, db, directory=os.path.join(os.path.dirname(os.path.dirname(__file__)), "migrations"),
                     render_as_batch=True)  # batch — для SQLite (ALTER TABLE через копию таблицы)
    login_manager.init_app(app)
    csrf.init_app(app)

    from . import admin, analytics, auth, blanks, bom, calc, charts, order, workspace, extra, itp, loadplan, logist, materials, ndt, otk, planning, production, progress, shipping, stall, views, wps

    app.register_blueprint(auth.bp)
    app.register_blueprint(views.bp)
    app.register_blueprint(admin.bp)  # раздел «Администрирование» для отдела IT
    app.register_blueprint(production.bp)  # «Заказы в работе» и «Сборка»
    app.register_blueprint(otk.bp)  # «Журнал предъявления» ОТК (QSP 08.02.F4)
    app.register_blueprint(calc.bp)  # «Калькулятор технолога»: развёртки (27.11.2026)
    app.register_blueprint(blanks.bp)  # заготовительный участок: запуск в производство, ведомости участков
    app.register_blueprint(ndt.bp)  # NDT — карта неразрушающего контроля
    app.register_blueprint(extra.bp)  # «Дополнительные операции» (работы без своей ведомости)
    app.register_blueprint(materials.bp)  # «Итоги по материалам» к части проекта
    app.register_blueprint(stall.bp)  # «Зависшие»: шаги цепочки, которые никто не сделал (04.12.2026)
    app.register_blueprint(planning.bp)  # «Плановые даты» этапов (руководитель проекта, маркетинг)
    app.register_blueprint(loadplan.bp)  # «Нормы и загрузка» (координатор производства, маркетинг)
    app.register_blueprint(shipping.bp)  # «Отгрузка» (склад, мастер)
    app.register_blueprint(analytics.bp)  # «Аналитика» (по умолчанию — IT)
    app.register_blueprint(charts.bp)  # «Диаграммы» (руководитель проекта)
    app.register_blueprint(workspace.bp)  # «Рабочее пространство» (руководитель проекта)
    app.register_blueprint(itp.bp)  # ITP — план контроля и испытаний, цепочка «чертежи → маршрутка» (23.11.2026)
    app.register_blueprint(progress.bp)  # Progress report заказчику (по ITP)
    app.register_blueprint(wps.bp)  # WPS — журнал сварочных технологий к маршрутке
    app.register_blueprint(order.bp)  # карточка заказа (изделия заказа, ITP, Progress report)
    app.register_blueprint(bom.bp)  # BOM — список деталей без работ (конструктор / РП → технолог)
    app.register_blueprint(logist.bp)  # «Логистика деталей» (задания мастера логисту)
    from . import pc

    app.register_blueprint(pc.bp)  # «Производственный контроль и самоконтроль» (24.11.2026)
    from . import heat_insp

    app.register_blueprint(heat_insp.bp)  # «Плавки» — инспектор качества (24.11.2026)
    from . import pboard

    app.register_blueprint(pboard.bp)  # «Общая картина изделий» — руководитель проекта (25.11.2026)
    from . import order_add

    app.register_blueprint(order_add.bp)  # «Добавить в заказ» — одобрение изделий не по цепочке (25.11.2026)
    from . import otk_skip

    app.register_blueprint(otk_skip.bp)  # «Приёмка ОТК не нужна» у изделия (25.11.2026)
    from . import substitute

    from . import correct
    app.register_blueprint(correct.bp)  # запросы на исправление и брак в ведомостях (04.12.2026)
    app.register_blueprint(substitute.bp)  # «Замещение» на время отсутствия (IT, 04.12.2026)
    app.context_processor(substitute.banner_context)  # полоса «Вы замещаете …» у заместителя

    # Фильтры и данные для шаблонов
    app.jinja_env.filters["dt"] = timeutil.fmt
    app.jinja_env.filters["qty"] = lambda v: f"{v:g}"
    from .materials import amount

    app.jinja_env.filters["amt"] = amount  # количество материала: 1 186,7 кг
    app.jinja_env.globals["ROLE_LABELS"] = ROLE_LABELS
    from .order import order_base, order_link

    app.jinja_env.globals.update(order_base=order_base, order_link=order_link)
    app.jinja_env.globals.update(corr_level=correct.level, corr_open=correct.open_for)
    from .fields import can_edit, can_view, display, field_mode
    from .menu import menu_context

    app.context_processor(menu_context)  # меню APL Production по роли (templates/layout.html)
    # шаблоны модулей: права текущего пользователя на колонки — в шаблонах страниц
    app.jinja_env.globals.update(field_mode=field_mode, can_edit=can_edit, can_view=can_view, field_display=display)

    for code, text in ((403, "У вас нет права на это действие. Если оно нужно вам по работе — скажите руководителю или в IT: доступ открывается в «Права доступа» (меню — раздел IT). Вернитесь назад или на стартовую страницу."), (404, "Страница не найдена."),
                       (413, f"Файлы слишком большие за один раз (максимум {app.config['MAX_CONTENT_LENGTH'] // (1024 * 1024)} МБ) "
                             "— загрузите по частям.")):
        app.register_error_handler(
            code, lambda e, code=code, text=text: (render_template("error.html", code=code, text=text), code)
        )

    with app.app_context():
        db.create_all()  # таблицы создаются при первом запуске
        if not app.config.get("TESTING"):
            _migrate_db(app)  # миграции: новые колонки существующих таблиц (база создана create_all — отметка head)
        from .catalog import seed_defaults
        from .fields import seed_field_access

        seed_defaults()  # отделы и права по умолчанию — только если таблицы пустые
        seed_field_access()  # права на колонки модулей (шаблоны) — встроенные колонки, один раз
        from .catalog import seed_charts_pm, seed_risk_pm, seed_ws_pm, seed_lead_no_load, seed_load_it, seed_load_v2, seed_org, seed_org_v2

        seed_org()  # структура отделов: начальники и подгруппы (один раз, после прав — копирует права мастера)
        seed_org_v2()  # роли в отделе (сколько угодно, «Руководитель» — одна из них), названия по списку владельца
        seed_load_it()  # IT — замена координатора в «Нормах и загрузке»
        seed_load_v2()  # нормы своего участка — руководителям заготовительного участка и сварочного отдела
        seed_lead_no_load()  # руководителю производства «Нормы и загрузка» пока не показываются
        seed_charts_pm()  # «Диаграммы» — руководителю проекта
        seed_ws_pm()  # «Рабочее пространство» — руководителю проекта
        seed_risk_pm()  # «Риски» — руководителю проекта
        from .catalog import seed_itp_v1

        seed_itp_v1()  # руководитель конструкторского отдела, подгруппа «Логистика деталей»
        from .catalog import seed_release_v1

        seed_release_v1()  # старые части проектов — «чертежи выданы в производство»
        from .catalog import seed_itp_brigade_v2

        seed_itp_brigade_v2()  # бригады назначает только руководитель производства
        from .catalog import seed_itp_qc_v1

        seed_itp_qc_v1()  # ОТК — модуль «Заказы» (пункты ITP)
        from .catalog import seed_dept_kanban_v1

        seed_dept_kanban_v1()  # «Канбан отдела» руководителям отделов, снабжению, мастеру, руководителю производства
        from .catalog import seed_svar_to_products_v1

        seed_svar_to_products_v1()  # прежние «сварщики на заказ» → на изделия
        from .catalog import seed_hand_tech_v1

        seed_hand_tech_v1()  # заказы с изделиями технолога без «Чертежи переданы…» — в технологический отдел
        from .catalog import seed_bom_tech_v1

        seed_bom_tech_v1()  # технологи загружают BOM («Показать»)
        from .catalog import seed_extra_depts_v1

        seed_extra_depts_v1()  # «Доп. операции» — руководителю производства и снабжению
        from .catalog import seed_otk_close_v1

        seed_otk_close_v1()  # пройденные позиции журнала ОТК — работы ОТК выполнены
        from .coop import seed_coop_lots_v1

        try:
            seed_coop_lots_v1()  # детали ВК партиями: старые отметки -> партии на всё количество (24.11.2026)
        except Exception:  # noqa: BLE001 — например, миграция vk0002 не применилась: приложение не падает
            db.session.rollback()
            app.logger.exception("Перенос старых отметок деталей ВК в партии не выполнен")
        from .qsp_migrate import migrate_qsp_v1, seed_op_config_v1, seed_plan_duty_v1

        try:
            if not app.config.get("SKIP_QSP_MIGRATE"):  # отчёт о переносе на копии базы — без автозапуска
                seed_op_config_v1()  # журнал QSP и «выполняет подрядчик» — начальные галочки кодов работ (24.11.2026)
                migrate_qsp_v1()  # журнал QSP: строки -> предъявления с проверками по видам контроля
                if not app.config.get("TESTING"):
                    seed_plan_duty_v1()  # «может ставить плановые даты» — тем, у кого было право по отделу
            from .pc import seed_pc_v1, seed_pc_v2

            seed_pc_v1()  # производственный контроль: контрольные точки по умолчанию и категории несоответствий
            seed_pc_v2()  # СК — 100% визуальный контроль сварки сварочным контролёром (24.11.2026)
            from .qsp_migrate import seed_tests_close_v1

            seed_tests_close_v1()  # ИГ, ИП, ИС закрываются «Принято» ОТК (25.11.2026)
        except Exception:  # noqa: BLE001
            db.session.rollback()
            app.logger.exception("Перенос журнала QSP в проверки по видам не выполнен")

    @app.cli.command("import-operations")
    @click.argument("path", type=click.Path(exists=True, dir_okay=False))
    def import_operations(path):
        """Загрузить справочник работ (группа 03) из xlsx «Услуги и работы»."""
        from .catalog import import_catalog, parse_catalog

        with open(path, "rb") as f:
            st = import_catalog(parse_catalog(f))
        click.echo(f"Операций в файле: {st['total']}, новых: {st['added']}, обновлено: {st['updated']}, "
                   f"помечено неактивными: {st['deactivated']}")

    @app.cli.command("send-reminders")
    def send_reminders_cmd():
        """Напоминания: журнал ОТК (2 дня — ОТК повторно, 4 дня — руководителю проекта); нет плановых дат этапов —
        руководителю проекта и маркетингу (раз в неделю на проект)."""
        from .notifications import otk_reminders

        from .planning import plan_reminders

        from .shipping import photo_reminders

        from .workspace import task_reminders

        from .itp import wps_reminders

        from .itp import empty_reminders

        res = otk_reminders() + plan_reminders() + photo_reminders() + wps_reminders() + empty_reminders()
        from .progress import progress_tasks

        progress_tasks()
        from .progress import order_tasks

        order_tasks()
        from .itp import auto_close_orders, pm_reminders, release_reminders, svar_reminders

        res += svar_reminders() + pm_reminders() + release_reminders()
        from .stall import run as stall_run

        res += stall_run()  # «сторож шагов»: ответственный → его руководитель → руководитель производства и РП
        auto_close_orders()
        task_reminders()
        from .autoarch import tick as autoarch_tick

        n_aa = autoarch_tick()  # автоархивирование запущенных проектов (25.11.2026)
        substitute.tick()  # замещения: начать наступившие, закончить истёкшие (04.12.2026)
        click.echo(f"Писем: {len(res)} (отправлено: {sum(1 for n in res if n.status == 'sent')}); "
                   f"автоархивирование: закрыто действий {n_aa}")

    @app.cli.command("backup")
    @click.option("--files", is_flag=True, help="ещё и архив загруженных файлов (instance/uploads)")
    def backup_cmd(files):
        """Резервная копия базы в instance/backups (для Планировщика заданий Windows, раз в сутки)."""
        from .backup import make_backup

        click.echo("Сделано: " + ", ".join(make_backup(with_files=files, auto=True)))

    @app.before_request
    def _otk_reminders():
        """Раз в час при обычной работе — напоминания журнала ОТК (в тестах — нет)."""
        import time

        from flask import g
        from flask import request as rq

        g.t0, g.q_n, g.q_t, g.hook_t = time.perf_counter(), 0, 0.0, 0.0
        if app.config.get("TESTING") or rq.endpoint in (None, "static"):
            return
        _stack_watch(app)  # запрос дольше 15 с — в instance/slow_stack.log попадает, где именно он застрял
        from .notifications import run_otk_reminders_if_due

        t = time.perf_counter()
        run_otk_reminders_if_due()
        from .backup import run_backup_if_due

        run_backup_if_due()  # автоматическая копия базы раз в сутки
        g.hook_t = time.perf_counter() - t

    @app.after_request
    def _slow_requests(resp):
        """Медленный запрос (дольше 1,5 с) — строка в instance/app.log: страница, время, сколько ушло на базу и на
        напоминания / копию базы при заходе (05.12.2026: «система висит» — чтобы видеть, на чём именно)."""
        import time

        from flask import g
        from flask import request as rq

        _stack_unwatch()
        t0 = getattr(g, "t0", None)
        if t0 is not None and not app.config.get("TESTING") and rq.endpoint not in (None, "static"):
            dt = time.perf_counter() - t0
            if dt > 1.5:
                _slow_logger(app).warning(
                    "Медленный запрос: %s %s — %.1f с (база: %.1f с, %d запросов; напоминания/копия при заходе: %.1f с)",
                    rq.method, rq.full_path.rstrip("?"), dt, g.q_t, g.q_n, g.hook_t)
        return resp

    from sqlalchemy import event as _sa_event
    from sqlalchemy.engine import Engine as _Engine

    if not getattr(_Engine, "_apl_q_hooked", False):  # слушатели ставятся один раз, сколько бы приложений ни создавалось
        _Engine._apl_q_hooked = True
        @_sa_event.listens_for(_Engine, "before_cursor_execute")
        def _q_start(conn, cursor, statement, parameters, context, executemany):
            context._apl_t = __import__("time").perf_counter()

        @_sa_event.listens_for(_Engine, "after_cursor_execute")
        def _q_end(conn, cursor, statement, parameters, context, executemany):
            from flask import g, has_request_context

            if has_request_context() and hasattr(g, "q_n"):
                g.q_n += 1
                g.q_t += __import__("time").perf_counter() - getattr(context, "_apl_t", __import__("time").perf_counter())

    @app.cli.command("import-goods")
    @click.argument("path", type=click.Path(exists=True, dir_okay=False))
    def import_goods_cmd(path):
        """Загрузить справочник товаров из xlsx «Кодировка товаров» (учётная система)."""
        from .materials import import_goods, parse_goods

        with open(path, "rb") as f:
            st = import_goods(parse_goods(f))
        click.echo(f"Товаров в файле: {st['total']}, новых: {st['added']}, обновлено: {st['updated']}, "
                   f"помечено неактивными: {st['deactivated']}")

    return app


_STACK_FH = None


def _stack_watch(app: Flask) -> None:
    """Сторожевой таймер: если запрос не закончился за 15 с, стеки потоков пишутся в instance/slow_stack.log
    (повторно каждые 15 с, пока запрос идёт). Один таймер на процесс — берётся последний начатый запрос."""
    global _STACK_FH
    try:
        import faulthandler

        if _STACK_FH is None:
            _STACK_FH = open(os.path.join(app.instance_path, "slow_stack.log"), "a", encoding="utf-8")
        faulthandler.dump_traceback_later(15, repeat=True, file=_STACK_FH)
    except Exception:  # noqa: BLE001 — журнал вспомогательный, запрос он ломать не должен
        pass


def _stack_unwatch() -> None:
    try:
        import faulthandler

        faulthandler.cancel_dump_traceback_later()
    except Exception:  # noqa: BLE001
        pass


def _slow_logger(app: Flask) -> logging.Logger:
    """Свой журнал медленных запросов — instance/slow.log (общий app.log после запуска миграций остаётся пустым:
    Alembic пересоздаёт настройки журнала)."""
    lg = logging.getLogger("apl.slow")
    if not lg.handlers:
        h = RotatingFileHandler(os.path.join(app.instance_path, "slow.log"), maxBytes=500_000, backupCount=2, encoding="utf-8")
        h.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
        lg.addHandler(h)
        lg.setLevel(logging.INFO)
        lg.propagate = False
    return lg


def _setup_logging(app: Flask) -> None:
    if app.testing:
        return
    handler = RotatingFileHandler(
        os.path.join(app.instance_path, "app.log"), maxBytes=1_000_000, backupCount=5, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    handler.setLevel(logging.INFO)
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
