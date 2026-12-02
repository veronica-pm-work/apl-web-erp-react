"""Стартовая страница и закладки по каркасу APL Production: меню по роли, права на сервере."""
from app.extensions import db
from app.models import ROLE_IT, ROLE_PM, Part, Project, User
from tests.conftest import SAMPLE, login, make_xlsx, order_all
from tests.test_workflow import upload


def add_user(name, role):
    u = User(username=name, role=role, full_name=name)
    u.set_password("password123")
    db.session.add(u)
    db.session.commit()


def test_login_lands_on_start_page_and_menu_by_role(app, sent):
    add_user("pm", ROLE_PM)
    add_user("it", ROLE_IT)
    c = app.test_client()
    r = c.post("/login", data={"username": "tech", "password": "password123"})
    assert r.headers["Location"] == "/home"
    page = c.get("/").data.decode()
    assert "Сводная по изделиям" in page and ">Перечень деталей ВК<" in page
    assert ">Загрузка проекта TRL<" in page and "Запуск в производство" not in page
    assert ">Открыть</button>" in page  # полоса «Проект / Открыть»: быстрый переход к части проекта
    assert c.get("/go").headers["Location"] == "/"  # «Все незавершённые» -> «Сводная по изделиям»
    assert "Войти как" not in page

    # кладовщик и ОТК попадают на свою первую закладку, как в каркасе
    assert login(app, "store").get("/").headers["Location"] == "/acc"
    assert login(app, "qc").get("/").headers["Location"] == "/qc"
    # руководитель проекта (решение владельца): сводная, архив проектов, журнал ОТК, сводка по ВК — без операций
    pm = login(app, "pm").get("/", follow_redirects=True).data.decode()
    # 25.11.2026: у РП вместо «Сводной» и «Перечня деталей ВК» — «Общая картина изделий»
    assert ">Общая картина изделий<" in pm and ">Сводная по изделиям<" not in pm and ">Перечень деталей ВК<" not in pm
    assert ">Журнал предъявления<" not in pm and ">Архив заказов<" not in pm  # 25.11.2026: в заказе, не в меню
    assert not any(t in pm for t in ("Лазерная резка", "Изделия в работе", "Загрузка проекта TRL", "Приёмка ВК по количеству"))
    # IT попадает в раздел «Администрирование», как в каркасе
    assert login(app, "it").get("/").headers["Location"] == "/admin/goods"  # первый пункт меню IT (порядок 22.11.2026)


def test_all_pages_in_apl_layout(app, sent):
    """Все страницы — в оформлении каркаса: левое меню, без Bootstrap."""
    tech = login(app, "tech")
    r = tech.post("/import", data={"file": (make_xlsx(SAMPLE), "t.xlsx")}, content_type="multipart/form-data")
    preview = r.headers["Location"]
    upload(tech)
    pid = Project.query.one().id
    for url in ("/", "/coop", "/projects", f"/projects/{pid}", "/import", preview, "/no-such-page"):
        html = tech.get(url).data.decode()
        assert 'class="side"' in html and "apl.css" in html and "bootstrap" not in html, url
    assert 'class="it on" href="/projects"' in tech.get(f"/projects/{pid}").data.decode()  # подсветка раздела
    login_page = app.test_client().get("/login").data.decode()
    assert "apl.css" in login_page and "bootstrap" not in login_page


def test_coop_screens_rights_on_server(app, sent):
    store, qc, tech = login(app, "store"), login(app, "qc"), login(app, "tech")
    assert tech.get("/coop").status_code == 200
    assert store.get("/coop").status_code == 403 and qc.get("/coop").status_code == 403
    assert store.get("/acc").status_code == 200 and qc.get("/acc").status_code == 403
    assert qc.get("/qc").status_code == 200 and store.get("/qc").status_code == 403


def test_receive_and_inspect_from_coop_return_to_screen(app, sent):
    tech, store = login(app, "tech"), login(app, "store")
    upload(tech)
    p = Project.query.one()
    a = p.parts[0].id
    assert "Принято</button>" not in store.get("/acc").data.decode()   # ещё не заказано снабжением
    order_all(app, p)
    page = store.get("/acc").data.decode()
    assert "Принято</button>" in page
    r = store.post(f"/projects/{p.id}/receive", data={"part_ids": a, "at": "2026-11-19T09:00", "next": "/acc?f=recv"})
    assert r.headers["Location"] == "/acc?f=recv"
    assert db.session.get(Part, a).received_at is not None
    # внешний адрес в next не принимается — уходим на страницу проекта
    r = tech.post(f"/projects/{p.id}/inspect", data={"no_protocol": "1", "part_ids": a, "at": "2026-11-19T10:00", "next": "//evil.example"})
    assert r.headers["Location"] == f"/projects/{p.id}"
    assert db.session.get(Part, a).inspected_at is not None
    # сводная считает по данным из БД
    assert "1 из 2" in tech.get("/").data.decode()
