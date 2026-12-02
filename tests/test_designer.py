"""Конструктор изделия: отдел «Конструкторский отдел», выбор технологом при загрузке и на странице проекта."""
import pytest

from app.extensions import db
from app.models import ROLE_DESIGN, Department, Product, ProjectFile, User
from tests.conftest import login
from tests.test_laser import COMP_FILE, add_user, add_worker, make_project


def test_design_department_exists(app):
    assert Department.query.filter_by(code=ROLE_DESIGN).one().name == "Конструкторский отдел"


def test_technologist_and_designer_on_project_and_laser(app, sent):
    p = make_project()
    pr = p.products[0]
    tech = User.query.filter_by(username="tech").one()
    tech.full_name = "Иван Технологов"
    db.session.add(ProjectFile(project=p, product=pr, original_name="a.xlsx", stored_name="x.xlsx", uploaded_by=tech))
    designer = add_user("kons", ROLE_DESIGN)
    other = add_worker("laser", "laser")
    db.session.commit()
    # технолог = кто загрузил; пока конструктор не выбран — «Исполнитель» из файла
    assert pr.technologist_name == "Иван Технологов" and pr.designer_name == "Veronica Baranova"

    c = login(app, "tech")
    page = c.get(f"/projects/{p.id}").data.decode()
    assert 'name="designer_id"' in page and ">Конструктор: Kons</option>" in page and "Laser</option>" not in page
    # чужой отдел выбрать нельзя
    c.post(f"/products/{pr.id}/designer", data={"designer_id": str(other.id)})
    db.session.expire_all()
    assert pr.designer is None
    c.post(f"/products/{pr.id}/designer", data={"designer_id": str(designer.id)})
    db.session.expire_all()
    assert pr.designer.username == "kons" and pr.designer_name == "Kons"
    page = c.get(f"/projects/{p.id}").data.decode()
    # у технолога конструктор показан выбранным в списке (без повтора текстом, дизайн 29)
    assert " selected>Конструктор: Kons</option>" in page and "<span>Технолог</span><b>Иван Технологов</b>" in page
    # видно в «Лазерной резке»
    page = login(app, "laser").get(f"/laser?project={p.id}").data.decode()
    assert "<i>Конструктор</i> Kons" in page
    # снять выбор; только технолог может менять
    c.post(f"/products/{pr.id}/designer", data={"designer_id": ""})
    db.session.expire_all()
    assert pr.designer is None
    assert login(app, "laser").post(f"/products/{pr.id}/designer",
                                    data={"designer_id": str(designer.id)}).status_code == 403


@pytest.mark.skipif(not COMP_FILE.exists(), reason="образец не найден")
def test_designer_chosen_on_import(app, sent):
    designer = add_user("kons", ROLE_DESIGN)
    c = login(app, "tech")
    with open(COMP_FILE, "rb") as f:
        r = c.post("/import", data={"file": (f, "comp.xlsx")}, content_type="multipart/form-data")
    preview = r.headers["Location"]
    page = c.get(preview).data.decode()
    assert 'name="designer_id"' in page and ">Kons</option>" in page
    c.post(preview + "/confirm", data={"mode": "add", "designer_id": str(designer.id)})
    pr = Product.query.one()
    assert pr.designer.username == "kons"
