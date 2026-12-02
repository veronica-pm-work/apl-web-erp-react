"""Детали ВК (24.11.2026): входной контроль «Пройден» / «Не пройден» (акт ОТК обязателен) с количеством; брак —
снабжению письмо, замену снабжение заказывает повторно, склад принимает заново; приёмка, контроль и выдача —
частями, у каждой партии своя дата; история детали."""
from app.extensions import db
from app.models import Part, PartCheck, PartOrder, PartReceipt, PartSheet, Project, User
from tests.conftest import login


def make_parts(qty=2):
    p = Project(number="26400/01")
    store = User.query.filter_by(username="store").one()
    for d in ("VK-1", "VK-2"):
        part = Part(drawing_no=d, qty_plan=qty)
        part.sheet, part.order = PartSheet(), PartOrder()
        part.receipts.append(PartReceipt(qty=qty, received_by=store))
        part.received_at, part.received_by = db.func.now(), store
        p.parts.append(part)
    db.session.add(p)
    db.session.commit()
    return p


def test_qc_pass_and_fail_with_act(app, sent):
    p = make_parts()
    qc = login(app, "qc")
    page = qc.get("/qc").data.decode()
    assert 'name="verdict"' in page and "Подтвердить" in page and "Не пройден" in page and 'name="qty"' in page
    a, b = sorted(p.parts, key=lambda x: x.drawing_no)
    qc.post(f"/parts/{a.id}/check", data={"no_protocol": "1", "verdict": "pass", "note": "размеры ок"})
    # не пройден без акта — не принимается
    r = qc.post(f"/parts/{b.id}/check", data={"verdict": "fail"}, follow_redirects=True).data.decode()
    assert "акт ОТК" in r
    db.session.expire_all()
    assert db.session.get(Part, b.id).received_at is not None and not any("брак" in s for _, s, _ in sent)
    # не пройден с актом — брак, письмо снабженцу; склад принять замену не может, пока снабжение не заказало
    qc.post(f"/parts/{b.id}/check", data={"verdict": "fail", "note": "Акт №12: трещина"})
    db.session.expire_all()
    a, b = db.session.get(Part, a.id), db.session.get(Part, b.id)
    assert a.inspected_at is not None and a.last_check.note == "размеры ок"
    assert b.received_at is None and b.inspected_at is None and b.rejected.note == "Акт №12: трещина"
    assert b.stage == "order" and b.qty_to_receive == 0 and b.qty_reorder_need == 2
    assert any(to == "office-supply@apl.ee" and "VK-2" in subj and "Акт №12" in body for to, subj, body in sent)
    assert "Брак 2 шт" in qc.get("/qc?f=all").data.decode()
    # повторный «Подтвердить» по проверенной детали ничего не меняет
    qc.post(f"/parts/{a.id}/check", data={"verdict": "fail", "note": "x"})
    assert PartCheck.query.count() == 2
    store = login(app, "store")
    store.post(f"/projects/{p.id}/receive", data={"part_ids": [b.id]})
    db.session.expire_all()
    assert db.session.get(Part, b.id).qty_received == 2                      # замена не заказана — не принята
    # снабжение: «Заказано повторно» -> письмо складу; склад принимает, ОТК проверяет снова
    sup = login(app, "supply")
    assert "Заказано повторно (2 шт)" in sup.get("/sup?f=all").data.decode()
    sup.post(f"/parts/{b.id}/reorder", data={"expected": "2026-12-05"})
    assert any(to == "office1@apl.ee" and "замена" in subj for to, subj, _ in sent)
    store.post(f"/projects/{p.id}/receive", data={"part_ids": [b.id]})
    db.session.expire_all()
    b = db.session.get(Part, b.id)
    assert b.stage == "qc" and b.qty_wait_qc == 2 and b.expected == "2026-12-05"
    qc.post(f"/parts/{b.id}/check", data={"no_protocol": "1", "verdict": "pass"})
    db.session.expire_all()
    b = db.session.get(Part, b.id)
    assert b.inspected_at is not None and [c.verdict for c in b.checks] == ["fail", "pass"]
    assert [e[1] for e in b.history][-1].startswith("Контроль пройден")


def test_qc_results_register(app, sent):
    """«Результаты контроля ВК» (ОТК): все проверки — пройден / брак с актом, фильтры, Excel; другим отделам — нет."""
    p = make_parts()
    qc = login(app, "qc")
    a, b = sorted(p.parts, key=lambda x: x.drawing_no)
    qc.post(f"/parts/{a.id}/check", data={"no_protocol": "1", "verdict": "pass", "note": "П-112"})
    qc.post(f"/parts/{b.id}/check", data={"verdict": "fail", "qty": "1", "note": "Акт 12: трещина"})
    page = qc.get("/qc/results").data.decode()
    assert "Результаты контроля ВК" in page and "П-112" in page and "Акт 12: трещина" in page and "не заказана" in page
    fail_only = qc.get("/qc/results?f=fail").data.decode()
    assert "Акт 12" in fail_only and "П-112" not in fail_only
    r = qc.get("/qc/results/export")
    assert r.status_code == 200 and r.mimetype.endswith("spreadsheetml.sheet")
    assert login(app, "store").get("/qc/results").status_code == 403


def test_vk_acceptance_protocol_sample_pending_receivers(app, sent):
    """Приёмка с кооперации (24.11.2026): «Принято» — только с протоколом подрядчика (PDF) или явной пометкой «без
    протокола»; один протокол — к нескольким деталям; выборочная проверка — только с причиной; отчёт «Детали ВК без
    проверки ОТК»; приёмщики по работе («Мои приёмки»), без приёмщика — «Не назначен исполнитель»."""
    import io

    from app.models import QcFile, OpReceiver

    p = make_parts(qty=10)
    a, b = sorted(p.parts, key=lambda x: x.drawing_no)
    qc = login(app, "qc")
    # отчёт: обе детали приняты и ждут проверки
    page = qc.get("/qc/results?f=pending").data.decode()
    assert "VK-1" in page and "VK-2" in page and "без проверки ОТК" in page
    # без протокола и без пометки — нельзя
    r = qc.post(f"/parts/{a.id}/check", data={"verdict": "pass"}, follow_redirects=True).data.decode()
    assert "протокол подрядчика" in r and db.session.get(Part, a.id).qty_passed == 0
    # не PDF — нельзя
    r = qc.post(f"/parts/{a.id}/check", data={"verdict": "pass", "file": (io.BytesIO(b"xx"), "p.pdf")},
                content_type="multipart/form-data", follow_redirects=True).data.decode()
    assert "только PDF" in r
    # выборочно без причины — нельзя; с причиной — да, протокол прикреплён
    r = qc.post(f"/parts/{a.id}/check", data={"verdict": "pass", "sample": "1", "sample_qty": "2",
                                              "file": (io.BytesIO(b"%PDF-1.4 x"), "protokol.pdf")},
                content_type="multipart/form-data", follow_redirects=True).data.decode()
    assert "выборочная проверка" in r and db.session.get(Part, a.id).qty_passed == 0
    qc.post(f"/parts/{a.id}/check", data={"verdict": "pass", "sample": "1", "sample_qty": "2",
                                          "sample_reason": "партия однородная, сертификат подрядчика",
                                          "checklist": ["qty", "mark"],
                                          "file": (io.BytesIO(b"%PDF-1.4 x"), "protokol.pdf")},
            content_type="multipart/form-data")
    db.session.expire_all()
    ca = db.session.get(Part, a.id).checks[-1]
    assert ca.status_label == "Принято" and ca.info.sample_qty == 2 and ca.info.checklist == "qty,mark"
    f = QcFile.query.one()
    # тот же протокол — к другой детали; затем «без протокола» явно
    qc.post(f"/parts/{b.id}/check", data={"verdict": "pass", "qty": "4", "file_ids": [f.id]})
    db.session.expire_all()
    cb = db.session.get(Part, b.id).checks[-1]
    assert cb.file_links[0].file.id == f.id and cb.status_label == "Принято частично"
    qc.post(f"/parts/{b.id}/check", data={"verdict": "pass", "no_protocol": "1"})
    db.session.expire_all()
    assert db.session.get(Part, b.id).checks[-1].status_label == "Принято без протокола"
    page = qc.get("/qc/results").data.decode()
    assert "Принято без протокола" in page and "выборочно: 2 шт" in page and "protokol.pdf" in page
    assert "Все принятые детали ВК проверены ОТК" in qc.get("/qc/results?f=pending").data.decode()
    # приёмщики: деталь с работой ВК(ЛР) — приёмщик qc2; qc её в «Моих приёмках» не видит
    from app.models import Component, ComponentOperation, Product, ROLE_QC
    from tests.test_otk_journal import add_user

    pr = Product(project=p, code="X")
    c = Component(nr="1", code="VK-3", row_order=1)
    c.ops.append(ComponentOperation(code="ВК(ЛР)", code_raw="ВК(ЛР)", seq=1))
    pr.components.append(c)
    db.session.add(pr)
    part = Part(drawing_no="VK-3", qty_plan=1)
    part.sheet, part.order = PartSheet(), PartOrder()
    part.receipts.append(PartReceipt(qty=1))
    p.parts.append(part)
    q2 = add_user("qc2", ROLE_QC)
    db.session.add(OpReceiver(code="ВК(ЛР)", user_id=q2.id))
    db.session.commit()
    assert "VK-3" not in qc.get("/qc?f=mine").data.decode()
    assert "VK-3" in login(app, "qc2").get("/qc?f=mine").data.decode()


def test_external_work_makes_vk_part(app, sent):
    """IT отметил «выполняет подрядчик» (ОК — окраска по умолчанию): деталь с этой работой — в приёмке ВК."""
    from app.excel_import import is_vk_code
    from app.models import OpConfig

    with app.test_request_context():
        assert is_vk_code("ОК") and is_vk_code("ТО") and not is_vk_code("ОТК") and not is_vk_code("ВКО")
    db.session.get(OpConfig, "ОК").external = False
    db.session.commit()
    with app.test_request_context():
        assert not is_vk_code("ОК")


def test_new_vk_parts_in_archived_project_are_closed(app, sent):
    """Повторная загрузка маршрутки в завершённую часть проекта: новые детали ВК (по новым правилам) закрыты сразу,
    часть проекта остаётся в архиве."""
    from app.coop import AUTO_NOTE, auto_complete
    from app.models import User

    p = make_parts(qty=3)
    tech = User.query.filter_by(username="tech").one()
    part = Part(drawing_no="FRAME", qty_plan=1)
    p.parts.append(part)
    db.session.commit()
    auto_complete(part, tech)
    db.session.commit()
    db.session.expire_all()
    part = Part.query.filter_by(drawing_no="FRAME").one()
    assert part.received_at and part.inspected_at and part.issue is not None and part.stage == "done"
    assert part.checks[0].note == AUTO_NOTE and part.checks[0].status_label == "Принято без протокола"


def test_partial_receive_check_issue(app, sent):
    """100 штук пришли двумя партиями, ОТК проверил частями, мастер отдал частями — у каждой партии своя дата."""
    from app.models import ROLE_BLANK

    app.config["NOTIFY_MASTER"] = "master@apl.ee"
    p = make_parts()
    part = Part(drawing_no="BIG", qty_plan=100)
    part.sheet, part.order = PartSheet(), PartOrder()
    p.parts.append(part)
    db.session.commit()
    store, qc = login(app, "store"), login(app, "qc")
    store.post(f"/projects/{p.id}/receive", data={"part_ids": [part.id], f"qty_{part.id}": "60",
                                                    "at": "2026-11-20T09:00"})
    db.session.expire_all()
    part = db.session.get(Part, part.id)
    assert part.qty_received == 60 and part.received_at is None and part.qty_to_receive == 40
    mail = [m for m in sent if m[0] == "office2@apl.ee"][-1]
    assert "только часть" in mail[1] and "BIG — принято сейчас 60 шт; всего принято 60 из 100" in mail[2]
    # больше, чем осталось, принять нельзя
    store.post(f"/projects/{p.id}/receive", data={"part_ids": [part.id], f"qty_{part.id}": "41"})
    db.session.expire_all()
    assert db.session.get(Part, part.id).qty_received == 60
    # ОТК проверяет часть
    qc.post(f"/parts/{part.id}/check", data={"no_protocol": "1", "verdict": "pass", "qty": "50"})
    db.session.expire_all()
    part = db.session.get(Part, part.id)
    assert part.qty_passed == 50 and part.qty_wait_qc == 10 and part.inspected_at is None
    assert len([m for m in sent if m[0] == "master@apl.ee" and "прошли контроль" in m[1]]) == 1             # мастеру — на каждую проверку
    # мастер отдаёт часть
    u = User(username="master", role=ROLE_BLANK, full_name="Мастер")
    u.set_password("password123")
    db.session.add(u)
    db.session.commit()
    master = login(app, "master")
    assert "BIG" in master.get("/iss").data.decode()
    from app.timeutil import input_value

    master.post(f"/projects/{p.id}/issue", data={"part_ids": [part.id], f"qty_{part.id}": "30",
                                                   "at": input_value()})
    db.session.expire_all()
    part = db.session.get(Part, part.id)
    assert part.qty_issued == 30 and part.issue is None and part.qty_to_issue == 20
    # вторая партия, остальное прошло контроль -> деталь готова целиком
    store.post(f"/projects/{p.id}/receive", data={"part_ids": [part.id], "at": "2026-11-22T09:00"})
    qc.post(f"/parts/{part.id}/check", data={"no_protocol": "1", "verdict": "pass"})
    db.session.expire_all()
    part = db.session.get(Part, part.id)
    assert part.qty_received == 100 and part.received_at is not None and part.inspected_at is not None
    assert [r.qty for r in part.receipts] == [60, 40]                          # две даты приёмки
    hist = [e[1] for e in part.history]
    assert hist.count("Принято складом: 60 шт") == 1 and hist.count("Принято складом: 40 шт") == 1
    # отмена последней выдачи
    master.post(f"/parts/{part.id}/unissue")
    db.session.expire_all()
    assert db.session.get(Part, part.id).qty_issued == 0


def test_supply_expected_dates(app, sent):
    """Снабжение: дата прихода при «Заказано» (необязательна) и потом в строке; фильтры «Без даты прихода»,
    «Приход просрочен»."""
    from tests.conftest import make_xlsx, SAMPLE

    tech = login(app, "tech")
    r = tech.post("/import", data={"file": (make_xlsx(SAMPLE, project="P-EXP"), "t.xlsx")}, content_type="multipart/form-data")
    tech.post(r.headers["Location"] + "/confirm", data={"mode": "add"})
    p = Project.query.filter_by(number="P-EXP").one()
    tech.post(f"/projects/{p.id}/sheet")
    sup = login(app, "supply")
    a, b = p.parts[0], p.parts[1]
    sup.post(f"/projects/{p.id}/order", data={"part_ids": a.id, "at": "2026-11-20T08:00", "expected": ""})
    sup.post(f"/projects/{p.id}/order", data={"part_ids": b.id, "at": "2026-11-20T08:00", "expected": "2026-11-01"})
    page = sup.get("/sup?f=nodate").data.decode()
    assert a.drawing_no in page and "нет даты прихода" in page and b.drawing_no not in page
    assert b.drawing_no in sup.get("/sup?f=late").data.decode()
    sup.post(f"/parts/{a.id}/expected", data={"expected": "2030-01-10"})
    db.session.expire_all()
    assert db.session.get(Part, a.id).order.expected == "2030-01-10"
    assert "нет даты прихода" not in sup.get("/sup?f=nodate").data.decode()


def test_technologist_excludes_and_restores_part(app, sent):
    """Технолог убирает деталь из списка ВК (маршрутка не меняется); повторная загрузка её не возвращает;
    «Вернуть» — снова в списке."""
    from app.models import ComponentOperation, PartExclude
    from tests.conftest import make_xlsx, SAMPLE

    tech = login(app, "tech")

    def load():
        r = tech.post("/import", data={"file": (make_xlsx(SAMPLE, project="P-X"), "t.xlsx")},
                      content_type="multipart/form-data")
        tech.post(r.headers["Location"] + "/confirm", data={"mode": "add"})

    load()
    p = Project.query.filter_by(number="P-X").one()
    ops_before = ComponentOperation.query.count()
    a = next(x for x in p.parts if x.drawing_no == "A-1")
    tech.post(f"/parts/{a.id}/delete")
    db.session.expire_all()
    p = Project.query.filter_by(number="P-X").one()
    assert [x.drawing_no for x in p.parts] == ["C-3"] and PartExclude.query.count() == 1
    assert ComponentOperation.query.count() == ops_before                       # маршрутка не тронута
    load()                                                                       # повторная загрузка
    db.session.expire_all()
    assert [x.drawing_no for x in Project.query.filter_by(number="P-X").one().parts] == ["C-3"]
    assert "Вернуть в список ВК" in tech.get(f"/projects/{p.id}").data.decode()
    tech.post(f"/parts/excluded/{PartExclude.query.one().id}/restore")
    db.session.expire_all()
    assert sorted(x.drawing_no for x in Project.query.filter_by(number="P-X").one().parts) == ["A-1", "C-3"]
    assert PartExclude.query.count() == 0
    # заказанную деталь убрать нельзя
    p = Project.query.filter_by(number="P-X").one()
    c = next(x for x in p.parts if x.drawing_no == "C-3")
    c.sheet, c.order = PartSheet(), PartOrder()
    db.session.commit()
    tech.post(f"/parts/{c.id}/delete")
    db.session.expire_all()
    assert db.session.get(Part, c.id) is not None
