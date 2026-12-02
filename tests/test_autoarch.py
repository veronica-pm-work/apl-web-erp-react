"""Автоархивирование запущенных проектов (IT, «Закрытие проектов», 25.11.2026): дата запуска, правила «Да / Нет» +
дней, предупреждение и закрытие через 2 дня, пометка «авто», «Вернуть», своё правило у проекта."""
from datetime import timedelta

from app import autoarch
from app.extensions import db
from app.models import (ROLE_IT, AutoClosed, AutoRule, AutoRuleProject, AutoWarn, ProjectLaunch, Setting,
                        StationArchive)
from app.timeutil import now_utc
from tests.conftest import login
from tests.test_blanks import make_project, op_of
from tests.test_laser import add_user


def _launched(days_ago):
    p = make_project()
    p.launch = ProjectLaunch(launched_at=now_utc() - timedelta(days=days_ago))
    db.session.commit()
    return p


def test_rules_off_by_default_nothing_closes(app):
    p = _launched(100)
    assert autoarch.tick() == 0
    assert op_of("111", "ЛР").done_at is None and AutoWarn.query.count() == 0
    row = autoarch.overview()[0]
    assert row["p"].id == p.id and row["age"] == 100
    keys = {it["key"] for it in row["items"]}
    assert {"laser", "roll", "saw", "tube", "mach", "other", "ndt", "ship"} <= keys and "asm" not in keys


def test_warn_then_close_after_two_days_and_undo(app, sent):
    p = _launched(40)
    db.session.add(Setting(key="mail.NOTIFY_MASTER", value="master@apl.ee"))
    db.session.add(AutoRule(key="roll", on=True, days=30))
    db.session.commit()
    now = now_utc()
    assert autoarch.tick(now) == 0  # срок прошёл, но сначала предупреждение
    assert AutoWarn.query.filter_by(project_id=p.id, key="roll").one()
    assert any("Вальцы" in s for _, s, _ in sent)
    assert op_of("111", "В").done_at is None
    assert autoarch.tick(now + timedelta(days=1)) == 0
    later = now + timedelta(days=2, minutes=1)
    assert autoarch.tick(later) == 1
    db.session.expire_all()
    o = op_of("111", "В")
    assert o.state == "d" and o.done_by_id is None  # «авто»
    assert op_of("111", "ЛР").done_at is None  # другие действия не тронуты
    assert StationArchive.query.filter_by(project_id=p.id, station="roll").one().archived_by_id is None
    ac = AutoClosed.query.one()
    assert ac.key == "roll" and ac.count == 1

    it = add_user("it", ROLE_IT)
    c = login(app, "it")
    html = c.get("/admin/projects").data.decode()
    assert "Автоархивирование" in html and "отправлено в производство" in html and "Журнал автоархивирования" in html
    c.post(f"/admin/autoarch/undo/{ac.id}")
    db.session.expire_all()
    assert op_of("111", "В").done_at is None and AutoClosed.query.count() == 0
    assert StationArchive.query.filter_by(project_id=p.id, station="roll").first() is None
    r = db.session.get(AutoRuleProject, (p.id, "roll"))
    assert r is not None and r.on is False  # после «Вернуть» у проекта — «Нет»
    assert autoarch.tick(later + timedelta(days=5)) == 0
    assert it is not None


def test_ship_and_ndt_close_project_goes_to_archive(app):
    p = _launched(30)
    db.session.add(AutoRule(key="ship", on=True, days=20))
    db.session.add(AutoRule(key="ndt", on=True, days=5))
    db.session.commit()
    now = now_utc()
    autoarch.tick(now)
    assert autoarch.tick(now + timedelta(days=3)) == 2
    db.session.expire_all()
    assert p.shipment.shipped_on is not None and p.shipment.doc_no == autoarch.AUTO_DOC
    assert p.ndt_skip is not None and p.ndt_skip.by_id is None
    assert autoarch.overview() == []  # отгружено — в архиве, из списка ушёл


def test_project_own_rule_and_close_now(app):
    p = _launched(3)
    add_user("it", ROLE_IT)
    c = login(app, "it")
    c.post("/admin/autoarch/rules", data={"on_laser": "1", "d_laser": "10"})
    assert db.session.get(AutoRule, "laser").on is True
    c.post(f"/admin/autoarch/project/{p.id}", data={"on_laser": "0", "d_laser": "10", "on_saw": "g"})
    db.session.expire_all()
    assert db.session.get(AutoRuleProject, (p.id, "laser")).on is False
    item = next(i for i in autoarch.overview()[0]["items"] if i["key"] == "laser")
    assert item["on"] is False and item["own"]
    c.post(f"/admin/autoarch/project/{p.id}/close/tube")
    db.session.expire_all()
    assert op_of("10", "ТЛ").state == "d" and AutoClosed.query.filter_by(key="tube").count() == 1
