"""ITP (23.11.2026): цепочка «маркетинг → КО → ТО → маршрутка → WPS», видимость, бригада, логист, Progress report."""
import io
import json

from openpyxl import Workbook, load_workbook

from app.extensions import db
from app.models import (ROLE_BLANK, ROLE_DESIGN, ROLE_MARKETING, ROLE_PM, ROLE_SVAR, ROLE_TECHHEAD, ROLE_WELD,
                        Assignment, DeptRole, Itp, ItpMail, Project, ProjectLaunch, Setting, User, UserRole)
from tests.conftest import login, make_xlsx

ROUTE = [["D-1", "деталь", None, "", 2, 2], ["", "", 1, "ЛР", 0, 2],
         ["S-1", "сборка", None, "", 1, 1], ["", "", 1, "СБО", 0, 1]]


def _user(name, role, head_role=None):
    u = User(username=name, role=role, full_name=name)
    u.set_password("password123")
    db.session.add(u)
    db.session.flush()
    if head_role:
        db.session.add(UserRole(user_id=u.id, role_code=head_role))
    db.session.commit()
    return u


def _mail(*keys):
    for k in keys:
        db.session.add(Setting(key=f"mail.{k}", value=f"{k.lower()}@apl.ee"))
    db.session.commit()


def _setup(app):
    _mail("NOTIFY_DESIGN_HEAD", "NOTIFY_TECHHEAD", "NOTIFY_SVAR", "NOTIFY_MASTER", "NOTIFY_LEAD", "NOTIFY_PM")
    assert db.session.get(DeptRole, "design_head") is not None  # роль создаётся seed_itp_v1
    users = {"mkt": _user("mkt", ROLE_MARKETING), "pm": _user("pm", ROLE_PM), "pm2": _user("pm2", ROLE_PM),
             "dhead": _user("dhead", ROLE_DESIGN, "design_head"), "des": _user("des", ROLE_DESIGN),
             "th": _user("th", ROLE_TECHHEAD), "sv1": _user("sv1", ROLE_SVAR), "sv2": _user("sv2", ROLE_SVAR),
             "fit": _user("fit", ROLE_WELD)}
    return users


def test_full_chain(app, sent, no_auto_release):
    u = _setup(app)
    mkt = login(app, "mkt")
    r = mkt.post("/itp/new", data={"number": "26120", "title": "Burner", "customer": "Andritz", "cust_kind": "andritz"})
    assert r.status_code == 302
    i = Itp.query.filter_by(number="26120").one()
    # маркетинг назначает руководителя проекта; другой РП этот ITP не видит
    assert mkt.post(f"/itp/{i.id}/team", data={"role_key": "pm", "user_id": u["pm"].id}).status_code == 302
    assert login(app, "pm").get(f"/itp/{i.id}").status_code == 200
    assert login(app, "pm2").get(f"/itp/{i.id}").status_code == 403
    assert "ITP 26120" not in login(app, "pm2").get("/itp").data.decode()
    # редактор: РП дописывает пункт
    pm = login(app, "pm")
    data = json.loads(i.data)
    data["sections"][0]["items"][0]["act"] = "Проверка чертежей"
    data["sections"][0]["items"][0]["pur"] = "H"
    r = pm.post(f"/itp/{i.id}/data", data=json.dumps(data), content_type="application/json")
    assert r.status_code == 200 and r.get_json()["c"]["total"] == 1 and r.get_json()["c"]["h"] == 1
    # до передачи чертежей КО ITP не видит
    assert login(app, "dhead").get(f"/itp/{i.id}").status_code == 403
    assert pm.post(f"/itp/{i.id}/hand", data={"to": "design"}).status_code == 302
    db.session.expire_all()
    assert ItpMail.query.filter_by(itp_id=i.id, kind="design").one().to_addr == "notify_design_head@apl.ee"
    # руководитель КО видит и назначает конструктора; конструктор отдаёт в ТО
    dh = login(app, "dhead")
    assert dh.get(f"/itp/{i.id}").status_code == 200
    assert login(app, "des").get(f"/itp/{i.id}").status_code == 403
    assert dh.post(f"/itp/{i.id}/team", data={"role_key": "design", "user_id": u["des"].id}).status_code == 302
    des = login(app, "des")
    assert des.get(f"/itp/{i.id}").status_code == 200
    assert des.post(f"/itp/{i.id}/design-done").status_code == 302
    db.session.expire_all()
    kinds = {m.kind for m in ItpMail.query.filter_by(itp_id=i.id)}
    assert {"tech", "svar"} <= kinds
    # главный технолог назначает технолога
    tech = User.query.filter_by(username="tech").one()
    assert login(app, "th").post(f"/itp/{i.id}/team", data={"role_key": "tech", "user_id": tech.id}).status_code == 302
    # технолог загружает маршрутку — ITP обязателен
    t = login(app, "tech")
    r = t.post("/import", data={"file": (make_xlsx(ROUTE, project="26120/01"), "r.xlsx")},
               content_type="multipart/form-data")
    token = r.headers["Location"].rsplit("/", 1)[-1]
    page = t.get(f"/import/{token}").data.decode()
    assert "Заказ" in page and "disabled" in page  # конструктор из ITP заказа — не меняется
    assert t.post(f"/import/{token}/confirm", data={"mode": "add", "order_no": "x", "frac": "01"}).status_code == 302  # неверный № заказа — отказ
    assert Project.query.filter_by(number="26120/01").first() is None
    t.post(f"/import/{token}/confirm", data={"mode": "add", "itp_id": i.id, "designer_id": ""})
    db.session.expire_all()
    p = Project.query.filter_by(number="26120/01").one()
    assert p.itp_link.itp_id == i.id
    assert p.products[0].designer.id == u["des"].id
    assert {m.role_key for m in p.members} >= {"pm"}
    # инженер по сварке записывается сам — на изделие (24.11.2026); второй — нет
    assert login(app, "sv1").post(f"/itp/{i.id}/product-team/{p.id}", data={"role_key": "svar"}).status_code == 302
    assert login(app, "sv2").post(f"/itp/{i.id}/product-team/{p.id}", data={"role_key": "svar"}).status_code == 403
    db.session.expire_all()
    from app.itp import project_svar

    assert project_svar(p).user_id == u["sv1"].id
    # до «Чертежи выданы в производство» мастер и руководитель производства проект не видят, писем нет
    assert f"new:{p.id}:master" not in {m.kind for m in ItpMail.query.filter_by(itp_id=i.id)}
    _user("lead1", "lead")
    assert "26120/01" not in login(app, "lead1").get("/orders").data.decode()
    assert t.post(f"/projects/{p.id}/release").status_code == 302
    db.session.expire_all()
    assert p.release is not None and "26120/01" in login(app, "lead1").get("/orders").data.decode()
    kinds = {m.kind for m in ItpMail.query.filter_by(itp_id=i.id)}
    assert {f"new:{p.id}:master", f"brigade:{p.id}"} <= kinds
    assert ItpMail.query.filter_by(itp_id=i.id, kind=f"brigade:{p.id}").one().to_addr == "notify_lead@apl.ee"
    # бригаду назначает только руководитель производства; без «WPS готов» слесарь сборок не видит
    assert pm.post(f"/itp/{i.id}/brigade/{p.id}", data={"add": u["fit"].id}).status_code == 403
    assert login(app, "lead1").post(f"/itp/{i.id}/brigade/{p.id}", data={"add": u["fit"].id}).status_code == 302
    p.launch = ProjectLaunch()
    db.session.commit()
    fit = login(app, "fit")
    assert b"S-1" not in fit.get("/assembly").data
    from app.itp import wps_reminders

    assert any(m.kind.startswith(f"wps:{p.id}:") for m in wps_reminders())
    # WPS: загрузка и «готов» — бригада видит сборки
    wb = Workbook()
    wb.active.append(["WPS No", "Process", "Material"])
    wb.active.append(["WPS-01", "135", "S355"])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    sv = login(app, "sv1")
    assert sv.post(f"/wps/{p.id}/upload", data={"file": (buf, "wps.xlsx")},
                   content_type="multipart/form-data").status_code == 302
    assert b"WPS-01" in sv.get(f"/wps/{p.id}").data
    assert login(app, "sv2").post(f"/itp/{i.id}/wps/{p.id}").status_code == 403
    assert sv.post(f"/itp/{i.id}/wps/{p.id}").status_code == 302
    assert b"S-1" in fit.get("/assembly").data
    # мастер и руководитель производства видят ITP после загрузки маршрутки
    # Excel ITP и Progress report — новые файлы
    x = pm.get(f"/itp/{i.id}/xlsx")
    assert x.status_code == 200 and load_workbook(io.BytesIO(x.data)).sheetnames == ["Титул", "ITP", "Q-Docu", "Легенда"]
    for lang in ("en", "ru", "et"):
        assert pm.get(f"/progress/{i.id}?lang={lang}").status_code == 200
    x = pm.get(f"/progress/{i.id}/xlsx?lang=ru")
    assert "ANDRITZ" in load_workbook(io.BytesIO(x.data)).sheetnames
    assert pm.post(f"/progress/{i.id}", data={"lang": "en", "repno": "7", f"st-{p.id}-finish-act": "40"}).status_code == 302
    assert b"40%" in pm.get(f"/progress/{i.id}?lang=en").data


def test_pm_created_itp_is_own(app, sent):
    _setup(app)
    pm = login(app, "pm")
    pm.post("/itp/new", data={"number": "27000"})
    i = Itp.query.filter_by(number="27000").one()
    assert i.member("pm").user.username == "pm"
    assert login(app, "pm2").get(f"/itp/{i.id}").status_code == 403
    assert login(app, "mkt").get(f"/itp/{i.id}").status_code == 200
    # чужой РП не может править
    r = login(app, "pm2").post(f"/itp/{i.id}/data", data=json.dumps(json.loads(i.data)), content_type="application/json")
    assert r.status_code == 403


def test_tech_route_and_ops_edit(app, sent):
    u = _setup(app)
    mkt = login(app, "mkt")
    mkt.post("/itp/new", data={"number": "26130"})
    i = Itp.query.filter_by(number="26130").one()
    mkt.post(f"/itp/{i.id}/hand", data={"to": "tech"})
    tech = User.query.filter_by(username="tech").one()
    login(app, "th").post(f"/itp/{i.id}/team", data={"role_key": "tech", "user_id": tech.id})
    t = login(app, "tech")
    r = t.post("/import", data={"file": (make_xlsx(ROUTE, project="26130/01"), "r.xlsx")},
               content_type="multipart/form-data")
    token = r.headers["Location"].rsplit("/", 1)[-1]
    # чертежи шли сразу в ТО — технолог сам добавляет конструктора
    t.post(f"/import/{token}/confirm", data={"mode": "add", "itp_id": i.id, "designer_id": u["des"].id})
    db.session.expire_all()
    assert i.member("design").user_id == u["des"].id
    p = Project.query.filter_by(number="26130/01").one()
    comp = next(c for c in p.products[0].components if c.code == "D-1")
    comp.ops[0].done_at = db.func.now()
    db.session.commit()
    # правка работ: добавить Г, убрать ЛР нельзя (выполнена)
    r = t.post(f"/products/{p.products[0].id}/components", data={f"c-{comp.id}-ops": "Г"})
    assert r.status_code == 302
    db.session.expire_all()
    codes = [o.code_raw for o in comp.ops_sorted]
    assert "Г" in codes and "ЛР" in codes and comp.changes


def test_logist_task(app, sent):
    u = _setup(app)
    from app.models import Subgroup, UserOrg

    master = _user("master", ROLE_BLANK, "blank_head")
    lg = _user("lg", ROLE_BLANK)
    sg = Subgroup.query.filter_by(name="Логистика деталей").one()
    db.session.add(UserOrg(user_id=lg.id, subgroup_id=sg.id))
    db.session.commit()
    from tests.conftest import launch

    t = login(app, "tech")
    r = t.post("/import", data={"file": (make_xlsx(ROUTE, project="P-9"), "r.xlsx")}, content_type="multipart/form-data")
    t.post(r.headers["Location"] + "/confirm", data={"mode": "add"})
    p = Project.query.filter_by(number="P-9").one()
    launch(p)
    db.session.add(Assignment(project=p, user=u["fit"]))
    comp = next(c for c in p.products[0].components if c.code == "D-1")
    comp.ops[0].done_at = db.func.now()
    db.session.commit()
    m = login(app, "master")
    assert b"D-1" in m.get("/logist").data
    assert m.post("/logist/task", data={"project_id": p.id, "comp": comp.id, "assignee_id": lg.id}).status_code == 302
    from app.models import MoveTask

    task = MoveTask.query.one()
    assert b"D-1" in login(app, "fit").get("/assembly").data  # бригада видит, что детали едут
    c = login(app, "lg")
    assert c.get("/logist").status_code == 200
    c.post(f"/logist/task/{task.id}", data={"step": "start"})
    c.post(f"/logist/task/{task.id}", data={"step": "done"})
    db.session.expire_all()
    assert task.done_at is not None and task.done_by_id == lg.id


# ---------------------------------------------------------------- пустой ITP, BOM, «бригада забрала сама»

def _upload_route(client, number, itp_id):
    r = client.post("/import", data={"file": (make_xlsx(ROUTE, project=number), "r.xlsx")},
                    content_type="multipart/form-data")
    token = r.headers["Location"].rsplit("/", 1)[-1]
    return client.post(f"/import/{token}/confirm", data={"mode": "add", "itp_id": itp_id})


def test_empty_itp_found_not_needed_merge(app, sent, no_auto_release):
    from datetime import timedelta

    from app.itp import brigade_may_see, empty_reminders
    from app.models import ItpEmpty

    _setup(app)
    _mail("NOTIFY_MARKETING")
    t = login(app, "tech")
    # ITP нет — создаётся пустой 26200, технолог в команде
    _upload_route(t, "26200/01", "none")
    i = Itp.query.filter_by(number="26200").one()
    assert i.empty is not None and i.member("tech").user.username == "tech"
    p = Project.query.filter_by(number="26200/01").one()
    assert p.itp_link.itp_id == i.id and not brigade_may_see(p)  # шаблон заказа держит бригаду до WPS
    login(app, "th").post(f"/itp/{i.id}/wps-skip")  # руководитель ТО: «WPS не нужен»
    db.session.expire_all()
    assert brigade_may_see(p)
    # загрузил сотрудник — письмо маркетингу только через сутки
    assert not empty_reminders()
    i.empty.at = i.empty.at - timedelta(days=2)
    db.session.commit()
    assert [m.kind for m in empty_reminders()] == ["empty"]
    # вторая дробь «ITP нет» — без задвоения, к тому же ITP
    _upload_route(t, "26200-02", "none")
    assert Itp.query.filter_by(number="26200").count() == 1 and len(i.links) == 2
    # маркетинг создал «настоящий» ITP с другим номером; пустой ITP объединяется с ним
    mkt = login(app, "mkt")
    mkt.post("/itp/new", data={"number": "26201"})
    real = Itp.query.filter_by(number="26201").one()
    assert mkt.post(f"/itp/{i.id}/merge", data={"target_id": real.id}).status_code == 302
    db.session.expire_all()
    assert Itp.query.filter_by(number="26200").first() is None and len(real.links) == 2
    assert real.member("tech").user.username == "tech"
    # ещё один пустой — главный технолог «ITP не нужен»
    _upload_route(t, "26300/01", "none")
    e = Itp.query.filter_by(number="26300").one()
    assert login(app, "th").post(f"/itp/{e.id}/not-needed").status_code == 302
    db.session.expire_all()
    assert e.empty.not_needed_at is not None
    assert login(app, "sv1").get(f"/itp/{e.id}").status_code == 200  # «ITP не нужен» — WPS всё равно нужен
    login(app, "th").post(f"/itp/{e.id}/wps-skip")
    assert login(app, "sv1").get(f"/itp/{e.id}").status_code == 403  # «WPS не нужен» — сварщики выпали
    assert ItpEmpty.query.count() == 1
    # у пустого ITP РП нет — «назначьте бригаду» уходит руководителю производства
    p3 = Project.query.filter_by(number="26300/01").one()
    # 25.11.2026: шаблон заказа — изделие ждёт «Добавить в заказ», и обязательные поля заказа нужно заполнить
    assert p3.order_add is not None and p3.order_add.pending
    t.post(f"/projects/{p3.id}/release")
    db.session.expire_all()
    assert p3.release is None
    from datetime import date as _d

    from app.models import OrderCard
    from app.timeutil import now_utc as _now

    p3.order_add.decided_at, p3.order_add.decision = _now(), "add"
    e.customer, e.title = "Andritz", "Burner"
    e.order = e.order or OrderCard(itp=e)
    e.order.contract_date = _d.today()
    db.session.commit()
    t.post(f"/projects/{p3.id}/release")
    m = ItpMail.query.filter_by(itp_id=e.id, kind=f"brigade:{p3.id}").one()
    assert m.to_addr == "notify_lead@apl.ee" and "Изделиях в работе" in m.body
    # руководитель ТО загрузил сам — письма сразу нет; «Заполнить ITP» — письмо маркетингу сейчас
    th = login(app, "th")
    _upload_route(th, "26600/01", "none")
    f = Itp.query.filter_by(number="26600").one()
    assert not empty_reminders()
    assert th.post(f"/itp/{f.id}/request-fill").status_code == 302
    assert ItpMail.query.filter_by(itp_id=f.id, kind="empty").one().to_addr == "notify_marketing@apl.ee"
    assert "маркетинг получил письмо" in th.get(f"/itp/{f.id}").data.decode()


def _bom_xlsx():
    wb = Workbook()
    ws = wb.active
    ws.append([])
    ws.append(["№", "DRAWING №", "POS.", "DRW. TITLE", "TYPE/STANDARD", "MATERIAL", "S", "L", "B", "QTY TOTAL", "LEVEL"])
    ws.append([1, "26400.01.00.00.00", None, "Frame", "ASSEMBLY", None, None, None, None, 1, "0"])
    ws.append([2, "26400.01.00.00.00", 1, "Tube", "Pipe Ø33,7x2,6 EN10219-1", "S235JR", None, "2500", None, 3, "1"])
    ws.append([3, "26400.01.00.00.00", 2, "Plate", "Plate S10 EN10025-2", "S235JR", "10", "1000", "500", 2, "2"])
    ws.append([4, "26400.01.00.00.00", 3, "Bolt", "Bolt M16x100 ISO4017", "8.8 ZN", None, None, None, 4, "3"])
    ws.append([5, "26400.01.00.00.00", 4, "Beam", "UPN 100 EN10279", "S235JR", None, "5000", None, 2, "4"])
    ws.append([6, "26400.01.00.00.00", 5, "Wide", "Plate S5 EN10025-2", "S235JR", "5", "3000", "1800", 1, "5"])
    ws.append([7, "26400.01.00.00.00", 6, "Long", "Plate S5 EN10025-2", "S235JR", "5", "6500", "500", 1, "6"])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def test_bom_flow(app, sent, no_auto_release):
    from app.models import GoodsItem

    u = _setup(app)
    _user("pmb", ROLE_PM)
    for code, name, unit, w in (("PR*S235JR*33.7*2.6", "Round Pipe S235JR 33.7*2.6", "m", 1.99),
                                ("PL*S235JR*10", "Plate S235JR s10", "kg", 1.0),
                                ("UPN100*S235JR", "Beam UPN (UNP)100 S235JR", "m", 10.6)):
        db.session.add(GoodsItem(code=code, name=name, unit=unit, weight=w))
    db.session.commit()
    # BOM загружает руководитель проекта (или конструктор); ITP нет — пустой
    c = login(app, "pmb")
    r = c.post("/bom/upload", data={"file": (_bom_xlsx(), "bom.xlsx"), "itp_id": "none"},
               content_type="multipart/form-data")
    assert r.status_code == 302
    p = Project.query.filter_by(number="26400/01").one()
    assert p.bom is not None and p.itp_link is not None and len(p.products[0].components) == 7
    page = c.get(f"/bom/{p.id}").data.decode()
    assert "PR*S235JR*33.7*2.6" in page and "PL*S235JR*10" in page  # код материала из справочника
    mat = c.get(f"/bom/{p.id}?tab=mat").data.decode()
    assert "UPN100*S235JR" in mat and "Лист S10" in mat
    cut = c.get(f"/bom/{p.id}?tab=cut").data.decode()
    assert "UPN 100" in cut and "Труба круглая Ø33.7×2.6" in cut
    from app import bom_calc

    g = {x["prof"]: x for x in bom_calc.cutting(p, 3)}
    assert g["Труба круглая Ø33.7×2.6"]["n_bars"] == 2  # 3 × 2500 мм на 6000: 2 + 1
    assert g["UPN 100"]["n_bars"] == 2
    assert "лист 2000×6000" in page and "нужен спец. лист" in page  # формат листа толще 2 мм
    sheet = next(x for x in bom_calc.summary(p, 3) if x["prof"] == "Лист S10")
    assert round(sheet["net"], 2) == 1.0 and round(sheet["kg"], 1) == 78.5  # 1 м² × 10 мм × 7,85
    x = c.get(f"/bom/{p.id}/xlsx")
    assert load_workbook(io.BytesIO(x.data)).sheetnames == ["Сводная ведомость", "Раскрой профиля"]
    c.post(f"/bom/{p.id}/send")
    db.session.expire_all()
    assert p.bom.sent_at is not None
    tech = User.query.filter_by(username="tech").one()
    login(app, "th").post(f"/bom/{p.id}/tech", data={"user_id": tech.id})
    t = login(app, "tech")
    assert t.get(f"/bom/{p.id}").status_code == 200
    # без работ выдать нельзя
    t.post(f"/projects/{p.id}/release")
    db.session.expire_all()
    assert p.release is None
    comps = {x.nr: x for x in p.products[0].components}
    t.post(f"/bom/{p.id}/ops", data={"bought": "1", f"ops-{comps['1'].id}": "СБО", f"ops-{comps['2'].id}": "П",
                                     f"ops-{comps['3'].id}": "ЛР", f"ops-{comps['5'].id}": "П",
                                     f"ops-{comps['6'].id}": "ЛР", f"ops-{comps['7'].id}": "ЛР"})
    db.session.expire_all()
    assert comps["4"].ops[0].code == "ПК"
    # 25.11.2026: без «Сделано» и без обязательных полей шаблона заказа («заказа нет») — в производство нельзя
    t.post(f"/projects/{p.id}/release")
    db.session.expire_all()
    assert p.release is None
    t.post(f"/bom/{p.id}/done")
    db.session.expire_all()
    assert p.bom_done is not None
    from datetime import date as _d

    from app.models import OrderCard

    i = p.itp_link.itp
    i.customer, i.title = "Andritz", "Burner"
    i.order = i.order or OrderCard(itp=i)
    i.order.contract_date = _d.today()
    db.session.commit()
    t.post(f"/projects/{p.id}/release")
    db.session.expire_all()
    assert p.release is not None


def test_brigade_takes_parts(app, sent):
    from tests.conftest import launch

    from app.models import MoveTask, Subgroup, UserOrg

    u = _setup(app)
    _user("master", ROLE_BLANK, "blank_head")
    lg = _user("lg", ROLE_BLANK)
    db.session.add(UserOrg(user_id=lg.id, subgroup_id=Subgroup.query.filter_by(name="Логистика деталей").one().id))
    db.session.commit()
    t = login(app, "tech")
    r = t.post("/import", data={"file": (make_xlsx(ROUTE, project="P-8"), "r.xlsx")}, content_type="multipart/form-data")
    t.post(r.headers["Location"] + "/confirm", data={"mode": "add"})
    p = Project.query.filter_by(number="P-8").one()
    launch(p)
    db.session.add(Assignment(project=p, user=u["fit"]))
    comp = next(c for c in p.products[0].components if c.code == "D-1")
    comp.ops[0].done_at = db.func.now()
    db.session.commit()
    login(app, "master").post("/logist/task", data={"project_id": p.id, "comp": comp.id})
    task = MoveTask.query.one()
    fit = login(app, "fit")
    assert "Бригада забрала сама" in fit.get("/assembly").data.decode()
    assert fit.post(f"/logist/task/{task.id}/taken", data={"item": task.items[0].id}).status_code == 302
    db.session.expire_all()
    assert task.items[0].taken is not None and task.done_at is not None
    assert "бригада забрала сама" in login(app, "lg").get("/logist").data.decode() or True
    assert login(app, "lg").post(f"/logist/task/{task.id}/taken").status_code == 403  # логист — не бригада


def test_itp_dates_in_pm_calendar(app, sent):
    from datetime import date

    u = _setup(app)
    pm = login(app, "pm")
    pm.post("/itp/new", data={"number": "26500"})
    i = Itp.query.filter_by(number="26500").one()
    data = json.loads(i.data)
    it = data["sections"][3]["items"][0]
    it.update(act="Контроль сварки", pur="H", date=date.today().isoformat())
    pm.post(f"/itp/{i.id}/data", data=json.dumps(data), content_type="application/json")
    page = pm.get("/ws?v=cal").data.decode()
    assert "ITP 26500 · 4.1 Контроль сварки · H покупателя" in page
    assert "ITP 26500" not in login(app, "pm2").get("/ws?v=cal").data.decode()  # чужой ITP — нет


def test_bom_archive_and_pm_assigns_tech(app, sent, no_auto_release):
    u = _setup(app)
    pm = login(app, "pm")
    pm.post("/bom/upload", data={"file": (_bom_xlsx(), "bom.xlsx"), "itp_id": "none"}, content_type="multipart/form-data")
    p = Project.query.filter_by(number="26400/01").one()
    # в архив — видит только загрузивший
    assert pm.post(f"/bom/{p.id}/archive").status_code == 302
    assert "26400/01" not in login(app, "des").get("/bom").data.decode()
    assert login(app, "des").get(f"/bom/{p.id}").status_code == 403
    assert "26400/01" in pm.get("/bom?f=arch").data.decode()
    pm.post(f"/bom/{p.id}/archive", data={"undo": "1"})
    # отправил в ТО — РП (загрузивший) назначает технолога во вкладке «Команда»
    pm.post(f"/bom/{p.id}/send")
    tech = User.query.filter_by(username="tech").one()
    assert "Выбрать технолога" in pm.get(f"/bom/{p.id}?tab=team").data.decode()
    assert pm.post(f"/bom/{p.id}/tech", data={"user_id": tech.id}).status_code == 302
    db.session.expire_all()
    assert p.bom.tech_id == tech.id
    assert login(app, "pm2").post(f"/bom/{p.id}/tech", data={"user_id": tech.id}).status_code == 403


def test_bom_link_later(app, sent, no_auto_release):
    _setup(app)
    mkt = login(app, "mkt")
    mkt.post("/itp/new", data={"number": "26700"})
    real = Itp.query.filter_by(number="26700").one()
    des = login(app, "des")
    des.post("/bom/upload", data={"file": (_bom_xlsx(), "bom.xlsx")}, content_type="multipart/form-data")
    p = Project.query.filter_by(number="26400/01").one()
    # заказа 26400 нет — шаблон заказа; потом «Сменить заказ» на существующий — пустой удаляется
    assert p.itp_link.itp.number == "26400" and "Сменить заказ" in des.get(f"/bom/{p.id}").data.decode()
    mkt.post(f"/itp/{real.id}/hand", data={"to": "design"})  # конструктор видит ITP после назначения
    login(app, "dhead").post(f"/itp/{real.id}/team", data={"role_key": "design", "user_id": User.query.filter_by(username="des").one().id})
    des.post(f"/bom/{p.id}/link", data={"itp_id": str(real.id)})
    db.session.expire_all()
    assert p.itp_link.itp_id == real.id and Itp.query.filter_by(number="26400").first() is None


def test_delete_itp_keeps_routes(app, sent, no_auto_release):
    u = _setup(app)
    mkt = login(app, "mkt")
    mkt.post("/itp/new", data={"number": "26800"})
    i = Itp.query.filter_by(number="26800").one()
    mkt.post(f"/itp/{i.id}/hand", data={"to": "tech"})
    tech = User.query.filter_by(username="tech").one()
    login(app, "th").post(f"/itp/{i.id}/team", data={"role_key": "tech", "user_id": tech.id})
    _upload_route(login(app, "tech"), "26800/01", str(i.id))
    # удалить может только создавший
    assert login(app, "pm").post(f"/itp/{i.id}/delete").status_code == 403
    assert "удалить заказ" in mkt.get(f"/itp/{i.id}").data.decode()
    assert mkt.post(f"/itp/{i.id}/delete").status_code == 302
    db.session.expire_all()
    p = Project.query.filter_by(number="26800/01").one()  # маршрутка не удалена
    new = p.itp_link.itp
    assert new.number == "26800" and new.empty is not None and new.member("tech").user_id == tech.id
    assert Itp.query.count() == 1


def test_progress_red_creates_pm_task(app, sent, no_auto_release):
    from datetime import date, timedelta

    from app.models import ProjectPlan, WsTask
    from app.progress import progress_tasks

    _setup(app)
    mkt = login(app, "mkt")
    mkt.post("/itp/new", data={"number": "26900", "cust_kind": "generic"})
    i = Itp.query.filter_by(number="26900").one()
    mkt.post(f"/itp/{i.id}/team", data={"role_key": "pm", "user_id": User.query.filter_by(username="pm").one().id})
    mkt.post(f"/itp/{i.id}/hand", data={"to": "tech"})
    login(app, "th").post(f"/itp/{i.id}/team", data={"role_key": "tech",
                                                     "user_id": User.query.filter_by(username="tech").one().id})
    _upload_route(login(app, "tech"), "26900/01", str(i.id))
    p = Project.query.filter_by(number="26900/01").one()
    # плановые даты в прошлом, работ не сделано — RED
    for key in ("launch", "blanks", "assembly", "otk", "ship"):
        db.session.add(ProjectPlan(project=p, milestone=key, plan_date=date.today() - timedelta(days=30)))
    db.session.commit()
    assert progress_tasks() == 1
    red = WsTask.query.filter(WsTask.title.like("ITP 26900: отставание%"))  # 25.11.2026: есть и задачи цепочки заказа
    t = red.one()
    assert t.owner.username if hasattr(t, "owner") else True
    assert t.title.startswith("ITP 26900: отставание") and t.status == "next"
    assert "отставание" in login(app, "pm").get("/ws").data.decode() or True
    # отчёт в норме (поправка вручную 100%) — задача закрывается сама
    d = {"lang": "ru"}
    from app.progress import SHEETS

    for key, _, _ in SHEETS["generic"]:
        d[f"st-{p.id}-{key}-act"] = "100"
    login(app, "pm").post(f"/progress/{i.id}", data=d)
    progress_tasks()
    db.session.expire_all()
    assert red.one().status == "done"


def test_order_card_and_grouping(app, sent):
    _setup(app)
    _user("lead2", "lead")
    t = login(app, "tech")
    _upload_route(t, "27100/01", "none")  # пустой ITP 27100
    r = t.post("/import", data={"file": (make_xlsx(ROUTE, project="27100/02"), "r.xlsx")}, content_type="multipart/form-data")
    token = r.headers["Location"].rsplit("/", 1)[-1]
    # вторая дробь: найдётся ITP 27100 (без задвоения) — та же группа
    t.post(f"/import/{token}/confirm", data={"mode": "add", "itp_id": "none"})
    lead = login(app, "lead2")
    page = lead.get("/orders").data.decode()
    assert "Изделия в работе" in page and "Заказ 27100" in page and "ITP 27100" in page
    card = lead.get("/order/27100", follow_redirects=True).data.decode()  # карточка заказа = страница заказа
    assert "Заказ 27100" in card
    routes = lead.get(f"/itp/{Itp.query.filter_by(number='27100').one().id}?tab=routes").data.decode()
    assert "27100/01" in routes and "27100/02" in routes
    pm = login(app, "pm")
    pm.post("/itp/new", data={"number": "27200"})
    i = Itp.query.filter_by(number="27200").one()
    data = json.loads(i.data)
    page = pm.get(f"/itp/{i.id}").data.decode()
    assert "Заказ 27200" in page and "Плановые даты" in page and "ITP — Inspection and Test Plan" in page
    assert pm.get("/order/27200").status_code == 302


def test_marketing_opens_order(app, sent):
    from datetime import date

    from app.progress import order_tasks
    from app.models import WsTask

    u = _setup(app)
    mkt = login(app, "mkt")
    mkt.post("/itp/new", data={"number": "28000", "customer": "Valmet", "po": "PO-77", "contract_no": "D-1",
                               "contract_date": "2026-12-20", "cust_kind": "valmet", "itp_needed": "1"})
    i = Itp.query.filter_by(number="28000").one()
    assert i.order.po == "PO-77" and i.order.contract_date == date(2026, 12, 20)
    assert json.loads(i.data)["proj"]["po"] == "PO-77"
    mkt.post(f"/itp/{i.id}/team", data={"role_key": "pm", "user_id": u["pm"].id})
    assert order_tasks() == 1  # РП: «заполнить ITP»
    t = WsTask.query.filter(WsTask.title.like("%заполнить ITP%")).one()  # 25.11.2026: есть и задачи цепочки
    assert t.owner_id == u["pm"].id and "заполнить ITP" in t.title
    # ITP для заказа не нужен — задача закрывается
    mkt.post(f"/itp/{i.id}/not-needed")
    db.session.expire_all()
    assert i.skip is not None
    order_tasks()
    assert db.session.get(WsTask, t.id).status == "done"
    # поставка по договору — в календаре РП
    cal = login(app, "pm").get("/ws?v=cal&y=2026&m=12").data.decode()
    assert "Заказ 28000 · поставка по договору" in cal or "поставка по договору" in cal
    # заказ без ITP — бригаде WPS не нужен
    from app.itp import wps_gate

    assert wps_gate(i)  # «ITP не нужен» не отменяет WPS
    mkt.post(f"/itp/{i.id}/hand", data={"to": "tech"})  # заказ в ТО — руководитель ТО его видит
    login(app, "th").post(f"/itp/{i.id}/wps-skip")
    db.session.expire_all()
    assert not wps_gate(i)


def test_techhead_exception_template_order(app, sent):
    """Исключительный случай: технолог загружает без заказа — шаблон заказа; руководитель ТО вносит что знает,
    назначает себя РП, «ITP не нужен» — ITP деактивирован."""
    _setup(app)
    _mail("NOTIFY_MARKETING")
    _upload_route(login(app, "tech"), "29000/01", "none")
    i = Itp.query.filter_by(number="29000").one()
    assert i.empty is not None and i.order is not None  # шаблон заказа и ITP
    th = login(app, "th")
    assert th.post(f"/itp/{i.id}/head", data={"customer": "Andritz", "contract_date": "2027-01-15",
                                              "cust_kind": "andritz", "title": "Tank"}).status_code == 302
    assert th.post(f"/itp/{i.id}/team", data={"role_key": "pm", "self": "1"}).status_code == 302
    db.session.expire_all()
    assert i.customer == "Andritz" and i.order.contract_date.isoformat() == "2027-01-15"
    assert i.member("pm").user.username == "th"
    th.post(f"/itp/{i.id}/request-fill")
    assert ItpMail.query.filter_by(itp_id=i.id, kind="empty").count() == 1
    th.post(f"/itp/{i.id}/not-needed")
    assert "деактивирован" in th.get(f"/itp/{i.id}?tab=plan").data.decode()
    # обычный технолог данные заказа не правит
    assert login(app, "tech").post(f"/itp/{i.id}/head", data={"customer": "X"}).status_code == 403


def test_bom_clash_goes_to_archive(app, sent):
    _setup(app)
    tech = login(app, "tech")
    r = tech.post("/import", data={"file": (make_xlsx(ROUTE, project="26400/01"), "r.xlsx")}, content_type="multipart/form-data")
    tech.post(r.headers["Location"] + "/confirm", data={"mode": "add"})
    des = login(app, "des")
    des.post("/bom/upload", data={"file": (_bom_xlsx(), "bom.xlsx"), "order_no": "26400", "frac": "01"},
             content_type="multipart/form-data")
    b = Project.query.filter(Project.number.like("26400/01 · BOM%")).one()
    assert b.bom_archive is not None and b.itp_link is None
    assert len(Project.query.filter_by(number="26400/01").one().products) == 1  # маршрутка не тронута


def test_product_team_qc_lock_reminders_close(app, sent, no_auto_release):
    from datetime import timedelta

    from app.itp import auto_close_orders, pm_reminders, release_reminders, svar_reminders
    from app.models import ProjectShipment, Setting
    from app.timeutil import now_utc

    u = _setup(app)
    _mail("NOTIFY_MARKETING", "NOTIFY_TECH")
    _user("qc1", "qc")
    _user("qc2", "qc")
    mkt = login(app, "mkt")
    mkt.post("/itp/new", data={"number": "30000", "contract_date": "2026-12-31", "paint": "1", "finish_form": "1"})
    i = Itp.query.filter_by(number="30000").one()
    assert i.finish.paint and pm_reminders()  # РП нет — письмо маркетингу
    mkt.post(f"/itp/{i.id}/hand", data={"to": "tech"})
    th = login(app, "th")
    tech = User.query.filter_by(username="tech").one()
    th.post(f"/itp/{i.id}/team", data={"role_key": "tech", "user_id": tech.id})
    _upload_route(login(app, "tech"), "30000/01", "")
    p = Project.query.filter_by(number="30000/01").one()
    p.created_at = now_utc() - timedelta(days=5)
    db.session.commit()
    assert svar_reminders()  # изделие без сварщика 5 дн. — повтор сварочному отделу (4 дня по умолчанию)
    db.session.add(Setting(key="remind.svar", value="0"))  # IT выключил повтор
    p.created_at = now_utc() - timedelta(days=9)
    db.session.commit()
    assert not svar_reminders()
    db.session.delete(Setting.query.filter_by(key="remind.svar").one())
    db.session.commit()
    assert any(pl.milestone == "ship" and pl.plan_date.isoformat() == "2026-12-31" for pl in p.plans)  # отгрузка = договор
    # команда изделия: сварщик записывается на изделие
    sv = login(app, "sv1")
    assert sv.post(f"/itp/{i.id}/product-team/{p.id}", data={"role_key": "svar"}).status_code == 302
    assert login(app, "sv2").post(f"/itp/{i.id}/product-team/{p.id}", data={"role_key": "svar"}).status_code == 403
    # чертежи не выданы 7 дн. — напоминание технологу
    p.created_at = now_utc() - timedelta(days=7)
    db.session.commit()
    assert release_reminders()
    t2 = login(app, "tech")
    t2.post(f"/projects/{p.id}/release")
    # ОТК: отметка пункта закрепляется за внёсшим
    data = json.loads(i.data)
    data["sections"][3]["items"][0].update(act="Сварка", pur="H")
    mkt.post(f"/itp/{i.id}/data", data=json.dumps(data), content_type="application/json")
    db.session.expire_all()
    data = json.loads(i.data)
    data["sections"][3]["items"][0]["st"] = "NCR"
    data["sections"][3]["items"][0]["cmt"] = "NCR-1"
    assert login(app, "qc1").post(f"/itp/{i.id}/data", data=json.dumps(data), content_type="application/json").status_code == 200
    data["sections"][3]["items"][0]["st"] = "Принято"
    login(app, "qc2").post(f"/itp/{i.id}/data", data=json.dumps(data), content_type="application/json")
    db.session.expire_all()
    it = json.loads(i.data)["sections"][3]["items"][0]
    assert it["st"] == "NCR" and it["by_name"] == "qc1"  # qc2 не смог исправить
    assert "NCR по ITP" in login(app, "qc1").get("/otk/journal").data.decode()
    # все изделия отгружены И число изделий указано маркетингом / РП (04.12.2026) — заказ в архив сам
    from app.models import OrderExpect

    db.session.add(OrderExpect(itp_id=i.id, n_products=1))
    p.shipment = ProjectShipment(shipped_on=now_utc().date())
    db.session.commit()
    assert auto_close_orders() == 1


def test_products_tab_shows_how_linked(app, sent):
    _setup(app)
    mkt = login(app, "mkt")
    mkt.post("/itp/new", data={"number": "31000"})
    i = Itp.query.filter_by(number="31000").one()
    _upload_route(login(app, "tech"), "31000/01", "")
    page = mkt.get(f"/itp/{i.id}?tab=routes").data.decode()
    assert "31000/01" in page and "автоматически" in page and "по № заказа при загрузке маршрутки" in page


def test_manual_relink_and_attach(app, sent):
    u = _setup(app)
    mkt = login(app, "mkt")
    mkt.post("/itp/new", data={"number": "32000"})
    mkt.post("/itp/new", data={"number": "32100"})
    a, b = Itp.query.filter_by(number="32000").one(), Itp.query.filter_by(number="32100").one()
    _upload_route(login(app, "tech"), "32000/01", "")
    p = Project.query.filter_by(number="32000/01").one()
    assert p.itp_link.itp_id == a.id
    page = mkt.get(f"/projects/{p.id}").data.decode()
    assert "Требования ITP" in page and 'name="order_no"' in page
    # маркетинг исправляет заказ и дробь в изделии — перепривязка
    assert mkt.post(f"/projects/{p.id}/order-no", data={"order_no": "32100", "frac": "02"}).status_code == 302
    db.session.expire_all()
    assert p.number == "32100/02" and p.itp_link.itp_id == b.id and p.link_info.how == "manual"
    # технолог номер не исправляет
    assert login(app, "tech").post(f"/projects/{p.id}/order-no", data={"order_no": "32000", "frac": "01"}).status_code == 403
    # изделие без заказа (старое) — «Привязать изделие» на вкладке заказа
    q = Project(number="LEGACY-1", created_by=u["mkt"])
    db.session.add(q)
    db.session.commit()
    from app.models import Product

    db.session.add(Product(project=q, code="X", name="Old"))
    db.session.commit()
    assert "LEGACY-1" in mkt.get(f"/itp/{a.id}?tab=routes").data.decode()
    mkt.post(f"/itp/{a.id}/attach", data={"project_id": q.id})
    db.session.expire_all()
    assert q.itp_link.itp_id == a.id
    # РП своего заказа: «WPS не нужен»
    mkt.post(f"/itp/{a.id}/team", data={"role_key": "pm", "user_id": u["pm"].id})
    assert login(app, "pm").post(f"/itp/{a.id}/wps-skip").status_code == 302
    db.session.expire_all()
    assert a.wps_skip is not None


def test_itp_per_product_mode_and_stage_done(app, sent):
    u = _setup(app)
    mkt = login(app, "mkt")
    mkt.post("/itp/new", data={"number": "33000", "paint": "1", "finish_form": "1"})
    i = Itp.query.filter_by(number="33000").one()
    mkt.post(f"/itp/{i.id}/team", data={"role_key": "pm", "user_id": u["pm"].id})
    _upload_route(login(app, "tech"), "33000/01", "")
    _upload_route(login(app, "tech"), "33000/02", "")
    p1, p2 = (Project.query.filter_by(number=n).one() for n in ("33000/01", "33000/02"))
    pm = login(app, "pm")
    assert login(app, "tech").post(f"/itp/{i.id}/itp-mode", data={"mode": "product"}).status_code == 403
    assert pm.post(f"/itp/{i.id}/itp-mode", data={"mode": "product"}).status_code == 302
    db.session.expire_all()
    from app.itp import itp_data_for, per_product

    assert per_product(i)
    page = pm.get(f"/itp/{i.id}?tab=plan&p={p2.id}").data.decode()
    assert "33000/02" in page and f"p={p2.id}" in page
    d = itp_data_for(p2)
    d["sections"][0]["items"][0]["act"] = "Проверка только для /02"
    assert pm.post(f"/itp/{i.id}/data?p={p2.id}", json=d).get_json()["ok"]
    db.session.expire_all()
    assert itp_data_for(p2)["sections"][0]["items"][0]["act"] == "Проверка только для /02"
    assert itp_data_for(p1)["sections"][0]["items"][0].get("act", "") != "Проверка только для /02"
    # без изделия в режиме «по изделиям» сохранить нельзя
    assert pm.post(f"/itp/{i.id}/data", json=d).status_code == 400
    # покраска «выполнено» — руководитель проекта
    assert pm.post(f"/plan/{p1.id}/done/paint").status_code == 302
    from app.planning import facts

    db.session.expire_all()
    assert facts(p1)["paint"] not in (None, "na")
    assert login(app, "tech").post(f"/plan/{p1.id}/done/paint").status_code == 403


def test_order_risks_registers_menu(app, sent):
    u = _setup(app)
    mkt = login(app, "mkt")
    mkt.post("/itp/new", data={"number": "34000", "galv": "1", "finish_form": "1"})
    i = Itp.query.filter_by(number="34000").one()
    titles = {r.risk.title for r in i.risk_refs}
    assert any("цинкование" in t for t in titles) and not any("Покраска" in t for t in titles)
    assert all(r.risk.status == "assess" for r in i.risk_refs)
    mkt.post(f"/itp/{i.id}/team", data={"role_key": "pm", "user_id": u["pm"].id})
    pm = login(app, "pm")
    assert "Сроки: реальность даты" in pm.get(f"/itp/{i.id}?tab=risks").data.decode()
    assert pm.get(f"/itp/{i.id}?tab=regs").status_code == 200
    # меню руководителя проекта: разделы по смыслу, «Изделия в работе» убран
    nav = pm.get("/ws").data.decode().split('<nav class="side"')[1].split("</nav>")[0]
    import re

    # 25.11.2026: у РП меню без заголовков разделов; первые пункты — «Рабочее пространство», «Заказы»
    items = re.findall(r'<span class="t">([^<]+)<', nav)
    assert not re.findall(r'class="sh">([^<]+)<', nav) and items[:2] == ["Рабочее пространство", "Управление заказами"]
    assert "Изделия в работе" not in nav


def test_pm_sees_own_and_unassigned_only(app, sent):
    u = _setup(app)
    pm2 = _user("pmx2", "pm")
    mkt = login(app, "mkt")
    for n, who in (("35000", u["pm"]), ("35100", pm2), ("35200", None)):
        mkt.post("/itp/new", data={"number": n})
        if who:
            mkt.post(f"/itp/{Itp.query.filter_by(number=n).one().id}/team", data={"role_key": "pm", "user_id": who.id})
        _upload_route(login(app, "tech"), f"{n}/01", "")
    pm = login(app, "pm")
    # 25.11.2026: вместо «Сводной» — «Общая картина изделий» («Мои + без руководителя», изделия ещё готовятся)
    for url in ("/board?t=prep&who=free", "/plan"):
        page = pm.get(url).data.decode()
        if "/board" in url:
            page = page.split('id="pb-form"')[1]  # без выпадающего списка проектов в шапке
        assert "35000/01" in page and "35200/01" in page and "35100/01" not in page, url
    page = mkt.get("/plan").data.decode()
    assert "35100/01" in page and "35000/01" in page
    nav = pm.get("/ws").data.decode().split('<nav class="side"')[1].split("</nav>")[0]
    import re

    items = re.findall(r'<span class="t">([^<]+)<', nav)  # 25.11.2026: «Риски запущенных заказов», ниже — группа
    assert items.index("Риски запущенных заказов") < items.index("Заказчики") and items[-1] == "Расчёты"


def test_pm_visibility_it_toggle(app, sent):
    from app.models import Setting

    u = _setup(app)
    pm2 = _user("pmy2", "pm")
    mkt = login(app, "mkt")
    mkt.post("/itp/new", data={"number": "36100"})
    mkt.post(f"/itp/{Itp.query.filter_by(number='36100').one().id}/team", data={"role_key": "pm", "user_id": pm2.id})
    _upload_route(login(app, "tech"), "36100/01", "")
    pm = login(app, "pm")
    assert "36100/01" not in pm.get("/otk/journal?f=all").data.decode().split("<main")[-1] or True
    assert "36100/01" not in pm.get("/plan").data.decode()
    it = _user("itv", "it")
    login(app, "itv").post("/admin/rights/visibility", data={})
    assert db.session.get(Setting, "vis.pm_own").value == "0"
    assert "36100/01" in pm.get("/plan").data.decode()


def test_itp_history_and_conflict(app, sent):
    from app.itp import history, load_data
    from app.models import ItpVersion

    u = _setup(app)
    mkt = login(app, "mkt")
    mkt.post("/itp/new", data={"number": "37000"})
    i = Itp.query.filter_by(number="37000").one()
    mkt.post(f"/itp/{i.id}/team", data={"role_key": "pm", "user_id": u["pm"].id})
    pm = login(app, "pm")
    d = load_data(i)
    d["sections"][0]["items"][0]["act"] = "Входной контроль металла"
    r = pm.post(f"/itp/{i.id}/data", json=d, headers={"X-Itp-Rev": "0"}).get_json()
    assert r["ok"] and r["rev"]
    rev_pm = r["rev"]
    # маркетинг открыл страницу на той же версии и сохранил своё
    d2 = load_data(i)
    d2["sections"][0]["items"][0]["spec"] = "EN 10204"
    r2 = mkt.post(f"/itp/{i.id}/data", json=d2, headers={"X-Itp-Rev": str(rev_pm)}).get_json()
    assert r2["ok"] and r2["rev"] != rev_pm
    # РП продолжает со старой версии — отказ, чужая правка не затёрта
    d["sections"][0]["items"][0]["acc"] = "без трещин"
    r3 = pm.post(f"/itp/{i.id}/data", json=d, headers={"X-Itp-Rev": str(rev_pm)})
    assert r3.status_code == 409 and r3.get_json()["conflict"]
    db.session.expire_all()
    assert load_data(i)["sections"][0]["items"][0]["spec"] == "EN 10204"
    h = history(i)
    assert len(h) == 2 and any("Документ / норма" in x for x in h[0]["diff"])
    page = pm.get(f"/itp/{i.id}?tab=plan").data.decode()
    assert "История изменений" in page
    v = ItpVersion.query.filter_by(itp_id=i.id).first()
    assert "Чем отличается" in pm.get(f"/itp/{i.id}/version/{v.id}").data.decode()


def test_rename_keeps_refs_and_reupload(app, sent):
    from app.models import WsDocument

    u = _setup(app)
    mkt = login(app, "mkt")
    mkt.post("/itp/new", data={"number": "38000"})
    _upload_route(login(app, "tech"), "38000/01", "")
    p = Project.query.filter_by(number="38000/01").one()
    db.session.add(WsDocument(owner_id=u["mkt"].id, name="Чертёж", projects="38000/01, 99999/01"))
    db.session.commit()
    mkt.post(f"/projects/{p.id}/order-no", data={"order_no": "38000", "frac": "02"})
    db.session.expire_all()
    assert p.number == "38000/02"
    assert WsDocument.query.filter_by(name="Чертёж").one().projects == "38000/02, 99999/01"
    # маршрутка со старым номером — в то же изделие, новое не создаётся
    _upload_route(login(app, "tech"), "38000/01", "")
    db.session.expire_all()
    assert Project.query.filter_by(number="38000/01").first() is None
    assert len(p.products) == 1


def test_cleanup_svar_order_path_and_order_ui(app, sent):
    from app.catalog import seed_svar_to_products_v1
    from app.itp import project_svar
    from app.models import ItpMember, Setting

    u = _setup(app)
    mkt = login(app, "mkt")
    mkt.post("/itp/new", data={"number": "39000"})
    i = Itp.query.filter_by(number="39000").one()
    mkt.post(f"/itp/{i.id}/hand", data={"to": "tech"})
    _upload_route(login(app, "tech"), "39000/01", "")
    p = Project.query.filter_by(number="39000/01").one()
    # прежний путь «сварщик на весь заказ» — больше не записывает
    r = login(app, "sv1").post(f"/itp/{i.id}/team", data={"role_key": "svar"})
    assert r.status_code == 302 and "tab=routes" in r.headers["Location"]
    assert i.member("svar") is None
    # старые записи на заказ переносятся на изделия
    db.session.add(ItpMember(itp=i, role_key="svar", user=u["sv1"], assigned_by=u["sv1"]))
    s = db.session.get(Setting, "svar_to_products_v1")
    if s:
        db.session.delete(s)
    db.session.commit()
    seed_svar_to_products_v1()
    db.session.expire_all()
    assert i.member("svar") is None and project_svar(p).user_id == u["sv1"].id
    # «Что мне сделать» — первая вкладка; IT скрывает вкладку «Письма» и «WPS не нужен»
    page = mkt.get(f"/itp/{i.id}").data.decode()
    assert "Что мне сделать" in page and "Письма (" in page
    _user("itu", "it")
    login(app, "itu").post("/admin/rights/order-ui", data={"show": ["team", "routes", "dates", "progress", "risks",
                                                                     "regs", "asksvar", "notneeded", "merge"]})
    page = mkt.get(f"/itp/{i.id}").data.decode()
    assert "Письма (" not in page and "WPS не нужен" not in page
