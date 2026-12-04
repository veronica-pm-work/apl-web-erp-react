"""Замещение (04.12.2026): IT назначает заместителя без смены логина; роль передаётся на срок и возвращается сама."""
from datetime import timedelta

from app.extensions import db
from app.models import ROLE_BLANK, ROLE_WELD, User, UserDuty, UserSubstitute
from app.substitute import check, tick
from app.timeutil import now_utc, to_local
from tests.test_e2e_lifecycle import _user, login, setup_people


def _it(app):
    """Обычный сотрудник IT (раздел «Администрирование» — только у роли IT; суперпользователь его не видит)."""
    _user("it_s", "it")
    return login(app, "it_s")


def test_deputy_gets_role_and_gets_it_back(app, no_auto_release, no_auto_dispatch):
    u = setup_people(app)
    master, fitter = u["master"], u["fit"]
    master_role, fit_role = master.role, fitter.role
    assert master_role == ROLE_BLANK and fit_role == ROLE_WELD
    its = _it(app)
    d = to_local(now_utc()).date()
    # слесарь не видит «Запуск в производство» и не может отметить отгрузку
    fit = login(app, "fit")
    assert fit.get("/blanks").status_code == 403
    r = its.post("/admin/substitutes", data={"absent": master.id, "deputy": fitter.id, "starts": d.isoformat(),
                                             "ends": (d + timedelta(days=7)).isoformat(), "note": "отпуск"})
    assert r.status_code == 302
    db.session.expire_all()
    s = UserSubstitute.query.one()
    assert s.state == "active"
    assert db.session.get(User, fitter.id).role == ROLE_BLANK      # роль мастера
    assert db.session.get(User, fitter.username and fitter.id).username == "fit"  # логин не менялся
    assert login(app, "fit").get("/blanks").status_code == 200      # то же меню, что у мастера
    assert db.session.get(User, master.id).role == ROLE_BLANK       # мастер никуда не делся
    # срок вышел → роль вернулась сама
    assert tick(now_utc() + timedelta(days=9)) == 1
    db.session.expire_all()
    assert db.session.get(User, fitter.id).role == fit_role
    assert UserSubstitute.query.one().state == "done"
    assert login(app, "fit").get("/blanks").status_code == 403


def test_end_now_and_future_start(app, no_auto_release, no_auto_dispatch):
    u = setup_people(app)
    its = _it(app)
    d = to_local(now_utc()).date()
    its.post("/admin/substitutes", data={"absent": u["master"].id, "deputy": u["fit"].id,
                                         "starts": (d + timedelta(days=3)).isoformat(), "ends": (d + timedelta(days=6)).isoformat()})
    s = UserSubstitute.query.one()
    assert s.state == "plan" and db.session.get(User, u["fit"].id).role == ROLE_WELD   # ещё не началось
    assert tick(now_utc() + timedelta(days=4)) == 1
    db.session.expire_all()
    assert UserSubstitute.query.one().state == "active" and db.session.get(User, u["fit"].id).role == ROLE_BLANK
    its.post(f"/admin/substitutes/{s.id}/end")
    db.session.expire_all()
    assert UserSubstitute.query.one().state == "done" and db.session.get(User, u["fit"].id).role == ROLE_WELD


def test_rules_and_rights(app, no_auto_release, no_auto_dispatch):
    u = setup_people(app)
    its = _it(app)
    d = to_local(now_utc()).date()
    e = d + timedelta(days=2)
    it_user = User.query.filter_by(username="it_s").one()
    assert check(u["master"], u["master"], d, e)                    # сам себя
    assert check(u["master"], u["fit"], e, d)                       # даты наоборот
    assert check(it_user, u["fit"], d, e) and check(u["master"], it_user, d, e)   # сотрудник IT
    sup = _user("sup_s", "pm")
    db.session.add(UserDuty(user_id=sup.id, duty="super"))
    db.session.commit()
    assert check(sup, u["fit"], d, e) and check(u["master"], sup, d, e)             # суперпользователь
    its.post("/admin/substitutes", data={"absent": u["master"].id, "deputy": u["fit"].id, "ends": e.isoformat()})
    assert check(u["pm"], u["fit"], d, e)                           # заместитель уже занят
    assert check(u["fit"], u["pm"], d, e)                           # замещающий сам не может отсутствовать (цепочка)
    # не IT и не суперпользователь страницу не открывает
    assert login(app, "fit").get("/admin/substitutes").status_code == 403
    assert login(app, "pm").post("/admin/substitutes", data={}).status_code == 403
