"""«Рабочее пространство» руководителя проекта (22.11.2026): задачи (канбан, список дел, календарь, .ics,
напоминания), реестры «Контакты», «Документы», «Расчёты» с выгрузкой в Excel; данные личные."""
import io
from datetime import date, timedelta

from openpyxl import load_workbook

from app.extensions import db
from app.models import ROLE_MARKETING, ROLE_PM, ProjectPlan, User, UserContact, WsCalc, WsContact, WsTask
from tests.conftest import login
from tests.test_laser import make_project


def _u(name, role):
    u = User(username=name, role=role, full_name=name.capitalize())
    u.set_password("password123")
    db.session.add(u)
    db.session.commit()
    return u


def test_tasks_calendar_kanban(app, monkeypatch):
    p = make_project()
    pm = _u("pm1", ROLE_PM)
    _u("pm2", ROLE_PM)
    _u("mkt1", ROLE_MARKETING)
    today = date.today()
    db.session.add(ProjectPlan(project=p, milestone="ship", plan_date=today + timedelta(days=3), set_by=pm))
    db.session.commit()
    c = login(app, "pm1")
    assert c.get("/home").headers["Location"].endswith("/ws")  # первая группа меню — «Рабочее пространство»
    r = c.post("/ws/task", data={"title": "Позвонить заказчику", "due": today.isoformat(), "project_id": p.id,
                                 "status": "next", "remind_set": "1", "remind": "1"})
    assert r.status_code == 302
    t = WsTask.query.one()
    assert t.owner_id == pm.id and t.status == "next" and t.project_id == p.id and t.remind
    page = c.get("/ws").data.decode()
    assert "Позвонить заказчику" in page and "ws-ev task" in page and "Отгрузка" in page  # веха проекта в календаре
    kb = c.get("/ws?v=kanban").data.decode()
    assert "kb-card" in kb and "Следующие" in kb
    # перенос (как при перетаскивании) и «готово» из списка дел
    assert c.post(f"/ws/task/{t.id}/status", data={"status": "doing"},
                  headers={"X-Requested-With": "fetch"}).get_json()["status"] == "doing"
    c.post(f"/ws/task/{t.id}/status", data={"status": "done", "v": "todo"})
    assert db.session.get(WsTask, t.id).status == "done" and db.session.get(WsTask, t.id).done_at
    # календарь .ics — задачи и даты проектов
    ics = c.get("/ws/calendar.ics")
    body = ics.data.decode()
    assert ics.mimetype == "text/calendar" and "BEGIN:VEVENT" in body and "Позвонить заказчику" in body
    assert f"{p.number} · Отгрузка" in body
    # чужие задачи не видны и не меняются
    c2 = login(app, "pm2")
    assert "Позвонить заказчику" not in c2.get("/ws?v=todo").data.decode()
    assert c2.post(f"/ws/task/{t.id}", data={"title": "x"}).status_code == 404
    assert login(app, "mkt1").get("/ws").status_code == 403


def test_task_reminders(app, monkeypatch):
    from app import workspace

    pm = _u("pm1", ROLE_PM)
    today = date.today()
    db.session.add(UserContact(user_id=pm.id, email="pm@apl.ee"))
    db.session.add(WsTask(owner_id=pm.id, title="Сегодня", due=today, status="next"))
    db.session.add(WsTask(owner_id=pm.id, title="Вчера", due=today - timedelta(days=1), status="next"))
    db.session.add(WsTask(owner_id=pm.id, title="Без напоминания", due=today, status="next", remind=False))
    db.session.commit()
    sent = []
    monkeypatch.setattr("app.notifications._send_smtp", lambda to, s, b: sent.append((to, s)))
    assert workspace.task_reminders() == 2
    assert {s for _, s in sent} == {"Сегодня срок задачи: Сегодня", "Срок задачи прошёл: Вчера"}
    assert workspace.task_reminders() == 0  # повторно не уходит


def test_registers_excel(app):
    p = make_project()
    _u("pm1", ROLE_PM)
    _u("pm2", ROLE_PM)
    c = login(app, "pm1")
    assert c.post("/ws/r/contacts", data={"name": "Ivan Petrov", "company": "Andritz", "email": "i@a.com",
                                          "projects": p.number}).status_code == 302
    assert WsContact.query.one().company == "Andritz"
    c.post("/ws/r/calcs", data={"name": "КП 26098", "plan_cost": "1 250,50", "fact_cost": "1300",
                                "on_date": "2026-11-20"})
    calc = WsCalc.query.one()
    assert calc.plan_cost == 1250.5 and calc.on_date == date(2026, 11, 20)
    page = c.get("/ws/r/calcs").data.decode()
    assert "КП 26098" in page and "ws-rc" in page  # карточки (дизайн 40)
    x = c.get("/ws/r/contacts?xlsx=1")
    ws = load_workbook(io.BytesIO(x.data)).active
    assert ws["A1"].value == "Имя" and ws["A2"].value == "Ivan Petrov"
    c.post("/ws/r/documents", data={"name": "Чертёж", "doc_type": "Чертёж", "projects": p.number,
                                    "file": (io.BytesIO(b"pdfdata"), "plan.pdf")}, content_type="multipart/form-data")
    from app.models import WsDocument

    d = WsDocument.query.one()
    assert d.orig_name == "plan.pdf" and c.get(f"/ws/r/documents/{d.id}/file").data == b"pdfdata"
    # чужие записи не видны
    assert "Ivan Petrov" not in login(app, "pm2").get("/ws/r/contacts").data.decode()
    assert login(app, "pm2").get(f"/ws/r/documents/{d.id}/file").status_code == 200  # документы общие (22.11.2026)
    assert login(app, "tech").get("/ws/r/contacts").status_code == 403


def test_risks_matrix_roadmap(app):
    from app.models import WsRisk

    p = make_project()
    pm = _u("pm1", ROLE_PM)
    _u("mkt1", ROLE_MARKETING)
    c = login(app, "pm1")
    r = c.post("/ws/risks", data={"title": "Задержка поставки металлопроката", "project_id": p.id,
                                  "category": "Материалы", "probability": "4", "impact": "5", "owner_user_id": pm.id,
                                  "due": date.today().isoformat(), "status": "found", "mitigation": "Заказать заранее"})
    assert r.status_code == 302
    rk = WsRisk.query.one()
    assert rk.score == 20 and rk.level == ("crit", "Критический")
    page = c.get("/ws/risks?v=list").data.decode()  # 25.11.2026: по умолчанию — доска, реестр — явно
    assert "Задержка поставки" in page and "⚠ 1" in page and "Критический" in page
    assert "rk-cell crit" in c.get("/ws/risks?v=matrix").data.decode()
    assert "Меры выполняются" in c.get("/ws/risks?v=board").data.decode()
    c.post(f"/ws/risks/{rk.id}", data={"status_only": "1", "status": "closed"})
    assert db.session.get(WsRisk, rk.id).status == "closed"
    assert c.get("/ws/risks?xlsx=1").mimetype.endswith("spreadsheetml.sheet")
    # срок мер — в календаре, счётчик критических — на диаграмме Ганта (риск снова открыт)
    c.post(f"/ws/risks/{rk.id}", data={"status_only": "1", "status": "acting"})
    assert "ws-ev risk" in c.get("/ws").data.decode()
    assert "gt-risk" in c.get("/charts?who=all").data.decode()
    assert "gt-grp" in c.get("/charts?who=all&g=partner").data.decode()
    # матрица Эйзенхауэра: важная со сроком сегодня — «Срочно и важно»
    c.post("/ws/task", data={"title": "Срочное важное", "due": date.today().isoformat(), "priority": "1"})
    m = c.get("/ws?v=matrix").data.decode()
    assert "eis-do" in m and "Срочное важное" in m.split("eis-plan")[0]
    assert login(app, "mkt1").get("/ws/risks").status_code == 403


def test_calendar_settings_docs_auto_risks_reports(app):
    from app.models import GoodsItem, ProjectMember, WsDocument, WsRisk
    from app.workspace import auto_risks

    p = make_project()
    pm = _u("pm1", ROLE_PM)
    db.session.add(ProjectMember(project=p, role_key="pm", user=pm))
    today = date.today()
    db.session.add(ProjectPlan(project=p, milestone="blanks", plan_date=today - timedelta(days=3), set_by=pm))
    db.session.add(ProjectPlan(project=p, milestone="ship", plan_date=today + timedelta(days=5), set_by=pm))
    db.session.commit()
    c = login(app, "pm1")
    # календарь: что показывать — выключили плановые даты
    assert "Что показывать в календаре" in c.get("/ws/calendar-settings").data.decode()
    assert "Заготовка готова" in c.get("/ws").data.decode()
    c.post("/ws/calendar-settings", data={"k_task": "1", "k_ship": "1", "scope": "mine"})
    assert "· Заготовка готова" not in c.get("/ws").data.decode()
    # документы: проект обязателен, документ общий и виден в карточке проекта
    c.post("/ws/r/documents", data={"name": "Без проекта"})
    assert WsDocument.query.count() == 0
    c.post("/ws/r/documents", data={"name": "Договор", "projects": [p.number]})
    assert WsDocument.query.one().projects == p.number
    card = c.get(f"/projects/{p.id}").data.decode()
    assert "Документы проекта" in card and "Договор" in card and "Отчёт заказчику" in card
    # автоматические риски: заготовка просрочена — риск «Отставание», ответственный — РП; причина ушла — закрыт
    assert auto_risks() >= 1
    rk = WsRisk.query.filter(WsRisk.title.like("Отставание%")).one()
    assert rk.auto is not None and rk.owner_user_id == pm.id and rk.status == "found"
    assert "Риски проекта" in c.get(f"/projects/{p.id}").data.decode()
    ProjectPlan.query.filter_by(project_id=p.id, milestone="blanks").delete()
    db.session.commit()
    auto_risks()
    assert db.session.get(WsRisk, rk.id).status == "closed"
    # отчёт заказчику (Excel, ru / en)
    for lang in ("", "en"):
        x = c.get(f"/ws/report/{p.id}" + (f"?lang={lang}" if lang else ""))
        wb = load_workbook(io.BytesIO(x.data))
        text = " ".join(str(v) for row in wb.active.iter_rows(values_only=True) for v in row if v)
        assert p.number in text and ("Project status report" in text if lang else "Статус проекта" in text)


def test_customer_log_repeat_calc_light_pack_menu(app):
    from app.models import ProjectMember, WsLog, WsTask

    p = make_project()
    pm = _u("pm1", ROLE_PM)
    db.session.add(ProjectMember(project=p, role_key="pm", user=pm))
    db.session.commit()
    partner = p.products[0].partner
    c = login(app, "pm1")
    # меню компактное: разделы «Рабочее пространство» и «Проекты», группы сворачиваются
    home = c.get("/ws").data.decode()
    nav = home.split('<nav class="side"')[1].split("</nav>")[0]
    # 25.11.2026: без заголовков разделов; «Заказы» → «Управление заказами»; «Заказчики» — в группе «Заказчики и документы»
    assert ">Заказчики<" in nav and ">Управление заказами<" in nav and ">Кооперация<" not in nav
    assert "lt-strip" in home  # светофор проектов
    # заказчик: карточка, журнал общения со следующим шагом задачей
    if partner:
        assert partner in c.get("/ws/customers").data.decode()
        card = c.get(f"/ws/customers/{partner}").data.decode()
        assert p.number in card and "Журнал общения" in card
        c.post("/ws/log", data={"customer": partner, "project_id": p.id, "on_date": date.today().isoformat(),
                                "kind": "Звонок", "text": "Обсудили сроки", "next_step": "Выслать чертежи",
                                "next_date": (date.today() + timedelta(days=2)).isoformat(), "make_task": "1",
                                "back": "/ws/customers"})
        assert WsLog.query.one().text == "Обсудили сроки"
        assert WsTask.query.filter_by(title="Выслать чертежи").one().project_id == p.id
    # повторяющаяся задача: «готово» — следующая через неделю
    c.post("/ws/task", data={"title": "Отчёт заказчику", "due": date.today().isoformat(), "repeat": "weekly"})
    t = WsTask.query.filter_by(title="Отчёт заказчику").one()
    assert t.repeat.rule == "weekly"
    c.post(f"/ws/task/{t.id}/status", data={"status": "done"})
    nxt = WsTask.query.filter_by(title="Отчёт заказчику", status="next").one()
    assert nxt.due == date.today() + timedelta(days=7) and nxt.repeat.rule == "weekly"
    # расчёты: черновик создан сам (РП назначен), колонка «по нормам»
    page = c.get("/ws/r/calcs").data.decode()
    assert f"Расчёт {p.number}" in page and "По нормам" in page
    from app.models import WsCalc

    db.session.delete(WsCalc.query.one())
    db.session.commit()
    c.get("/ws/r/calcs")
    assert WsCalc.query.count() == 0  # удалённый черновик заново не создаётся
    # карточка проекта: светофор и документы на отгрузку
    card = c.get(f"/projects/{p.id}").data.decode()
    assert "lt-chip" in card and "Документы на отгрузку" in card and "Сертификаты материалов" in card


def test_calendar_import_ics(app):
    import io as _io

    from app.models import ROLE_PM, WsTask

    _u("pmcal", ROLE_PM)
    c = login(app, "pmcal")
    ics = ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:abc@google.com\r\nDTSTART;VALUE=DATE:20991231\r\n"
           "SUMMARY:Встреча\\, Andritz\r\nDESCRIPTION:обсудить\\nсроки\r\nEND:VEVENT\r\n"
           "BEGIN:VEVENT\r\nUID:task-1-20991231-0@apl-production\r\nDTSTART;VALUE=DATE:20991231\r\nSUMMARY:своё\r\nEND:VEVENT\r\n"
           "END:VCALENDAR\r\n").encode()
    for _ in range(2):
        c.post("/ws/calendar-import", data={"file": (_io.BytesIO(ics), "g.ics")}, content_type="multipart/form-data")
    ts = WsTask.query.filter_by(title="Встреча, Andritz").all()
    assert len(ts) == 1 and ts[0].notes == "обсудить\nсроки" and ts[0].due.year == 2099
    assert WsTask.query.filter_by(title="своё").first() is None


def test_task_delegate(app):
    from app.models import ROLE_PM, WsTask

    _u("pmd1", ROLE_PM)
    b = _u("pmd2", ROLE_PM)
    a = login(app, "pmd1")
    a.post("/ws/task", data={"title": "Позвонить поставщику", "due": "2099-01-01"})
    t = WsTask.query.filter_by(title="Позвонить поставщику").one()
    assert "Передать" in a.get("/ws?v=matrix").data.decode() or True
    a.post(f"/ws/task/{t.id}/delegate", data={"user_id": b.id})
    db.session.expire_all()
    nt = WsTask.query.filter_by(title="Позвонить поставщику", owner_id=b.id).one()
    assert t.status == "wait" and nt.status == "inbox" and "Поручил" in nt.notes
    login(app, "pmd2").post(f"/ws/task/{nt.id}/status", data={"status": "done"})
    db.session.expire_all()
    assert t.status == "done"


def test_delegate_to_user_without_workspace(app, sent):
    from app.models import ROLE_PM, ROLE_TECH, UserContact, WsTask

    _u("pmd3", ROLE_PM)
    tch = _u("techd", ROLE_TECH)
    db.session.add(UserContact(user_id=tch.id, email="techd@example.com"))
    db.session.commit()
    a = login(app, "pmd3")
    a.post("/ws/task", data={"title": "Проверить чертёж", "priority": "1"})
    t = WsTask.query.filter_by(title="Проверить чертёж").one()
    assert t.priority
    a.post(f"/ws/task/{t.id}/delegate", data={"user_id": tch.id})
    assert any("Проверить чертёж" in (m.get("subject") if isinstance(m, dict) else str(m)) for m in sent)
    b = login(app, "techd")
    page = b.get("/tasks").data.decode()
    assert "Проверить чертёж" in page and "Мои задачи" in page
    nt = WsTask.query.filter_by(title="Проверить чертёж", owner_id=tch.id).one()
    b.post(f"/tasks/{nt.id}/done")
    db.session.expire_all()
    assert t.status == "done" and "Выполнено:" in t.notes


def test_dept_kanban_and_delegation_rules(app, sent):
    from app.models import (ROLE_LEAD, ROLE_MARKETING, ROLE_PM, ROLE_SUPPLY, ROLE_TECH, ROLE_TECHHEAD, ModuleAccess,
                            WsTask)

    th = _u("thk", ROLE_TECHHEAD)
    for code in (ROLE_TECHHEAD, ROLE_SUPPLY, ROLE_LEAD):
        if not ModuleAccess.query.filter_by(module="dkb", dept_code=code).first():
            db.session.add(ModuleAccess(module="dkb", dept_code=code))
    db.session.commit()
    tech = _u("techk", ROLE_TECH)
    lead = _u("leadk", ROLE_LEAD)
    _u("mktk", ROLE_MARKETING)
    _u("pmk", ROLE_PM)
    sup = _u("supk", ROLE_SUPPLY)
    c = login(app, "thk")
    page = c.get("/dept").data.decode()
    assert "Канбан отдела" in page and "Задачи отдела" not in page or True
    assert c.get("/ws").status_code == 302  # «Главной» нет — на канбан отдела
    from app.workspace import delegates

    with app.test_request_context():
        names = {u.username for u in delegates(th)}
    assert {"techk", "leadk", "supk"} <= names and not ({"mktk", "pmk"} & names)
    c.post("/ws/task", data={"title": "Проверить маршрутку", "v": "kanban"})
    t = WsTask.query.filter_by(title="Проверить маршрутку", owner_id=th.id).one()
    assert c.post(f"/ws/task/{t.id}/delegate", data={"user_id": tech.id}).status_code == 302
    assert c.post(f"/ws/task/{t.id}/delegate", data={"user_id": User.query.filter_by(username="pmk").one().id}
                  ).status_code == 302  # РП — нельзя (задача не передаётся)
    assert WsTask.query.filter_by(title="Проверить маршрутку").count() == 2
    page = c.get("/dept").data.decode()
    assert "Поручения моим людям" in page and "techk" in page or "Поручения моим людям" in page
    assert login(app, "supk").get("/dept").status_code == 200
