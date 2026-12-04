"""Отгрузка с незакрытыми работами (04.12.2026): все пути, которыми изделие становится «Отгружено» / «в архиве»,
пока работы маршрута не закрыты. Тест ФИКСИРУЕТ ТЕКУЩЕЕ поведение — что код позволяет — и печатает его (-s).
Запуск: python -m pytest tests/test_ship_open_works.py -s -q
"""
from datetime import timedelta

from app.extensions import db
from app.models import AutoRule, Itp, Project, ProjectLaunch, ShipSkip
from app.summary import project_stats
from app.timeutil import now_utc
from tests.conftest import make_xlsx
from tests.test_e2e_lifecycle import ROUTE, login, ops_of, open_order, setup_people, upload_route

SHORT = [["S-1", "Сборка", None, "", 1, 1], ["", "", 1, "СБО", 0, 1], ["", "", 2, "ОТК", 0, 1]]


def _open(p):
    return [f"{o.code} {o.component.code}" for o in ops_of(p) if o.state != "d"]


def _flash(r):
    return " | ".join(m for _, m in getattr(r, "flashes", []))


def test_path1_manual_ship_anything(app, sent, no_auto_release, no_auto_dispatch):
    """Путь 1: кнопка «Отгружено» не смотрит на работы — отгрузить можно изделие, которое даже не запущено."""
    u = setup_people(app)
    i = open_order(app, u, "26300")
    p = upload_route(app, i)
    assert p.launch is None and len(_open(p)) == len(ops_of(p))   # не запущено, ни одной работы не сделано
    r = login(app, "master").post(f"/ship/{p.id}/ship", data={"doc_no": "CMR-1"})
    db.session.expire_all()
    p = db.session.get(Project, p.id)
    print("[1] отгрузка незапущенного изделия:", r.status_code, _flash(r))
    assert p.shipment.shipped_on is not None                     # отгрузили
    assert project_stats()[p.id].completed                        # изделие в архиве
    assert db.session.get(Itp, i.id).closed_at is not None        # заказ закрыт сам
    assert len(_open(p)) == len(ops_of(p))                        # а работы все открыты
    assert "не закрыты работы" in _flash(r)                       # единственная защита — предупреждение


def test_path2_second_product_not_loaded(app, sent, no_auto_release, no_auto_dispatch):
    """Путь 2: заказ из двух изделий, второе ещё не загружено. Отгрузили первое → заказ закрылся → второе
    загружено в ЗАКРЫТЫЙ заказ: отметки в нём блокируются."""
    from app.itp import order_closed

    u = setup_people(app)
    i = open_order(app, u, "26301")
    p1 = upload_route(app, i, "01")
    login(app, "master").post(f"/ship/{p1.id}/ship", data={})
    db.session.expire_all()
    assert db.session.get(Itp, i.id).closed_at is not None
    p2 = upload_route(app, i, "02")
    db.session.expire_all()
    i = db.session.get(Itp, i.id)
    print("[2] второе изделие загружено в закрытый заказ:", p2 is not None and p2.number,
          "| заказ закрыт:", i.closed_at is not None, "| отметки блокируются:", p2 is not None and order_closed(p2))
    # фиксируем текущее поведение: заказ остаётся закрытым, новое изделие в нём «заморожено»
    assert p2 is not None


def test_path3_ship_skip_ignores_otk(app, sent, no_auto_release, no_auto_dispatch):
    """Путь 3: «Упаковка и отгрузка не нужны» — готовность не учитывает работы ОТК / ОТК(ВК) (их закрывает журнал)."""
    from app.shipping import ship_skip_apply

    u = setup_people(app)
    i = open_order(app, u, "26302")
    p = upload_route(app, i, "01", rows=SHORT)
    next(o for o in ops_of(p) if o.code == "СБО").done_at = now_utc()
    db.session.add(ShipSkip(itp_id=i.id))
    db.session.commit()
    st = project_stats()[p.id]
    print("[3] готовность по сводной:", st.work_done, "| открыто:", _open(p))
    n = ship_skip_apply(i)
    db.session.expire_all()
    p = db.session.get(Project, p.id)
    print("[3] ship_skip: отгружено", n, "| открыто после:", _open(p))
    assert n == 1 and p.shipment.shipped_on is not None
    assert _open(p) == ["ОТК S-1"]                                # ОТК не закрыт, а изделие в архиве


def test_path4_autoarch_ship(app, sent, no_auto_release, no_auto_dispatch):
    """Путь 4: автоархив «Отгрузка» (правило IT): через N дней после запуска — «Отгружено» (авто-архив), даже если
    работы никто не закрывал, а правила на сами работы выключены."""
    from app import autoarch

    u = setup_people(app)
    i = open_order(app, u, "26303")
    p = upload_route(app, i)
    long_ago = now_utc() - timedelta(days=40)
    db.session.add(ProjectLaunch(project_id=p.id, launched_at=long_ago))
    db.session.add(AutoRule(key="ship", on=True, days=20))
    db.session.commit()
    n1 = autoarch.tick(now_utc())                                # первый проход — предупреждение
    n2 = autoarch.tick(now_utc() + timedelta(days=3))            # через WARN_DAYS — закрытие
    db.session.expire_all()
    p = db.session.get(Project, p.id)
    print("[4] автоархив: проход 1 →", n1, ", проход 2 →", n2, "| отгружено:", p.shipment is not None and p.shipment.shipped_on,
          "| открыто работ:", len(_open(p)), "из", len(ops_of(p)))
    assert p.shipment is not None and p.shipment.shipped_on is not None
    assert len(_open(p)) == len(ops_of(p))


def test_path5_work_done_zero_total(app, sent, no_auto_release, no_auto_dispatch):
    """Путь 5: у изделия только ОТК-работа, деталей ВК нет — «готовность» не считается вообще (total = 0)."""
    u = setup_people(app)
    i = open_order(app, u, "26304")
    p = upload_route(app, i, "01", rows=[["S-1", "Сборка", None, "", 1, 1], ["", "", 1, "ОТК", 0, 1]])
    st = project_stats()[p.id]
    print("[5] только ОТК: work =", st.work, "| work_done =", st.work_done)
    assert st.work_done is False                                 # изделие не может стать «готовым» само
