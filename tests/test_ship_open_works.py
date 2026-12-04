"""Пути к «Отгружено» при незакрытых работах (04.12.2026) — ПОСЛЕ исправления. Раньше этот файл фиксировал, что код позволял:
отгрузить незапущенное изделие без вопросов; закрыть заказ при незагруженном втором изделии; архивировать изделие с открытой
работой ОТК; авто-архив считался настоящей отгрузкой. Теперь каждый путь закрыт или помечен; подробности — docs/12_action_map.md.
Запуск: python -m pytest tests/test_ship_open_works.py -s -q
"""
from datetime import timedelta

from app.extensions import db
from app.models import AutoRule, Itp, Project, ProjectLaunch, ShipSkip
from app.summary import archive_kind, open_ops, project_stats
from app.timeutil import now_utc
from tests.test_e2e_lifecycle import login, ops_of, open_order, setup_people, upload_route

SHORT = [["S-1", "Сборка", None, "", 1, 1], ["", "", 1, "СБО", 0, 1], ["", "", 2, "ОТК", 0, 1]]


def _open(p):
    return [f"{o.code} {o.component.code}" for o in ops_of(p) if o.state != "d"]


def _flash(r):
    return " | ".join(m for _, m in getattr(r, "flashes", []))


def test_path1_manual_ship_needs_reason(app, sent, no_auto_release, no_auto_dispatch):
    """Путь 1: кнопка «Отгружено» при незакрытых работах — только с причиной (проверка в самом обработчике)."""
    u = setup_people(app)
    i = open_order(app, u, "26300")
    p = upload_route(app, i)
    assert p.launch is None and len(_open(p)) == len(ops_of(p))
    master = login(app, "master")
    r = master.post(f"/ship/{p.id}/ship", data={"doc_no": "CMR-1"})
    db.session.expire_all()
    assert "причиной" in _flash(r) and db.session.get(Project, p.id).shipment is None
    r = master.post(f"/ship/{p.id}/ship", data={"doc_no": "CMR-1", "reason": "заказчик забрал раньше срока"})
    db.session.expire_all()
    p = db.session.get(Project, p.id)
    assert p.shipment.shipped_on is not None and "заказчик забрал" in p.shipment.note   # причина записана
    assert "не закрыто" in _flash(r) or "незакрытых" in _flash(r)
    assert len(_open(p)) == len(ops_of(p))                                              # работы остались открытыми


def test_path2_order_not_closed_with_unloaded_products(app, sent, no_auto_release, no_auto_dispatch):
    """Путь 2: заказ не закрывается, пока не указано число изделий и не загружены все."""
    from app.itp import order_closed

    u = setup_people(app)
    i = open_order(app, u, "26301")
    p1 = upload_route(app, i, "01")
    login(app, "master").post(f"/ship/{p1.id}/ship", data={"reason": "тест отгрузки"})
    db.session.expire_all()
    assert db.session.get(Itp, i.id).closed_at is None                  # число изделий не указано — не закрылся
    p2 = upload_route(app, i, "02")
    assert p2 is not None and not order_closed(p2)                      # второе изделие не попало в закрытый заказ


def test_path3_ship_skip_waits_for_otk(app, sent, no_auto_release, no_auto_dispatch):
    """Путь 3: «Упаковка и отгрузка не нужны» ждёт, пока закрыта и работа ОТК."""
    from app.shipping import ship_skip_apply

    u = setup_people(app)
    i = open_order(app, u, "26302")
    p = upload_route(app, i, "01", rows=SHORT)
    next(o for o in ops_of(p) if o.code == "СБО").done_at = now_utc()
    db.session.add(ShipSkip(itp_id=i.id))
    db.session.commit()
    assert project_stats()[p.id].work_done and open_ops(p) == ["ОТК S-1"]
    assert ship_skip_apply(i) == 0
    next(o for o in ops_of(p) if o.code == "ОТК").done_at = now_utc()
    db.session.commit()
    assert ship_skip_apply(i) == 1


def test_path4_autoarch_is_not_a_real_shipment(app, sent, no_auto_release, no_auto_dispatch):
    """Путь 4: авто-архив «Отгрузка» по-прежнему закрывает брошенные проекты, но отгрузкой в отчётах не считается."""
    from app import autoarch
    from app.planning import facts

    u = setup_people(app)
    i = open_order(app, u, "26303")
    p = upload_route(app, i)
    db.session.add(ProjectLaunch(project_id=p.id, launched_at=now_utc() - timedelta(days=40)))
    db.session.add(AutoRule(key="ship", on=True, days=20))
    db.session.commit()
    autoarch.tick(now_utc())
    autoarch.tick(now_utc() + timedelta(days=3))
    db.session.expire_all()
    p = db.session.get(Project, p.id)
    assert p.shipment.shipped_on is not None and archive_kind(p) == "auto"
    assert facts(p)["ship"] == "na"                                     # плановые даты: отгрузки не было


def test_path5_only_otk_work(app, sent, no_auto_release, no_auto_dispatch):
    """Путь 5: у изделия только ОТК-работа — «готово» само не станет (0 из 0)."""
    u = setup_people(app)
    i = open_order(app, u, "26304")
    p = upload_route(app, i, "01", rows=[["S-1", "Сборка", None, "", 1, 1], ["", "", 1, "ОТК", 0, 1]])
    assert project_stats()[p.id].work_done is False
