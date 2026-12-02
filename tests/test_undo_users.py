"""24.11.2026: откат на шаг назад (журнал WPS, NDT) для сварочного отдела, правка строк NDT; суперпользователь;
инспектор качества — «Плавки»."""
from app.extensions import db
from app.models import (ROLE_IT, ROLE_QC, ROLE_SVAR, NdtFile, NdtWeld, OpRecord, UserDuty, UserModule, UserProfile,
                        WpsWeld)
from tests.conftest import login
from tests.test_blanks import make_project, op_of
from tests.test_laser import add_user


def test_wps_and_ndt_undo_and_ndt_rows(app, sent):
    from app.models import Itp, ItpLink, User

    p = make_project()
    tech = User.query.filter_by(username="tech").one()
    i = Itp(number="26120", created_by=tech, handed_to="")
    db.session.add(i)
    db.session.add(ItpLink(itp=i, project=p, linked_by=tech))  # журнал WPS — у частей проектов заказа (ITP)
    db.session.commit()
    add_user("svar", ROLE_SVAR)
    s = login(app, "svar")
    rows = lambda vals: {"id": ["new"] * len(vals), "weld_no": vals, **{k: [""] * len(vals) for k in  # noqa: E731
                         ("wps_no", "thickness", "diameter", "stamp", "heat_no", "weld_date", "info")}}
    s.post(f"/wps/{p.id}/rows", data=rows(["1", "2"]))
    assert [w.weld_no for w in WpsWeld.query.order_by(WpsWeld.sort)] == ["1", "2"]
    w2 = WpsWeld.query.filter_by(weld_no="2").one()
    s.post(f"/wps/{p.id}/rows", data={"id": [str(w2.id)], "drop": [str(w2.id)], "weld_no": ["2"],
                                      **{k: [""] for k in ("wps_no", "thickness", "diameter", "stamp", "heat_no",
                                                            "weld_date", "info")}})
    assert [w.weld_no for w in WpsWeld.query] == ["1"]
    assert "↶ Отменить последнее изменение" in s.get(f"/wps/{p.id}").data.decode()
    s.post(f"/wps/{p.id}/undo")                                     # вернуть удалённую строку
    assert sorted(w.weld_no for w in WpsWeld.query) == ["1", "2"]
    s.post(f"/wps/{p.id}/undo")                                     # и ещё шаг — журнал до первых строк
    assert WpsWeld.query.count() == 0
    # NDT: правка и удаление строк, отмена
    nf = NdtFile(project=p, original_name="ndt.xlsx", stored_name="x1.xlsx")
    nf.welds = [NdtWeld(weld_no="W1", drawing="D-1", pt_mt="100%"), NdtWeld(weld_no="W2", drawing="D-2")]
    db.session.add(nf)
    db.session.commit()
    w1, w2 = sorted(nf.welds, key=lambda w: w.weld_no)
    s.post(f"/ndt/{p.id}/rows", data={"id": [str(w1.id), str(w2.id), "new"], "drop": [str(w2.id)],
                                      "weld_no": ["W1", "W2", "W3"], "drawing": ["D-1", "D-2", "D-3"],
                                      "description": ["", "", ""], "pt_mt": ["10%", "", ""], "rt_ut": ["", "", ""],
                                      "remarks": ["", "", "новая"]})
    db.session.expire_all()
    assert sorted((w.weld_no, w.pt_mt) for w in NdtWeld.query) == [("W1", "10%"), ("W3", "")]
    s.post(f"/ndt/{p.id}/undo")
    db.session.expire_all()
    assert sorted((w.weld_no, w.pt_mt) for w in NdtWeld.query) == [("W1", "100%"), ("W2", "")]
    # без права — нельзя
    assert login(app, "tech").post(f"/ndt/{p.id}/undo").status_code == 403


def test_superuser_and_heat_inspector(app, sent):
    p = make_project()
    sup = add_user("superu", ROLE_IT)
    db.session.add(UserDuty(user_id=sup.id, duty="super"))
    insp = add_user("insp", ROLE_QC)
    db.session.add_all([UserDuty(user_id=insp.id, duty="heat_insp"),
                        UserProfile(user_id=insp.id, position="Инспектор качества", custom_modules=True),
                        UserModule(user_id=insp.id, module="heats")])
    db.session.commit()
    su = login(app, "superu")
    for url in ("/coop", "/otk/journal", "/pc", "/heats", f"/projects/{p.id}"):
        assert su.get(url).status_code in (200, 302), url
    assert su.get("/admin/operations").status_code == 403  # 25.11.2026: раздел IT у суперпользователя не виден
    assert su.post(f"/projects/{p.id}/release").status_code == 302          # роль технолога не нужна
    i = login(app, "insp")
    page = i.get("/heats").data.decode()
    assert p.number in page and "0 из 3" in page and "Плавки проверены" not in page.split("<tbody>")[1]
    for nr, code, heat in (("111", "ЛР", "H-1"), ("85", "П", "H-2"), ("10", "ТЛ", "H-3")):
        db.session.add(OpRecord(op=op_of(nr, code), heat_no=heat))
    db.session.commit()
    assert "⬇ Маршрутка с плавками" in i.get("/heats").data.decode()
    assert i.get(f"/projects/{p.id}/route-heats").status_code == 200
    i.post(f"/heats/{p.id}/check", data={"note": "сверено с сертификатами"})
    db.session.expire_all()
    assert p.heat_check is not None and p.heat_check.by.username == "insp"
    assert login(app, "tech").post(f"/heats/{p.id}/check").status_code == 403


def test_outsourced_station_hidden(app, sent):
    """25.11.2026: IT отметил работу ведомости «Выполняет подрядчик» — ведомость не видна (мастеру и суперпользователю)."""
    from app.models import ROLE_BLANK, OpConfig
    from tests.conftest import login
    from tests.test_laser import add_user

    add_user("master", ROLE_BLANK)
    m = login(app, "master")
    assert m.get("/blanks/abrasive").status_code == 200
    db.session.add(OpConfig(code="АО", qsp_tab="", external=True))
    db.session.commit()
    assert m.get("/blanks/abrasive").status_code == 403
    assert "/blanks/abrasive" not in m.get("/blanks").data.decode()  # и в меню нет


def test_order_card_quality_block(app, sent):
    """25.11.2026: «Контроль качества» в карточке заказа — мастеру и РП видно, сварщику нет."""
    from app.models import ROLE_BLANK, ROLE_PM, Itp, ItpLink, User
    from app.itp import order_qc, qc_in_order
    from tests.test_blanks import make_project
    from tests.test_laser import add_user

    p = make_project()
    tech = User.query.filter_by(username="tech").one()
    i = Itp(number="26777", created_by=tech, handed_to="")
    db.session.add_all([i, ItpLink(itp=i, project=p, linked_by=tech)])
    db.session.commit()
    m, pm, sv = add_user("master", ROLE_BLANK), add_user("pm2", ROLE_PM), add_user("svar2", ROLE_SVAR)
    assert qc_in_order(m) and qc_in_order(pm) and not qc_in_order(sv)
    from app.models import ROLE_DESIGN
    assert qc_in_order(add_user("kd2", ROLE_DESIGN))  # 25.11.2026: конструкторам — тоже
    q = order_qc(i, m)
    assert [x["p"].number for x in q] == [p.number] and "rows" in q[0] and "ctrl" in q[0]


def test_designer_menu_and_decisions(app, sent):
    """25.11.2026: конструктору «Качество и сварка» в меню не видно; «Не принято» ОТК без решения конструктора —
    в «Что мне сделать» заказа."""
    from app.itp import design_decisions
    from app.models import ROLE_DESIGN, Itp, ItpLink, OtkEntry, ProductDesigner, User
    from tests.conftest import login
    from tests.test_blanks import make_project, op_of
    from tests.test_laser import add_user

    p = make_project()
    kd = add_user("kd3", ROLE_DESIGN)
    tech = User.query.filter_by(username="tech").one()
    i = Itp(number="26778", created_by=tech, handed_to="")
    comp = op_of("10", "ТЛ").component
    db.session.add(i)
    db.session.flush()
    db.session.add_all([ItpLink(itp_id=i.id, project_id=p.id, linked_by=tech),
                        ProductDesigner(product_id=comp.product_id, user_id=kd.id)])
    e = OtkEntry(source="pm")
    comp.otk_entry = e
    db.session.commit()
    assert design_decisions(i, kd) == []
    e.verdict = OtkEntry.REWORK  # ОТК: доработка — нужно решение конструктора
    db.session.commit()
    assert design_decisions(i, kd) == [e]
    page = login(app, "kd3").get("/itp").data.decode()
    assert ">Журнал предъявления<" not in page and 'href="/ndt"' not in page
    e.designer_decision = "переварить шов"
    db.session.commit()
    assert design_decisions(i, kd) == []


def test_user_readonly_module(app, sent):
    """25.11.2026: IT оставил лично «только смотреть» — «Изменяет» отдела у сотрудника становится «Видит»."""
    from flask_login import login_user

    from app.admin import set_hidden
    from app.fields import can_edit, field_mode
    from app.models import ROLE_SVAR
    from tests.test_laser import add_user

    a, b = add_user("svA", ROLE_SVAR), add_user("svB", ROLE_SVAR)
    set_hidden(a, {"wps"}, "mod.ro.")
    db.session.commit()
    with app.test_request_context():
        login_user(a)
        assert field_mode("wps", "upload") == "view" and not can_edit("wps", "upload")
    with app.test_request_context():
        login_user(b)
        assert field_mode("wps", "upload") == "edit"  # остальным сотрудникам отдела — как было


def test_technologist_decisions(app, sent):
    """25.11.2026: «Не принято» ОТК без решения технолога — в «Что мне сделать» технолога изделия (главному — все)."""
    from app.itp import design_decisions
    from app.models import ROLE_TECH, ROLE_TECHHEAD, Itp, ItpLink, OtkEntry, User
    from tests.test_blanks import make_project, op_of
    from tests.test_laser import add_user

    p = make_project()
    t1, t2, th = add_user("tA", ROLE_TECH), add_user("tB", ROLE_TECH), add_user("thA", ROLE_TECHHEAD)
    tech = User.query.filter_by(username="tech").one()
    i = Itp(number="26779", created_by=tech, handed_to="")
    db.session.add(i)
    db.session.flush()
    db.session.add(ItpLink(itp_id=i.id, project_id=p.id, linked_by=tech))
    comp = op_of("10", "ТЛ").component
    comp.product.technologist = t1.display_name  # загрузивший неизвестен — «Исполнитель» из файла
    comp.otk_entry = OtkEntry(source="pm", verdict=OtkEntry.REWORK)
    db.session.commit()
    assert len(design_decisions(i, t1)) == 1 and design_decisions(i, t2) == [] and len(design_decisions(i, th)) == 1
    comp.otk_entry.tech_decision = "переделать"
    db.session.commit()
    assert design_decisions(i, t1) == []


def test_order_zip_export(app, sent):
    """25.11.2026: «⬇ Выгрузить» — весь заказ одним ZIP (Excel изделия, маршрутка с плавками, ITP, состав архива)."""
    import io
    import zipfile

    from app.models import Itp, ItpLink, User
    from tests.conftest import login
    from tests.test_blanks import make_project

    p = make_project()
    tech = User.query.filter_by(username="tech").one()
    i = Itp(number="26780", created_by=tech, handed_to="")
    db.session.add(i)
    db.session.flush()
    db.session.add(ItpLink(itp_id=i.id, project_id=p.id, linked_by=tech))
    db.session.commit()
    from app.models import ROLE_IT, UserDuty
    from tests.test_laser import add_user

    su = add_user("superz", ROLE_IT)
    db.session.add(UserDuty(user_id=su.id, duty="super"))
    db.session.commit()
    r = login(app, "superz").get(f"/itp/{i.id}/archive.zip")
    assert r.status_code == 200 and r.mimetype == "application/zip"
    names = zipfile.ZipFile(io.BytesIO(r.data)).namelist()
    assert "Состав архива.txt" in names and any(n.endswith(".xlsx") and "/" in n for n in names)


def test_delegations_archive(app, sent):
    """25.11.2026: выполненные поручения — в «Архиве поручений»; выполненные по заказу в архиве — не показываются."""
    from app.models import ROLE_PM, ProjectClosed, WsTask, WsTaskDelegate
    from app.timeutil import now_utc
    from app.workspace import my_delegations
    from tests.test_blanks import make_project
    from tests.test_laser import add_user

    p = make_project()
    pm, kd = add_user("pmD", ROLE_PM), add_user("kdD", "design")
    t1 = WsTask(owner_id=kd.id, title="в работе", status="next")
    t2 = WsTask(owner_id=kd.id, title="сделано", status="done", done_at=now_utc())
    t3 = WsTask(owner_id=kd.id, title="сделано по закрытому", status="done", done_at=now_utc(), project_id=p.id)
    db.session.add_all([t1, t2, t3])
    db.session.flush()
    db.session.add_all([WsTaskDelegate(task_id=t.id, by_id=pm.id) for t in (t1, t2, t3)])
    db.session.commit()
    assert {x["t"].title for x in my_delegations(pm)} == {"в работе", "сделано", "сделано по закрытому"}
    db.session.add(ProjectClosed(project_id=p.id))
    db.session.commit()
    assert {x["t"].title for x in my_delegations(pm)} == {"в работе", "сделано"}


def test_pboard_overview_and_report(app, sent):
    """25.11.2026: «Общая картина изделий» — запущенные / готовятся, светофор, полоски, отчёт по выбранным (Excel)."""
    import io

    from openpyxl import load_workbook

    from app.models import ROLE_PM, Project, ProjectLaunch
    from tests.conftest import login
    from tests.test_blanks import make_project
    from tests.test_laser import add_user

    p = make_project()
    p2 = Project(number="26999/01")
    db.session.add(p2)
    db.session.flush()
    from app.models import Product

    db.session.add(Product(project=p2, code="Y", name="Готовится", partner="Z"))
    db.session.add(ProjectLaunch(project_id=p.id))
    db.session.commit()
    add_user("pmB", ROLE_PM)
    c = login(app, "pmB")
    run = c.get("/board").data.decode()
    # 25.11.2026: по умолчанию «Мои» — у pmB нет своих изделий; «Мои + без руководителя проекта» — оба изделия ничьи
    assert "Общая картина изделий" in run and p.number not in run.split('id="pb-form"')[1]
    run = c.get("/board?who=free").data.decode()
    body = run.split('id="pb-form"')[1]  # список изделий (без выпадающего списка проектов в шапке)
    assert p.number in body and "26999/01" not in body and "Всего работ" in body
    prep = c.get("/board?t=prep&who=free").data.decode().split('id="pb-form"')[1]
    assert "26999/01" in prep and "ждёт запуска мастером" in prep
    from app.models import ProjectMember, User

    db.session.add(ProjectMember(project_id=p.id, user_id=User.query.filter_by(username="pmB").one().id, role_key="pm"))
    db.session.commit()
    mine = c.get("/board").data.decode().split('id="pb-form"')[1]
    assert p.number in mine  # назначил себя — изделие во «Мои»
    r = c.get(f"/board/xlsx?id={p.id}&who=free")
    assert r.status_code == 200
    wb = load_workbook(io.BytesIO(r.data))
    assert wb.sheetnames[:2] == ["Общая картина", "Изделия"]  # 25.11.2026: отчёт для презентации — диаграммы и таблица
    assert any(c.value == p.number for row in wb["Изделия"].iter_rows() for c in row)
    assert wb["Общая картина"]._charts  # кольцевые диаграммы и «Готовность по изделиям»
    nav = run.split("<main")[0]
    assert ">Общая картина изделий<" in nav and ">Сводная по изделиям<" not in nav and ">Перечень деталей ВК<" not in nav
