"""Структура отделов (22.11.2026): отдел → роли (базовая «Сотрудник», «Руководитель», другие — IT; у каждой свои
закладки и права) → подгруппы (участки, бригады; свои закладки)."""
import pytest

from app.extensions import db
from app.menu import can
from app.models import (ROLE_BLANK, ROLE_IT, ROLE_LEAD, ROLE_PM, ROLE_QC, ROLE_SVAR, ROLE_TECH, ROLE_TECHHEAD,
                        ROLE_WELD, Department, DeptRole, ModuleAccess, Subgroup, User, UserOrg, UserRole)
from tests.conftest import login


@pytest.fixture
def it(app):
    u = User(username="it", role=ROLE_IT, full_name="it")
    u.set_password("password123")
    db.session.add(u)
    db.session.commit()
    return login(app, "it")


def _user(name, role, role_code=None, sg=None):
    u = User(username=name, role=role, full_name=name.capitalize())
    u.set_password("password123")
    db.session.add(u)
    db.session.flush()
    u.org = UserOrg(user_id=u.id, subgroup=sg)
    if role_code:
        u.dept_role = UserRole(user_id=u.id, role_code=role_code)
    db.session.commit()
    return u


def _sg(dept, name):
    return Subgroup.query.filter_by(dept_code=dept, name=name).one()


def test_seed_structure(app):
    """Новая база: роли «Руководитель» у производства, техотдела, заготовительного (права — копия отдела);
    подгруппы заготовительного — по списку владельца; в «Производстве» — «Слесарно-сборочная группа»."""
    names = {d.code: d.name for d in Department.query.all()}
    assert names[ROLE_WELD] == "Производство" and names[ROLE_LEAD] == "Производство — руководитель"
    assert names[ROLE_TECH] == "Технологический отдел" and names[ROLE_SVAR] == "Сварочный отдел"
    roles = {r.code: (r.parent_code, r.is_head, r.name) for r in DeptRole.query.all()}
    assert roles[ROLE_LEAD] == (ROLE_WELD, True, "Руководитель") and roles[ROLE_TECHHEAD][0] == ROLE_TECH
    assert roles["blank_head"] == (ROLE_BLANK, True, "Руководитель")
    blank = {a.module for a in ModuleAccess.query.filter_by(dept_code=ROLE_BLANK)}
    head = {a.module for a in ModuleAccess.query.filter_by(dept_code="blank_head")}
    # + «Нормы и загрузка» (нормы участка); 23.11.2026 — + ITP и «Логистика деталей» (мастер даёт задания логисту)
    assert blank and head - blank == {"load", "itp", "logist", "dkb", "stall"}  # 04.12.2026 — + «Зависшие» (мастер); 24.11.2026 — + «Канбан отдела» and blank <= head
    sgs = {s.name: {m.module for m in s.modules} for s in Subgroup.query.filter_by(dept_code=ROLE_BLANK)}
    assert sgs["Лазерная резка листовая"] == {"laser"} and sgs["Лазерная резка трубная"] == {"tube"}
    assert sgs["Механика"] == {"mach"} and sgs["Плазменная резка"] == {"plasma"}
    assert _sg(ROLE_WELD, "Слесарно-сборочная группа")


def test_roles_subgroups_rights(app):
    """Подгруппа: только её закладки; руководитель — набор своей роли; роль важнее подгруппы."""
    from app.fields import can_edit

    laser = _sg(ROLE_BLANK, "Лазерная резка листовая")
    worker = _user("ivan", ROLE_BLANK, sg=laser)
    master = _user("boss", ROLE_BLANK, role_code="blank_head")
    assert worker.access_code == ROLE_BLANK and worker.restricted and not worker.is_head
    assert worker.role_name == "Сотрудник"
    assert can(worker, "laser") and not can(worker, "launch") and not can(worker, "tube")
    assert can_edit("laser", "cut", worker) and not can_edit("launch", "go", worker)
    assert master.is_head and master.access_code == "blank_head" and master.role_name == "Руководитель"
    assert not master.restricted and can(master, "launch") and master.subgroup is None
    ModuleAccess.query.filter_by(dept_code="blank_head", module="metal").delete()
    db.session.commit()
    plain = _user("plain", ROLE_BLANK)
    assert not can(master, "metal") and can(plain, "metal")
    lead = _user("lead1", ROLE_LEAD)  # прежние: role lead = роль «Руководитель» «Производства»
    assert lead.is_head and lead.org_dept == ROLE_WELD and lead.role_label == "Производство"


def test_admin_roles(app, it):
    """IT: несколько ролей в отделе (Сотрудник 2 со своими закладками); руководитель — один; роль lead → role lead;
    подгруппа — только своего отдела; роль важнее подгруппы; удалить — только пустую роль."""
    r = it.post(f"/admin/departments/{ROLE_PM}/roles/add", data={"name": "Сотрудник 2"}, follow_redirects=True)
    assert "роль «Сотрудник 2» добавлена" in r.data.decode()
    r2 = DeptRole.query.filter_by(parent_code=ROLE_PM, name="Сотрудник 2").one()
    assert not r2.is_head and Department.query.filter_by(code=r2.code).one().name.endswith("— Сотрудник 2")
    it.post(f"/admin/departments/{ROLE_PM}/roles/add", data={"name": "Руководитель", "head": "1"})
    r = it.post(f"/admin/departments/{ROLE_PM}/roles/add", data={"name": "Второй", "head": "1"}, follow_redirects=True)
    assert "роль руководителя одна на отдел" in r.data.decode()
    # два сотрудника одного отдела — разные роли, разные закладки
    for name, code in (("pm1", ""), ("pm2", r2.code)):
        it.post("/admin/users", data={"username": name, "full_name": name, "role": ROLE_PM, "dept_role": code,
                                      "password": "password123"})
    pm1, pm2 = User.query.filter_by(username="pm1").one(), User.query.filter_by(username="pm2").one()
    assert pm1.role == pm2.role == ROLE_PM and pm1.role_name == "Сотрудник" and pm2.role_name == "Сотрудник 2"
    it.post(f"/admin/rights/{r2.code}", data={"mod": ["parch"]})
    assert can(pm2, "parch") and not can(pm2, "sum") and can(pm1, "sum") is (
        ModuleAccess.query.filter_by(dept_code=ROLE_PM, module="sum").first() is not None)
    # руководитель производства — роль lead
    lead = DeptRole.query.filter_by(parent_code=ROLE_WELD, is_head=True).one()
    it.post("/admin/users", data={"username": "p_boss", "full_name": "P", "role": ROLE_WELD, "dept_role": lead.code,
                                  "password": "password123"})
    assert User.query.filter_by(username="p_boss").one().role == ROLE_LEAD
    # роль чужого отдела не принимается — базовая «Сотрудник»
    it.post("/admin/users", data={"username": "qc_one", "full_name": "Q", "role": ROLE_QC, "dept_role": r2.code,
                                  "password": "password123"})
    q1 = User.query.filter_by(username="qc_one").one()
    assert q1.role == ROLE_QC and q1.dept_role_code is None
    # подгруппа своего отдела; роль важнее подгруппы
    fit = _sg(ROLE_WELD, "Слесарно-сборочная группа")
    it.post(f"/admin/rights/sg/{fit.id}", data={"mod": ["asm"]})
    it.post("/admin/users", data={"username": "fit1", "full_name": "F", "role": ROLE_WELD, "dept_role": "",
                                  "subgroup": str(fit.id), "password": "password123"})
    f1 = User.query.filter_by(username="fit1").one()
    assert f1.subgroup.id == fit.id and f1.subgroup_modules == {"asm"}
    # удалить роль с людьми нельзя, пустую — можно
    it.post(f"/admin/roles/{r2.code}/delete")
    assert db.session.get(DeptRole, r2.code) is not None
    it.post(f"/admin/users/{pm2.id}", data={"username": "pm2", "full_name": "pm2", "role": ROLE_PM, "dept_role": ""})
    it.post(f"/admin/roles/{r2.code}/delete")
    db.session.expire_all()
    assert db.session.get(DeptRole, r2.code) is None and not Department.query.filter_by(code=r2.code).first()
    page = it.get(f"/admin/departments?d={ROLE_WELD}").data.decode()
    assert "Слесарно-сборочная группа" in page and "Роли и люди" in page and "Руководитель" in page


def test_menu_card_shows_role(app):
    _user("boss", ROLE_BLANK, role_code="blank_head")
    page = login(app, "boss").get("/blanks").data.decode()
    assert "Руководитель" in page and "Заготовительный участок" in page
    _user("ivan", ROLE_BLANK, sg=_sg(ROLE_BLANK, "Лазерная резка листовая"))
    page = login(app, "ivan").get("/laser").data.decode()
    # карточка в меню убрана (22.11.2026): роль и подгруппа — в подсказке строки «кто вошёл» вверху
    assert "роль: Сотрудник" in page and "подгруппа: Лазерная резка листовая" in page


def test_individual_bookmarks(app, it):
    """«Индивидуальные»: закладки отдела + отмеченные лично; «как у отдела» — личные убираются."""
    it.post("/admin/users", data={"username": "pm_ind", "full_name": "PM", "role": ROLE_PM, "dept_role": "",
                                  "password": "password123"})
    u = User.query.filter_by(username="pm_ind").one()
    base = {a.module for a in ModuleAccess.query.filter_by(dept_code=ROLE_PM)}
    extra = "metal" if "metal" not in base else "goods"
    it.post(f"/admin/users/{u.id}", data={"username": "pm_ind", "full_name": "PM", "role": ROLE_PM, "dept_role": "",
                                          "custom": "2", "modules": [extra]})
    db.session.expire_all()
    assert u.bookmarks_mode == "extra" and u.extra_modules == {extra}
    assert can(u, extra) and all(can(u, m) for m in base)
    page = it.get("/admin/users").data.decode()
    assert "индивидуальные" in page
    it.post(f"/admin/users/{u.id}", data={"username": "pm_ind", "full_name": "PM", "role": ROLE_PM, "dept_role": "",
                                          "custom": "0"})
    db.session.expire_all()
    assert u.bookmarks_mode == "base" and not can(u, extra) or extra in base


def test_departments_page_warn_and_move(app, it):
    """«Отделы»: ⚠ — сотрудник без подгруппы там, где у подгрупп свои закладки; ↑ ↓ — порядок отделов."""
    _user("newbie", ROLE_BLANK)
    page = it.get(f"/admin/departments?d={ROLE_BLANK}").data.decode()
    assert "Без подгруппы: Newbie" in page and "Лазерная резка листовая" in page and "★ Руководитель" in page
    from app.catalog import org_departments

    names = [d.code for d in org_departments()]
    k = names.index(ROLE_BLANK)
    blank = Department.query.filter_by(code=ROLE_BLANK).one()
    r = it.post(f"/admin/departments/{blank.id}/move", data={"dir": "up"})
    assert r.status_code == 302 and f"d={ROLE_BLANK}" in r.headers["Location"]
    assert [d.code for d in org_departments()].index(ROLE_BLANK) == k - 1