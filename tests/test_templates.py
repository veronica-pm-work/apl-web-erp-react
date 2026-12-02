"""Шаблоны модулей: права отделов на колонки (видит / изменяет) и свои колонки IT. Проверки — на сервере."""
import io

from openpyxl import load_workbook

from app.extensions import db
from app.models import (ROLE_IT, ROLE_LEAD, ROLE_WELD, CustomField, CustomValue, FieldAccess, Part, PartOrder, PartSheet, Project, User,
                        WorkOrder)
from tests.conftest import login


def add_user(name, role):
    u = User(username=name, role=role, full_name=name)
    u.set_password("password123")
    db.session.add(u)
    db.session.commit()
    return u


def project_with_part():
    p = Project(number="T-1")
    p.parts.append(Part(drawing_no="D-1", qty_plan=2, sheet=PartSheet(), order=PartOrder()))  # уже заказана
    db.session.add(p)
    db.session.commit()
    return p


def save_template(it, module, modes):
    """modes: {(поле, отдел): режим}; остальные клетки — «—»."""
    data = {f"m_{f}_{d}": m for (f, d), m in modes.items()}
    return it.post(f"/admin/templates/{module}", data=data)


def test_page_only_for_it_and_shows_builtin_columns(app, sent):
    add_user("it", ROLE_IT)
    page = login(app, "it").get("/admin/templates?module=orders").data.decode()
    assert "Шаблоны модулей" in page and "Бригада" in page and "Срок изготовления" in page
    assert 'name="m_brigade_lead"' in page
    assert login(app, "tech").get("/admin/templates").status_code == 403


def test_builtin_column_rights_enforced_on_server(app, sent):
    add_user("it", ROLE_IT)
    it, store, tech = login(app, "it"), login(app, "store"), login(app, "tech")
    p = project_with_part()
    part = p.parts[0]
    # по умолчанию кладовщик принимает
    assert "Принято</button>" in store.get("/acc").data.decode()
    # IT: кладовщик только видит «Принято», изменяет только технолог
    current = {(a.field, a.dept_code): a.mode for a in FieldAccess.query.filter_by(module="acc")}
    current[("received", "storekeeper")] = "view"
    save_template(it, "acc", current)
    assert "Принято</button>" not in store.get("/acc").data.decode()
    r = store.post(f"/projects/{p.id}/receive", data={"part_ids": part.id, "at": "2026-11-19T09:00"})
    assert r.status_code == 403 and db.session.get(Part, part.id).received_at is None
    tech.post(f"/projects/{p.id}/receive", data={"part_ids": part.id, "at": "2026-11-19T09:00"})
    assert db.session.get(Part, part.id).received_at is not None


def test_orders_brigade_and_deadline_separately(app, sent):
    add_user("it", ROLE_IT)
    add_user("lead", ROLE_LEAD)
    fitter = add_user("belov", ROLE_WELD)
    it, lead = login(app, "it"), login(app, "lead")
    p = project_with_part()
    # руководитель производства: бригаду изменяет, срок только видит
    save_template(it, "orders", {("brigade", "lead"): "edit", ("deadline", "lead"): "view"})
    lead.post(f"/orders/{p.id}", data={"fitters": [fitter.id], "deadline": "2026-12-01"})
    db.session.expire_all()
    assert [a.user_id for a in p.assignments] == [fitter.id]
    assert WorkOrder.query.count() == 0                         # срок не изменён — нет права
    # ни одного права на изменение — 403
    save_template(it, "orders", {("brigade", "lead"): "view", ("deadline", "lead"): "view"})
    assert lead.post(f"/orders/{p.id}", data={"fitters": []}).status_code == 403


def test_project_card_columns_by_department(app, sent):
    """Таблица изделия (Сводная → проект): технолог правит свои колонки, мастер заготовительного участка — свои."""
    from app.models import ROLE_BLANK, Component, Product
    add_user("master", ROLE_BLANK)
    p = Project(number="26108/01")
    pr = Product(project=p, code="56020074", name="Scrubber")
    c = Component(nr="4", code="26108.01.01.01.00.01", name="Plate", material="Plate s3", row_order=0)
    pr.components.append(c)
    db.session.add(p)
    db.session.commit()
    tech, master, store = login(app, "tech"), login(app, "master"), login(app, "store")

    page = master.get(f"/projects/{p.id}").data.decode()
    assert "26108.01.01.01.00.01" in page and "Режим правки" in page       # мастер видит таблицу и может править
    assert 'name="c-%d-serials"' % c.id in page and 'name="c-%d-material"' % c.id not in page
    master.post(f"/products/{pr.id}/components", data={f"c-{c.id}-serials": "661592", f"c-{c.id}-cert": "407201"})
    db.session.expire_all()
    assert (c.serials, c.cert) == ("661592", "407201")
    # материал — колонка технолога: мастер не может, даже подделав запрос
    assert master.post(f"/products/{pr.id}/components", data={f"c-{c.id}-material": "X"}).status_code == 403
    # технолог: материал и количество — да, серийные номера — нет; № чертежа не меняет никто
    tech.post(f"/products/{pr.id}/components", data={f"c-{c.id}-material": "Plate s4", f"c-{c.id}-qty": "2,5"})
    db.session.expire_all()
    assert c.material == "Plate s4" and c.qty == 2.5
    assert tech.post(f"/products/{pr.id}/components", data={f"c-{c.id}-serials": "1"}).status_code == 403
    assert tech.post(f"/products/{pr.id}/components", data={f"c-{c.id}-code": "NEW"}).status_code == 400
    r = tech.post(f"/products/{pr.id}/components", data={f"c-{c.id}-weight": "abc"}, follow_redirects=True)
    assert "нужно число" in r.data.decode()
    # кладовщику таблица изделия не показывается (нет «Сводной»), сохранить нельзя
    assert "26108.01.01.01.00.01" not in store.get(f"/projects/{p.id}").data.decode()
    assert store.post(f"/products/{pr.id}/components", data={f"c-{c.id}-note": "x"}).status_code == 403
    # IT в шаблоне может скрыть колонку от мастера и нельзя дать «Изменяет» на № чертежа
    add_user("it", ROLE_IT)
    it = login(app, "it")
    modes = {(a.field, a.dept_code): a.mode for a in FieldAccess.query.filter_by(module="sum")}
    modes[("cert", ROLE_BLANK)] = ""
    modes[("code", "technologist")] = "edit"
    save_template(it, "sum", {k: v for k, v in modes.items() if v})
    assert FieldAccess.query.filter_by(module="sum", field="code", dept_code="technologist").one().mode == "view"
    assert "Сертификат" not in master.get(f"/projects/{p.id}").data.decode()


def test_custom_column_added_by_it(app, sent):
    add_user("it", ROLE_IT)
    it, store, qc = login(app, "it"), login(app, "store"), login(app, "qc")
    p = project_with_part()
    part = p.parts[0]
    it.post("/admin/templates/acc/add", data={"label": "Номер плавки", "ftype": "text"})
    it.post("/admin/templates/acc/add", data={"label": "Масса, кг", "ftype": "number"})
    heat, mass = CustomField.query.order_by(CustomField.id).all()
    # по умолчанию кладовщик (есть доступ к «Приёмке») колонку только ВИДИТ — сохранить нельзя
    assert "Номер плавки" in store.get("/acc").data.decode()
    assert store.post(f"/field/{heat.id}/{part.id}", data={"value": "512949"}).status_code == 403
    # IT даёт кладовщику «Изменяет»
    modes = {(a.field, a.dept_code): a.mode for a in FieldAccess.query.filter_by(module="acc")}
    modes[(heat.key, "storekeeper")] = modes[(mass.key, "storekeeper")] = "edit"
    save_template(it, "acc", modes)
    store.post(f"/field/{heat.id}/{part.id}", data={"value": "512949", "next": "/acc"})
    assert CustomValue.query.filter_by(field_id=heat.id, entity_id=part.id).one().value == "512949"
    r = store.post(f"/field/{mass.id}/{part.id}", data={"value": "abc"}, follow_redirects=True)
    assert "нужно число" in r.data.decode() and CustomValue.query.filter_by(field_id=mass.id).count() == 0
    store.post(f"/field/{mass.id}/{part.id}", data={"value": "12,5"})
    assert CustomValue.query.filter_by(field_id=mass.id).one().value == "12.5"
    # ОТК без доступа к модулю «Приёмка» — не может, даже если подделать запрос
    assert qc.post(f"/field/{heat.id}/{part.id}", data={"value": "x"}).status_code == 403
    # значение в выгрузке Excel (лист «Детали ВК» файла проекта)
    tech = login(app, "tech")
    modes[(heat.key, "technologist")] = "view"
    save_template(it, "acc", modes)
    ws = load_workbook(io.BytesIO(tech.get(f"/export?project={p.id}").data))["Детали ВК"]
    assert ws.cell(5, 9).value == "Номер плавки" and ws.cell(6, 9).value == "512949"
    # удаление колонки удаляет и значения
    it.post(f"/admin/templates/field/{heat.id}/delete")
    assert CustomValue.query.filter_by(field_id=heat.id).count() == 0 and db.session.get(CustomField, heat.id) is None
