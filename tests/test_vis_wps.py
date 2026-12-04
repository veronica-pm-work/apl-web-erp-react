"""24.11.2026: исключение «технолог привязал изделие к заказу без передачи чертежей», «без проработки конструктора»,
кто какие изделия видит в журнале / NDT / доп. операциях, серая группа «Ждут выдачи в производство», журнал WPS по
образцу «List of used WPS's» (таблица в программе, загрузка .xls / .xlsx, выгрузка по образцу)."""
import io
from datetime import date
from pathlib import Path

import pytest
from openpyxl import load_workbook

from app.extensions import db
from app.models import (ROLE_BLANK, ROLE_TECH, ROLE_WELD, Assignment, Component, ComponentOperation, Itp, ItpLink,
                        OtkEntry, Product, Project, ProjectRelease, Setting, User, WpsJournal)
from tests.conftest import login, make_xlsx
from tests.test_itp import ROUTE, _setup, _user

SAMPLE = Path(__file__).resolve().parents[2] / "files" / "Pic" / "26114.01 List of used WPS's.xls"


def _upload(app, who, number, designer_id=""):
    t = login(app, who)
    r = t.post("/import", data={"file": (make_xlsx(ROUTE, project=number), "r.xlsx")}, content_type="multipart/form-data")
    token = r.headers["Location"].rsplit("/", 1)[-1]
    t.post(f"/import/{token}/confirm", data={"mode": "add", "designer_id": designer_id})
    db.session.expire_all()
    return Project.query.filter_by(number=number).one()


def _super_it(name):
    """IT-суперпользователь (04.12.2026: «Закрыть заказ» — только IT / суперпользователь; обычному IT нужно ещё включить модуль)."""
    from app.models import ROLE_IT, UserDuty
    u = _user(name, ROLE_IT)
    db.session.add(UserDuty(user_id=u.id, duty="super"))
    db.session.commit()
    return u



def test_tech_links_without_handoff_no_designer(app, sent, no_auto_release):
    u = _setup(app)
    mkt = login(app, "mkt")
    mkt.post("/itp/new", data={"number": "26109", "title": "Load burner", "customer": "Andritz", "cust_kind": "andritz"})
    i = Itp.query.filter_by(number="26109").one()
    assert not i.handed_to
    # главный технолог видит все заказы (просмотр) ещё до передачи чертежей
    assert "26109" in login(app, "th").get("/itp").data.decode()
    assert login(app, "th").get(f"/itp/{i.id}").status_code == 200
    # технолог привязал изделие без конструктора — заказ «в технологическом отделе», без проработки конструктора
    p = _upload(app, "tech", "26109/01")
    i = db.session.get(Itp, i.id)
    assert p.itp_link.itp_id == i.id and i.handed_to == "tech" and i.handed_by.username == "tech"
    assert i.member("design") is None
    assert "без проработки конструктора" in login(app, "th").get(f"/itp/{i.id}").data.decode()
    assert login(app, "des").get(f"/itp/{i.id}").status_code == 403
    assert login(app, "dhead").get(f"/itp/{i.id}").status_code == 403
    assert login(app, "sv1").get(f"/itp/{i.id}").status_code == 200   # сварочный отдел — видит заказ
    # технолог видит свой заказ; конструктор — не может переключить
    assert login(app, "tech").get(f"/itp/{i.id}").status_code == 200
    assert login(app, "des").post(f"/itp/{i.id}/design-need", data={"need": "1"}).status_code == 403
    # маркетинг: «Нужна проработка конструктора» -> руководитель КО видит и назначает
    page = mkt.get(f"/itp/{i.id}").data.decode()
    assert "Нужна проработка конструктора" in page
    assert mkt.post(f"/itp/{i.id}/design-need", data={"need": "1"}).status_code == 302
    i = db.session.get(Itp, i.id)
    assert i.handed_to == "design"
    dh = login(app, "dhead")
    assert dh.get(f"/itp/{i.id}").status_code == 200
    assert dh.post(f"/itp/{i.id}/team", data={"role_key": "design", "user_id": u["des"].id}).status_code == 302
    assert login(app, "des").get(f"/itp/{i.id}").status_code == 200
    # конструктор назначен — переключатель больше не показывается
    db.session.expire_all()
    assert login(app, "th").post(f"/itp/{i.id}/design-need", data={"need": "0"}).status_code == 403


def test_tech_links_with_designer_and_techhead_toggle(app, sent, no_auto_release):
    u = _setup(app)
    login(app, "mkt").post("/itp/new", data={"number": "26110", "title": "X", "customer": "A", "cust_kind": "andritz"})
    i = Itp.query.filter_by(number="26110").one()
    _upload(app, "th", "26110/01", designer_id=str(u["des"].id))  # главный технолог загрузил сам
    i = db.session.get(Itp, i.id)
    assert i.handed_to == "tech" and i.member("design").user_id == u["des"].id
    assert login(app, "des").get(f"/itp/{i.id}").status_code == 200
    assert login(app, "dhead").get(f"/itp/{i.id}").status_code == 200   # заказ с конструктором его отдела
    # другой заказ без конструктора: главный технолог сам ставит и снимает «нужна проработка»
    login(app, "mkt").post("/itp/new", data={"number": "26111", "title": "Y", "customer": "A", "cust_kind": "andritz"})
    j = Itp.query.filter_by(number="26111").one()
    _upload(app, "tech", "26111/01")
    th = login(app, "th")
    th.post(f"/itp/{j.id}/design-need", data={"need": "1"})
    assert db.session.get(Itp, j.id).handed_to == "design"
    th.post(f"/itp/{j.id}/design-need", data={"need": "0"})
    assert db.session.get(Itp, j.id).handed_to == "tech"


def test_seed_hand_tech_for_old_orders(app):
    from app.catalog import seed_hand_tech_v1

    from app.models import ROLE_MARKETING

    tech = User.query.filter_by(username="tech").one()
    mkt = User(username="mkt", role=ROLE_MARKETING, full_name="mkt")
    mkt.set_password("password123")
    i = Itp(number="26098", created_by=mkt, handed_to="")
    p = Project(number="26098/01", created_by=tech)       # маршрутку загрузил технолог
    i2 = Itp(number="26015", created_by=mkt, handed_to="")
    p2 = Project(number="26015/01", created_by=mkt)        # не технолог — не трогаем
    db.session.add_all([mkt, i, p, i2, p2])
    db.session.flush()
    db.session.add(ItpLink(itp=i, project=p, linked_by=mkt))  # привязал маркетинг вручную
    db.session.add(ItpLink(itp=i2, project=p2, linked_by=mkt))
    db.session.delete(db.session.get(Setting, "hand_tech_v2"))
    db.session.commit()
    seed_hand_tech_v1()
    assert db.session.get(Itp, i.id).handed_to == "tech" and db.session.get(Itp, i.id).handed_by.username == "tech"
    assert not db.session.get(Itp, i2.id).handed_to


def _project_with_otk(number="26200/01", creator="tech"):
    from app.models import Operation

    op = Operation(code="ТР", code_raw="ТР", name_ru="Транспортировка", dept_confirmed=True)
    op.set_depts([ROLE_BLANK])  # отмечает мастер
    db.session.add(op)
    p = Project(number=number, created_by=User.query.filter_by(username=creator).one())
    pr = Product(project=p, code="X", name="Frame")
    c = Component(nr="1", code="ASM-1", qty=1, row_order=1)
    pr.components.append(c)
    for n, o in enumerate(["СБО", "С", "ТР"], 1):
        c.ops.append(ComponentOperation(code=o, code_raw=o, seq=n, qty_plan=1))
    c.otk_entry = OtkEntry(source="pm")
    db.session.add(p)
    db.session.commit()
    return p


def test_journal_extra_visibility(app, sent, no_auto_release):
    from app.models import ROLE_LEAD, ROLE_TECHHEAD

    p = _project_with_otk()
    for name, role in (("master", ROLE_BLANK), ("fit", ROLE_WELD), ("tech2", ROLE_TECH), ("th", ROLE_TECHHEAD),
                       ("lead", ROLE_LEAD)):
        _user(name, role)
    # до «Чертежи выданы в производство» — ни мастер, ни руководитель производства, ни слесарь не видят
    for who in ("master", "lead", "fit"):
        assert "26200/01" not in login(app, who).get("/otk/journal?f=all").data.decode(), who
    assert "26200/01" not in login(app, "master").get("/extra?f=all").data.decode()
    e = OtkEntry.query.one()
    assert login(app, "master").post(f"/otk/{e.id}/present").status_code == 403
    # технолог — только свои; главный технолог — все
    assert "26200/01" in login(app, "tech").get("/otk/journal?f=all").data.decode()
    assert "26200/01" not in login(app, "tech2").get("/otk/journal?f=all").data.decode()
    assert "26200/01" in login(app, "th").get("/otk/journal?f=all").data.decode()
    # выдано в производство — мастер видит; слесарь — только со своей бригадой
    p.release = ProjectRelease()
    db.session.commit()
    assert "26200/01" in login(app, "master").get("/otk/journal?f=all").data.decode()
    assert "26200/01" in login(app, "master").get("/extra?f=all").data.decode()
    assert "26200/01" not in login(app, "fit").get("/otk/journal?f=all").data.decode()
    db.session.add(Assignment(project=p, user=User.query.filter_by(username="fit").one()))
    db.session.commit()
    assert "26200/01" in login(app, "fit").get("/otk/journal?f=all").data.decode()


def test_waiting_group_in_orders(app, sent, no_auto_release):
    from app.models import ROLE_LEAD, ROLE_MARKETING

    p = _project_with_otk()
    _user("mkt", ROLE_MARKETING)
    _user("lead", ROLE_LEAD)
    page = login(app, "mkt").get("/orders").data.decode()
    assert "Ждут выдачи в производство" in page and "26200/01" in page
    assert "26200/01" not in login(app, "lead").get("/orders").data.decode()   # руководителю производства — нет
    p.release = ProjectRelease()
    db.session.commit()
    assert "Ждут выдачи в производство" not in login(app, "mkt").get("/orders").data.decode()


def test_bom_visibility(app, sent, no_auto_release):
    """BOM: другой конструктор не видит чужой BOM; руководитель КО — видит; назначенный технолог видит BOM, его заказ и
    изделие в журнале; до выдачи в производство мастер BOM-изделия не видит, маркетинг — в серой группе."""
    from app.models import ROLE_DESIGN, ROLE_MARKETING
    from tests.test_itp import _bom_xlsx

    u = _setup(app)
    _user("des2", ROLE_DESIGN)
    _user("master", ROLE_BLANK)
    des = login(app, "des")
    des.post("/bom/upload", data={"file": (_bom_xlsx(), "bom.xlsx"), "order_no": "26400", "frac": "01"},
             content_type="multipart/form-data")
    p = Project.query.filter_by(number="26400/01").one()
    assert "26400/01" in des.get("/bom").data.decode()
    assert "26400/01" not in login(app, "des2").get("/bom").data.decode()
    assert login(app, "des2").get(f"/bom/{p.id}").status_code == 403
    assert "26400/01" in login(app, "dhead").get("/bom").data.decode()
    # 25.11.2026: конструктор в ТО сам не отправляет — «Отправить руководителю проекта»; РП нет — решает маркетинг
    assert des.post(f"/bom/{p.id}/send").status_code == 403
    des.post(f"/bom/{p.id}/request")
    db.session.expire_all()
    assert p.order_add is not None and p.order_add.pending and p.bom.sent_at is None
    login(app, "mkt").post(f"/order-add/{p.id}", data={"decision": "add"})
    db.session.expire_all()
    assert p.bom.sent_at is not None  # добавлен в заказ — сразу в технологический отдел
    tech = User.query.filter_by(username="tech").one()
    login(app, "th").post(f"/bom/{p.id}/tech", data={"user_id": tech.id})
    db.session.expire_all()
    t = login(app, "tech")
    assert t.get(f"/bom/{p.id}").status_code == 200
    assert t.get(f"/itp/{p.itp_link.itp_id}").status_code == 200   # технолог BOM видит заказ
    from app.itp import sees_project

    assert sees_project(tech, p) and sees_project(u["des"], p) and not sees_project(User.query.filter_by(
        username="master").one(), p)
    assert "26400/01" in login(app, "mkt").get("/orders").data.decode()   # «Ждут выдачи в производство»


def _wps_project(app):
    u = _setup(app)
    login(app, "mkt").post("/itp/new", data={"number": "26114", "title": "Burner", "customer": "Andritz",
                                             "cust_kind": "andritz"})
    p = _upload(app, "tech", "26114/01", designer_id=str(u["des"].id))
    login(app, "sv1").post(f"/itp/{p.itp_link.itp_id}/product-team/{p.id}", data={"role_key": "svar"})
    db.session.expire_all()
    return p


def test_wps_journal_in_app_and_export(app, sent):
    p = _wps_project(app)
    sv = login(app, "sv1")
    page = sv.get(f"/wps/{p.id}").data.decode()
    assert "Шапка журнала" in page and "26114/01" in page and "sv1" in page   # шапка из программы
    # строки — в программе: две новые, пустая не сохраняется
    form = {"id": ["new", "new", "new"], "weld_no": ["1", "2", ""], "wps_no": ["W-1", "W-2", ""],
            "thickness": ["BW4", "FW5", ""], "diameter": ["", "21", ""], "stamp": ["A1", "", ""],
            "heat_no": ["", "", ""], "weld_date": ["", "", ""], "info": ["703860203", "", ""]}
    assert sv.post(f"/wps/{p.id}/rows", data=form).status_code == 302
    j = db.session.get(WpsJournal, p.id)
    assert [w.wps_no for w in j.welds] == ["W-1", "W-2"]
    # удалить вторую, поправить первую
    w1, w2 = j.welds
    form = {"id": [str(w1.id), str(w2.id)], "drop": [str(w2.id)], "weld_no": ["1", "2"], "wps_no": ["W-1a", "W-2"],
            "thickness": ["", ""], "diameter": ["", ""], "stamp": ["", ""], "heat_no": ["", ""],
            "weld_date": ["", ""], "info": ["", ""]}
    sv.post(f"/wps/{p.id}/rows", data=form)
    db.session.expire_all()
    assert [w.wps_no for w in db.session.get(WpsJournal, p.id).welds] == ["W-1a"]
    # шапка: своё значение хранится, пустое — снова из программы
    sv.post(f"/wps/{p.id}/head", data={"serial": "257-E057", "order_no": "", "customer": "ANDRITZ"})
    db.session.expire_all()
    j = db.session.get(WpsJournal, p.id)
    assert j.serial == "257-E057" and j.order_no == ""
    # выгрузка по образцу
    r = sv.get(f"/wps/{p.id}/export")
    assert r.status_code == 200
    ws = load_workbook(io.BytesIO(r.data)).active
    assert ws["A1"].value == "List of used WPS's" and ws["C2"].value == "257-E057" and ws["C4"].value == "26114/01"
    assert ws["A12"].value == "1" and ws["B12"].value == "W-1a" and ws["H7"].value.startswith("VT 100%")
    # без права — только просмотр
    _user("lead9", "lead")
    assert login(app, "des").post(f"/wps/{p.id}/rows", data=form).status_code in (403, 302)


def test_wps_upload_sample_xls(app, sent):
    if not SAMPLE.exists():
        pytest.skip("нет образца files/Pic/26114.01 List of used WPS's.xls")
    p = _wps_project(app)
    sv = login(app, "sv1")
    raw = SAMPLE.read_bytes()
    assert sv.post(f"/wps/{p.id}/upload", data={"file": (io.BytesIO(raw), SAMPLE.name)},
                   content_type="multipart/form-data").status_code == 302
    j = db.session.get(WpsJournal, p.id)
    assert len(j.welds) == 14 and j.serial == "257-E057" and j.designer == "A. Stepanenko" and j.dwg == "703899110"
    assert j.welds[0].wps_no == "1+8.1.T6.4ml rev.1" and j.welds[0].info == "703860203"
    # ещё раз «добавить» — 28 строк, «заменить» — снова 14
    sv.post(f"/wps/{p.id}/upload", data={"file": (io.BytesIO(raw), SAMPLE.name)}, content_type="multipart/form-data")
    db.session.expire_all()
    assert len(db.session.get(WpsJournal, p.id).welds) == 28
    sv.post(f"/wps/{p.id}/upload", data={"file": (io.BytesIO(raw), SAMPLE.name), "mode": "replace"},
            content_type="multipart/form-data")
    db.session.expire_all()
    assert len(db.session.get(WpsJournal, p.id).welds) == 14
    assert len(p.wps_files) == 3   # исходные файлы — в истории

def test_store_sees_purchases_after_release(app, sent, no_auto_release):
    """Склад видит покупные (ПК) только после «Чертежи выданы в производство» (решение владельца 24.11.2026)."""
    p = Project(number="26300/01", created_by=User.query.filter_by(username="tech").one())
    pr = Product(project=p, code="X", name="Frame")
    c = Component(nr="1", code="BOLT-1", qty=4, row_order=1)
    c.ops.append(ComponentOperation(code="ПК", code_raw="ПК", seq=1, qty_plan=4))
    pr.components.append(c)
    db.session.add(p)
    db.session.commit()
    st = login(app, "store")
    assert "26300/01" not in st.get("/store/buy").data.decode()
    p.release = ProjectRelease()
    db.session.commit()
    assert "26300/01" in st.get("/store/buy").data.decode()


def test_bom_by_tech_show_button(app, sent, no_auto_release):
    """BOM технолога: сразу «в ТО», технолог — он сам; до «Показать» видят технолог и главный технолог; после — маркетинг,
    РП, руководитель КО. Предварительный BOM РП главный технолог не видит (ни BOM, ни его заказ)."""
    from tests.test_itp import _bom_xlsx

    _setup(app)
    t = login(app, "tech")
    assert t.post("/bom/upload", data={"file": (_bom_xlsx(), "bom.xlsx"), "order_no": "26400", "frac": "01"},
                  content_type="multipart/form-data").status_code == 302
    p = Project.query.filter_by(number="26400/01").one()
    assert p.bom.sent_at is None and p.bom.tech.username == "tech"  # 25.11.2026: BOM технолога — черновик
    assert "26400/01" in login(app, "th").get("/bom").data.decode()
    for who in ("mkt", "pm", "dhead", "des"):
        assert login(app, who).get(f"/bom/{p.id}").status_code == 403, who
    assert "26400/01" not in login(app, "mkt").get("/orders").data.decode()
    page = t.get(f"/bom/{p.id}").data.decode()
    assert ">Показать</button>" in page and "Отправить в технологический отдел" not in page
    assert t.post(f"/bom/{p.id}/show").status_code == 302
    for who in ("mkt", "pm", "dhead"):
        assert login(app, who).get(f"/bom/{p.id}").status_code == 200, who
    assert login(app, "des").get(f"/bom/{p.id}").status_code == 403
    assert "26400/01" in login(app, "mkt").get("/orders").data.decode()   # серая группа
    # предварительный расчёт РП: главный технолог не видит ни BOM, ни шаблон заказа
    pm = login(app, "pm")
    pm.post("/bom/upload", data={"file": (_bom_xlsx(), "bom.xlsx"), "order_no": "26401", "frac": "01"},
            content_type="multipart/form-data")
    q = Project.query.filter_by(number="26401/01").one()
    th = login(app, "th")
    assert th.get(f"/bom/{q.id}").status_code == 403 and "26401" not in th.get("/itp").data.decode()
    assert "Добавить в заказ и отправить в ТО" in pm.get(f"/bom/{q.id}").data.decode()   # РП одобряет сам (25.11.2026)
    pm.post(f"/bom/{q.id}/send")
    assert th.get(f"/bom/{q.id}").status_code == 200 and "26401" in th.get("/itp").data.decode()

def test_it_bom_see_all(app, sent, no_auto_release):
    """IT («Права доступа» → «BOM — кто видит все BOM»): отдел или пользователь видит все BOM без цепочки."""
    from app.models import ROLE_IT
    from tests.test_itp import _bom_xlsx

    _setup(app)
    _user("it9", ROLE_IT)
    t = login(app, "tech")
    t.post("/bom/upload", data={"file": (_bom_xlsx(), "bom.xlsx"), "order_no": "26400", "frac": "01"},
           content_type="multipart/form-data")
    p = Project.query.filter_by(number="26400/01").one()
    assert login(app, "des").get(f"/bom/{p.id}").status_code == 403
    it = login(app, "it9")
    assert "BOM — кто видит все BOM" in it.get("/admin/rights").data.decode()
    des = User.query.filter_by(username="des").one()
    assert it.post("/admin/rights/bom", data={"user": [des.id]}).status_code == 302
    assert login(app, "des").get(f"/bom/{p.id}").status_code == 200
    assert login(app, "pm").get(f"/bom/{p.id}").status_code == 403
    it.post("/admin/rights/bom", data={"dept": ["pm"]})
    assert login(app, "pm").get(f"/bom/{p.id}").status_code == 200
    assert login(app, "des").get(f"/bom/{p.id}").status_code == 403   # пользователя сняли

def test_chain_fixes_from_full_run(app, sent, no_auto_release):
    """Прогон 4 заказов (24.11.2026): «Журнал WPS готов» по журналу из программы; заключение «Проверка пройдена»
    закрывает работы ОТК позиции; ВК(…) без детали ВК отмечает снабжение; Progress report — «Отделка» вместе с
    завершением изделия."""
    from app.models import ROLE_QC, ROLE_SUPPLY, Operation, Part

    p = _wps_project(app)
    i = p.itp_link.itp
    sv = login(app, "sv1")
    sv.post(f"/wps/{p.id}/rows", data={"id": ["new"], "weld_no": ["1"], "wps_no": ["W-1"], "thickness": [""],
                                        "diameter": [""], "stamp": [""], "heat_no": [""], "weld_date": [""],
                                        "info": [""]})
    sv.post(f"/itp/{i.id}/wps/{p.id}")
    assert db.session.get(Project, p.id).wps_ready is not None
    # работа ОТК (ДСЦ) — закрывается заключением журнала
    op = Operation(code="ДСЦ", code_raw="ДСЦ", name_ru="Пенетрант", dept_confirmed=True)
    op.set_depts([ROLE_QC])
    vk = Operation(code="ВК(ЛР)", code_raw="ВК(ЛР)", name_ru="Лазер на стороне", dept_confirmed=True)
    vk.set_depts([ROLE_SUPPLY])
    db.session.add_all([op, vk])
    c = p.products[0].components[0]
    c.ops.append(ComponentOperation(code="ДСЦ", code_raw="ДСЦ", seq=10, qty_plan=1))
    c2 = p.products[0].components[1]
    c2.ops.append(ComponentOperation(code="ВК(ЛР)", code_raw="ВК(ЛР)", seq=10, qty_plan=1))
    p.release = ProjectRelease()
    db.session.commit()
    login(app, "qc").get("/otk/journal?f=all")
    e = db.session.get(Component, c.id).otk_entry
    _user("master", ROLE_BLANK)
    login(app, "master").post(f"/otk/{e.id}/present")
    login(app, "qc").post(f"/otk/{e.id}/verdict", data={"verdict": OtkEntry.PASS, "act": "P-1"})
    db.session.expire_all()
    assert next(o for o in db.session.get(Component, c.id).ops if o.code == "ДСЦ").state == "d"
    # ВК(ЛР) без детали ВК — снабжение в «Доп. операциях»
    assert Part.query.filter_by(project_id=p.id).count() == 0
    vop = next(o for o in db.session.get(Component, c2.id).ops if o.code == "ВК(ЛР)")
    assert login(app, "supply").post(f"/extra/{vop.id}", data={"done": "1"}).status_code == 302
    db.session.expire_all()
    assert db.session.get(ComponentOperation, vop.id).state == "d"
    # Progress report: «Отделка» без покраски по договору — вместе с завершением / отгрузкой
    from app.progress import auto_values
    from app.summary import project_stats
    from app.itp import counts, load_data

    pp = db.session.get(Project, p.id)
    assert auto_values(pp.itp_link.itp, pp, project_stats(), counts(load_data(pp.itp_link.itp)), None)["finish"] is None
    from app.models import ProjectShipment

    pp.shipment = ProjectShipment(shipped_on=date.today())
    db.session.commit()
    assert auto_values(pp.itp_link.itp, pp, project_stats(), counts(load_data(pp.itp_link.itp)), None)["finish"] == 1.0

def test_it_dept_kanban_switch(app, sent):
    """IT: «Канбан отдела — кому включён»: выключить одному человеку, снять у роли, включить роли."""
    from app.models import ROLE_IT, ROLE_LEAD

    _user("it9", ROLE_IT)
    lead = _user("lead9", ROLE_LEAD)
    lead2 = _user("lead8", ROLE_LEAD)
    assert login(app, "lead9").get("/dept").status_code == 200   # по роли (seed_dept_kanban_v1)
    it = login(app, "it9")
    page = it.get("/admin/rights").data.decode()
    assert "Канбан отдела — кому включён" in page and "lead9" in page
    roles = [a.dept_code for a in __import__("app.models", fromlist=["ModuleAccess"]).ModuleAccess.query
             .filter_by(module="dkb").all()]
    # выключить одному lead9 — у lead8 остаётся
    it.post("/admin/rights/dkb", data={"role": roles, "shown": [lead.id, lead2.id], "on": [lead2.id]})
    assert login(app, "lead9").get("/dept").status_code == 403
    assert "Канбан отдела" not in login(app, "lead9").get("/orders").data.decode()
    assert login(app, "lead8").get("/dept").status_code == 200
    # снять у роли руководителя производства — нет ни у кого; включить lead9 обратно и роль — снова есть
    it.post("/admin/rights/dkb", data={"role": [r for r in roles if r != ROLE_LEAD], "shown": [lead.id, lead2.id],
                                       "on": [lead.id, lead2.id]})
    assert login(app, "lead8").get("/dept").status_code == 403
    it.post("/admin/rights/dkb", data={"role": roles, "shown": [lead.id], "on": [lead.id]})
    assert login(app, "lead9").get("/dept").status_code == 200

def test_owner_decisions_coop_unknown_archive(app, sent, no_auto_release):
    """Решения владельца 24.11.2026: детали ВК — только после выдачи в производство (ведомость в снабжение уходит сама);
    код работы без отдела — отмечает мастер; архив — после «Отгружено» или кнопкой «Закрыть заказ» с сообщением."""
    from app.models import ROLE_MARKETING, Part, ProjectShipment

    p = _wps_project(app)
    # 25.11.2026: заказ маркетинг в ТО не передавал — маршрутка «в обход» ждёт «Добавить в заказ» (РП нет — маркетинг)
    assert p.order_add is not None and p.order_add.pending
    login(app, "mkt").post(f"/order-add/{p.id}", data={"decision": "add"})
    db.session.expire_all()
    assert not p.order_add.pending
    part = Part(project_id=p.id, drawing_no="VK-1", qty_plan=1)
    c = p.products[0].components[0]
    c.ops.append(ComponentOperation(code="ХХ99", code_raw="ХХ99", seq=20, qty_plan=1))  # кода нет в справочнике
    db.session.add(part)
    db.session.commit()
    sup, st = login(app, "supply"), login(app, "store")
    # до выдачи: ведомость не отправить, снабжение и склад деталь не видят, «Заказано» не проходит
    t = login(app, "tech")
    t.post(f"/projects/{p.id}/sheet")
    assert db.session.get(Part, part.id).sheet is None
    assert "VK-1" not in sup.get("/sup?f=all").data.decode()
    sup.post(f"/projects/{p.id}/order", data={"all": "1", "at": "2026-11-24T10:00", "expected": ""})
    assert db.session.get(Part, part.id).order is None
    # «Чертежи выданы в производство» — ведомость ушла сама, снабжение видит и заказывает
    t.post(f"/projects/{p.id}/release")
    db.session.expire_all()
    assert db.session.get(Part, part.id).sheet is not None
    assert "VK-1" in sup.get("/sup").data.decode()
    # неизвестный код — отмечает мастер
    _user("master", ROLE_BLANK)
    from app.models import ProjectLaunch

    db.session.get(Project, p.id).launch = ProjectLaunch()
    db.session.commit()
    op = next(o for o in db.session.get(Component, c.id).ops if o.code == "ХХ99")
    assert login(app, "master").post(f"/extra/{op.id}", data={"done": "1"}).status_code == 302
    db.session.expire_all()
    assert db.session.get(ComponentOperation, op.id).state == "d"
    # архив: «Закрыть заказ» без отгрузки — изделие в архив с пометкой; «вернуть в работу» — обратно
    from app.summary import project_stats

    assert not project_stats()[p.id].completed
    i = db.session.get(Project, p.id).itp_link.itp
    mkt = login(app, "mkt")
    itu_u = _super_it("it9")
    itu = login(app, "it9")  # 04.12.2026: «Закрыть заказ» — экстренная кнопка, по умолчанию только IT / суперпользователь
    assert "закрыть заказ" not in mkt.get(f"/itp/{i.id}").data.decode()
    assert mkt.post(f"/itp/{i.id}/close", data={"reason": "x"}).status_code == 403
    page = itu.get(f"/itp/{i.id}").data.decode()
    assert "Не отгружены: 26114/01" in page and "Не закрыты работы" in page
    itu.post(f"/itp/{i.id}/close")  # без причины — не закрывает
    db.session.expire_all()
    assert db.session.get(Project, p.id).closed is None
    itu.post(f"/itp/{i.id}/close", data={"reason": "заказчик отказался"})
    db.session.expire_all()
    pp = db.session.get(Project, p.id)
    assert pp.closed is not None and "без отгрузки" in pp.closed.note and project_stats()[p.id].completed
    assert "заказчик отказался" in pp.closed.note and "не закрыты работы" in pp.closed.note
    assert mkt.post(f"/itp/{i.id}/close", data={"undo": "1"}).status_code == 403  # маркетинг вернуть не может
    itu.post(f"/itp/{i.id}/close", data={"undo": "1"})  # IT / суперпользователь — может (РП своего заказа — см. test_e2e_lifecycle, сценарий E)
    db.session.expire_all()
    assert db.session.get(Project, p.id).closed is None and not project_stats()[p.id].completed
    # «Отгружено» — изделие в архиве, заказ закрыт сам
    pp = db.session.get(Project, p.id)
    pp.shipment = ProjectShipment()
    from app.models import OrderExpect

    db.session.add(OrderExpect(itp_id=pp.itp_link.itp_id, n_products=1))  # число изделий указано (04.12.2026)
    db.session.commit()
    st.post(f"/ship/{p.id}/ship", data={"on": date.today().isoformat(), "reason": "тест: отгрузка при открытых работах"})
    db.session.expire_all()
    assert project_stats()[p.id].completed and db.session.get(Project, p.id).itp_link.itp.closed_at is not None

def test_archived_bom_hides_template_order(app, sent, no_auto_release):
    """BOM РП «В архив» (предварительный расчёт) — шаблон заказа, созданный этой загрузкой, не виден в «Заказах»
    (кроме загрузившего); «Вернуть из архива» — снова виден."""
    from tests.test_itp import _bom_xlsx

    _setup(app)
    pm = login(app, "pm")
    pm.post("/bom/upload", data={"file": (_bom_xlsx(), "bom.xlsx"), "order_no": "26015", "frac": "01"},
            content_type="multipart/form-data")
    p = Project.query.filter_by(number="26015/01").one()
    mkt = login(app, "mkt")
    assert "Заказ 26015" in mkt.get("/itp").data.decode()
    pm.post(f"/bom/{p.id}/archive")
    assert "Заказ 26015" not in mkt.get("/itp").data.decode()
    assert "Заказ 26015" not in mkt.get("/itp?f=closed").data.decode()
    assert "Заказ 26015" not in pm.get("/itp").data.decode()      # у загрузившего — не «в работе»,
    page = pm.get("/itp?f=closed").data.decode()                  # а во вкладке «закрыто» с пометкой
    assert "Заказ 26015" in page and "BOM в архиве — видите только вы" in page
    pm.post(f"/bom/{p.id}/archive", data={"undo": "1"})
    assert "Заказ 26015" in mkt.get("/itp").data.decode()

def test_archive_exports(app, sent):
    """Архивное изделие: в «Архиве проектов» — выгрузки (Отчёт заказчику с диаграммами, Progress report, ITP);
    «Progress report» → «Закрытые» — закрытый заказ с Excel."""
    from app.models import ProjectShipment

    p = _wps_project(app)
    i = p.itp_link.itp
    pp = db.session.get(Project, p.id)
    pp.shipment = ProjectShipment(shipped_on=date.today())
    from app.models import OrderExpect

    db.session.add(OrderExpect(itp_id=i.id, n_products=1))  # число изделий указано (04.12.2026)
    db.session.commit()
    login(app, "store")  # склад отмечать не нужно — отгрузка уже записана
    from app.itp import auto_close_orders

    auto_close_orders()
    pm = login(app, "pm")
    login(app, "mkt").post(f"/itp/{i.id}/team", data={"role_key": "pm", "user_id": User.query.filter_by(username="pm").one().id})
    page = pm.get("/archive").data.decode()
    assert "Отгружено" in page and "⬇ Отчёт заказчику" in page and "⬇ Progress report" in page and "⬇ ITP" in page
    for url in (f"/ws/report/{p.id}?lang=ru", f"/progress/{i.id}/xlsx", f"/itp/{i.id}/xlsx"):
        r = pm.get(url)
        assert r.status_code == 200 and r.data[:2] == b"PK", url
    lst = pm.get("/progress?f=closed").data.decode()
    assert "Заказ 26114" in lst and f"/progress/{i.id}/xlsx" in lst
    assert "Заказ 26114" not in pm.get("/progress").data.decode()

def test_archived_bom_visible_only_to_uploader_everywhere(app, sent, no_auto_release):
    """p2–p7 (24.11.2026): РП загрузил BOM, никуда не отправил, не нажимал «Показать / Отправить» — «В архив». Изделие и
    его шаблон заказа не видны НИГДЕ (сводная, плановые даты, диаграммы, Progress report, риски, изделия в работе /
    производстве, архив проектов, заказы) ни у кого; у загрузившего — только «BOM → Архив» и «Заказы → закрыто»."""
    from app.models import ROLE_LEAD, ROLE_PM, Setting
    from tests.test_itp import _bom_xlsx

    _setup(app)
    _user("lead9", ROLE_LEAD)
    _user("master9", ROLE_BLANK)
    db.session.add(Setting(key="vis.pm_own", value="0"))  # РП видят и чужое — строже проверка
    db.session.commit()
    pm = login(app, "pm")
    pm.post("/bom/upload", data={"file": (_bom_xlsx(), "bom.xlsx"), "order_no": "26015", "frac": "01"},
            content_type="multipart/form-data")
    p = Project.query.filter_by(number="26015/01").one()
    # пока BOM не в архиве — РП видит его в работе (сводная, плановые даты)
    assert "26015/01" in pm.get("/plan").data.decode()
    pm.post(f"/bom/{p.id}/archive")
    pages = ["/", "/plan", "/charts?who=all", "/charts?done=1&who=all", "/progress", "/progress?f=closed", "/ws/risks?f=all",
             "/orders", "/launched", "/archive", "/itp", "/bom", "/otk/journal?f=all", "/ndt"]
    for who in ("pm", "pm2", "mkt", "th", "dhead", "lead9", "master9", "sv1"):
        c = login(app, who)
        for url in pages:
            r = c.get(url)
            if r.status_code != 200:
                continue  # модуль не положен этой роли
            html = r.data.decode()
            # номер может стоять в выпадающем списке «Проект» — проверяем карточки и ссылки, а не <option>
            body = html.replace('>26015/01</option>', '')
            assert "26015/01" not in body and "Заказ 26015" not in body, (who, url)
    # у загрузившего — только в архиве BOM и во вкладке «закрыто» заказов
    assert "26015/01" in pm.get("/bom?f=arch").data.decode()
    assert "Заказ 26015" in pm.get("/itp?f=closed").data.decode()
    assert login(app, "pm2").get(f"/bom/{p.id}").status_code == 403
    assert login(app, "mkt").get(f"/projects/{p.id}").status_code in (200, 403)  # карточка изделия — по ссылке

def test_risks_of_closed_order_not_open(app, sent, no_auto_release):
    """p4 (24.11.2026): риски закрытого заказа — не «открытые» (вкладка «закрыто»); вернули заказ — снова открытые."""
    from app.models import WsRisk

    u = _setup(app)
    mkt = login(app, "mkt")
    mkt.post("/itp/new", data={"number": "26777", "title": "X", "customer": "A", "cust_kind": "andritz"})
    i = Itp.query.filter_by(number="26777").one()
    mkt.post(f"/itp/{i.id}/team", data={"role_key": "pm", "user_id": u["pm"].id})
    n = sum(1 for r in WsRisk.query.all() if r.order is not None and r.order.id == i.id)
    assert n > 0
    pm = login(app, "pm")
    page = pm.get(f"/ws/risks?order={i.id}&v=list").data.decode()  # 25.11.2026: по умолчанию — доска
    assert "заказ 26777" in page
    _super_it("it9")
    login(app, "it9").post(f"/itp/{i.id}/close", data={"reason": "тест"})
    page = pm.get(f"/ws/risks?order={i.id}&v=list").data.decode()
    assert "заказ 26777" not in page                               # в «открытых» нет
    assert "заказ 26777" in pm.get(f"/ws/risks?order={i.id}&f=closed&v=list").data.decode()
    login(app, "it9").post(f"/itp/{i.id}/close", data={"undo": "1"})
    assert "заказ 26777" in pm.get(f"/ws/risks?order={i.id}&v=list").data.decode()

def test_done_visible_months_and_register_archive(app, sent):
    """Выполненное видно N месяцев (IT, по умолчанию 4): задачи и «отгружено»; реестр — записи архивных изделий во
    вкладке «Архив» (24.11.2026)."""
    from datetime import timedelta

    from app.models import ROLE_IT, ProjectShipment, WsCalc, WsTask
    from app.timeutil import now_utc
    from app.workspace import done_months

    u = _setup(app)
    _user("it9", ROLE_IT)
    assert done_months() == 4
    pm = u["pm"]
    db.session.add_all([WsTask(owner_id=pm.id, title="Свежая", status="done", done_at=now_utc() - timedelta(days=20)),
                        WsTask(owner_id=pm.id, title="Старая", status="done", done_at=now_utc() - timedelta(days=200))])
    db.session.commit()
    c = login(app, "pm")
    page = c.get("/ws?v=list").data.decode()
    assert "Свежая" in page and "Старая" not in page
    login(app, "it9").post("/admin/rights/done-months", data={"months": "12"})
    assert done_months() == 12 and "Старая" in c.get("/ws?v=list").data.decode()
    # реестр: расчёт отгруженного изделия — в «Архиве»
    p = Project(number="26555/01")
    db.session.add(p)
    db.session.flush()
    p.shipment = ProjectShipment(shipped_on=date.today())
    db.session.add(WsCalc(owner_id=pm.id, name="Расчёт 26555/01", projects="26555/01"))
    db.session.commit()
    assert "Расчёт 26555/01" not in c.get("/ws/r/calcs").data.decode()
    assert "Расчёт 26555/01" in c.get("/ws/r/calcs?arch=1").data.decode()

def test_customers_archive_by_months(app, sent):
    """«Заказчики» (25.11.2026): текущие — есть изделия в работе; всё отгружено — «Архив», виден N месяцев (IT), старше —
    только в базе."""
    from datetime import timedelta

    from app.models import ROLE_PM, Product, ProjectShipment

    _user("pm9", ROLE_PM)
    for num, partner, days in (("26700/01", "Work AB", None), ("26701/01", "Fresh AB", 10), ("26702/01", "Old OY", 300)):
        p = Project(number=num)
        db.session.add(p)
        db.session.flush()
        db.session.add(Product(project=p, code="X", name="Item", partner=partner))
        if days is not None:
            p.shipment = ProjectShipment(shipped_on=date.today() - timedelta(days=days))
    db.session.commit()
    c = login(app, "pm9")
    page = c.get("/ws/customers").data.decode()
    assert "Work AB" in page and "Fresh AB" not in page and "Old OY" not in page
    arch = c.get("/ws/customers?arch=1").data.decode()
    assert "Fresh AB" in arch and "Old OY" not in arch and "Work AB" not in arch


def test_order_add_rules(app, sent, no_auto_release):
    """25.11.2026: маршрутка «в обход» ждёт «Добавить в заказ»; главный технолог решает только через N дней;
    напоминание одно; руководитель ТО — «конструктор» (без проработки); маршрутка заменяет BOM; неотправленный BOM — в
    архив через 30 дней; «Удалить» BOM."""
    from datetime import timedelta

    from app.models import BomInfo, OrderAdd
    from app.order_add import auto_archive_boms, reminders
    from app.timeutil import now_utc
    from tests.test_itp import _bom_xlsx

    u = _setup(app)
    mkt = login(app, "mkt")
    mkt.post("/itp/new", data={"number": "26500", "title": "Unit", "customer": "Yara", "cust_kind": "generic"})
    th_user = User.query.filter_by(username="th").one()
    p = _upload(app, "tech", "26500/01", designer_id=str(th_user.id))  # конструктор — руководитель ТО
    i = p.itp_link.itp
    assert i.handed_to == "tech" and i.member("design") is None          # без проработки конструктора
    assert p.order_add.pending
    th = login(app, "th")
    assert th.post(f"/order-add/{p.id}", data={"decision": "add"}).status_code == 403  # ещё рано
    p.order_add.requested_at = now_utc() - timedelta(days=3)
    db.session.commit()
    assert reminders() == 1 and reminders() == 0                          # напоминание — одно
    assert th.post(f"/order-add/{p.id}", data={"decision": "add", "wps_skip": "1"}).status_code == 302
    db.session.expire_all()
    assert p.order_add.decision == "add" and i.wps_skip is not None
    # BOM конструктора того же изделия 26500/02 → маршрутка заменяет BOM
    des = login(app, "des")
    des.post("/bom/upload", data={"file": (_bom_xlsx(), "bom.xlsx"), "order_no": "26500", "frac": "02"},
             content_type="multipart/form-data")
    q = Project.query.filter_by(number="26500/02").one()
    assert q.bom is not None
    q2 = _upload(app, "tech", "26500/02")
    assert q2.id == q.id and q2.bom is None and q2.products and all(c.ops for pr in q2.products for c in pr.components)
    # неотправленный BOM — в архив через 30 дней; «Удалить»
    des.post("/bom/upload", data={"file": (_bom_xlsx(), "bom.xlsx"), "order_no": "26500", "frac": "03"},
             content_type="multipart/form-data")
    r = Project.query.filter_by(number="26500/03").one()
    db.session.get(BomInfo, r.id).uploaded_at = now_utc() - timedelta(days=31)
    db.session.commit()
    assert auto_archive_boms() == 1
    db.session.expire_all()
    assert r.bom_archive is not None
    assert des.post(f"/bom/{r.id}/delete").status_code == 302
    assert Project.query.filter_by(number="26500/03").first() is None
    assert OrderAdd.query.filter_by(project_id=r.id).first() is None


def test_order_add_zero_days(app, sent, no_auto_release):
    """25.11.2026: «через сколько дней» = 0 — руководитель технологического отдела добавляет в заказ сразу."""
    from app.models import Setting

    _setup(app)
    db.session.add(Setting(key="order_add.days", value="0"))
    db.session.commit()
    login(app, "mkt").post("/itp/new", data={"number": "26510", "title": "Unit", "customer": "Yara"})
    p = _upload(app, "tech", "26510/01")
    assert p.order_add.pending
    assert login(app, "th").post(f"/order-add/{p.id}", data={"decision": "add"}).status_code == 302
    db.session.expire_all()
    assert p.order_add.decision == "add"


def test_order_add_with_pm_defers_and_reject_unlinks(app, sent, no_auto_release):
    """25.11.2026: у заказа есть РП — до «Добавить в заказ» заказ не меняется (не «передан в ТО»); РП решает «нужна
    проработка конструктора»; отказ — маршрутка отвязана. Без РП — руководитель ТО (0 дней) «руководитель проекта — я»."""
    from app.models import Setting

    u = _setup(app)
    mkt = login(app, "mkt")
    mkt.post("/itp/new", data={"number": "26520", "title": "Unit", "customer": "Yara"})
    i = Itp.query.filter_by(number="26520").one()
    mkt.post(f"/itp/{i.id}/team", data={"role_key": "pm", "user_id": u["pm"].id})
    p = _upload(app, "tech", "26520/01")
    db.session.expire_all()
    assert p.order_add.pending and not i.handed_to                     # заказ не тронут
    login(app, "pm").post(f"/order-add/{p.id}", data={"decision": "add", "design": "need"})
    db.session.expire_all()
    assert p.order_add.decision == "add" and i.handed_to == "design"
    q2 = _upload(app, "tech", "26520/02")   # заказ уже передан дальше — по цепочке, одобрения не ждёт
    assert q2.order_add is None
    mkt.post("/itp/new", data={"number": "26521", "title": "Unit", "customer": "Yara"})
    i2 = Itp.query.filter_by(number="26521").one()
    mkt.post(f"/itp/{i2.id}/team", data={"role_key": "pm", "user_id": u["pm"].id})
    q = _upload(app, "tech", "26521/01")
    assert q.order_add.pending
    login(app, "pm").post(f"/order-add/{q.id}", data={"decision": "reject", "note": "не наш"})
    db.session.expire_all()
    assert q.itp_link is None and q.order_add.decision == "reject"
    # заказ без РП: руководитель ТО при 0 днях — сразу и становится РП
    db.session.add(Setting(key="order_add.days", value="0"))
    db.session.commit()
    mkt.post("/itp/new", data={"number": "26530", "title": "Unit", "customer": "Yara"})
    j = Itp.query.filter_by(number="26530").one()
    r = _upload(app, "tech", "26530/01")
    db.session.expire_all()
    assert r.order_add.pending and j.handed_to == "tech"               # без РП — сразу в ТО
    login(app, "th").post(f"/order-add/{r.id}", data={"decision": "add", "pm_self": "1"})
    db.session.expire_all()
    assert j.member("pm").user.username == "th" and r.order_add.decision == "add"


def test_order_chain_tasks(app, sent, no_auto_release):
    """25.11.2026 (этап 2): маркетинг «передал в КО» → задача руководителю КО → назначил конструктора → задача у него;
    его «Готово» = «Чертежи проработаны» → задача главному технологу → назначил технолога (переназначил — задача ушла к
    новому, у прежнего исчезла) → «Готово» технолога — только после маршрутки, привязанной к заказу."""
    from app.chain import sync
    from app.models import ROLE_TECH, WsTask

    u = _setup(app)
    _user("tech2", ROLE_TECH)
    mkt = login(app, "mkt")
    mkt.post("/itp/new", data={"number": "26600", "title": "Unit", "customer": "Yara"})
    i = Itp.query.filter_by(number="26600").one()
    mkt.post(f"/itp/{i.id}/hand", data={"to": "design"})

    def tasks(who):
        uid = User.query.filter_by(username=who).one().id
        return [t for t in WsTask.query.filter_by(owner_id=uid).all() if "Заказ 26600" in t.title]

    dh = tasks("dhead")
    assert len(dh) == 1 and "назначить конструктора" in dh[0].title and dh[0].status != "done"
    login(app, "dhead").post(f"/itp/{i.id}/team", data={"role_key": "design", "user_id": u["des"].id})
    db.session.expire_all()
    assert tasks("dhead")[0].status == "done"                       # назначил — его задача выполнена
    d = tasks("des")
    assert len(d) == 1 and "проработать чертежи" in d[0].title
    des = login(app, "des")
    des.post(f"/tasks/{d[0].id}/done")                               # «Готово» = «Чертежи проработаны»
    db.session.expire_all()
    assert i.design_done_at is not None
    th = tasks("th")
    assert th and "назначить технолога" in th[0].title
    tech2 = User.query.filter_by(username="tech2").one()
    login(app, "th").post(f"/itp/{i.id}/team", data={"role_key": "tech", "user_id": tech2.id})
    db.session.expire_all()
    assert tasks("tech2") and not tasks("tech")
    tech = User.query.filter_by(username="tech").one()
    login(app, "th").post(f"/itp/{i.id}/team", data={"role_key": "tech", "user_id": tech.id})   # переназначил
    db.session.expire_all()
    assert not tasks("tech2") and len(tasks("tech")) == 1           # у прежнего задача исчезла
    t = tasks("tech")[0]
    tc = login(app, "tech")
    tc.post(f"/tasks/{t.id}/done")
    db.session.expire_all()
    assert db.session.get(WsTask, t.id).status != "done"            # маршрутки ещё нет
    _upload(app, "tech", "26600/01")
    tc.post(f"/tasks/{t.id}/done")
    db.session.expire_all()
    assert db.session.get(WsTask, t.id).status == "done"
    # руководитель ТО снял технолога — задача исчезает (выполненная остаётся в архиве у технолога)
    login(app, "th").post(f"/itp/{i.id}/team", data={"role_key": "tech", "remove": "1"})
    db.session.expire_all()
    assert db.session.get(WsTask, t.id) is not None
    assert sync() >= 0


def test_pm_ndt_not_needed(app, sent, no_auto_release):
    """25.11.2026 (pict 47): руководитель проекта заказа может «NDT не нужен» / «NDT нужен»; чужой РП — нет."""
    from app.models import ROLE_PM

    u = _setup(app)
    _user("pm_other", ROLE_PM)
    mkt = login(app, "mkt")
    mkt.post("/itp/new", data={"number": "26700", "title": "Unit", "customer": "Yara"})
    i = Itp.query.filter_by(number="26700").one()
    mkt.post(f"/itp/{i.id}/team", data={"role_key": "pm", "user_id": u["pm"].id})
    mkt.post(f"/itp/{i.id}/hand", data={"to": "tech"})
    p = _upload(app, "tech", "26700/01")
    assert login(app, "pm_other").post(f"/ndt/{p.id}/skip").status_code in (403, 404)
    pm = login(app, "pm")
    assert "NDT не нужен" in pm.get(f"/itp/{i.id}").data.decode()
    r = pm.post(f"/ndt/{p.id}/skip", data={"next": f"/itp/{i.id}"})
    assert r.status_code == 302, r.status_code
    db.session.expire_all()
    assert p.ndt_skip is not None
    pm.post(f"/ndt/{p.id}/skip", data={"undo": "1"})
    db.session.expire_all()
    assert p.ndt_skip is None


def test_otk_not_needed(app, sent, no_auto_release):
    """25.11.2026: «Приёмка ОТК не нужна» (РП заказа, причина обязательна) — проверки ОТК изделия «пройдены» с пометкой,
    «Проверка ОТК» 100 %; «нужна — включить» — снова ждут ОТК."""
    from app.production import _otk_progress
    from app.models import OtkEntry

    u = _setup(app)
    mkt = login(app, "mkt")
    mkt.post("/itp/new", data={"number": "26800", "title": "Ложементы", "customer": "Yara"})
    i = Itp.query.filter_by(number="26800").one()
    mkt.post(f"/itp/{i.id}/team", data={"role_key": "pm", "user_id": u["pm"].id})
    mkt.post(f"/itp/{i.id}/hand", data={"to": "tech"})
    p = _upload(app, "tech", "26800/01")
    comp = p.products[0].components[0]
    if comp.otk_entry is None:
        from app.models import OtkCheck

        comp.otk_entry = OtkEntry(source="pm")
        comp.otk_entry.checks.append(OtkCheck(code="ОТК", source="request"))
        db.session.commit()
    before = _otk_progress(p)
    assert before[1] >= 1 and before[0] < before[1]
    pm = login(app, "pm")
    pm.post(f"/otk-skip/{p.id}", data={"reason": ""})
    db.session.expire_all()
    assert p.otk_skip is None                                        # без причины — нельзя
    pm.post(f"/otk-skip/{p.id}", data={"reason": "транспортные ложементы"})
    db.session.expire_all()
    assert p.otk_skip is not None
    done = _otk_progress(p)
    assert done[0] == done[1]                                        # 100 %
    pm.post(f"/otk-skip/{p.id}", data={"undo": "1"})
    db.session.expire_all()
    assert p.otk_skip is None and _otk_progress(p)[0] < _otk_progress(p)[1]


def test_ship_not_needed(app, sent, no_auto_release):
    """25.11.2026: «Упаковка и отгрузка не нужны» (РП заказа) — изделие с выполненными работами само в архив."""
    from app.models import ComponentOperation
    from app.summary import project_stats
    from app.timeutil import now_utc

    u = _setup(app)
    mkt = login(app, "mkt")
    mkt.post("/itp/new", data={"number": "26900", "title": "Ложементы", "customer": "Yara"})
    i = Itp.query.filter_by(number="26900").one()
    mkt.post(f"/itp/{i.id}/team", data={"role_key": "pm", "user_id": u["pm"].id})
    mkt.post(f"/itp/{i.id}/hand", data={"to": "tech"})
    p = _upload(app, "tech", "26900/01")
    assert login(app, "mkt").post(f"/itp/{i.id}/ship-skip").status_code == 403
    pm = login(app, "pm")
    pm.post(f"/itp/{i.id}/ship-skip")
    db.session.expire_all()
    assert i.ship_skip is not None and not project_stats()[p.id].completed   # работы ещё не сделаны
    for o in ComponentOperation.query.all():
        o.done_at = now_utc()
    for x in p.parts:
        x.received_at = x.inspected_at = now_utc()
    db.session.commit()
    pm.get(f"/itp/{i.id}")
    db.session.expire_all()
    assert project_stats()[p.id].completed and p.shipment.doc_no == "отгрузка не нужна"
