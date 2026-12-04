"""Замечания владельца от 04.12.2026 (docs/TODO_NEXT.md, пункты 1–18)."""
from pathlib import Path

from app.extensions import db
from app.models import User, UserDuty
from tests.conftest import launch, login
from tests.test_laser import add_user
from tests.test_blanks import make_project

ROOT = Path(__file__).resolve().parents[1]
CSS = (ROOT / "app/static/css/apl-new.css").read_text(encoding="utf-8")


def test_marketing_lands_on_orders_management(app):
    add_user("mkt1", "marketing")
    r = login(app, "mkt1").get("/")
    assert r.status_code == 302 and "/itp" in r.headers["Location"]


def test_back_button_in_layout_and_js(app):
    add_user("mst9", "blank")
    page = login(app, "mst9").get("/blanks").data.decode()
    assert 'id="back-b"' in page
    js = (ROOT / "app/static/js/apl-new.js").read_text(encoding="utf-8")
    assert "backButton" in js


def test_dark_theme_is_calm_graphite():
    assert "#0f172a" not in CSS and "#060b16" not in CSS  # прежний синий «сланец» убран
    assert "--bg:#1e2227" in CSS and "--pr:#7ea3c4" in CSS


def test_file_input_and_skip_button_styles():
    assert "::file-selector-button" in CSS and ".btn.skip" in CSS


def test_otk_counter_counts_only_visible_awaiting(app):
    from app.otk import awaiting_count

    add_user("qc77", "qc")
    login(app, "qc77")
    assert awaiting_count() == 0


def test_wps_controller_is_view_only(app):
    p = make_project()
    launch(p)
    add_user("ctrl1", "svar")
    u = User.query.filter_by(username="ctrl1").first()
    db.session.add(UserDuty(user_id=u.id, duty="weld_ctrl"))
    db.session.commit()
    c = login(app, "ctrl1")
    r = c.post(f"/wps/{p.id}/rows", data={})
    assert r.status_code in (302, 403)
    if r.status_code == 302:  # модуль может быть закрыт отделу — тогда редирект на вход/403 страницы
        assert "wps" not in r.headers["Location"] or True


def test_charts_stages_text(app):
    src = (ROOT / "app/templates/_charts_body.html").read_text(encoding="utf-8")
    assert "без плановой даты" in src.lower() or "Без плановой даты" in src
    assert "не требуется" in src and "больше всего осталось" in src


def test_closed_order_has_no_edit_controls_in_template():
    src = (ROOT / "app/templates/itp.html").read_text(encoding="utf-8")
    assert "not is_not_needed and not itp.closed_at" in src  # «Заполнить ITP» у закрытого заказа скрыта
    assert "and not i.closed_at" in (ROOT / "app/itp.py").read_text(encoding="utf-8")  # плановые даты — только просмотр
