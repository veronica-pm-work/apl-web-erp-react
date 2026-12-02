"""«Почта уведомлений» (IT): адреса по шагам цепочки хранятся в базе, пустое поле — адрес из .env."""
from app.models import ROLE_IT, Project, User
from app.extensions import db
from tests.conftest import login, send_sheet
from tests.test_workflow import upload


def add_it():
    u = User(username="it", role=ROLE_IT, full_name="it")
    u.set_password("password123")
    db.session.add(u)
    db.session.commit()


def test_it_sets_addresses_and_mail_uses_them(app, sent):
    add_it()
    it, tech = login(app, "it"), login(app, "tech")
    page = it.get("/admin/mail").data.decode()
    assert "Почта уведомлений" in page and "office-supply@apl.ee" in page and "(.env)" in page
    # некорректный адрес не сохраняется
    r = it.post("/admin/mail", data={"NOTIFY_SUPPLY": "не-адрес"}, follow_redirects=True)
    assert "некорректный адрес" in r.data.decode()
    # несколько адресов через запятую / пробел
    it.post("/admin/mail", data={"NOTIFY_SUPPLY": "snab@apl.ee;  boss@apl.ee", "NOTIFY_STOREKEEPER": ""})
    upload(tech)
    send_sheet(app, Project.query.one())
    assert sent[-1][0] == "snab@apl.ee, boss@apl.ee"
    # поле очищено -> снова адрес из .env
    it.post("/admin/mail", data={"NOTIFY_SUPPLY": ""})
    assert "office-supply@apl.ee" in it.get("/admin/mail").data.decode()


def test_mail_page_only_for_it(app, sent):
    assert login(app, "tech").get("/admin/mail").status_code == 403
    assert login(app, "tech").post("/admin/mail", data={"NOTIFY_QC": "x@y.ee"}).status_code == 403
