import io
import re

from app.extensions import db
from app.models import Notification, Part, Project
from tests.conftest import login, make_xlsx, order_all, send_sheet, SAMPLE


def upload(c, number="P-1", mode=None):
    r = c.post("/import", data={"file": (make_xlsx(SAMPLE, project=number), "t.xlsx")},
               content_type="multipart/form-data")
    assert r.status_code == 302, r.data.decode()
    token = r.headers["Location"].rsplit("/", 1)[1]
    assert c.get(f"/import/{token}").status_code == 200   # предпросмотр
    data = {"mode": mode} if mode else {}
    return c.post(f"/import/{token}/confirm", data=data)


def ids(app, number):
    return [p.id for p in Project.query.filter_by(number=number).one().parts]


def test_roles_enforced_on_server(app, sent):
    store, qc, tech = login(app, "store"), login(app, "qc"), login(app, "tech")
    assert store.get("/import").status_code == 403
    assert qc.post("/projects/new", data={"number": "Z"}).status_code == 403
    upload(tech)
    pid = Project.query.one().id
    part = Project.query.one().parts[0].id
    assert store.post(f"/projects/{pid}/delete").status_code == 403
    assert store.post(f"/parts/{part}/delete").status_code == 403
    assert qc.post(f"/projects/{pid}/receive", data={"part_ids": part}).status_code == 403
    assert store.post(f"/projects/{pid}/inspect", data={"no_protocol": "1", "part_ids": part}).status_code == 403


def test_full_cycle_sends_each_mail_once(app, sent, no_auto_dispatch):
    tech, store, qc, sup = login(app, "tech"), login(app, "store"), login(app, "qc"), login(app, "supply")
    upload(tech)
    assert sent == []                                  # при загрузке писем нет — ждём ведомость
    p = Project.query.one()
    a, b = [x.id for x in p.parts]
    assert p.status == "await_sheet"
    # снабжение не видит детали и не может заказать, пока технолог не отправил ведомость
    assert "A-1" not in sup.get("/sup?f=all").data.decode()
    sup.post(f"/projects/{p.id}/order", data={"part_ids": a, "at": "2026-11-19T07:00"})
    assert db.session.get(Part, a).order is None
    # 1) технолог одной кнопкой: «Ведомость отправлена» -> письмо снабженцу
    tech.post(f"/projects/{p.id}/sheet")
    db.session.expire_all()
    assert all(x.sheet for x in p.parts) and p.status == "await_order"
    assert [m[0] for m in sent] == ["office-supply@apl.ee"]
    assert "детали внешней кооперации (ВК)" in sent[0][2] and "Технолог пришлёт вам чертежи" in sent[0][2]
    assert "№P-1" in sent[0][2] and "http://test/projects/" in sent[0][2]
    tech.post(f"/projects/{p.id}/sheet")             # повторно — письма нет
    assert len(sent) == 1
    assert "A-1" in sup.get("/sup").data.decode() and "Заказано всё по P-1" in sup.get("/sup").data.decode()
    # склад не может принять незаказанную деталь
    store.post(f"/projects/{p.id}/receive", data={"part_ids": a, "at": "2026-11-19T09:00"})
    assert db.session.get(Part, a).received_at is None
    # 2) снабженец: заказана одна — склад ещё не уведомлён; заказаны все — письмо кладовщику
    sup.post(f"/projects/{p.id}/order", data={"part_ids": a, "at": "2026-11-19T08:00"})
    assert len(sent) == 1
    # заказанная, но не отправленная мастером на ВК деталь: склад видит её только во «Все», кнопка «Принято» выключена
    assert "Мастер ещё не отметил" in store.get("/acc?f=all").data.decode()
    assert "A-1" not in store.get("/acc").data.decode()
    sup.post(f"/projects/{p.id}/order", data={"all": "1", "at": "2026-11-19T08:10", "expected": "2026-11-25"})
    # 02.12.2026: письмо — МАСТЕРУ (отправить детали на ВК), а не кладовщику
    assert [m[0] for m in sent] == ["office-supply@apl.ee", "office3@apl.ee"]
    assert "отправьте детали на внешнюю кооперацию" in sent[1][1] and "«Отправлено на ВК»" in sent[1][2]
    assert "Время заказа: 19.11.2026 08:00 — 19.11.2026 08:10" in sent[1][2] and "ожидается 25.11.2026" in sent[1][2]
    # склад не может принять, пока мастер не нажал «Отправлено на ВК»
    store.post(f"/projects/{p.id}/receive", data={"part_ids": a, "at": "2026-11-19T08:30"})
    db.session.expire_all()
    assert db.session.get(Part, a).received_at is None and not db.session.get(Part, a).receipts
    from app.models import ROLE_BLANK, User
    mu = User(username="master0", role=ROLE_BLANK, full_name="master0")
    mu.set_password("password123")
    db.session.add(mu)
    db.session.commit()
    master0 = login(app, "master0")
    assert store.post(f"/projects/{p.id}/dispatch", data={"all": "1"}).status_code == 403   # только мастер
    master0.post(f"/projects/{p.id}/dispatch", data={"all": "1"})
    db.session.expire_all()
    assert all(x.dispatch for x in p.parts)
    # мастер отправил — кладовщику письмо (принять по приходу с кооперации)
    assert [m[0] for m in sent] == ["office-supply@apl.ee", "office3@apl.ee", "office1@apl.ee"]
    assert "Необходимо принять материал с кооперации по проекту №P-1" in sent[2][2]
    master0.post(f"/projects/{p.id}/dispatch", data={"all": "1"})                 # повторно — письма нет
    assert len(sent) == 3

    # ОТК не может проверить непринятую деталь
    qc.post(f"/projects/{p.id}/inspect", data={"no_protocol": "1", "part_ids": a, "at": "2026-11-19T10:00"})
    assert db.session.get(Part, a).inspected_at is None

    # 24.11.2026: письмо ОТК — на каждую приёмку (можно частями)
    store.post(f"/projects/{p.id}/receive", data={"part_ids": a, "at": "2026-11-19T09:00"})
    assert [m[0] for m in sent][-1] == "office2@apl.ee" and len(sent) == 4
    assert "приняты на склад" in sent[3][1] and "A-1 — принято сейчас 3 шт; всего принято 3 из 3" in sent[3][2]
    store.post(f"/projects/{p.id}/receive", data={"part_ids": [a, b], "at": "2026-11-19T09:30"})
    assert [m[0] for m in sent][-1] == "office2@apl.ee" and len(sent) == 5   # A-1 уже принята — только C-3
    assert "C-3" in sent[4][2] and "A-1" not in sent[4][2] and "19.11.2026 09:30" in sent[4][2]

    # письмо мастеру — на каждую проверку «пройден»
    qc.post(f"/projects/{p.id}/inspect", data={"no_protocol": "1", "part_ids": a, "at": "2026-11-19T11:00"})
    assert [m[0] for m in sent][-1] == "office3@apl.ee" and len(sent) == 6
    qc.post(f"/projects/{p.id}/inspect", data={"no_protocol": "1", "part_ids": b, "at": "2026-11-19T12:15"})
    assert [m[0] for m in sent][-1] == "office3@apl.ee" and len(sent) == 7
    assert "можно отдать в бригаду" in sent[6][1] and "можно брать в работу" in sent[6][2]
    assert "19.11.2026 12:15" in sent[6][2]
    assert Project.query.one().status == "done"
    assert "можно в работу" in tech.get(f"/projects/{p.id}").data.decode()
    # мастер заготовительного участка видит отметку в «Сводной»
    from app.models import ROLE_BLANK, User
    u = User(username="master", role=ROLE_BLANK, full_name="master")
    u.set_password("password123")
    db.session.add(u)
    db.session.commit()
    assert "Кооперация проверена — можно в работу" in login(app, "tech").get("/").data.decode()  # «Сводная» — у технолога

    # отмена проверки и новая проверка — это новая проверка: мастер получает письмо о ней
    qc.post(f"/parts/{a}/uninspect")
    db.session.expire_all()
    assert db.session.get(Part, a).inspected_at is None
    qc.post(f"/projects/{p.id}/inspect", data={"no_protocol": "1", "part_ids": a, "at": "2026-11-19T12:30"})
    assert len(sent) == 8 and db.session.get(Part, a).inspected_at is not None
    tech.post(f"/projects/{p.id}/sheet")                       # повторная ведомость — письма нет
    assert len(sent) == 8


def test_master_issues_checked_parts_to_brigade(app, sent):
    from app.models import ROLE_BLANK, User
    u = User(username="master", role=ROLE_BLANK, full_name="Мастер")
    u.set_password("password123")
    db.session.add(u)
    db.session.commit()
    tech, store, qc, master = login(app, "tech"), login(app, "store"), login(app, "qc"), login(app, "master")
    upload(tech)
    p = Project.query.one()
    a, b = [x.id for x in p.parts]
    order_all(app, p)
    store.post(f"/projects/{p.id}/receive", data={"part_ids": [a, b], "at": "2026-11-19T09:00"})
    qc.post(f"/projects/{p.id}/inspect", data={"no_protocol": "1", "part_ids": a, "at": "2026-11-19T10:00"})
    # у мастера — раздел с проверенными ОТК деталями: только A-1 (C-3 ещё на контроле)
    page = master.get("/iss").data.decode()
    assert "Отправка и выдача ВК" in page and "A-1" in page and "C-3" not in page
    assert "Отданы в бригаду</button>" in page and "Отдать всё по P-1" in page
    # непроверенную деталь отдать нельзя
    master.post(f"/projects/{p.id}/issue", data={"part_ids": b, "at": "2026-11-19T11:00"})
    assert db.session.get(Part, b).issue is None
    # по детали
    master.post(f"/projects/{p.id}/issue", data={"part_ids": a, "at": "2026-11-19T11:00", "next": "/iss"})
    db.session.expire_all()
    assert db.session.get(Part, a).issue.issued_by.username == "master"
    # ОТК не может снять контроль у отданной детали
    qc.post(f"/parts/{a}/uninspect")
    db.session.expire_all()
    assert db.session.get(Part, a).inspected_at is not None
    # на всю часть проекта
    qc.post(f"/projects/{p.id}/inspect", data={"no_protocol": "1", "part_ids": b, "at": "2026-11-19T10:30"})
    master.post(f"/projects/{p.id}/issue", data={"all": "1", "at": "2026-11-19T12:00"})
    db.session.expire_all()
    assert all(x.issue for x in Project.query.one().parts)
    assert "Кооперация отдана в бригаду" in login(app, "tech").get("/").data.decode()
    # остальные отметить не могут
    assert tech.post(f"/projects/{p.id}/issue", data={"all": "1"}).status_code == 403
    assert store.get("/iss").status_code == 403


def test_supply_screen_and_rights(app, sent, no_auto_dispatch):
    tech, sup, store = login(app, "tech"), login(app, "supply"), login(app, "store")
    upload(tech)
    p = Project.query.one()
    a = p.parts[0].id
    assert sup.get("/").headers["Location"] == "/sup"          # своя закладка
    # технолог: кнопка на всю часть проекта, «Заказано» технолог не ставит
    page = tech.get("/coop").data.decode()
    assert "Ведомость отправлена</button>" in page and "Заказано</button>" not in page
    assert tech.post(f"/projects/{p.id}/order", data={"all": "1"}).status_code == 403
    assert sup.post(f"/projects/{p.id}/sheet").status_code == 403
    send_sheet(app, p)
    page = sup.get("/sup").data.decode()
    assert "Заказ деталей ВК" in page and "Заказано</button>" in page and "A-1" in page
    # склад видит «Ещё не заказано», кнопка «Принято» недоступна; заказывать склад не может
    assert "Ещё не заказано" in store.get("/acc?f=all").data.decode()
    assert store.post(f"/projects/{p.id}/order", data={"part_ids": a}).status_code == 403
    sup.post(f"/projects/{p.id}/order", data={"part_ids": a, "at": "2026-11-19T08:00", "next": "/sup"})
    db.session.expire_all()
    assert db.session.get(Part, a).order.ordered_by.username == "supply"
    # отмена «Заказано» до приёмки — можно; после приёмки — нельзя
    sup.post(f"/parts/{a}/unorder")
    db.session.expire_all()
    assert db.session.get(Part, a).order is None
    order_all(app, p)
    from app.models import ROLE_BLANK, User
    mu = User(username="master0", role=ROLE_BLANK, full_name="master0")
    mu.set_password("password123")
    db.session.add(mu)
    db.session.commit()
    login(app, "master0").post(f"/projects/{p.id}/dispatch", data={"all": "1"})   # шаг мастера «Отправлено на ВК»
    store.post(f"/projects/{p.id}/receive", data={"part_ids": a, "at": "2026-11-19T09:00"})
    sup.post(f"/parts/{a}/unorder")
    db.session.expire_all()
    assert db.session.get(Part, a).order is not None


def test_smtp_failure_is_logged_and_retry_works(app, sent):
    tech = login(app, "tech")
    upload(tech)
    sent.fail = True
    r = tech.post(f"/projects/{Project.query.one().id}/sheet")   # письмо снабженцу
    assert r.status_code == 302                         # приложение не упало
    n = Notification.query.one()
    assert n.status == "error" and "smtp down" in n.error
    page = tech.get(f"/projects/{n.project_id}").data.decode()
    assert "smtp down" in page and "Повторить" in page
    sent.fail = False
    tech.post(f"/notifications/{n.id}/retry")
    assert Notification.query.one().status == "sent" and len(sent) == 1


def test_reupload_keeps_statuses_and_notifies_new_parts(app, sent):
    tech, store = login(app, "tech"), login(app, "store")
    upload(tech)
    p = Project.query.one()
    a = p.parts[0].id
    order_all(app, p)
    store.post(f"/projects/{p.id}/receive", data={"part_ids": a, "at": "2026-11-19T09:00"})
    # повторная загрузка, режим «заменить»: файл содержит ту же пару деталей, статусы не сбрасываются
    upload(tech, mode="replace")
    assert db.session.get(Part, a).received_at is not None and db.session.get(Part, a).order is not None
    assert Project.query.count() == 1 and len(Project.query.one().parts) == 2
    # вручную добавленная деталь -> новый раунд; письмо снабженцу — после «Ведомость отправлена» только с ней
    before = len(sent)
    tech.post(f"/projects/{p.id}/parts/add", data={"drawing_no": "NEW-1", "qty_plan": "2"})
    assert len(sent) == before and Project.query.one().cycle == 2
    send_sheet(app, Project.query.one())
    assert len(sent) == before + 1 and "дополн" in sent[-1][1] and sent[-1][0] == "office-supply@apl.ee"
    assert "NEW-1" in sent[-1][2] and "A-1" not in sent[-1][2]
    # после заказа новой детали — письмо МАСТЕРУ (дополнение, отправить на ВК) только с ней
    order_all(app, Project.query.one())
    assert sent[-1][0] == "office3@apl.ee" and "дополн" in sent[-1][1] and "NEW-1" in sent[-1][2]
    assert "A-1" not in sent[-1][2]


def test_future_time_rejected_and_login_required(app, sent):
    anon = app.test_client()
    assert anon.get("/projects").status_code == 302
    tech, store = login(app, "tech"), login(app, "store")
    upload(tech)
    p = Project.query.one()
    order_all(app, p)
    store.post(f"/projects/{p.id}/receive", data={"part_ids": p.parts[0].id, "at": "2099-01-01T00:00"})
    assert p.parts[0].received_at is None
