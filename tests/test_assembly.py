"""«Заказы в работе» (руководитель производства) и «Сборка» (слесарь-сборщик)."""
import io

from openpyxl import load_workbook

from app.extensions import db
from app.models import (ROLE_LEAD, ROLE_WELD, Assignment, Component, ComponentOperation, Operation, Product, Project,
                        User, WorkOrder)
from tests.conftest import login


def add_user(name, role):
    u = User(username=name, role=role, full_name=name.capitalize())
    u.set_password("password123")
    db.session.add(u)
    db.session.commit()
    return u


def make_project(number="26108/01"):
    """Изделие: 2 сборки (СБО) + 1 деталь (ЛР); СБО в справочнике — у слесарно-сборочной группы."""
    op = Operation(code="СБО", code_raw="СБО", name_ru="Слесарно-сборочная", dept_confirmed=True)
    op.set_depts([ROLE_WELD])
    db.session.add(op)
    p = Project(number=number)
    pr = Product(project=p, code="56020074", name="Scrubber", partner="Andritz AB", qty_text="1tk / 1kg")
    for nr, code, ops in (("1", "VX-1", ["СБО", "СК"]), ("2", "SHELL", ["СБО"]), ("3", "PLATE", ["ЛР", "С"])):
        c = Component(nr=nr, code=code, name=code, row_order=int(nr))
        pr.components.append(c)
        for i, o in enumerate(ops, 1):
            c.ops.append(ComponentOperation(code=o, code_raw=o, seq=i))
    db.session.add(p)
    db.session.commit()
    return p


def test_lead_assigns_brigade_and_deadline(app, sent):
    add_user("lead", ROLE_LEAD)
    f1, f2 = add_user("belov", ROLE_WELD), add_user("antonuk", ROLE_WELD)
    p = make_project()
    lead, tech = login(app, "lead"), login(app, "tech")
    page = lead.get("/orders").data.decode()
    assert "26108/01" in page and "Andritz AB" in page and "не назначена" in page and "0 из 2" in page
    lead.post(f"/orders/{p.id}", data={"fitters": [f1.id, f2.id], "deadline": "2026-12-01"})
    db.session.expire_all()
    assert {a.user.username for a in p.assignments} == {"belov", "antonuk"}
    assert WorkOrder.query.one().deadline.isoformat() == "2026-12-01"
    # снять одного из бригады
    lead.post(f"/orders/{p.id}", data={"fitters": [f1.id], "deadline": "2026-12-01"})
    assert Assignment.query.count() == 1
    # технолог не видит модуль (по умолчанию), назначать может только руководитель производства
    assert tech.get("/orders").status_code == 403
    assert tech.post(f"/orders/{p.id}", data={"fitters": [f2.id]}).status_code == 403
    # выгрузка в формате «Заказы в работе»
    r = lead.get("/orders/export")
    ws = load_workbook(io.BytesIO(r.data)).active
    assert [c.value for c in ws[1]][:6] == ["ЗАКАЗЫ", "КОЛ-ВО", "ЗАКАЗЧИК", "НАИМЕНОВАНИЕ", "БРИГАДА", "СРОК ИЗГОТОВЛЕНИЯ"]
    assert [c.value for c in ws[2]][:5] == ["26108/01", "1tk", "Andritz AB", "Scrubber", "Belov"]


def test_orders_inline_pick_fitter_and_comment(app, sent):
    add_user("lead", ROLE_LEAD)
    f1, f2 = add_user("belov", ROLE_WELD), add_user("antonuk", ROLE_WELD)
    p = make_project()
    lead = login(app, "lead")
    page = lead.get("/orders").data.decode()
    assert 'name="add_fitter"' in page and "+ добавить слесаря" in page and 'name="comment"' in page
    # выбрать слесаря в строке + комментарий -> «Применить»
    r = lead.post(f"/orders/{p.id}", data={"add_fitter": f1.id, "deadline": "", "comment": "Срочно, до пятницы"},
                  follow_redirects=True)
    assert "бригада: Belov" in r.data.decode() and "комментарий сохранён" in r.data.decode()
    lead.post(f"/orders/{p.id}", data={"add_fitter": f2.id})
    db.session.expire_all()
    assert {a.user.username for a in p.assignments} == {"belov", "antonuk"}
    assert p.order_comment.text == "Срочно, до пятницы" and p.order_comment.updated_by.username == "lead"
    # ✕ — убрать из бригады
    lead.post(f"/orders/{p.id}", data={"remove": f1.id})
    db.session.expire_all()
    assert [a.user.username for a in p.assignments] == ["antonuk"]
    # назначить можно только из Слесарно-сборочной группы
    r = lead.post(f"/orders/{p.id}", data={"add_fitter": User.query.filter_by(username="tech").one().id},
                  follow_redirects=True)
    assert "только сотрудника Слесарно-сборочной группы" in r.data.decode() and len(p.assignments) == 1
    # комментарий — в выгрузке; руководитель проекта видит, но не меняет
    ws = load_workbook(io.BytesIO(lead.get("/orders/export").data)).active
    assert ws.cell(1, 8).value == "КОММЕНТАРИЙ" and ws.cell(2, 8).value == "Срочно, до пятницы"
    add_user("pmuser", "pm")
    from app.models import ModuleAccess

    db.session.add(ModuleAccess(module="orders", dept_code="pm"))  # IT открыл закладку только для просмотра
    db.session.commit()
    pm = login(app, "pmuser")
    assert "Срочно, до пятницы" in pm.get("/orders").data.decode() and 'name="comment"' not in pm.get("/orders").data.decode()
    assert pm.post(f"/orders/{p.id}", data={"comment": "x"}).status_code == 403


def test_fitter_sees_only_assemblies_and_marks_them(app, sent):
    add_user("lead", ROLE_LEAD)
    fitter, other = add_user("belov", ROLE_WELD), add_user("petrov", ROLE_WELD)
    p = make_project()
    from tests.conftest import parts_ready

    parts_ready(p)
    make_project_other = Project(number="99999/01")
    db.session.add(make_project_other)
    db.session.commit()
    login(app, "lead").post(f"/orders/{p.id}", data={"fitters": [fitter.id]})
    me, stranger = login(app, "belov"), login(app, "petrov")

    assert me.get("/").headers["Location"] == "/assembly"           # своя закладка
    page = me.get("/assembly").data.decode()
    assert "VX-1" in page and "SHELL" in page and "PLATE" not in page  # только сборки
    assert "0 из 2" in page
    assert "Вызвать ОТК" in page  # 25.11.2026: ОТК — прямо в строке сборки
    assert "VX-1" not in stranger.get("/assembly").data.decode()      # не назначен — не видит

    sbo = ComponentOperation.query.join(Component).filter(Component.code == "VX-1", ComponentOperation.code == "СБО").one()
    assert stranger.post(f"/assembly/{sbo.id}", data={"done": "1"}).status_code == 403   # чужой заказ
    me.post(f"/assembly/{sbo.id}", data={"done": "1"})
    db.session.expire_all()
    assert sbo.state == "d" and sbo.marks[0].done_by.username == "belov"
    page = me.get("/assembly").data.decode()
    assert "✓ сделано" in page and "1 из 2" in page
    # отметку видит технолог в карточке проекта и «Сводная»
    assert "отметил" in login(app, "tech").get(f"/projects/{p.id}").data.decode()
    # вторая сборка — заказ уходит в «Завершённые»
    shell = ComponentOperation.query.join(Component).filter(Component.code == "SHELL").one()
    me.post(f"/assembly/{shell.id}", data={"done": "1"})
    page = me.get("/assembly").data.decode()
    assert "Завершённые заказы" in page and "1 — все сборки готовы" in page
    # снять отметку
    me.post(f"/assembly/{shell.id}", data={"done": "0"})
    db.session.expire_all()
    assert shell.state == "w"
    # если СБО в справочнике не у отдела слесаря — отметить нельзя
    Operation.query.filter_by(code="СБО").one().set_depts(["qc"])
    db.session.commit()
    r = me.post(f"/assembly/{shell.id}", data={"done": "1"}, follow_redirects=True)
    assert "не назначена вашему отделу" in r.data.decode() and not shell.marks


def test_summary_counts_marks(app, sent):
    fitter = add_user("belov", ROLE_WELD)
    p = make_project()
    from tests.conftest import parts_ready

    parts_ready(p)
    db.session.add(Assignment(project=p, user=fitter))
    db.session.commit()
    me = login(app, "belov")
    for c in ComponentOperation.query.filter_by(code="СБО"):
        me.post(f"/assembly/{c.id}", data={"done": "1"})
    page = login(app, "tech").get("/").data.decode()
    assert "2 из 2" in page and "3 из 5" in page  # «Сборки»: обе СБО; «Все работы»: 3 из 5 (СБО, СК за ней — вместе, СБО)
