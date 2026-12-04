"""«Плановые даты», «Нормы и загрузка», «Резервные копии» (22.11.2026)."""
import os

from app import create_app
from app.extensions import db
from app.models import ROLE_HR, ROLE_IT, ROLE_MARKETING, ROLE_PM, Notification, OpNorm, ProjectPlan, User
from tests.conftest import login
from tests.test_laser import make_project


def _u(name, role):
    u = User(username=name, role=role, full_name=name.capitalize())
    u.set_password("password123")
    db.session.add(u)
    db.session.commit()
    return u


def test_plan_dates_and_reminders(app, sent):
    from app.planning import facts, plan_reminders

    p = make_project()  # запущен мастером, работы ЛР
    _u("pm1", ROLE_PM)
    _u("mkt1", ROLE_MARKETING)
    pm = login(app, "pm1")
    page = pm.get("/plan").data.decode()
    assert "Плановые даты" in page and "26108/01" in page and "нет дат" in page
    assert facts(p)["launch"] is not None and facts(p)["coop"] == "na"
    r = pm.post(f"/plan/{p.id}", data={"launch": "2026-11-20", "blanks": "2026-11-25", "ship": "2026-12-10"})
    assert r.status_code == 302
    assert {x.milestone for x in ProjectPlan.query.filter_by(project_id=p.id)} == {"launch", "blanks", "ship"}
    # маркетинг тоже ставит; пустое поле — дата снимается
    login(app, "mkt1").post(f"/plan/{p.id}", data={"launch": "2026-11-20", "blanks": "", "ship": "2026-12-10"})
    assert {x.milestone for x in ProjectPlan.query.filter_by(project_id=p.id)} == {"launch", "ship"}
    # заготовка с прошедшей плановой датой и не сделана — «отстаёт»
    login(app, "mkt1").post(f"/plan/{p.id}", data={"launch": "2026-11-01", "blanks": "2026-11-02", "ship": "2026-12-10"})
    assert "отстаёт" in pm.get("/plan").data.decode()
    # напоминание: не все даты (сняли заготовку) — письмо РП и маркетингу, раз в неделю
    pm.post(f"/plan/{p.id}", data={"launch": "2026-11-01", "blanks": "", "ship": "2026-12-10"})
    app.config["NOTIFY_PM"], app.config["NOTIFY_MARKETING"] = "pm@apl.ee", "mkt@apl.ee"
    res = plan_reminders()
    assert {n.to_addr for n in res} == {"pm@apl.ee", "mkt@apl.ee"} and "не заданы плановые даты" in res[0].subject
    assert plan_reminders() == []  # в ту же неделю — повторно не уходит
    assert Notification.query.filter(Notification.kind.like("plan_missing:%")).count() == 2
    # технолог модуль не видит
    assert login(app, "tech").get("/plan").status_code == 403


def test_norms_and_load(app):
    from app.loadplan import summary

    make_project()
    _u("coord", ROLE_HR)
    _u("mkt1", ROLE_MARKETING)
    c = login(app, "coord")
    page = c.get("/load").data.decode()
    assert "Заполнить сегодня" in page and "ЛР" in page
    # ЛР по умолчанию — по формуле резки листа (толщина, размер): считается без норм
    s0 = summary()
    assert next(x for x in s0["codes"] if x["code"] == "ЛР")["basis"] == "sheet"
    assert next(r for r in s0["rows"] if r["id"] == "laser")["hours"] > 0
    # переключили на «минут на шт» — считается по норме
    c.post("/load/norms", data={"basis_ЛР": "piece", "norm_ЛР": "6"})
    assert db.session.get(OpNorm, "ЛР").minutes == 6
    c.post("/load/capacity", data={"people_laser": "2", "hours_laser": "8"})
    s = summary()
    laser = next(r for r in s["rows"] if r["id"] == "laser")
    assert laser["pcs"] == 14 and round(laser["hours"], 2) == round(14 * 6 / 60, 2) and laser["day"] == 16
    assert laser["cover"] == 100
    # параметр скорости — сохраняется, пусто — по умолчанию
    c.post("/load/params", data={"p_v3": "12"})
    from app.loadplan import params

    assert params()["v3"] == 12
    c.post("/load/params", data={"p_v3": ""})
    assert params()["v3"] == 10
    # маркетинг смотрит, но не меняет
    m = login(app, "mkt1")
    assert m.get("/load").status_code == 200
    assert m.post("/load/norms", data={"norm_ЛР": "1"}).status_code == 403
    # очистка в «Все нормы» снимает норму
    c.post("/load/norms", data={"norm_ЛР": "", "clear_ЛР": "1"})
    assert db.session.get(OpNorm, "ЛР") is None


def test_backup_module(tmp_path):
    a = create_app({"TESTING": True, "SECRET_KEY": "t", "WTF_CSRF_ENABLED": False,
                    "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'b.db'}", "BASE_URL": "http://t",
                    "UPLOAD_FOLDER": str(tmp_path / "uploads")})
    a.instance_path = str(tmp_path)
    with a.app_context():
        _u("it", ROLE_IT)
        it = login(a, "it")
        assert "Сделать копию сейчас" in it.get("/admin/backup").data.decode()
        it.post("/admin/backup/run", data={"files": "1"})
        files = os.listdir(tmp_path / "backups")
        assert any(f.endswith(".db") for f in files) and any(f.endswith(".zip") for f in files)
        name = next(f for f in files if f.endswith(".db"))
        assert it.get(f"/admin/backup/file/{name}").status_code == 200
        assert it.get("/admin/backup/file/..%2Fb.db").status_code == 404
        it.post("/admin/backup/wal")
        from app.backup import status

        assert status()["journal"].lower() == "wal" and status()["timeout"] == 15
        it.post(f"/admin/backup/file/{name}/delete")
        assert name not in os.listdir(tmp_path / "backups")
        db.session.remove()


def test_shipping_photo_and_lead_estimate(app, sent):
    """Отгрузка: склад отмечает «Упаковано» и «Отгружено» — факт этапа «Отгрузка»; за 5 дней до плановой отгрузки —
    письмо ОТК о фотографиях; руководитель производства даёт оценку сроков и получает просьбу, если её нет."""
    from datetime import date, timedelta

    from app.models import ROLE_LEAD, ROLE_STORE, ProjectShipment
    from app.planning import facts, plan_reminders
    from app.shipping import photo_reminders
    from app.timeutil import now_utc, to_local

    p = make_project()
    _u("pm1", ROLE_PM)
    _u("lead1", ROLE_LEAD)
    login(app, "pm1").post(f"/plan/{p.id}", data={"ship": (to_local(now_utc()).date() + timedelta(days=3)).isoformat()})
    app.config["NOTIFY_QC"], app.config["NOTIFY_LEAD"], app.config["NOTIFY_PM"] = "qc@apl.ee", "lead@apl.ee", "pm@apl.ee"
    res = photo_reminders()
    assert len(res) == 1 and res[0].to_addr == "qc@apl.ee" and "фотографии" in res[0].subject
    assert photo_reminders() == []
    # руководитель производства: письмо-просьба об оценке; оценка видна РП
    assert any(n.to_addr == "lead@apl.ee" for n in plan_reminders())
    lead = login(app, "lead1")
    lead_page = lead.get("/plan").data.decode()  # простой вид руководителя производства
    assert "К какой дате производство сделает" in lead_page and "нужна ваша оценка" in lead_page
    lead.post(f"/plan/{p.id}/lead", data={"lead": "2026-12-20", "note": "лазер загружен до 05.12"})
    assert "оценка дана" in lead.get("/plan?f=all").data.decode()
    page = login(app, "pm1").get("/plan").data.decode()
    assert "готовность к 20.12.2026" in page and "лазер загружен до 05.12" in page
    assert lead.post(f"/plan/{p.id}", data={"ship": "2026-12-01"}).status_code == 403  # даты ставят РП и маркетинг
    # склад: упаковано, отгружено — факт отгрузки
    st = login(app, "store")
    assert "Отгрузка" in st.get("/ship").data.decode()
    st.post(f"/ship/{p.id}/pack")
    st.post(f"/ship/{p.id}/ship", data={"on": "2026-11-30", "doc_no": "CMR 123", "reason": "тест: отгрузка при открытых работах"})
    sh = db.session.get(ProjectShipment, p.id)
    assert sh.packed_at and sh.shipped_on == date(2026, 11, 30) and sh.doc_no == "CMR 123"
    assert facts(p)["ship"] == date(2026, 11, 30)
    assert "CMR 123" in st.get("/ship?v=done").data.decode()
    assert login(app, "pm1").post(f"/ship/{p.id}/pack").status_code == 302  # 25.11.2026: РП тоже отмечает


def test_mailing_templates(app, sent):
    """«Рассылка»: IT видит все письма, меняет шаблон — письмо уходит с новым текстом; «Вернуть стандартный»."""
    from app.planning import plan_reminders

    p = make_project()
    _u("it", ROLE_IT)
    it = login(app, "it")
    page = it.get("/admin/mailing").data.decode()
    assert "Снабжению: в проекте есть детали ВК" in page and "ОТК: скоро отгрузка" in page and "адрес не задан" in page
    assert "{missing}" in it.get("/admin/mailing/plan_missing").data.decode()
    it.post("/admin/mailing/plan_missing", data={"subject": "Даты по {project}", "body": "Нет: {missing}. {неизвестно}"})
    app.config["NOTIFY_PM"] = "pm@apl.ee"
    n = plan_reminders()[0]
    assert n.subject == "Даты по 26108/01" and n.body.startswith("Нет: ") and "{неизвестно}" in n.body
    assert "шаблон изменён" in it.get("/admin/mailing").data.decode()
    it.post("/admin/mailing/plan_missing", data={"reset": "1"})
    from app.mailtpl import is_custom

    assert not is_custom("plan_missing")
    assert login(app, "tech").get("/admin/mailing").status_code == 403
    assert it.get("/admin/mailing/nope").status_code == 404


def test_norm_rights_by_area(app):
    """Нормы по участкам: руководитель заготовительного участка — коды участка и параметры резки, не сборку/сварку;
    руководитель сварочного отдела — сварку."""
    from app.models import ROLE_BLANK, ROLE_SVAR, ROLE_WELD, Component, ComponentOperation, DeptRole, UserOrg, UserRole

    p = make_project()
    pr = p.products[0]
    c = Component(nr="99", code="A-99", material="", qty=1, weight=10, row_order=99)
    c.ops += [ComponentOperation(code="СБО", code_raw="СБО", seq=1, qty_plan=1),
              ComponentOperation(code="СК", code_raw="СК", seq=2, qty_plan=1)]
    pr.components.append(c)
    db.session.add(DeptRole(code="svar_head", parent_code=ROLE_SVAR, name="Руководитель", is_head=True))
    db.session.commit()
    from app.catalog import _grant
    from app.models import ModuleAccess

    # руководителю заготовительного участка модуль и права выдаются при запуске; сварочному — как IT при создании роли
    db.session.add(ModuleAccess(module="load", dept_code="svar_head"))
    _grant("load", "norms_weld", "svar_head")
    db.session.commit()
    m = _u("mast", ROLE_BLANK)
    m.dept_role = UserRole(user_id=m.id, role_code="blank_head")
    w = _u("weldboss", ROLE_SVAR)
    w.dept_role = UserRole(user_id=w.id, role_code="svar_head")
    db.session.commit()
    mc = login(app, "mast")
    mc.post("/load/norms", data={"basis_ЛР": "piece", "norm_ЛР": "5", "norm_СБО": "2", "norm_СК": "3"})
    assert db.session.get(OpNorm, "ЛР").minutes == 5 and db.session.get(OpNorm, "СБО") is None
    assert db.session.get(OpNorm, "СК") is None
    assert mc.post("/load/params", data={"p_v3": "11"}).status_code == 302
    wc = login(app, "weldboss")
    wc.post("/load/norms", data={"norm_СК": "3", "norm_ЛР": "9"})
    assert db.session.get(OpNorm, "СК").minutes == 3 and db.session.get(OpNorm, "ЛР").minutes == 5
    assert wc.post("/load/params", data={"p_v3": "1"}).status_code == 403


def test_analytics_page(app, sent):
    """«Аналитика»: у IT открывается (с данными и без), у технолога — нет."""
    p = make_project()
    _u("it", ROLE_IT)
    it = login(app, "it")
    login(app, "tech")
    from app.models import ComponentOperation, Component

    op = ComponentOperation.query.join(Component).filter(Component.nr == "50", ComponentOperation.code == "ЛР").one()
    from app.timeutil import now_utc

    op.done_at, op.qty_fact = now_utc(), 12
    db.session.commit()
    for d in (30, 90, 365):
        page = it.get(f"/analytics?d={d}").data.decode()
        assert "Качество данных" in page and "Выработка участков" in page and "Кооперация ВК" in page
    assert "Лазерная резка" in page and "мало данных" in page
    assert login(app, "tech").get("/analytics").status_code == 403
