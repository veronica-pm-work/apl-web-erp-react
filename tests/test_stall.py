"""«Сторож шагов» (04.12.2026): страница «Зависшие», уровни лестницы, настройка сроков, «напомнить сейчас»."""
from datetime import timedelta

from app.extensions import db
from app.models import Itp, Notification, Setting
from app.stall import level_of, run, scan
from app.timeutil import now_utc
from tests.test_e2e_lifecycle import login, open_order, setup_people


def test_levels_and_page(app, sent, no_auto_release, no_auto_dispatch):
    u = setup_people(app)
    for k in ("NOTIFY_TECH", "NOTIFY_MARKETING"):
        db.session.add(Setting(key=f"mail.{k}", value=f"{k.lower()}@apl.ee"))
    db.session.commit()
    i = open_order(app, u, "26200")
    i = db.session.get(Itp, i.id)
    # шаг «заказ не передан»: РП назначен, чертежи уходят КО — состояние после open_order уже прошло; ищем любой шаг
    assert level_of(1, [2, 4, 7]) == 0 and level_of(2, [2, 4, 7]) == 1 and level_of(5, [2, 4, 7]) == 2 and level_of(9, [2, 4, 7]) == 3
    assert level_of(9, [0, 0, 7]) == 3 and level_of(5, [0, 0, 7]) == 0  # 0 — уровень выключен
    items = scan()
    assert all(it.step in ("route",) for it in items)  # заказ дошёл до технолога, маршрутки нет
    it = items[0]
    now = now_utc() + timedelta(days=5)
    mails = run(now)
    kinds = sorted(m.kind for m in mails)
    assert kinds == ["stall:route:1", "stall:route:2"]  # день 5: уровни 1 и 2, один раз
    assert run(now) == []  # повтор — писем нет
    mails3 = run(now_utc() + timedelta(days=8))
    assert [m.kind for m in mails3] == ["stall:route:3"] and "NOTIFY_LEAD".lower() in mails3[0].to_addr
    # страница: руководитель производства видит зависший шаг; обычный слесарь — нет модуля
    lead = login(app, "lead1")
    assert lead.get("/stall").status_code == 200
    assert login(app, "fit").get("/stall").status_code == 403
    # «Напомнить сейчас»
    r = lead.post("/stall/remind", data={"step": "route", "itp": i.id})
    assert r.status_code == 302
    # сроки меняет IT: 0 — выключено
    for k in ("stall1", "stall2", "stall3"):
        db.session.add(Setting(key=f"remind.{k}", value="0"))
    db.session.commit()
    assert run(now_utc() + timedelta(days=30)) == []
