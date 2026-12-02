import io

import pytest
from flask import g
from openpyxl import Workbook

from app import create_app, notifications
from app.extensions import db
from app.models import ROLE_QC, ROLE_STORE, ROLE_SUPPLY, ROLE_TECH, User


def make_xlsx(rows, header_at=4, project="P-1"):
    """Мини-файл в формате «Контроль производства»: шапка отчёта (с «Проект: …»), затем заголовок и строки."""
    wb = Workbook()
    ws = wb.active
    for i in range(header_at - 1):
        ws.append([f"Проект: {project}   Партия: 1.1" if i == 0 and project else f"шапка {i}"])
    ws.append(["Код изд.", "Наименование изд.", "Nr", "Код", "Кол.изд.", "Кол. план"])
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


# строка детали: [чертёж, имя, None, "", кол.изд., кол.план];  операция: ["", "", 1, "СК", 0, 5]
SAMPLE = [
    ["A-1", "деталь ВК", None, "", 3, 0],
    ["", "", 1, "СК", 0, 3],
    ["", "", 2, "OTK(BK) ", 0, 3],    # латинские O, T, K, B и пробел
    ["B-2", "без ВК", None, "", 5, 5],
    ["", "", 1, "С", 0, 5],
    ["C-3", "ВК, план в строке", None, "", 9, 7],
    ["", "", 1, "ОТК(ВК)", 0, 7],
]


@pytest.fixture
def sample_xlsx():
    return make_xlsx(SAMPLE)


@pytest.fixture
def sent(monkeypatch):
    """Подменяет SMTP: письма копятся в списке; sent.fail = True имитирует сбой."""
    box = type("Box", (list,), {"fail": False})()

    def fake(to, subject, body):
        if box.fail:
            raise ConnectionError("smtp down")
        box.append((to, subject, body))

    monkeypatch.setattr(notifications, "_send_smtp", fake)
    return box


AUTO_RELEASE = {"on": True}
AUTO_DISPATCH = {"on": True}


@pytest.fixture
def no_auto_dispatch():
    """Тесты шага мастера «Отправлено на ВК» (02.12.2026) проверяют его сами."""
    AUTO_DISPATCH["on"] = False
    yield
    AUTO_DISPATCH["on"] = True


def _auto_dispatch(session, flush_context, instances=None):
    """Старые тесты писались до шага мастера «Отправлено на ВК»: заказанные детали в них сразу считаются отправленными."""
    from app.models import Part, PartDispatch

    if not AUTO_DISPATCH["on"]:
        return
    with session.no_autoflush:
        for obj in list(session.new) + list(session.dirty):
            if isinstance(obj, Part) and obj.order is not None and obj.dispatch is None:
                obj.dispatch = PartDispatch()


@pytest.fixture
def no_auto_release():
    """Новые тесты (23.11.2026) проверяют кнопку «Чертежи выданы в производство» сами."""
    AUTO_RELEASE["on"] = False
    yield
    AUTO_RELEASE["on"] = True


def _auto_release(session, flush_context, instances=None):
    """Старые тесты писались до кнопки технолога «Чертежи выданы в производство»: новые части проектов в них сразу
    считаются выданными (как прежде — их видят мастер и руководитель производства)."""
    from app.models import Project, ProjectRelease

    if not AUTO_RELEASE["on"]:
        return
    for obj in list(session.new):
        if isinstance(obj, Project) and obj.release is None:
            obj.release = ProjectRelease()


@pytest.fixture
def app(tmp_path):
    app = create_app({"TESTING": True, "SECRET_KEY": "test", "WTF_CSRF_ENABLED": False,
                      "SQLALCHEMY_DATABASE_URI": "sqlite://", "BASE_URL": "http://test",
                      "NOTIFY_SUPPLY": "office-supply@apl.ee",
                      "UPLOAD_FOLDER": str(tmp_path / "uploads")})  # загруженные Excel — во временную папку
    # Тесты держат один app-context открытым, поэтому Flask-Login кэшировал бы первого
    # вошедшего пользователя в g для всех клиентов. В продакшене контекст на каждый запрос свой.

    @app.before_request
    def _reset_cached_user():
        g.pop("_login_user", None)  # ничего не возвращаем, иначе Flask примет это за ответ

    from sqlalchemy import event

    if not event.contains(db.session, "before_flush", _auto_release):
        event.listen(db.session, "before_flush", _auto_release)
    if not event.contains(db.session, "before_flush", _auto_dispatch):
        event.listen(db.session, "before_flush", _auto_dispatch)
    with app.app_context():
        for role, name in ((ROLE_TECH, "tech"), (ROLE_STORE, "store"), (ROLE_QC, "qc"), (ROLE_SUPPLY, "supply")):
            u = User(username=name, role=role, full_name=name)
            u.set_password("password123")
            db.session.add(u)
        db.session.commit()
        yield app


def login(app, name):
    c = app.test_client()
    r = c.post("/login", data={"username": name, "password": "password123"})
    assert r.status_code == 302
    return c


def send_sheet(app, project):
    """Технолог: «Ведомость отправлена в снабжение» по всей части проекта."""
    r = login(app, "tech").post(f"/projects/{project.id}/sheet")
    assert r.status_code == 302
    db.session.expire_all()
    return r


def order_all(app, project, at="2026-11-19T08:00"):
    """Технолог отправляет ведомость, снабженец отмечает «Заказано» на всю часть проекта (шаги перед складом)."""
    send_sheet(app, project)
    r = login(app, "supply").post(f"/projects/{project.id}/order", data={"all": "1", "at": at})
    assert r.status_code == 302
    db.session.expire_all()
    return r

def launch(*projects):
    """Мастер «Отправить в производство»: без этого рабочие участков (и «Лазерная резка») часть проекта не видят."""
    from app.models import ProjectLaunch

    for p in projects:
        if p.launch is None:
            p.launch = ProjectLaunch()
    db.session.commit()


def parts_ready(*projects):
    """Для «Сборки»: проект запущен мастером, у позиций, входящих в сборки, маршрут пройден (кроме «С»)."""
    from app.extra import parent_map
    from app.timeutil import now_utc

    launch(*projects)
    for p in projects:
        for pr in p.products:
            parents = parent_map(pr)
            for comp in pr.components:
                if comp.id in parents:
                    for o in comp.ops:
                        if o.code != "С" and o.state != "d":
                            o.done_at = now_utc()
    db.session.commit()
