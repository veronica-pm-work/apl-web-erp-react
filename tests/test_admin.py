"""Раздел IT: операции и отделы, отделы, права доступа, пользователи и пароли. Права — на сервере."""
import io
from pathlib import Path

import pytest
from openpyxl import Workbook

from app.extensions import db
from app.models import ROLE_BLANK, ROLE_IT, Department, ModuleAccess, Operation, User
from tests.conftest import login

CATALOG = Path(__file__).resolve().parents[2] / "files" / "работы (1).xlsx"


@pytest.fixture
def it(app):
    u = User(username="it", role=ROLE_IT, full_name="it")
    u.set_password("password123")
    db.session.add(u)
    db.session.commit()
    return login(app, "it")


def catalog_xlsx(rows):
    wb = Workbook()
    ws = wb.active
    ws.append(["Aktsiaselts APL Production"])
    ws.append(["Код", "Наименование", "Русское название", "Код группы", "Группа"])
    ws.append(["03", "TOOTMINE"])                                   # заголовок группы — пропускается
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def test_admin_only_for_it(app, it):
    page = it.get("/admin/operations").data.decode()
    for title in ("Операции и отделы", "Отделы", "Права доступа", "Пользователи и пароли"):
        assert title in page
    tech = login(app, "tech")
    for url in ("/admin/operations", "/admin/departments", "/admin/rights", "/admin/users", "/admin/users/1"):
        assert tech.get(url).status_code == 403, url
    assert tech.post("/admin/users", data={"username": "x1234", "role": "it", "password": "12345678"}).status_code == 403
    assert "Администрирование" not in tech.get("/").data.decode()


def test_catalog_import_group_03_and_departments(app, it):
    rows = [["ЛР", "Laser", "Лазерная резка", "03", "TOOTMINE"],
            ["ИC", "Static Testing", "Испытание статическое", "03", "TOOTMINE"],   # латинская C
            ["ВК(ЛР ТРУБ)", "Pipe", "Резка труб", "03", "TOOTMINE"],
            ["010037", "Other", "", "01", "OSTUTEENUSED"]]                      # другая группа
    r = it.post("/admin/operations/import", data={"file": (catalog_xlsx(rows), "работы.xlsx")},
                content_type="multipart/form-data", follow_redirects=True)
    assert "новых — 3" in r.data.decode()
    assert {o.code for o in Operation.query} == {"ЛР", "ИС", "ВК(ЛРТРУБ)", "ОТК"}  # ОТК — габаритный контроль (заводится сам)
    lr = Operation.query.filter_by(code="ЛР").one()
    assert lr.dept_code == ROLE_BLANK and not lr.dept_confirmed               # предварительно, как в каркасе
    ic = Operation.query.filter_by(code="ИС").one()
    # IT назначает отдел и сохраняет -> подтверждено
    it.post("/admin/operations/save", data={f"present_{lr.id}": 1, f"depts_{lr.id}": ROLE_BLANK, f"present_{ic.id}": 1, f"depts_{ic.id}": "qc"})
    db.session.expire_all()
    assert lr.dept_confirmed and ic.dept_code == "qc"
    # повторная загрузка без ИС: отдел ЛР не сбрасывается, ИС становится неактивной (не удаляется)
    it.post("/admin/operations/import", data={"file": (catalog_xlsx(rows[:1]), "w.xlsx")}, content_type="multipart/form-data")
    db.session.expire_all()
    assert lr.dept_confirmed and lr.dept_code == ROLE_BLANK and Operation.query.count() == 4
    assert not Operation.query.filter_by(code="ИС").one().active
    # кнопка «Применить» в строке: одна операция, сразу подтверждено, строка подсвечена
    r = it.post(f"/admin/operations/{ic.id}/dept", data={f"present_{ic.id}": 1, f"depts_{ic.id}": ROLE_BLANK, f"present_{lr.id}": 1})
    assert r.headers["Location"].endswith(f"?applied={ic.id}#op-{ic.id}")
    db.session.expire_all()
    assert ic.dept_code == ROLE_BLANK and ic.dept_confirmed and lr.dept_code == ROLE_BLANK   # другие строки не трогает
    assert 'class="hl"' in it.get(f"/admin/operations?applied={ic.id}").data.decode()
    # добавление вручную
    it.post("/admin/operations/add", data={"code": "КЛ", "name_ru": "Контроль лабораторный", "dept": "qc"})
    assert Operation.query.filter_by(code="КЛ").one().dept_confirmed


def test_operation_with_two_departments(app, it):
    """ВИК — Сварочный отдел и ОТК: каждый отдел отмечает своё, выполнено — когда отметили оба."""
    from app.models import Component, ComponentOperation, ComponentOperationMark, OperationDept, Product, Project
    rows = [["ВИК", "Visual inspection of welds (VT)", "Визуальный контроль сварных швов (VT)", "03", "TOOTMINE"]]
    it.post("/admin/operations/import", data={"file": (catalog_xlsx(rows), "w.xlsx")}, content_type="multipart/form-data")
    vik = Operation.query.filter_by(code="ВИК").one()
    r = it.post(f"/admin/operations/{vik.id}/dept",
                data={f"present_{vik.id}": 1, f"depts_{vik.id}": ["qc", "svar"]}, follow_redirects=True)
    assert "отделы применены — ОТК, Сварочный отдел" in r.data.decode()
    db.session.expire_all()
    assert vik.dept_codes == ["qc", "svar"] and vik.dept_confirmed       # порядок — как в списке отделов
    assert OperationDept.query.filter_by(dept_code="svar").count() == 1
    page = it.get("/admin/operations").data.decode()
    assert '<span class="chip s-w">ОТК</span> <span class="chip s-w">Сварочный отдел</span>' in page
    # отдел с этой операцией нельзя удалить, пока она назначена
    svar = Department.query.filter_by(code="svar").one()
    it.post(f"/admin/departments/{svar.id}/delete")
    assert db.session.get(Department, svar.id) is not None

    # отметки: сварщик — частично, ОТК — выполнено
    p = Project(number="T-1")
    pr = Product(project=p, code="X")
    comp = Component(nr="1", code="D-1", row_order=0)
    pr.components.append(comp)
    cop = ComponentOperation(code="ВИК", code_raw="ВИК")
    comp.ops.append(cop)
    db.session.add(p)
    db.session.commit()
    assert cop.state == "w"
    cop.marks.append(ComponentOperationMark(dept_code="svar"))
    db.session.commit()
    assert cop.state == "p"
    cop.marks.append(ComponentOperationMark(dept_code="qc"))
    db.session.commit()
    assert cop.state == "d"
    # снять все отделы
    it.post(f"/admin/operations/{vik.id}/dept", data={f"present_{vik.id}": 1})
    db.session.expire_all()
    assert vik.dept_codes == [] and vik.dept_code is None and not vik.dept_confirmed


@pytest.mark.skipif(not CATALOG.exists(), reason="образец работы.xlsx не найден")
def test_real_catalog_has_66_codes(app, it):
    it.post("/admin/operations/import", data={"file": (io.BytesIO(CATALOG.read_bytes()), "работы.xlsx")},
            content_type="multipart/form-data")
    assert Operation.query.count() == 67 and Operation.query.filter_by(code="ИС").count() == 1


def test_rights_matrix_controls_menu_and_server(app, it):
    store, qc = login(app, "store"), login(app, "qc")
    assert store.get("/acc").status_code == 200
    granted = {f"{a.module}:{a.dept_code}" for a in ModuleAccess.query}
    granted.discard("acc:storekeeper")       # забираем «Приёмку» у склада
    granted.add("sum:qc")                    # даём ОТК «Сводную»
    it.post("/admin/rights", data={"acc": sorted(granted)})
    assert store.get("/acc").status_code == 403
    page = qc.get("/").data.decode()
    assert "Сводная по изделиям" in page and ">Входной контроль ВК<" in page


def test_departments(app, it):
    it.post("/admin/departments/add", data={"name": "Гибка, вальцовка, правка"})
    d = Department.query.filter_by(name="Гибка, вальцовка, правка").one()
    it.post(f"/admin/departments/{d.id}/save", data={"name": "Гибка и вальцовка", "sort_order": "5"})
    assert db.session.get(Department, d.id).name == "Гибка и вальцовка"
    tech_dept = Department.query.filter_by(code="technologist").one()
    it.post(f"/admin/departments/{tech_dept.id}/delete")                     # системный — не удаляется
    assert db.session.get(Department, tech_dept.id) is not None
    it.post(f"/admin/departments/{d.id}/delete")
    assert db.session.get(Department, d.id) is None


def test_users_and_passwords(app, it):
    r = it.post("/admin/users", data={"username": "ivanov", "full_name": "Иванов", "role": "hr", "password": "123"},
                follow_redirects=True)
    assert "не короче 8" in r.data.decode() and User.query.filter_by(username="ivanov").count() == 0
    r = it.post("/admin/users", data={"username": "ivanov", "full_name": "Иванов", "role": "hr", "password": "secret123"})
    # новый пароль показан один раз в ответе, страница не кэшируется; в списке пользователей его потом нет
    assert "secret123" in r.data.decode() and r.headers["Cache-Control"] == "no-store"
    assert "secret123" not in it.get("/admin/users").data.decode()
    u = User.query.filter_by(username="ivanov").one()
    assert u.password_hash != "secret123" and u.check_password("secret123")   # хранится только хеш
    c = app.test_client()
    assert c.post("/login", data={"username": "ivanov", "password": "secret123"}).status_code == 302
    # смена пароля
    it.post(f"/admin/users/{u.id}", data={"username": "ivanov", "full_name": "Иванов", "role": "hr", "password": "newpass99"})
    db.session.expire_all()
    assert u.check_password("newpass99") and not u.check_password("secret123")
    # последнего IT нельзя перевести в другой отдел и удалить, себя удалить нельзя
    me = User.query.filter_by(username="it").one()
    it.post(f"/admin/users/{me.id}", data={"username": "it", "full_name": "", "role": "hr", "password": ""})
    it.post(f"/admin/users/{me.id}/delete")
    db.session.expire_all()
    assert me.role == ROLE_IT and db.session.get(User, me.id) is not None
    it.post(f"/admin/users/{u.id}/delete")
    assert User.query.filter_by(username="ivanov").count() == 0


def test_rights_by_department(app, it):
    """«Права доступа» по отделу: показывает модули отдела; сохранение меняет только этот отдел."""
    from app.models import ModuleAccess

    page = it.get("/admin/rights?dept=storekeeper").data.decode()
    assert "Так выглядит меню отдела" in page and 'name="mod"' in page
    other = {(a.module, a.dept_code) for a in ModuleAccess.query.filter(ModuleAccess.dept_code != "storekeeper")}
    it.post("/admin/rights/storekeeper", data={"mod": ["acc", "buy"]})
    assert {a.module for a in ModuleAccess.query.filter_by(dept_code="storekeeper")} == {"acc", "buy"}
    assert {(a.module, a.dept_code) for a in ModuleAccess.query.filter(ModuleAccess.dept_code != "storekeeper")} == other
    assert "Таблица всех отделов" in it.get("/admin/rights?view=table").data.decode()
