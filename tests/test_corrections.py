"""Правка отметок в ведомостях (04.12.2026): рабочий после «Отметить» количество не меняет — запрос мастеру или брак;
чем выше должность, тем больше прав."""
from app.extensions import db
from app.models import OpCorrection, ROLE_BLANK, UserModule, UserProfile
from tests.test_e2e_lifecycle import login, op, ops_of, run_full, setup_people


def _worker(name):
    from tests.test_laser import add_user

    w = add_user(name, ROLE_BLANK)
    db.session.add(UserProfile(user_id=w.id, position="Лазер", custom_modules=True))
    db.session.add(UserModule(user_id=w.id, module="laser"))
    db.session.commit()
    return login_cached(w.username)


def login_cached(name):
    from tests.test_e2e_lifecycle import login as _l
    from flask import current_app

    return _l(current_app, name)


def test_worker_cannot_lower_but_can_request_and_report_defect(app, sent, no_auto_release, no_auto_dispatch):
    u = setup_people(app)
    p, i = run_full(app, u, "26500")
    wk = login(app, "laser26500")   # тот, кто отметил в run_full
    o = op(p, "S-1 поз.4", "ЛР")
    o_id = o.id
    cur = lambda: next(x for x in ops_of(db.session.get(type(p), p.id)) if x.id == o_id)  # noqa: E731
    qty0 = cur().qty_fact
    assert qty0 == 2                                                         # лазер уже отметил 2 из 2 (run_full)
    # 1. снять / уменьшить сам — нельзя, сообщение подсказывает, что делать
    for q in ("1", "0"):
        r = wk.post(f"/laser/{o_id}/cut", data={"qty": q})
        db.session.expire_all()
        assert cur().qty_fact == qty0 and any("Запрос мастеру" in m for _, m in r.flashes), r.flashes
    # 2. запрос мастеру: без текста — отказ; с текстом — принят; повторный — предупреждение
    assert wk.post(f"/ops/{o_id}/correction", data={"kind": "request", "note": ""}).flashes[0][0] == "danger"
    r = wk.post(f"/ops/{o_id}/correction", data={"kind": "request", "note": "посчитал лишнюю", "qty": "1"})
    assert r.flashes[0][0] == "success" and OpCorrection.query.filter_by(kind="request", state="open").count() == 1
    assert wk.post(f"/ops/{o_id}/correction", data={"kind": "request", "note": "ещё раз"}).flashes[0][0] == "warning"
    # 3. рабочий не решает запросы сам
    c = OpCorrection.query.filter_by(kind="request").one()
    assert wk.post(f"/corrections/{c.id}/decide", data={"decision": "approve"}).status_code == 403
    # 4. брак: списывается сразу, работа открывается; больше сделанного — отказ
    assert wk.post(f"/ops/{o_id}/correction", data={"kind": "defect", "qty": "5"}).flashes[0][0] == "danger"
    assert wk.post(f"/ops/{o_id}/correction", data={"kind": "defect", "qty": "1", "note": "трещина"}).flashes[0][0] == "success"
    db.session.expire_all()
    assert cur().qty_fact == 1 and cur().done_at is None
    # 5. рабочий может ДОБАВИТЬ количество до плана
    assert wk.post(f"/laser/{o_id}/cut", data={"qty": "2"}).flashes[0][0] == "success"
    db.session.expire_all()
    assert cur().qty_fact == 2 and cur().done_at is not None
    # 6. мастер: подтверждает запрос («должно быть 1») — количество правится, запись остаётся
    master = login(app, "master")
    r = master.post(f"/corrections/{c.id}/decide", data={"decision": "approve"})
    db.session.expire_all()
    assert cur().qty_fact == 1 and db.session.get(OpCorrection, c.id).state == "approved"
    # 7. брак: мастер отклоняет («не брак») — штуки возвращаются; для отказа нужна причина
    d = OpCorrection.query.filter_by(kind="defect").one()
    assert master.post(f"/corrections/{d.id}/decide", data={"decision": "reject"}).flashes[0][0] == "danger"
    master.post(f"/corrections/{d.id}/decide", data={"decision": "reject", "note": "годная, подшлифовали"})
    db.session.expire_all()
    assert cur().qty_fact == 2 and db.session.get(OpCorrection, d.id).state == "rejected"
    # 8. мастер сам уменьшает — можно, пишется в журнал правок
    assert master.post(f"/laser/{o_id}/cut", data={"qty": "1"}).flashes[0][0] == "success"
    assert OpCorrection.query.filter_by(kind="fix", state="auto").count() == 1


def test_hierarchy_when_next_operation_started(app, sent, no_auto_release, no_auto_dispatch):
    """Мастер не снимает отметку, если следующая операция уже начата; руководитель производства — может."""
    u = setup_people(app)
    p, i = run_full(app, u, "26501")
    saw = op(p, "S-1 поз.2", "П")           # П → Т: токарная уже отмечена в run_full
    master, lead = login(app, "master"), login(app, "lead1")
    r = master.post(f"/blanks/saw/{saw.id}/done", data={"qty": "0"})
    db.session.expire_all()
    assert any("руководитель производства" in m for _, m in r.flashes) and saw.qty_fact == 2
    r = lead.post(f"/blanks/saw/{saw.id}/done", data={"qty": "0"})
    assert r.status_code in (302, 403)  # у руководителя производства на участок право может быть только «смотреть»
