"""Команда изделия — сварочный отдел (25.11.2026): инженер по сварке записывает себя, пока место свободно; руководитель
проекта своего заказа и руководитель сварочного отдела назначают инженера и координатора сварки (необязательно)."""
from app.extensions import db
from app.itp import link_project, project_svar
from app.models import Itp, Project, ProjectMember, User
from tests.conftest import login
from tests.test_itp import _setup, _user


def _order(app, u):
    mkt = login(app, "mkt")
    mkt.post("/itp/new", data={"number": "26300", "title": "Tank", "customer": "X", "cust_kind": "andritz"})
    i = Itp.query.filter_by(number="26300").one()
    mkt.post(f"/itp/{i.id}/team", data={"role_key": "pm", "user_id": u["pm"].id})
    p = Project(number="26300/01")
    db.session.add(p)
    db.session.flush()
    from flask_login import login_user

    with app.test_request_context():
        login_user(db.session.get(User, u["mkt"].id))
        link_project(p, i, u["mkt"], "manual")
        db.session.commit()
    return i, p


def test_pm_assigns_engineer_and_coordinator(app, sent):
    u = _setup(app)
    from app.models import ROLE_SVAR, Department, DeptRole

    if db.session.get(DeptRole, "svar_head") is None:  # роль руководителя (как в test_plan_load_backup)
        if Department.query.filter_by(code="svar_head").first() is None:
            db.session.add(Department(code="svar_head", name="Сварочный отдел — руководитель"))
        db.session.add(DeptRole(code="svar_head", parent_code=ROLE_SVAR, name="Руководитель", is_head=True))
        db.session.commit()
    head = _user("svh", "svar", "svar_head")
    i, p = _order(app, u)
    url = f"/itp/{i.id}/product-team/{p.id}"
    # сварщики видят заказ и кнопки «записать себя»
    html = login(app, "sv1").get(f"/itp/{i.id}?tab=routes").data.decode()
    assert "Записать себя на изделие" in html and "Записать себя координатором" in html
    # чужой РП не назначает; свой — назначает инженера и координатора
    assert login(app, "pm2").post(url, data={"role_key": "svar", "user_id": u["sv1"].id}).status_code in (403, 404)
    pm = login(app, "pm")
    assert "назначить инженера по сварке" in pm.get(f"/itp/{i.id}?tab=routes").data.decode()
    assert pm.post(url, data={"role_key": "svar", "user_id": u["sv1"].id}).status_code == 302
    db.session.expire_all()
    assert project_svar(p).user_id == u["sv1"].id
    # место занято — второй инженер записать себя не может
    assert login(app, "sv2").post(url, data={"role_key": "svar"}).status_code == 403
    # координатор необязателен: записывает себя sv2, руководитель отдела меняет на себя
    assert login(app, "sv2").post(url, data={"role_key": "svarc"}).status_code == 302
    assert login(app, "svh").post(url, data={"role_key": "svarc", "user_id": head.id}).status_code == 302
    db.session.expire_all()
    c = ProjectMember.query.filter_by(project_id=p.id, role_key="svarc").one()
    assert c.user_id == head.id
    assert "Координатор сварки" in pm.get(f"/itp/{i.id}?tab=team").data.decode()
    # не сварщика назначить нельзя
    assert pm.post(url, data={"role_key": "svar", "user_id": u["fit"].id}).status_code == 302
    db.session.expire_all()
    assert project_svar(p).user_id == u["sv1"].id
    # снять координатора — РП
    assert pm.post(url, data={"role_key": "svarc", "remove": "1"}).status_code == 302
    assert ProjectMember.query.filter_by(project_id=p.id, role_key="svarc").first() is None
    assert User.query.filter_by(username="sv2").one()
