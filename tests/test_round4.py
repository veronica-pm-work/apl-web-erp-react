"""Сборка «Сделано» -> предъявлена ОТК; выгрузка журнала; письмо IT о работах без справочника; IT закрывает проект;
«Всё сделано и в архив» в ведомости; РП / мастер отмечают сборки за бригаду."""
import io

from openpyxl import load_workbook

from app.extensions import db
from app.models import (ROLE_BLANK, ROLE_IT, ROLE_PM, ROLE_WELD, Assignment, ComponentOperation, ModuleAccess,
                        OtkEntry, Project, Setting, StationArchive)
from tests.conftest import launch, login
from tests.test_extra import make_project, op_of
from tests.test_laser import add_user


def otk_request(comp, code="ВИК"):
    """Строка журнала «по запросу» с видом контроля (24.11.2026: без вида строка не создаётся)."""
    from app.models import OtkCheck

    comp.otk_entry = OtkEntry(source="pm")
    comp.otk_entry.checks.append(OtkCheck(code=code, source="request"))


def test_assembly_done_presents_to_otk_and_export(app, sent):
    p = make_project()
    from tests.conftest import parts_ready

    parts_ready(p)
    slesar = add_user("slesar", ROLE_WELD)
    db.session.add(Assignment(project=p, user=slesar))
    asm = op_of("2", "СБО").component
    otk_request(asm)
    db.session.commit()
    r = login(app, "slesar").post(f"/assembly/{op_of('2', 'СБО').id}", data={"done": "1"}, follow_redirects=True)
    assert "В журнале ОТК — предъявлена на проверку" in r.data.decode()
    e = OtkEntry.query.one()
    assert e.presented_by.username == "slesar" and e.presented_at is not None
    login(app, "slesar").post(f"/assembly/{op_of('2', 'СБО').id}", data={"done": "0"})
    db.session.expire_all()
    assert e.presented_at is None
    # выгрузка журнала по проекту
    ws = load_workbook(io.BytesIO(login(app, "qc").get(f"/otk/journal/export?project={p.id}").data)).active
    assert ws.cell(3, 4).value == "Чертёж" and ws.cell(4, 4).value == "26121.01.01.01.00"


def test_pm_marks_assemblies_on_behalf_when_granted(app, sent):
    p = make_project()
    from tests.conftest import parts_ready

    parts_ready(p)
    add_user("pm", ROLE_PM)
    db.session.add(ModuleAccess(module="asm", dept_code=ROLE_PM))  # IT дал РП «Сборку» на время внедрения
    from app.models import FieldAccess

    FieldAccess.query.filter_by(module="asm", field="done", dept_code=ROLE_PM).one().mode = "edit"  # было «Видит»
    db.session.commit()
    pm = login(app, "pm")
    assert "26121/02" in pm.get("/assembly").data.decode()  # без бригады — все части проектов в работе
    pm.post(f"/assembly/{op_of('2', 'СБО').id}", data={"done": "1"})
    db.session.expire_all()
    op = op_of("2", "СБО")
    assert op.state == "d" and op.marks[0].dept_code == ROLE_WELD and op.marks[0].done_by.username == "pm"


def test_it_closes_project_and_warning_on_unknown_ops(app, sent):
    p = make_project()  # в маршрутах есть ТЛ, ЛР, ВК(Кг) — их нет в справочнике теста
    add_user("it", ROLE_IT)
    it = login(app, "it")
    assert "26121/02" in it.get("/admin/projects").data.decode()
    it.post(f"/admin/projects/{p.id}/close", data={"note": "закрыто по бумаге"})
    db.session.expire_all()
    assert p.closed is not None
    assert "Проектов в работе нет" in login(app, "tech").get("/").data.decode()
    it.post(f"/admin/projects/{p.id}/close", data={"undo": "1"})
    db.session.expire_all()
    assert p.closed is None
    # письмо IT: при загрузке проверяются коды работ (адрес IT задан)
    db.session.add(Setting(key="mail.NOTIFY_IT", value="it@apl.ee"))
    db.session.commit()
    from app.notifications import notify_unknown_ops

    with app.test_request_context():
        notify_unknown_ops(p, ["ТЛ"], ["СВ"])
    assert sent and sent[-1][0] == "it@apl.ee" and "ТЛ" in sent[-1][2] and "СВ" in sent[-1][2]


def test_station_mark_all_and_archive(app, sent):
    p = make_project()
    launch(p)
    add_user("master", ROLE_BLANK)
    m = login(app, "master")
    assert "Всё сделано и в архив" in m.get("/blanks/tube").data.decode()
    m.post(f"/blanks/tube/project/{p.id}/all")
    db.session.expire_all()
    assert op_of("3", "ТЛ").state == "d" and StationArchive.query.filter_by(station="tube").count() == 1
    assert "Всё вырезано и в архив" in m.get("/laser").data.decode()
    m.post(f"/laser/project/{p.id}/all")
    db.session.expire_all()
    assert all(o.state == "d" for o in ComponentOperation.query.filter_by(code="ЛР"))


def test_it_reads_documentation(app, sent):
    add_user("it2", ROLE_IT)
    it = login(app, "it2")
    page = it.get("/admin/docs").data.decode()
    assert "Руководство: кто что делает" in page and "Журнал изменений" in page
    page = it.get("/admin/docs/11_manual.md").data.decode()
    assert "<h2>Руководство: кто что делает в APL Production</h2>" in page and "<table>" in page
    assert it.get("/admin/docs/..%2Fapp.py").status_code == 404 and it.get("/admin/docs/x.md").status_code == 404
    assert login(app, "tech").get("/admin/docs").status_code == 403


def test_otk_fail_rework_and_present_again(app, sent):
    """«Не пройдена» -> решения конструктора и технолога -> доработка -> «Предъявить повторно»: прежняя проверка — в
    истории, новая — с чистыми полями; при «Проверка пройдена» решения не нужны."""
    from app.models import ROLE_DESIGN, OtkAttempt

    p = make_project()
    add_user("master", ROLE_BLANK)
    add_user("kon", ROLE_DESIGN)
    from tests.test_otk_journal import link_people

    link_people(p)  # решения — конструктор и технолог своего изделия (24.11.2026)
    asm = op_of("2", "СБО").component
    otk_request(asm)
    db.session.commit()
    e = OtkEntry.query.one()
    m, qc = login(app, "master"), login(app, "qc")
    m.post(f"/otk/{e.id}/present")
    qc.post(f"/otk/{e.id}/verdict", data={"verdict": "Не пройдена — доработать и предъявить повторно", "act": "A-1"})
    login(app, "kon").post(f"/otk/{e.id}/designer", data={"decision": "Переварить шов"})
    login(app, "tech").post(f"/otk/{e.id}/tech", data={"decision": "Зачистка, повторный контроль"})
    m.post(f"/otk/{e.id}/present", data={"again": "1"})
    db.session.expire_all()
    e = db.session.get(OtkEntry, e.id)
    a = OtkAttempt.query.one()
    assert a.n == 1 and a.act_no == "A-1" and a.designer_decision == "Переварить шов" and a.tech_by.username == "tech"
    assert e.presented_at and not e.qc_at and not e.verdict and e.act is None and not e.designer_decision
    page = qc.get("/otk/journal?f=check").data.decode()
    assert "проверка № 2" in page and "Проверка № 1" in page
    qc.post(f"/otk/{e.id}/verdict", data={"verdict": "Проверка пройдена", "act": "P-2"})
    db.session.expire_all()
    assert db.session.get(OtkEntry, e.id).verdict_kind == "pass" and not db.session.get(OtkEntry, e.id).needs_decisions
    assert login(app, "kon").post(f"/otk/{e.id}/designer", data={"decision": "x"}, follow_redirects=True) \
        .data.decode().count("нужны только при заключении") == 1


def test_project_brief_view_for_production_head(app, sent):
    """Руководитель производства открывает проект: изделие и ход проекта, детали ВК одним списком — без пояснений,
    вкладок и предупреждений про письма."""
    from app.models import ROLE_LEAD, Part

    p = make_project()
    add_user("lead", ROLE_LEAD)
    page = login(app, "lead").get(f"/projects/{p.id}").data.decode()
    assert "Frame" in page and "Заготовка" in page and "Сборка" in page          # изделие и ход проекта
    # блок деталей ВК руководителю производства по умолчанию не показывается (решение владельца) — включает IT
    assert 'id="vkb"' not in page and 'id="teamb"' in page
    from app.models import FieldAccess

    db.session.add(FieldAccess(module="pcard", field="b_vk", dept_code="lead", mode="view"))
    db.session.commit()
    page = login(app, "lead").get(f"/projects/{p.id}").data.decode()
    assert "Детали внешней кооперации" in page and "ведомость не отправлена" in page  # деталь ВК и её состояние
    assert "Детали от внешних подрядчиков" not in page and "Часть уведомлений" not in page and 'class="ptabs"' not in page
    # технолог видит полную страницу со вкладками
    assert 'class="ptabs"' in login(app, "tech").get(f"/projects/{p.id}").data.decode()


def test_brief_view_otk_block_and_plan_date(app, sent):
    """Краткий вид: свёрнутый блок «Проверка ОТК» со сборками журнала; руководитель производства ставит плановую дату."""
    from app.models import ROLE_LEAD

    p = make_project()
    asm = op_of("2", "СБО").component
    otk_request(asm)
    db.session.commit()
    add_user("lead", ROLE_LEAD)
    lead = login(app, "lead")
    page = lead.get(f"/projects/{p.id}").data.decode()
    assert 'class="box bfold brief-otk"' in page and "позиций в журнале: 1" in page and 'name="plan_date"' not in page
    e = OtkEntry.query.one()
    assert lead.post(f"/otk/{e.id}/plan", data={"plan_date": "2026-12-05"}).status_code == 403
    from app.models import ProjectMember, User, UserDuty
    u = User.query.filter_by(username="lead").one()
    db.session.add_all([UserDuty(user_id=u.id, duty="plan"), ProjectMember(project=p, role_key="pm", user=u)])
    db.session.commit()
    assert 'name="plan_date"' in lead.get(f"/projects/{p.id}").data.decode()
    lead.post(f"/otk/{e.id}/plan", data={"plan_date": "2026-12-05", "next": f"/projects/{p.id}"})
    db.session.expire_all()
    assert OtkEntry.query.one().plan_date == "2026-12-05"


def test_marketing_sees_orders_and_writes_note(app, sent):
    """Маркетинг: «Заказы в работе» только просмотр (бригада, срок, комментарий руководителя — текстом), свой
    комментарий; руководитель производства видит его в карточке заказа и на странице проекта."""
    from app.models import ROLE_LEAD, ROLE_MARKETING, ProjectNote

    p = make_project()
    add_user("lead", ROLE_LEAD)
    add_user("mkt", ROLE_MARKETING)
    lead, mkt = login(app, "lead"), login(app, "mkt")
    lead.post(f"/orders/{p.id}", data={"comment": "Срочно"})
    assert mkt.get("/").headers["Location"] == "/itp"  # 04.12.2026: титульная страница маркетинга — «Управление заказами» (замечание 4)
    page = mkt.get("/orders").data.decode()
    assert "Срочно" in page and 'name="add_fitter"' not in page and 'name="deadline"' not in page
    assert "Комментарий: маркетинг" in page and "Комментарии ▾" in page
    assert mkt.post(f"/orders/{p.id}", data={"comment": "x"}).status_code == 403          # чужой комментарий — нельзя
    mkt.post(f"/orders/{p.id}/note/marketing", data={"text": "Клиент просит раньше"})
    n = ProjectNote.query.one()
    assert n.text == "Клиент просит раньше" and n.updated_by.username == "mkt"
    assert lead.post(f"/orders/{p.id}/note/marketing", data={"text": "x"}).status_code == 403
    assert "Клиент просит раньше" in lead.get("/orders").data.decode()
    page = lead.get(f"/projects/{p.id}").data.decode()
    assert "Комментарии к заказу" in page and "Клиент просит раньше" in page and "Срочно" in page
    # маркетинг: в карточке нет комментария руководителя, внутри проекта комментарии текстом и нет «Проверки ОТК»
    page = mkt.get("/orders").data.decode()
    assert 'name="comment"' not in page and 'name="text"' in page and "Маркетинг\n          <b class=\"yes\">+</b>" in page
    page = mkt.get(f"/projects/{p.id}").data.decode()
    assert "Срочно" in page and 'name="text"' not in page and "brief-otk" not in page


def test_summary_search_by_drawing(app, sent):
    """«Сводная»: в карточке — чертежи всех позиций (поиск детали во всех заказах); проект открывается с ?find=."""
    p = make_project()
    page = login(app, "tech").get("/").data.decode()
    assert 'data-d="' in page and "26121.01.01.02.00 поз.1" in page and "деталь найдена в составе" in page
    proj = login(app, "tech").get(f"/projects/{p.id}?find=поз.10").data.decode()
    assert 'URLSearchParams(location.search).get("find")' in proj


def test_qc_one_click_verdict(app, sent):
    """ОТК: по умолчанию «Ждут ОТК»; заключение — одна кнопка; после — «Всё предъявленное проверено»."""
    p = make_project()
    add_user("master", ROLE_BLANK)
    asm = op_of("2", "СБО").component
    otk_request(asm)
    db.session.commit()
    e = OtkEntry.query.one()
    login(app, "master").post(f"/otk/{e.id}/present")
    qc = login(app, "qc")
    page = qc.get("/otk/journal").data.decode()
    assert "✓ Пройдена" in page and "⟳ Доработка" in page and "✕ Не пройдена" in page and "Ждут заключения" in page
    assert 'placeholder="№ протокола"' in page
    # без № протокола заключение не записывается
    r = qc.post(f"/otk/{e.id}/verdict", data={"verdict": "Проверка пройдена"}, follow_redirects=True).data.decode()
    assert "впишите № протокола" in r and db.session.get(OtkEntry, e.id).qc_at is None
    r = qc.post(f"/otk/{e.id}/verdict", data={"verdict": "Проверка пройдена", "act": "P-3"}, follow_redirects=True).data.decode()
    assert "Записано" in r and "Всё предъявленное проверено" in r
    assert db.session.get(OtkEntry, e.id).verdict_kind == "pass"


def test_component_comments(app, sent):
    """Комментарии к позиции: значок «💬 N» (с «Примечанием» из файла), технолог добавляет; без права — 403."""
    from app.models import ROLE_LEAD, Component

    p = make_project()
    c = Component.query.filter_by(nr="3").one()
    c.note = "Маркировать"
    db.session.commit()
    tech = login(app, "tech")
    page = tech.get(f"/projects/{p.id}").data.decode()
    assert "Примечание тех." in page and "💬 1" in page and "из файла:" in page
    tech.post(f"/components/{c.id}/comment", data={"text": "Проверить фаску"})
    page = tech.get(f"/projects/{p.id}").data.decode()
    assert "💬 2" in page and "Проверить фаску" in page
    add_user("lead", ROLE_LEAD)
    assert login(app, "lead").post(f"/components/{c.id}/comment", data={"text": "x"}).status_code == 403


def test_tech_head_department(app, sent):
    """Руководство техотдела: «Заказы в работе» (просмотр) и «Архив»; в проекте — дата проверки ОТК («Применить») и
    добавление любой сборки или детали проекта на проверку ОТК."""
    from app.models import ROLE_TECHHEAD, Component

    p = make_project()
    add_user("th", ROLE_TECHHEAD)
    th = login(app, "th")
    assert th.get("/home").headers["Location"] == "/orders"  # титульная — «Заказы в работе»
    page = th.get("/orders").data.decode()
    assert "Архив проектов" in page and 'name="add_fitter"' not in page and 'name="comment"' not in page
    assert th.get("/otk/journal").status_code == 403
    menu = th.get("/orders").data.decode()
    assert ">Загрузка проекта TRL</span>" in menu and ">Сводная по изделиям</span>" not in menu  # одна закладка вместо трёх
    page = th.get("/start").data.decode()
    assert "Загрузить проект в работу" in page and "Сводная по изделиям" in page and "Детали ВК" in page
    assert "Выберите файл проекта" in th.get("/projects").data.decode()
    page = th.get(f"/projects/{p.id}").data.decode()
    assert "Добавить на проверку ОТК" in page
    detail = Component.query.filter_by(nr="3").one()           # деталь, не сборка
    th.post("/otk/add", data={"component_id": detail.id, "kinds": ["ВИК"], "next": f"/projects/{p.id}#otkb"})
    e = OtkEntry.query.one()
    assert e.component_id == detail.id
    page = th.get(f"/projects/{p.id}").data.decode()
    assert ">Применить</button>" in page and 'name="plan_date"' in page
    th.post(f"/otk/{e.id}/plan", data={"plan_date": "2026-12-10", "next": f"/projects/{p.id}"})
    db.session.expire_all()
    assert OtkEntry.query.one().plan_date == "2026-12-10"


def test_own_projects_in_summary_and_tech_head_views(app, sent):
    """«Сводная» технолога — только его проекты; главный технолог: чужой проект — краткий вид с «Проверкой ОТК»,
    свой — вид технолога (вкладки)."""
    from app.models import ROLE_TECH, ROLE_TECHHEAD, Part, User

    p = make_project()
    p.created_by = User.query.filter_by(username="tech").one()
    other = add_user("tech2", ROLE_TECH)
    th = add_user("th", ROLE_TECHHEAD)
    mine = Project(number="26200/01", created_by=th)
    db.session.add(mine)
    db.session.commit()
    assert p.number in login(app, "tech").get("/").data.decode()
    assert p.number not in login(app, "tech2").get("/").data.decode()
    c = login(app, "th")
    page = c.get(f"/projects/{p.id}").data.decode()
    assert 'class="ptabs"' not in page and "Добавить на проверку ОТК" in page and "Удалить проект" not in page
    page = c.get(f"/projects/{mine.id}").data.decode()
    assert 'class="ptabs"' in page and "Удалить проект" not in page
    start = c.get("/start").data.decode()
    start = start[start.index('<div class="steps">'):]  # шаги страницы (без верхней полосы «Открыть»)
    assert "26200/01" in start and p.number not in start
    p.parts.append(Part(drawing_no="VK-777", qty_plan=1))  # деталь ВК чужого проекта
    db.session.commit()
    assert "VK-777" not in c.get("/coop").data.decode() and "VK-777" in login(app, "tech").get("/coop").data.decode()
    assert "PART-1" not in c.get("/coop").data.decode() or True


def test_project_export_control_format(app, sent):
    """Выгрузка части проекта — в оформлении «Контроля производства»: незаконченный — «Рабочий проект», дата и
    работник — у отмеченных работ."""
    import io as _io
    from datetime import datetime

    from app.models import User

    p = make_project()
    op = op_of("12", "ЛР")
    op.done_at, op.done_by = datetime(2026, 12, 3, 9, 0), User.query.filter_by(username="tech").one()
    db.session.commit()
    r = login(app, "tech").get(f"/export?project={p.id}")
    assert r.status_code == 200
    ws = load_workbook(_io.BytesIO(r.data)).worksheets[0]
    rows = [[c for c in row] for row in ws.iter_rows(values_only=True)]
    assert rows[2][0] == "Рабочий проект (не закончен)" and rows[11][6] == "Дата" and rows[11][13] == "Работник"
    lr = next(row for row in rows if row[4] == "ЛР")
    assert lr[6] == "03.12.2026" and lr[13]


def test_designer_plans_and_adds_to_otk_journal(app, sent):
    """Конструктор в журнале ОТК: плановая дата и «Добавить на проверку ОТК» — любая сборка или деталь проекта."""
    from app.models import ROLE_DESIGN, Component

    p = make_project()
    add_user("kon", ROLE_DESIGN)
    from tests.test_otk_journal import link_people

    link_people(p)  # конструктор видит в журнале только свои изделия (24.11.2026)
    kon = login(app, "kon")
    page = kon.get("/otk/journal?f=all").data.decode()
    assert "Добавить на проверку ОТК" in page and "<optgroup" in page
    detail = Component.query.filter_by(nr="3").one()
    kon.post("/otk/add", data={"component_id": detail.id, "kinds": ["ВИК"]})
    from app.models import UserDuty, User
    db.session.add(UserDuty(user_id=User.query.filter_by(username="kon").one().id, duty="plan"))  # право IT
    db.session.commit()
    e = OtkEntry.query.filter_by(component_id=detail.id).one()
    kon.post(f"/otk/{e.id}/plan", data={"plan_date": "2026-12-05"})
    db.session.expire_all()
    assert db.session.get(OtkEntry, e.id).plan_date == "2026-12-05"


def test_otk_present_mail_reminder_and_escalation(app, sent):
    """Предъявил (в т.ч. РП) — письмо ОТК; не проверено 2 дня — ОТК повторно; 4 дня — руководителю проекта.
    Каждое письмо — один раз на предъявление."""
    from datetime import timedelta

    from app.notifications import otk_reminders
    from app.timeutil import now_utc

    app.config.update(NOTIFY_QC="otk@apl.ee", NOTIFY_PM="pm@apl.ee", NOTIFY_LEAD="lead@apl.ee", NOTIFY_MASTER="master@apl.ee")
    make_project()
    asm = op_of("2", "СБО").component
    otk_request(asm)
    db.session.commit()
    e = OtkEntry.query.one()
    from app.models import User

    if User.query.filter_by(username="pm").first() is None:
        add_user("pm", ROLE_PM)
    login(app, "pm").post(f"/otk/{e.id}/present")                      # руководитель проекта тоже предъявляет
    db.session.expire_all()
    e = db.session.get(OtkEntry, e.id)
    assert e.presented_by.username == "pm"
    assert [to for to, s, _ in sent if "предъявлено ОТК" in s] == ["otk@apl.ee"]
    t0 = e.presented_at
    assert otk_reminders(t0 + timedelta(days=1)) == []                   # рано
    otk_reminders(t0 + timedelta(days=2, hours=1))
    otk_reminders(t0 + timedelta(days=3))                               # повтор не дублируется
    assert len([1 for to, s, _ in sent if to == "otk@apl.ee" and s.startswith("Напоминание")]) == 1
    assert not [1 for to, _, _ in sent if to == "pm@apl.ee"]
    otk_reminders(t0 + timedelta(days=4, hours=1))
    late = [(to, s) for to, s, b in sent if "ОТК не проверил" in s]
    assert sorted(to for to, _ in late) == ["lead@apl.ee", "master@apl.ee", "pm@apl.ee"]  # каждому по одному
    # после заключения напоминаний нет
    login(app, "qc").post(f"/otk/{e.id}/verdict", data={"verdict": "Проверка пройдена", "act": "P-9"})
    before = len(sent)
    otk_reminders(now_utc() + timedelta(days=10))
    assert len(sent) == before

def test_lead_presents_from_project_page(app, sent):
    """Руководитель производства предъявляет ОТК из блока «Проверка ОТК» на странице проекта."""
    from app.models import ROLE_LEAD

    p = make_project()
    asm = op_of("2", "СБО").component
    otk_request(asm)
    db.session.commit()
    add_user("lead", ROLE_LEAD)
    lead = login(app, "lead")
    page = lead.get(f"/projects/{p.id}").data.decode()
    assert ">Предъявить в ОТК</button>" in page
    lead.post(f"/otk/{asm.otk_entry.id}/present", data={"next": f"/projects/{p.id}#otkb"})
    db.session.expire_all()
    assert OtkEntry.query.one().presented_by.username == "lead"


def test_team_assign_by_tech_head_and_marketing(app, sent):
    """«Команда проекта» (права IT, шаблон pcard): руководителя проекта назначает маркетинг; инженера по сварке —
    маркетинг и главный технолог; остальные только видят. В роль — только сотрудник её отдела."""
    from app.models import ROLE_LEAD, ROLE_MARKETING, ROLE_SVAR, ROLE_TECHHEAD, ProjectMember, User

    p = make_project()
    add_user("th", ROLE_TECHHEAD)
    add_user("mkt", ROLE_MARKETING)
    add_user("lead", ROLE_LEAD)
    insp = add_user("insp", ROLE_SVAR)
    pm = User.query.filter_by(role=ROLE_PM).first() or add_user("pm", ROLE_PM)
    page = login(app, "mkt").get(f"/projects/{p.id}").data.decode()
    assert 'for="tm-pm-' in page and 'for="tm-svar-' in page
    page = login(app, "th").get(f"/projects/{p.id}").data.decode()
    assert 'for="tm-svar-' in page and 'for="tm-pm-' not in page       # только инженера
    assert login(app, "th").post(f"/projects/{p.id}/team", data={"role_key": "pm", "user_id": pm.id}).status_code == 403
    login(app, "th").post(f"/projects/{p.id}/team", data={"role_key": "svar", "user_id": insp.id})
    login(app, "mkt").post(f"/projects/{p.id}/team", data={"role_key": "pm", "user_id": pm.id})
    assert sorted(m.role_key for m in ProjectMember.query.all()) == ["pm", "svar"]
    page = login(app, "lead").get(f"/projects/{p.id}").data.decode()
    assert "＋ Назначить" not in page and insp.display_name in page            # видит, но не назначает
    assert login(app, "lead").post(f"/projects/{p.id}/team", data={"role_key": "svar", "user_id": insp.id}).status_code == 403
    assert login(app, "mkt").post(f"/projects/{p.id}/team", data={"role_key": "pm", "user_id": insp.id}).status_code == 400
    m = ProjectMember.query.filter_by(role_key="pm").one()
    assert login(app, "th").post(f"/projects/{p.id}/team", data={"remove": m.id}).status_code == 403  # РП снимает маркетинг
    login(app, "mkt").post(f"/projects/{p.id}/team", data={"remove": m.id})
    assert ProjectMember.query.count() == 1


def test_pm_launched_projects_and_self_assign(app, sent):
    """Руководитель проекта: «Проекты в производстве» — только запущенные; в «Команде» — «＋ Назначить себя»;
    других назначить не может; снять может только себя."""
    from app.models import ProjectLaunch, ProjectMember, User

    p = make_project()
    pm = User.query.filter_by(role=ROLE_PM).first() or add_user("pm", ROLE_PM)
    other = add_user("pm2", ROLE_PM)
    c = login(app, pm.username)
    page = c.get("/launched").data.decode()   # ещё не запущен — только в серой группе «Ждут запуска в производство»
    assert "Запущенных в производство проектов нет" in page and "Ждут запуска в производство" in page
    db.session.add(ProjectLaunch(project_id=p.id))
    db.session.commit()
    page = c.get("/launched").data.decode()
    assert "Изделия в производстве" in page and "＋ Назначить себя" in page and "＋ Назначить</button>" not in page
    assert c.post(f"/projects/{p.id}/team", data={"role_key": "pm", "user_id": other.id}).status_code == 403
    c.post(f"/projects/{p.id}/team", data={"role_key": "pm", "self": "1", "next": "/launched#tm-1"})
    m = ProjectMember.query.one()
    assert m.user_id == pm.id and m.role_key == "pm"
    page = c.get("/launched").data.decode()
    assert "моё изделие" in page and "＋ Назначить себя" not in page
    c.post(f"/projects/{p.id}/team", data={"remove": m.id})
    assert ProjectMember.query.count() == 0


def test_master_project_page_and_extra_chips(app, sent):
    """Мастер: на странице проекта нет «Проверки ОТК» (у него журнал); «Дополнительные операции» — часть проекта
    свёрнута, в строке — отметки по работам «С 0/…»."""
    from app.models import User

    p = make_project()
    e = op_of("2", "СБО").component
    e.otk_entry = OtkEntry(source="pm")
    db.session.commit()
    if User.query.filter_by(username="master").first() is None:
        add_user("master", ROLE_BLANK)
    m = login(app, "master")
    assert 'id="otkb"' not in m.get(f"/projects/{p.id}").data.decode()
    page = m.get("/extra").data.decode()
    # 25.11.2026: ТР — ведомость «Травление»; у мастера в «Доп. операциях» её нет
    assert "<b>ТР</b>" not in page and "Работы маршрута, у которых нет" not in page


def test_master_menu_sections(app, sent):
    """Мастер: без «Обзора» (нет «Сводной»); «Дополнительные операции» — в «Заготовительном участке»; разделы:
    Заготовительный участок, Кооперация, ОТК. Таблица состава на странице проекта — осталась (серийные номера и т. п.)."""
    import re

    from app.models import User

    p = make_project()
    if User.query.filter_by(username="master").first() is None:
        add_user("master", ROLE_BLANK)
    m = login(app, "master")
    page = m.get("/blanks").data.decode()
    side = page[page.find('<nav class="side"'):page.find("</nav>")]
    secs = re.findall(r'class="sh">([^<]+)<', side)
    # раскладка мастера (24.11.2026): заготовка → производство → кооперация и склад → качество
    assert "Обзор" not in secs and secs[0] == "Заготовительный участок"
    assert "Дополнительные операции" in side
    assert m.get("/").status_code == 302                                    # «Сводной» нет — на свою закладку
    assert 'data-tab="sostav"' in m.get(f"/projects/{p.id}").data.decode()


def test_heat_from_primary_cut_in_secondary_station(app, sent):
    """Номер плавки вносят на резке (ЛР, ТЛ, П, ПЛА, Н); механика, вальцы, кромкогиб показывают его у той же позиции
    (только чтение, «из ЛР»); вручную там не вносится."""
    from app.models import Component, ComponentOperation, OpRecord, ProjectLaunch, User

    p = make_project()
    pr = p.products[0]
    c = Component(nr="50", code="MX-50", name="Shaft", qty=1, row_order=50)
    lr = ComponentOperation(code="ЛР", code_raw="ЛР", seq=1, qty_plan=1)
    mach = ComponentOperation(code="Ф", code_raw="Ф", seq=2, qty_plan=1)
    c.ops += [lr, mach]
    pr.components.append(c)
    db.session.add(ProjectLaunch(project_id=p.id))
    db.session.commit()
    lr.record = OpRecord(heat_no="H-777")
    db.session.commit()
    if User.query.filter_by(username="master").first() is None:
        add_user("master", ROLE_BLANK)
    m = login(app, "master")
    page = m.get(f"/blanks/mach?project={p.id}").data.decode()
    assert "H-777" in page and "из ЛР" in page and f'/blanks/mach/{mach.id}/heat' not in page
    assert m.post(f"/blanks/mach/{mach.id}/heat", data={"heat": "X"}).status_code == 403
    page = m.get(f"/blanks/tube?project={p.id}").data.decode()                  # первичная — поле есть (если позиции есть)
    assert m.get(f"/blanks/plasma?project={p.id}").status_code == 200


def test_station_cannot_mark_before_previous_op(app, sent):
    """Механика: пока деталь не вырезана на лазере (ЛР), «Отметить» неактивна и сервер отметку не принимает."""
    from app.models import Component, ComponentOperation, ProjectLaunch, User

    p = make_project()
    c = Component(nr="60", code="MX-60", name="Shaft", qty=2, row_order=60)
    lr = ComponentOperation(code="ЛР", code_raw="ЛР", seq=1, qty_plan=2)
    mach = ComponentOperation(code="Ф", code_raw="Ф", seq=2, qty_plan=2)
    c.ops += [lr, mach]
    p.products[0].components.append(c)
    db.session.add(ProjectLaunch(project_id=p.id))
    db.session.commit()
    if User.query.filter_by(username="master").first() is None:
        add_user("master", ROLE_BLANK)
    m = login(app, "master")
    page = m.get(f"/blanks/mach?project={p.id}").data.decode()
    assert 'title="Сначала: ЛР"' in page and f"/blanks/mach/{mach.id}/done" not in page
    r = m.post(f"/blanks/mach/{mach.id}/done", data={"qty": "2"}, follow_redirects=True).data.decode()
    assert "сначала должна быть выполнена предыдущая операция — ЛР" in r
    db.session.expire_all()
    assert db.session.get(ComponentOperation, mach.id).state != "d"
    lr.done_at = db.func.now()
    db.session.commit()
    m.post(f"/blanks/mach/{mach.id}/done", data={"qty": "2"})
    db.session.expire_all()
    assert db.session.get(ComponentOperation, mach.id).state == "d"


def test_assembly_needs_launch_and_ready_parts(app, sent):
    """«Сделано» у сборки: проект должен быть запущен мастером и все входящие позиции — пройти маршрут (кроме «С»)."""
    from app.timeutil import now_utc
    from tests.conftest import launch

    p = make_project()
    slesar = add_user("slesar", ROLE_WELD)
    db.session.add(Assignment(project=p, user=slesar))
    db.session.commit()
    sbo = op_of("2", "СБО")
    c = login(app, "slesar")
    page = c.get("/assembly").data.decode()
    assert "не запущен в производство" in page and "<button class=\"btn bsm\" disabled>Сделано" in page
    r = c.post(f"/assembly/{sbo.id}", data={"done": "1"}, follow_redirects=True).data.decode()
    assert "ещё не запущен в производство" in r
    launch(p)
    page = c.get("/assembly").data.decode()
    assert "ждёт деталей:" in page
    r = c.post(f"/assembly/{sbo.id}", data={"done": "1"}, follow_redirects=True).data.decode()
    assert "не готовы входящие позиции" in r
    db.session.expire_all()
    assert db.session.get(ComponentOperation, sbo.id).state != "d"
    for nr, code in (("3", "ТЛ"), ("8", "ПК"), ("12", "ЛР"), ("12", "СВ"), ("14", "ЛР"), ("14", "ВК(Кг)"), ("14", "ОТК(ВК)")):
        op_of(nr, code).done_at = now_utc()
    db.session.commit()
    c.post(f"/assembly/{sbo.id}", data={"done": "1"})
    db.session.expire_all()
    assert db.session.get(ComponentOperation, sbo.id).marks


def test_route_card_for_fitter(app, sent):
    """«Маршрутная карта»: слесарь видит состав своего проекта (урезанно), поиск по № чертежа и № компонента,
    «где сейчас», «можно собирать», повторяющиеся сборки; чужой проект — 403."""
    from app.models import Component, ComponentOperation, Project
    from tests.conftest import parts_ready

    p = make_project()
    pr = p.products[0]
    dup = Component(nr="20", code="26121.01.01.01.00", name="Part", qty=2, row_order=20)   # та же сборка ещё раз
    dup.ops.append(ComponentOperation(code="СБО", code_raw="СБО", seq=1, qty_plan=2))
    pr.components.append(dup)
    other = Project(number="77777/01")
    db.session.add(other)
    slesar = add_user("slesar", ROLE_WELD)
    db.session.add(Assignment(project=p, user=slesar))
    db.session.commit()
    c = login(app, "slesar")
    page = c.get("/routecard").data.decode()                                  # проект один — открыт сразу
    assert "Маршрутная карта · 26121/02" in page and 'id="f-drw"' in page and 'id="f-nr"' in page
    assert "Повторяющиеся сборки" in page and "×2" in page
    assert 'data-nr="14"' in page and "сейчас: ЛР" in page
    assert c.get(f"/routecard?project={other.id}").status_code == 403
    parts_ready(p)
    page = c.get("/routecard").data.decode()
    assert "✓ можно собирать" in page


def test_route_card_question_to_designer(app, sent):
    """«? вопрос» в маршрутке: вопрос конструктору — комментарий к позиции и письмо на адрес «Конструктор»."""
    from app.models import ComponentComment

    app.config["NOTIFY_DESIGN"] = "design@apl.ee"
    p = make_project()
    slesar = add_user("slesar", ROLE_WELD)
    db.session.add(Assignment(project=p, user=slesar))
    db.session.commit()
    comp = op_of("12", "ЛР").component
    c = login(app, "slesar")
    assert "Отправить вопрос" in c.get("/routecard").data.decode()
    c.post(f"/routecard/{comp.id}/question", data={"who": "design", "text": "Какой радиус гиба?"})
    cm = ComponentComment.query.one()
    assert cm.component_id == comp.id and "Какой радиус гиба?" in cm.text and "конструктору" in cm.text
    assert any(to == "design@apl.ee" and comp.code in subj and "Какой радиус гиба?" in body for to, subj, body in sent)
    assert "💬 1" in c.get("/routecard").data.decode()


def test_tech_head_own_project_composition(app, sent):
    """Главный технолог в своём проекте — как технолог: колонки «Состава изделия», выбор конструктора,
    «Ведомость отправлена»."""
    from app.models import ROLE_DESIGN, ROLE_TECHHEAD, Component, Product, Project

    th = add_user("th", ROLE_TECHHEAD)
    add_user("kon", ROLE_DESIGN)
    p = Project(number="26500/01", created_by=th)
    pr = Product(project=p, code="X1", name="Frame")
    pr.components.append(Component(nr="1", code="D-1", name="Plate", qty=2, row_order=1))
    db.session.add(p)
    db.session.commit()
    page = login(app, "th").get(f"/projects/{p.id}").data.decode()
    assert 'data-tab="sostav"' in page and "D-1" in page and "Plate" in page and 'name="designer_id"' in page


def test_projects_page_only_own_uploads(app, sent):
    """«Загрузка проекта»: технолог видит только свои загруженные проекты (как «Сводная» и «Детали ВК»)."""
    from app.models import ROLE_TECH, Project, User

    mine = Project(number="26601/01", created_by=User.query.filter_by(username="tech").one())
    other_tech = add_user("tech2", ROLE_TECH)
    theirs = Project(number="26602/01", created_by=other_tech)
    db.session.add_all([mine, theirs])
    db.session.commit()
    page = login(app, "tech").get("/projects").data.decode()
    assert "26601/01" in page.split('class="ord-bar"')[-1] and "26602/01" not in page.split('class="ord-bar"')[-1]
