"""Карточка детали (образец по gm, 03.12.2026): только просмотр, открывается значком-глазом."""
from app.models import Component
from tests.conftest import launch, login
from tests.test_blanks import make_project
from tests.test_laser import add_user


def test_part_card_opens_from_laser_eye(app):
    p = make_project()
    launch(p)
    add_user("mst7", "blank")
    c = login(app, "mst7")
    page = c.get(f"/laser?project={p.id}").data.decode()
    assert 'class="ic-b eye"' in page
    comp = Component.query.filter(Component.ops.any(code="ЛР")).first()
    r = c.get(f"/part/{comp.id}")
    assert r.status_code == 200
    body = r.data.decode()
    assert comp.code in body and "Маршрут изготовления" in body and "Вернуться в ведомость" in body


def test_part_card_needs_login_and_rights(app):
    p = make_project()
    launch(p)
    comp = Component.query.first()
    assert app.test_client().get(f"/part/{comp.id}").status_code == 302
    add_user("wk7", "marketing")
    assert login(app, "wk7").get(f"/part/{comp.id}").status_code == 403
    assert login(app, "wk7").get("/part/999999").status_code in (403, 404)


def test_part_card_has_unique_uid_and_qr(app):
    from app import db
    from app.models import Component

    p = make_project()
    launch(p)
    add_user("mst9", "blank")
    c = login(app, "mst9")
    comps = Component.query.limit(2).all()
    bodies = [c.get(f"/part/{x.id}").data.decode() for x in comps]
    db.session.expire_all()
    uids = [x.uid for x in comps]
    assert all(u and u.startswith("D-") and len(u) == 10 for u in uids) and len(set(uids)) == len(uids)
    assert "<svg" in bodies[0] and uids[0] in bodies[0]
    assert c.get(f"/part/{comps[0].id}").data.decode().count(uids[0]) >= 1 and comps[0].uid == uids[0]  # номер не меняется
    r = c.get(f"/p/{uids[0]}")
    assert r.status_code == 302 and r.headers["Location"].endswith(f"/part/{comps[0].id}")
