"""Заготовительный участок: запуск в производство мастером, ведомости участков (трубный лазер, пила, вальцы,
механика…), цепочка «предыдущая операция сделана — можно делать», номер плавки, архив участка, загрузка участков."""
import io
from datetime import timedelta

from openpyxl import load_workbook

from app.extensions import db
from app.models import (ROLE_BLANK, ROLE_HR, ROLE_MARKETING, ROLE_SVAR, Component, ComponentOperation, Department,
                        Operation, OtkEntry, Product, Project, StationArchive, UserModule, UserProfile)
from app.timeutil import now_utc
from tests.conftest import login
from tests.test_laser import add_user


def add_worker(name, module, position="Рабочий"):
    """Рабочий участка: отдел «Заготовительный участок» (как мастер), лично — только своя ведомость."""
    u = add_user(name, ROLE_BLANK)
    db.session.add(UserProfile(user_id=u.id, position=position, custom_modules=True))
    db.session.add(UserModule(user_id=u.id, module=module))
    db.session.commit()
    return u


def make_project(number="26120/01"):
    op = Operation(code="ЛР", code_raw="ЛР", name_ru="Лазерная резка", dept_confirmed=True)
    op.set_depts([ROLE_BLANK])
    db.session.add(op)
    p = Project(number=number)
    pr = Product(project=p, code="703823375", name="NPP12 CNCG Burner", partner="ANDRITZ", ship_date="15.02.2027")
    data = [  # № по МК, код, материал, заготовка, кол-во, маршрут, эскиз
        ("111", "703793619 поз.2", "Plate S3 EN10088-2 1,4301", "1520*75", 1, ["ЛР", "В", "С"], "ЭСКИЗ"),
        ("85", "703791204 поз.3", "Round bar Ø20h9 EN10088-3 1,4301", "L=1102", 1, ["П", "Т", "Ф", "С"], ""),
        ("10", "703862983 поз.7", "Pipe Ø139,7x2,6 EN10217-7 1,4404", "L=475", 2, ["ТЛ", "Т", "С"], ""),
    ]
    for nr, code, mat, blank, qty, ops, sketch in data:
        c = Component(nr=nr, code=code, name="Part", material=mat, blank=blank, qty=qty, mat_note=sketch,
                      row_order=int(nr))
        pr.components.append(c)
        for i, o in enumerate(ops, 1):
            c.ops.append(ComponentOperation(code=o, code_raw=o, seq=i, qty_plan=qty))
    db.session.add(p)
    db.session.commit()
    return p


def op_of(nr, code):
    return ComponentOperation.query.join(Component).filter(Component.nr == nr, ComponentOperation.code == code).one()


def test_departments_exist(app):
    names = {d.code: d.name for d in Department.query}
    assert names[ROLE_MARKETING] == "Маркетинг" and "tube" not in names  # участки — один отдел с мастером
    assert names[ROLE_HR] == "HR" and "mech" not in names  # «Мехобработка» упразднена


def test_launch_chain_marks_and_archive(app, sent):
    p = make_project()
    add_user("master", ROLE_BLANK)
    add_user("mkt", ROLE_MARKETING)
    for name, module in (("tube", "tube"), ("saw", "saw"), ("roll", "roll"), ("mech", "mach"), ("laser", "laser")):
        add_worker(name, module)
    tube, master = login(app, "tube"), login(app, "master")
    # рабочий в отделе мастера, но права мастера ему не достаются: запуск, выдача в бригаду, чужие ведомости
    assert tube.get("/blanks").status_code == 403 and tube.post(f"/blanks/launch/{p.id}").status_code == 403
    assert tube.post(f"/projects/{p.id}/issue", data={"all": "1"}).status_code == 403
    assert tube.get(f"/projects/{p.id}").status_code == 403  # карточка проекта — только с закладками проекта

    # своя закладка; пока мастер не запустил — части проекта у рабочего нет
    assert tube.get("/").headers["Location"] == "/blanks/tube"
    page = tube.get("/blanks/tube").data.decode()
    assert "Трубный лазер" in page and "26120/01" not in page and "Пила" not in page  # чужих участков в меню нет
    assert tube.get(f"/blanks/tube?project={p.id}").status_code == 302
    assert tube.post(f"/blanks/tube/{op_of('10', 'ТЛ').id}/done", data={"qty": "2"}).status_code == 403

    # мастер: «Отправить в производство»; маркетингу «Запуск в производство» не нужен (решение владельца)
    assert ">▶ Отправить в производство</button>" in master.get("/blanks").data.decode()
    mkt = login(app, "mkt")
    assert mkt.get("/blanks").status_code == 403
    assert mkt.post(f"/blanks/launch/{p.id}").status_code == 403
    master.post(f"/blanks/launch/{p.id}")
    db.session.expire_all()
    assert p.launch is not None

    # ведомость трубного лазера: колонки бланка, № чертежа и поз. разделены, сортамент и марка разобраны
    page = tube.get(f"/blanks/tube?project={p.id}").data.decode()
    assert ">26120/01<" in page and "<b>703862983</b>" in page and "<td>7</td>" in page
    assert "Pipe Ø139,7x2,6 EN10217-7" in page and "1.4404" in page and "можно делать" in page
    assert "703791204" not in page  # пила — не трубный лазер
    # рабочий отмечает, пишет плавку; больше плана нельзя
    tl = op_of("10", "ТЛ")
    assert "от 0 до 2" in tube.post(f"/blanks/tube/{tl.id}/done", data={"qty": "3"}, follow_redirects=True).data.decode()
    tube.post(f"/blanks/tube/{tl.id}/heat", data={"heat": "H-512"})
    r = tube.post(f"/blanks/tube/{tl.id}/done", data={"qty": "2"}, follow_redirects=True).data.decode()
    assert "Следующая операция — Т" in r
    db.session.expire_all()
    assert tl.state == "d" and tl.done_by.username == "tube" and tl.record.heat_no == "H-512"
    # чужой участок: нет модуля
    assert login(app, "saw").post(f"/blanks/tube/{tl.id}/done", data={"qty": "1"}).status_code == 403
    assert login(app, "saw").get("/blanks/tube").status_code == 403

    # цепочка: вальцы ждут лазер; после ЛР — «можно делать»
    roll = login(app, "roll")
    assert "ждёт ЛР" in roll.get(f"/blanks/roll?project={p.id}").data.decode()
    login(app, "laser").post(f"/laser/{op_of('111', 'ЛР').id}/cut", data={"qty": "1"})
    page = roll.get(f"/blanks/roll?project={p.id}").data.decode()
    assert "ждёт ЛР" not in page and "можно делать" in page and "ЭСКИЗ" in page
    # механика: токарная по трубе готова (трубный лазер сделан), по валу ждёт пилу; маршрут детали виден
    page = login(app, "mech").get(f"/blanks/mach?project={p.id}").data.decode()
    assert "ждёт П" in page and 'class="route"' in page and "Операция" in page
    # мастер может отметить за рабочего (по бумажной ведомости)
    master.post(f"/blanks/saw/{op_of('85', 'П').id}/done", data={"qty": "1"})
    db.session.expire_all()
    assert op_of("85", "П").done_by.username == "master"

    # выгрузка ведомости
    ws = load_workbook(io.BytesIO(tube.get(f"/blanks/tube/export?project={p.id}").data)).active
    rows = list(ws.iter_rows(min_row=6, values_only=True))
    assert len(rows) == 1 and rows[0][0] == "10" and "H-512" in rows[0] and "Готово" in rows[0]

    # архив: всё сделано -> «в архив», часть проекта уходит из списка участка; можно вернуть
    assert "в архив" in tube.get(f"/blanks/tube?project={p.id}").data.decode()
    tube.post(f"/blanks/tube/project/{p.id}/archive")
    assert StationArchive.query.filter_by(station="tube", project_id=p.id).count() == 1
    page = tube.get("/blanks/tube").data.decode()
    assert "Открыть ведомость" not in page and "Архив (" not in page  # рабочему архив не показывается (IT)
    assert "26120/01" not in tube.get("/blanks/tube?archive=1").data.decode()
    assert "26120/01" in master.get("/blanks/tube?archive=1").data.decode()  # мастер видит архив
    tube.post(f"/blanks/tube/project/{p.id}/archive", data={"undo": "1"})
    assert StationArchive.query.count() == 0
    # нельзя убрать в архив, пока не всё сделано
    roll.post(f"/blanks/roll/project/{p.id}/archive")
    assert StationArchive.query.count() == 0
    # сам уходит в архив через неделю после последней отметки
    tl.done_at = now_utc() - timedelta(days=8)
    db.session.commit()
    assert "Открыть ведомость" not in tube.get("/blanks/tube").data.decode()

    # загрузка участков у мастера: вальцы — 1 работа, можно делать 1
    page = master.get("/blanks").data.decode()
    assert "в производстве с" in page and "можно делать сейчас: 1" in page and "Вальцы <b>1</b>" in page
    # отмена запуска — рабочие больше не видят
    master.post(f"/blanks/launch/{p.id}", data={"undo": "1"})
    db.session.expire_all()
    assert p.launch is None and roll.get(f"/blanks/roll?project={p.id}").status_code == 302


def test_otk_act_number_and_welding_inspector(app, sent):
    p = make_project()
    comp = Component(nr="1", code="703823375", name="Burner", qty=1, row_order=1)  # сборка (СБО)
    comp.ops.append(ComponentOperation(code="СБО", code_raw="СБО", seq=1, qty_plan=1))
    p.products[0].components.append(comp)
    db.session.commit()
    add_user("svar", ROLE_SVAR)
    add_user("master", ROLE_BLANK)
    svar = login(app, "svar")
    # инспектор по сварке видит только журнал: добавляет сборку прямо в журнале, ставит плановую дату, предъявляет
    page = svar.get("/otk/journal").data.decode()
    assert "Добавить на проверку ОТК" in page and "703823375" in page and "Сводная по изделиям" not in page
    svar.post("/otk/add", data={"component_id": comp.id, "kinds": ["ВИК"]})  # вида нет в маршруте — выбор обязателен
    e = OtkEntry.query.one()
    # плановая дата (24.11.2026): отметка IT «может ставить плановые даты» + в команде изделия; мастер без неё — нет
    from app.models import ProjectMember, User, UserDuty

    u = User.query.filter_by(username="svar").one()
    db.session.add_all([UserDuty(user_id=u.id, duty="plan"), ProjectMember(project=p, role_key="svar", user=u)])
    db.session.commit()
    svar.post(f"/otk/{e.id}/plan", data={"plan_date": "2026-12-01"})
    assert login(app, "master").post(f"/otk/{e.id}/plan", data={"plan_date": "2026-12-02"}).status_code == 403
    svar.post(f"/otk/{e.id}/present")
    db.session.expire_all()
    assert e.plan_date == "2026-12-01" and e.presented_by.username == "svar"
    # ОТК: заключение + № акта + комментарий; второй раз перезаписать нельзя
    qc = login(app, "qc")
    qc.post(f"/otk/{e.id}/verdict", data={"verdict": "Не пройдена — доработать и предъявить повторно", "act": "NCR-17",
                                          "note": "непровар"})
    r = qc.post(f"/otk/{e.id}/verdict", data={"verdict": "Проверка пройдена", "act": "P-1"}, follow_redirects=True).data.decode()
    db.session.expire_all()
    assert e.verdict_kind == "fail" and e.act.act_no == "NCR-17" and "изменить его нельзя" in r
    # своё производство: решения конструктора и технолога; писем снабжению нет (есть только «предъявлено» — ОТК)
    assert e.needs_decisions and all("предъявлено ОТК" in s for _, s, _ in sent)
    assert "протокол № NCR-17" in qc.get("/otk/journal?f=all").data.decode()
