"""«Лазерная резка» (как в каркасе): ведомость заготовок по части проекта, «Вырезано», номер плавки."""
import io
from pathlib import Path

import pytest
from openpyxl import load_workbook

from app.extensions import db
from app.models import (ROLE_BLANK, ROLE_WELD, Component, ComponentOperation, Operation, Product, Project, User)
from app.production import parse_blank, parse_material
from tests.conftest import launch, login

COMP_FILE = Path(__file__).resolve().parents[2] / "files" / "Маршрут по компонентам.xlsx"


def add_user(name, role):
    u = User(username=name, role=role, full_name=name.capitalize())
    u.set_password("password123")
    db.session.add(u)
    db.session.commit()
    return u


def add_worker(name, module, position="Рабочий"):
    """Рабочий участка: отдел «Заготовительный участок» (как мастер), лично — только своя ведомость."""
    from app.models import ROLE_BLANK, UserModule, UserProfile

    u = add_user(name, ROLE_BLANK)
    db.session.add(UserProfile(user_id=u.id, position=position, custom_modules=True))
    db.session.add(UserModule(user_id=u.id, module=module))
    db.session.commit()
    return u


def make_project():
    op = Operation(code="ЛР", code_raw="ЛР", name_ru="Лазерная резка", dept_confirmed=True)
    op.set_depts([ROLE_BLANK])
    db.session.add(op)
    p = Project(number="26108/01")
    pr = Product(project=p, code="56020074", name="Scrubber", partner="Andritz AB", technologist="Veronica Baranova")
    data = [("4", "26108.01.01.01.00.01", "Plate EN1.4301 (AISI 304) s3 EN10028-7", "3760.4*1990", 1, ["ЛР", "Ф", "В", "С"]),
            ("32", "26108.01.01.00.18", "Plate EN1.4301 (AISI 304) s15", "Ø1400/Ø1140", 1, ["ЛР", "С"]),
            ("50", "26108.01.01.19.21", "Plate EN1.4301 (AISI 304) s5", "112*30", 12, ["ЛР", "КГ", "В", "С"]),
            ("19", "26108.01.01.00.10", "Round bar d40", "L=380", 1, ["П", "ПТ", "С"])]
    for nr, code, mat, blank, qty, ops in data:
        c = Component(nr=nr, code=code, material=mat, blank=blank, qty=qty, mat_note="чертеж", row_order=int(nr))
        pr.components.append(c)
        for i, o in enumerate(ops, 1):
            c.ops.append(ComponentOperation(code=o, code_raw=o, seq=i, qty_plan=qty))
    db.session.add(p)
    db.session.commit()
    launch(p)
    return p


def test_parse_material_and_blank():
    assert parse_material("Plate EN1.4301 (AISI 304) s3 EN10028-7") == ("Plate S3 EN10028-7", "1.4301", 3.0)
    assert parse_material("Plate EN1.4307 (AISI 304L) s3") == ("Plate S3", "1.4307", 3.0)
    assert parse_blank("3760.4*1990") == (3760.4, 1990.0)
    assert parse_blank("Ø1300/Ø1200") == ("Ø1300/Ø1200", "")


def test_laser_sheet_and_marks(app, sent):
    p = make_project()
    laser, welder = add_worker("laser", "laser"), add_user("welder", ROLE_WELD)
    me = login(app, "laser")
    assert me.get("/").headers["Location"] == "/laser"            # своя закладка
    menu = me.get("/laser").data.decode()
    assert "Лазерная резка" in menu and ">26108/01<" in menu.replace('<span class="n">3</span>', "")  # подпункт части
    page = me.get(f"/laser?project={p.id}").data.decode()
    # только детали с ЛР; разобраны стандарт, материал, толщина, размеры; следующая операция из маршрута
    assert "26108.01.01.01.00.01" in page and "26108.01.01.00.10" not in page
    assert "Plate S3 EN10028-7" in page and "1.4301" in page and "3760.4" in page and "Ø1400/Ø1140" in page
    assert '<span class="opc">Ф</span>' in page and '<span class="opc">КГ</span>' in page and "Andritz AB" in page and "Общие требования" in page
    op = ComponentOperation.query.join(Component).filter(Component.nr == "50", ComponentOperation.code == "ЛР").one()
    # частично: 5 из 12 -> в работе; всё -> готово, кто и когда
    me.post(f"/laser/{op.id}/cut", data={"qty": "5"})
    db.session.expire_all()
    assert op.state == "p" and op.qty_fact == 5 and op.done_at is None
    me.post(f"/laser/{op.id}/cut", data={"qty": "12"})
    db.session.expire_all()
    assert op.state == "d" and op.done_by.username == "laser" and op.done_at is not None
    r = me.post(f"/laser/{op.id}/cut", data={"qty": "13"}, follow_redirects=True)
    assert "от 0 до 12" in r.data.decode()
    # номер плавки
    me.post(f"/laser/{op.id}/heat", data={"heat": "512949"})
    db.session.expire_all()
    assert op.record.heat_no == "512949"
    # «Сводная» считает вырезанное
    assert "1 из 3" in login(app, "tech").get("/").data.decode()
    # выгрузка ведомости
    ws = load_workbook(io.BytesIO(me.get(f"/laser/export?project={p.id}").data)).active
    rows = list(ws.iter_rows(min_row=6, values_only=True))
    assert len(rows) == 3 and any(r[0] == "50" and r[10] == "512949" and r[11] == 12 for r in rows)
    # чужой отдел: нет модуля -> 403; технолог видит (по умолчанию нет модуля) -> 403
    welder_c = login(app, "welder")
    assert welder_c.get("/laser").status_code == 403
    assert welder_c.post(f"/laser/{op.id}/cut", data={"qty": "1"}).status_code == 403


def test_laser_sheet_summary(app, sent):
    """Кнопка «Материал»: список листов проекта (толщина, марка, стандарт) — без количеств, без прутка/профиля."""
    from app.production import laser_sheet_summary, _laser_rows

    p = make_project()
    pr = p.products[0]
    c = Component(nr="60", code="26108.01.01.00.60", material="Square bar 50*50 EN1.4404", blank="L=100", qty=2,
                  row_order=60)
    c.ops.append(ComponentOperation(code="ЛР", code_raw="ЛР", seq=1, qty_plan=2))
    pr.components.append(c)
    db.session.commit()
    add_worker("laser", "laser")
    me = login(app, "laser")
    assert "▦ Материал" in me.get(f"/laser?project={p.id}").data.decode()
    page = me.get(f"/laser?project={p.id}&view=mat").data.decode()
    assert "Листы в проекте" in page and "← Ведомость" in page and "Square bar" not in page
    s = laser_sheet_summary(_laser_rows(p))
    assert [(g["thick"], g["grade"]) for g in s] == [(3.0, "1.4301"), (5.0, "1.4301"), (15.0, "1.4301")]
    assert set(s[0]) == {"thick", "grade", "standard"}                      # никаких сумм


def test_mark_locked_for_other_worker(app, sent):
    """Кто первым отметил деталь — занял её: второй рабочий не может изменить, мастер — может (22.11.2026)."""
    p = make_project()
    add_worker("ivan", "laser")
    add_worker("petr", "laser")
    add_user("master", ROLE_BLANK)                                   # мастер: отдел blank без «своих закладок»
    op = ComponentOperation.query.join(Component).filter(Component.nr == "50", ComponentOperation.code == "ЛР").one()
    ivan, petr = login(app, "ivan"), login(app, "petr")
    ivan.post(f"/laser/{op.id}/cut", data={"qty": "5"})
    db.session.expire_all()
    assert op.qty_fact == 5 and op.done_by.username == "ivan"
    page = petr.get(f"/laser?project={p.id}").data.decode()
    assert "🔒 Ivan" in page                                         # у Петра — занято
    r = petr.post(f"/laser/{op.id}/cut", data={"qty": "12"}, follow_redirects=True)
    assert "отметку уже поставил Ivan" in r.data.decode()
    db.session.expire_all()
    assert op.qty_fact == 5 and op.done_by.username == "ivan"       # не изменилось
    r = petr.post(f"/laser/project/{p.id}/all", follow_redirects=True)  # «всё вырезано» тоже нельзя
    assert "уже начаты другим рабочим" in r.data.decode()
    ivan.post(f"/laser/{op.id}/cut", data={"qty": "8"})              # свою — можно
    db.session.expire_all()
    assert op.qty_fact == 8
    login(app, "master").post(f"/laser/{op.id}/cut", data={"qty": "12"})  # мастер исправляет любую
    db.session.expire_all()
    assert op.qty_fact == 12 and op.done_by.username == "master"


def test_station_mark_locked_for_other_worker(app, sent):
    """То же на ведомости участка (механика: несколько токарей на одной ведомости)."""
    from app.models import ROLE_BLANK as BL

    op = Operation(code="ПТ", code_raw="ПТ", name_ru="Токарная", dept_confirmed=True)
    op.set_depts([BL])
    db.session.add(op)
    p = Project(number="26300/01")
    pr = Product(project=p, code="1", name="Shaft", partner="X")
    c = Component(nr="1", code="S1", material="Round bar EN1.4301 d40", blank="L=380", qty=4, row_order=1)
    c.ops.append(ComponentOperation(code="ПТ", code_raw="ПТ", seq=1, qty_plan=4))
    pr.components.append(c)
    db.session.add(p)
    db.session.commit()
    launch(p)
    add_worker("t1", "mach")
    add_worker("t2", "mach")
    wop = c.ops[0]
    login(app, "t1").post(f"/blanks/mach/{wop.id}/done", data={"qty": "2"})
    t2 = login(app, "t2")
    assert "🔒 T1" in t2.get(f"/blanks/mach?project={p.id}").data.decode()
    r = t2.post(f"/blanks/mach/{wop.id}/done", data={"qty": "4"}, follow_redirects=True)
    assert "отметку уже поставил T1" in r.data.decode()
    db.session.expire_all()
    assert wop.qty_fact == 2 and wop.done_by.username == "t1"


def test_laser_without_cut_right_is_read_only(app, sent):
    from app.models import ROLE_LEAD
    p = make_project()
    add_user("lead", ROLE_LEAD)
    from app.models import ModuleAccess

    db.session.add(ModuleAccess(module="laser", dept_code="lead"))  # IT открыл закладку только для просмотра
    db.session.commit()
    lead = login(app, "lead")
    page = lead.get(f"/laser?project={p.id}").data.decode()
    assert "26108.01.01.01.00.01" in page and ">Отметить</button>" not in page and 'name="heat"' not in page
    op = ComponentOperation.query.filter_by(code="ЛР").first()
    assert lead.post(f"/laser/{op.id}/cut", data={"qty": "1"}).status_code == 403


@pytest.mark.skipif(not COMP_FILE.exists(), reason="образец не найден")
def test_real_file_all_laser_parts(app, sent):
    tech = login(app, "tech")
    r = tech.post("/import", data={"file": (io.BytesIO(COMP_FILE.read_bytes()), "mk.xlsx")}, content_type="multipart/form-data")
    tech.post(r.headers["Location"] + "/confirm", data={"mode": "add"})
    add_worker("laser", "laser")
    launch(Project.query.one())
    pid = Project.query.one().id
    page = login(app, "laser").get(f"/laser?project={pid}").data.decode()
    assert page.count('<tr id="l-') == 40                                     # все 40 деталей с ЛР
