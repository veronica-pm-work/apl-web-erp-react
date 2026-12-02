"""«Журнал предъявления» ОТК (QSP 08.02.F4), перестроен 24.11.2026: предъявление позиции — несколько проверок по
видам контроля; общий статус сам; повтор — только непройденной; габаритный контроль — только с PDF; направления
специалистов, «Не назначен исполнитель», переназначение, отмена с причиной, «не выполняем» (УЗК / МПД / ГАМ), запрос
вида, право планирования."""
import io

from app.extensions import db
from app.models import (ROLE_BLANK, ROLE_DESIGN, ROLE_PM, ROLE_QC, Component, ComponentOperation, OpConfig,
                        OtkCheck, OtkEntry, Product, ProjectMember, Project, User, UserDuty)
from tests.conftest import login

PDF = b"%PDF-1.4\n% test\n"


def add_user(name, role):
    u = User(username=name, role=role, full_name=name.capitalize())
    u.set_password("password123")
    db.session.add(u)
    db.session.commit()
    return u


def make_project():
    p = Project(number="26121/02")
    pr = Product(project=p, code="X1", name="Frame")
    for nr, code, ops in (("1", "D-1", ["ЛР", "ДСЦ", "УЗК"]), ("2", "D-2", ["ЛР", "С"]), ("3", "ASM-3", ["СБО", "С"]),
                          ("4", "VK-4", ["ВК(ЛР)", "ОТК(ВК)"])):
        c = Component(nr=nr, code=code, qty=2, row_order=int(nr))
        pr.components.append(c)
        for i, o in enumerate(ops, 1):
            c.ops.append(ComponentOperation(code=o, code_raw=o, seq=i, qty_plan=2))
    db.session.add(p)
    db.session.commit()
    return p


def link_people(p, designer="kon", tech="tech"):
    from app.models import ProductDesigner

    p.created_by = User.query.filter_by(username=tech).one()
    p.products[0].designer_link = ProductDesigner(user=User.query.filter_by(username=designer).one())
    db.session.commit()


def comp(code):
    return Component.query.filter_by(code=code).one()


def chk(code, kind):
    return next(c for c in comp(code).otk_entry.checks if c.code == kind)


def test_route_checks_status_and_repeat_only_failed(app, sent):
    p = make_project()
    for name, role in (("pm", ROLE_PM), ("master", ROLE_BLANK), ("kon", ROLE_DESIGN)):
        add_user(name, role)
    link_people(p)
    pm, master, qc, kon, tech = (login(app, n) for n in ("pm", "master", "qc", "kon", "tech"))
    qc.get("/otk/journal")
    # по маршруту — две проверки у D-1; деталь ВК и детали без контроля в журнал не попадают
    e = comp("D-1").otk_entry
    assert sorted(c.code for c in e.checks) == ["ДСЦ", "УЗК"] and all(c.source == "route" for c in e.checks)
    assert comp("VK-4").otk_entry is None and comp("D-2").otk_entry is None
    assert e.status == "nodate"
    # ОТК не даёт заключение до предъявления; мастер не может дать заключение
    qc.post(f"/otk/check/{chk('D-1', 'ДСЦ').id}/verdict", data={"verdict": "Проверка пройдена", "act": "P-1"})
    assert chk("D-1", "ДСЦ").result is None
    assert master.post(f"/otk/check/{chk('D-1', 'ДСЦ').id}/verdict", data={"verdict": "Проверка пройдена"}).status_code == 403
    # мастер предъявляет обе проверки
    master.post(f"/otk/{e.id}/present", data={"qty": "1"})
    db.session.expire_all()
    e = comp("D-1").otk_entry
    assert e.presented_by.username == "master" and e.qty == 1 and e.status == "check"
    page = qc.get("/otk/journal").data.decode()
    assert "D-1" in page and "проверяет любой сотрудник ОТК" in page  # специалистов по ДСЦ / УЗК нет — видят все ОТК
    # ДСЦ — пройдена; общий статус — «Ожидает завершения контроля»
    qc.post(f"/otk/check/{chk('D-1', 'ДСЦ').id}/verdict", data={"verdict": "Проверка пройдена", "act": "P-1"})
    db.session.expire_all()
    assert comp("D-1").otk_entry.status == "check" and comp("D-1").otk_entry.qc_at is None
    # УЗК — не пройдена: «Несоответствие», решения конструктора и технолога
    qc.post(f"/otk/check/{chk('D-1', 'УЗК').id}/verdict", data={"verdict": "Не пройдена — доработать и предъявить повторно",
                                                             "act": "NCR-1", "note": "непровар"})
    db.session.expire_all()
    e = comp("D-1").otk_entry
    assert e.status == "nc" and e.needs_decisions and e.qc_at is not None
    assert tech.post(f"/otk/{e.id}/designer", data={"decision": "x"}).status_code == 403
    kon.post(f"/otk/{e.id}/designer", data={"decision": "Переварить"})
    tech.post(f"/otk/{e.id}/tech", data={"decision": "Ремонт шва"})
    # повторно предъявляется только УЗК; ДСЦ сохраняет результат
    master.post(f"/otk/{e.id}/present", data={"again": "1"})
    db.session.expire_all()
    dsc, uzk = chk("D-1", "ДСЦ"), chk("D-1", "УЗК")
    assert dsc.kind == "pass" and dsc.round == 1 and uzk.round == 2 and uzk.result is None and uzk.presented_at
    assert comp("D-1").otk_entry.attempts and comp("D-1").otk_entry.designer_decision == ""  # решения — в истории
    qc.post(f"/otk/check/{uzk.id}/verdict", data={"verdict": "Проверка пройдена", "act": "P-2"})
    db.session.expire_all()
    e = comp("D-1").otk_entry
    assert e.status == "done" and e.verdict == "Проверка пройдена" and "P-1" in e.act.act_no and "P-2" in e.act.act_no
    assert [a.n for a in chk("D-1", "УЗК").attempts] == [1, 2]
    # ошибочное заключение — отмена только с причиной; запись остаётся
    r = qc.post(f"/otk/check/{chk('D-1', 'ДСЦ').id}/cancel", data={"reason": ""}, follow_redirects=True).data.decode()
    assert "только с причиной" in r
    qc.post(f"/otk/check/{chk('D-1', 'ДСЦ').id}/cancel", data={"reason": "не та позиция"})
    db.session.expire_all()
    a = chk("D-1", "ДСЦ").attempts[-1]
    assert a.cancelled_reason == "не та позиция" and chk("D-1", "ДСЦ").result is None
    assert comp("D-1").otk_entry.status == "check"


def test_request_kind_dim_pdf_specialists_and_remove(app, sent):
    p = make_project()
    add_user("pm", ROLE_PM)
    add_user("master", ROLE_BLANK)
    qc2 = add_user("qc2", ROLE_QC)
    pm, master, qc = login(app, "pm"), login(app, "master"), login(app, "qc")
    # без вида в маршруте — выбор вида обязателен
    r = pm.post(f"/components/{comp('ASM-3').id}/otk", data={"on": "1"}, follow_redirects=True).data.decode()
    assert "выберите вид" in r and comp("ASM-3").otk_entry is None
    pm.post(f"/components/{comp('ASM-3').id}/otk", data={"on": "1", "kinds": ["ОТК", "ВИК"]})
    e = comp("ASM-3").otk_entry
    assert sorted((c.code, c.source) for c in e.checks) == [("ВИК", "request"), ("ОТК", "request")]
    # дублей нет
    pm.post(f"/components/{comp('ASM-3').id}/otk", data={"on": "1", "kinds": ["ВИК"]})
    assert len(comp("ASM-3").otk_entry.checks) == 2
    # направления: qc2 — специалист ВИК; ВИК видит только он, габариты (без специалиста) — все
    db.session.add(UserDuty(user_id=qc2.id, duty="qc:ВИК"))
    db.session.commit()
    master.post(f"/otk/{e.id}/present")
    vik, dim = chk("ASM-3", "ВИК"), chk("ASM-3", "ОТК")
    assert qc.post(f"/otk/check/{vik.id}/verdict", data={"verdict": "Проверка пройдена", "act": "V-1"}).status_code == 403
    q2 = login(app, "qc2")
    q2.post(f"/otk/check/{vik.id}/verdict", data={"verdict": "Проверка пройдена", "act": "V-1"})
    assert chk("ASM-3", "ВИК").kind == "pass"
    # габаритный контроль: «Годно» без PDF нельзя; PDF — только PDF
    r = qc.post(f"/otk/check/{dim.id}/verdict", data={"verdict": "Проверка пройдена", "act": "G-1"},
                follow_redirects=True).data.decode()
    assert "только с PDF" in r and chk("ASM-3", "ОТК").result is None
    r = qc.post("/otk/files", data={"check_ids": [dim.id], "revision": "B",
                                    "file": (io.BytesIO(b"not a pdf"), "x.pdf")},
                content_type="multipart/form-data", follow_redirects=True).data.decode()
    assert "только PDF" in r
    qc.post("/otk/files", data={"check_ids": [dim.id], "revision": "B", "file": (io.BytesIO(PDF), "razmery.pdf")},
            content_type="multipart/form-data")
    qc.post(f"/otk/check/{dim.id}/verdict", data={"verdict": "Проверка пройдена", "act": "G-1"})
    db.session.expire_all()
    dim = chk("ASM-3", "ОТК")
    assert dim.kind == "pass" and dim.file_links[0].file.revision == "B" and comp("ASM-3").otk_entry.status == "done"
    # мастер видит PDF (открывает), но заключение не меняет
    assert master.get(f"/otk/files/{dim.file_links[0].file.id}").status_code == 200
    assert master.post(f"/otk/check/{dim.id}/cancel", data={"reason": "x"}).status_code == 403
    # УЗК «не выполняем» — ОТК убирает с причиной; ДСЦ убрать нельзя
    qc.get("/otk/journal")
    assert qc.post(f"/otk/check/{chk('D-1', 'ДСЦ').id}/remove", data={"reason": "x"}).status_code == 403
    qc.post(f"/otk/check/{chk('D-1', 'УЗК').id}/remove", data={"reason": "делает лаборатория заказчика"})
    db.session.expire_all()
    u = chk("D-1", "УЗК")
    assert u.removed_reason == "делает лаборатория заказчика" and [c.code for c in comp("D-1").otk_entry.active_checks] == ["ДСЦ"]
    # переназначение
    qc.post(f"/otk/check/{chk('D-1', 'ДСЦ').id}/assign", data={"user_id": qc2.id})
    assert chk("D-1", "ДСЦ").assignee_id == qc2.id
    # ОТК добавляет габаритный контроль по любой сборке изделия
    qc.post("/otk/dim/request", data={"code": "ОТК", "component_ids": [comp("D-2").id]})
    assert chk("D-2", "ОТК").presented_at is not None and chk("D-2", "ОТК").source == "request"


def test_planning_right(app, sent):
    p = make_project()
    planner = add_user("planner", ROLE_PM)
    other = add_user("pm2", ROLE_PM)
    login(app, "qc").get("/otk/journal")
    e = comp("D-1").otk_entry
    # без отметки IT — нельзя; с отметкой, но не в команде — нельзя; в команде — можно
    assert login(app, "planner").post(f"/otk/{e.id}/plan", data={"plan_date": "2026-12-01"}).status_code == 403
    db.session.add_all([UserDuty(user_id=planner.id, duty="plan"), UserDuty(user_id=other.id, duty="plan")])
    db.session.commit()
    assert login(app, "pm2").post(f"/otk/{e.id}/plan", data={"plan_date": "2026-12-01"}).status_code == 403
    db.session.add(ProjectMember(project=p, role_key="pm", user=planner))
    db.session.commit()
    login(app, "planner").post(f"/otk/{e.id}/plan", data={"plan_date": "2026-12-01"})
    db.session.expire_all()
    assert comp("D-1").otk_entry.plan_date == "2026-12-01" and comp("D-1").otk_entry.status == "wait"


def test_master_and_lead_plan_released_products(app, sent):
    """Мастер (руководитель заготовки) и руководитель производства — команда всех выданных изделий (24.11.2026)."""
    from app.models import ROLE_LEAD, ProjectRelease, UserRole

    p = make_project()
    lead = add_user("lead", ROLE_LEAD)
    master = add_user("master", ROLE_BLANK)
    db.session.add(UserRole(user_id=master.id, role_code="blank_head"))
    db.session.add_all([UserDuty(user_id=lead.id, duty="plan"), UserDuty(user_id=master.id, duty="plan")])
    db.session.commit()
    login(app, "qc").get("/otk/journal")
    e = comp("D-1").otk_entry
    p.release = p.release or ProjectRelease()
    db.session.commit()
    login(app, "lead").post(f"/otk/{e.id}/plan", data={"plan_date": "2026-12-03"})
    login(app, "master").post(f"/otk/{e.id}/plan", data={"plan_date": "2026-12-04"})
    db.session.expire_all()
    assert comp("D-1").otk_entry.plan_date == "2026-12-04"


def test_auto_assign_by_direction(app, sent):
    """Исполнитель сам: у вида один специалист — назначается; несколько — «любой из»; ручное назначение не трогается."""
    make_project()
    s1, s2, s3 = add_user("otk1", ROLE_QC), add_user("otk2", ROLE_QC), add_user("otk3", ROLE_QC)
    db.session.add_all([UserDuty(user_id=s1.id, duty="qc:ДСЦ"), UserDuty(user_id=s2.id, duty="qc:УЗК"),
                        UserDuty(user_id=s3.id, duty="qc:УЗК")])
    db.session.commit()
    login(app, "qc").get("/otk/journal")
    db.session.expire_all()
    assert chk("D-1", "ДСЦ").assignee_id == s1.id and chk("D-1", "УЗК").assignee_id is None
    page = login(app, "otk2").get("/otk/journal?f=all").data.decode()
    assert "любой из: <b>Otk2, Otk3</b>" in page and "D-1" in page
    assert "назначен: <b>Otk1</b>" in login(app, "otk1").get("/otk/journal?f=all").data.decode()


def test_vacation_reassign_by_it(app, sent):
    """Отпуск: IT снимает направление у специалиста — его открытые проверки этого вида переходят к другому."""
    from app.models import ROLE_IT

    make_project()
    s1, s2 = add_user("otk1", ROLE_QC), add_user("otk2", ROLE_QC)
    db.session.add(UserDuty(user_id=s1.id, duty="qc:ДСЦ"))
    db.session.commit()
    login(app, "qc").get("/otk/journal")
    assert chk("D-1", "ДСЦ").assignee_id == s1.id
    add_user("itx", ROLE_IT)
    it = login(app, "itx")
    base = {"full_name": "X", "role": ROLE_QC, "custom": "0", "duties_present": "1"}
    it.post(f"/admin/users/{s2.id}", data={**base, "username": "otk2", "duties": ["qc:ДСЦ"]})
    it.post(f"/admin/users/{s1.id}", data={**base, "username": "otk1"})          # у otk1 направление снято
    db.session.expire_all()
    assert chk("D-1", "ДСЦ").assignee_id == s2.id


def test_route_check_removed_when_work_gone(app, sent):
    make_project()
    qc = login(app, "qc")
    qc.get("/otk/journal")
    assert comp("D-1").otk_entry is not None
    # IT убирает ДСЦ и УЗК из журнала — пустые проверки убираются
    for code in ("ДСЦ", "УЗК"):
        db.session.get(OpConfig, code).qsp_tab = ""
    db.session.commit()
    qc.get("/otk/journal")
    db.session.expire_all()
    assert comp("D-1").otk_entry is None and OtkCheck.query.count() == 0
    assert OtkEntry.query.count() == 0
