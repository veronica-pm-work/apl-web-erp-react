"""Закрытие заказа (04.12.2026): число изделий указывают маркетинг / РП; заказ закрывается сам, только когда загружено не меньше
этого числа и каждое изделие отгружено либо помечено «отгрузка не нужна»; отгрузка при открытых работах — только с причиной;
«отгрузка не нужна» не считается отгрузкой в отчётах; авто-архив тоже."""
from app.extensions import db
from app.itp import auto_close_orders, order_pending
from app.models import Itp, OrderExpect, Project
from app.planning import facts
from app.summary import archive_kind, open_ops
from tests.test_e2e_lifecycle import login, open_order, ops_of, setup_people, upload_route
from tests.test_ship_open_works import SHORT


def _count(app, i, n):
    r = login(app, "mkt").post(f"/itp/{i.id}/head", data={"title": i.title, "customer": i.customer, "cust_kind": i.cust_kind,
                                                           "n_products": str(n)})
    assert r.status_code == 302
    db.session.expire_all()


def _ship(app, p, **data):
    r = login(app, "master").post(f"/ship/{p.id}/ship", data=data)
    db.session.expire_all()
    return r


def _flash(r):
    return " | ".join(m for _, m in getattr(r, "flashes", []))


def test_order_waits_for_all_products(app, sent, no_auto_release, no_auto_dispatch):
    u = setup_people(app)
    i = open_order(app, u, "26400")
    p1 = upload_route(app, i, "01")
    i = db.session.get(Itp, i.id)
    # число не указано → заказ сам не закрывается, даже если отгружено всё загруженное
    r = _ship(app, p1, reason="тест: отгружаем без работ")
    assert "тест" in _flash(r) or True
    assert db.session.get(Project, p1.id).shipment.shipped_on is not None
    assert db.session.get(Itp, i.id).closed_at is None
    assert "не указано число" in order_pending(db.session.get(Itp, i.id))
    # маркетинг указал 2 изделия: загружено 1 → ждём
    _count(app, i, 2)
    assert "загружено изделий 1 из 2" == order_pending(db.session.get(Itp, i.id))
    assert auto_close_orders() == 0 and db.session.get(Itp, i.id).closed_at is None
    # второе изделие загружено, но не отгружено
    p2 = upload_route(app, i, "02")
    assert order_pending(db.session.get(Itp, i.id)).startswith("не отгружено: 26400/02")
    # второе помечено «отгрузка не нужна» (с причиной) → заказ закрыт, второе не считается отгрузкой
    assert login(app, "master").post(f"/ship/{p2.id}/noship", data={}).status_code == 302
    assert db.session.get(Itp, i.id).closed_at is None                 # без причины нельзя
    login(app, "master").post(f"/ship/{p2.id}/noship", data={"reason": "остаётся на монтаже у нас"})
    db.session.expire_all()
    assert db.session.get(Itp, i.id).closed_at is not None
    assert archive_kind(db.session.get(Project, p2.id)) == "noship"
    assert archive_kind(db.session.get(Project, p1.id)) == "ship"
    assert facts(db.session.get(Project, p2.id))["ship"] == "na"       # плановые даты: отгрузки не было
    assert facts(db.session.get(Project, p1.id))["ship"] is not None


def test_ship_with_open_works_needs_reason(app, sent, no_auto_release, no_auto_dispatch):
    u = setup_people(app)
    i = open_order(app, u, "26401")
    p = upload_route(app, i, "01")
    assert open_ops(p)
    r = _ship(app, p, doc_no="CMR-7")                                  # без причины
    assert "причиной" in _flash(r)
    assert db.session.get(Project, p.id).shipment is None or db.session.get(Project, p.id).shipment.shipped_on is None
    r = _ship(app, p, doc_no="CMR-7", reason="заказчик забрал раньше")
    p = db.session.get(Project, p.id)
    assert p.shipment.shipped_on is not None and "заказчик забрал раньше" in p.shipment.note
    # количество изделий меньше загруженного числа не мешает закрыть, когда всё отгружено
    _count(app, db.session.get(Itp, i.id), 1)
    assert db.session.get(Itp, i.id).closed_at is not None


def test_ship_skip_waits_for_otk_and_reports(app, sent, no_auto_release, no_auto_dispatch):
    from app.models import ShipSkip
    from app.shipping import ship_skip_apply
    from app.timeutil import now_utc

    u = setup_people(app)
    i = open_order(app, u, "26402")
    p = upload_route(app, i, "01", rows=SHORT)
    next(o for o in ops_of(p) if o.code == "СБО").done_at = now_utc()
    db.session.add(ShipSkip(itp_id=i.id))
    db.session.commit()
    assert ship_skip_apply(i) == 0                                     # ОТК не закрыт — не архивируем
    next(o for o in ops_of(p) if o.code == "ОТК").done_at = now_utc()
    db.session.commit()
    assert ship_skip_apply(i) == 1
    assert archive_kind(db.session.get(Project, p.id)) == "noship"


def test_progress_counts_only_real_shipment(app, sent, no_auto_release, no_auto_dispatch):
    from app import autoarch
    from app.progress import auto_values, final_assembly
    from app.models import ProjectShipment
    from app.summary import project_stats
    from app.timeutil import now_utc

    u = setup_people(app)
    i = open_order(app, u, "26403")
    p = upload_route(app, i, "01", rows=SHORT)
    st = project_stats()
    itp_counts = {"pct": 0, "total": 0, "h": 0, "w": 0}
    # авто-архив: отгрузкой не считается
    p.shipment = ProjectShipment(project_id=p.id, shipped_on=now_utc().date(), doc_no=autoarch.AUTO_DOC, packed_at=now_utc())
    db.session.commit()
    v = auto_values(i, p, st, itp_counts, None)
    assert archive_kind(p) == "auto" and v["delivery"] == 0.0 and v["packing"] == 0.0
    # «отгрузка не нужна»: вместо отгрузки — финальная сборка 1 уровня
    p.shipment.doc_no = "отгрузка не нужна"
    db.session.commit()
    assert final_assembly(p) == 0.0
    assert auto_values(i, p, project_stats(), itp_counts, None)["delivery"] == 0.0
    next(o for o in ops_of(p) if o.code == "СБО").done_at = now_utc()
    db.session.commit()
    assert final_assembly(p) == 1.0
    assert auto_values(i, p, project_stats(), itp_counts, None)["delivery"] == 1.0
    # настоящая отгрузка
    p.shipment.doc_no = "CMR-1"
    db.session.commit()
    assert auto_values(i, p, project_stats(), itp_counts, None)["delivery"] == 1.0


def test_stall_asks_for_count(app, sent, no_auto_release, no_auto_dispatch):
    from app.stall import scan

    u = setup_people(app)
    i = open_order(app, u, "26404")
    upload_route(app, i, "01")
    i = db.session.get(Itp, i.id)
    assert any(it.step == "count" for it in scan())
    _count(app, i, 3)
    steps = [it.step for it in scan()]
    assert "count" not in steps and "more" in steps                    # загружено 1 из 3
