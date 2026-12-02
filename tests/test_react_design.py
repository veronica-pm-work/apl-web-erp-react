"""React-эксперимент (02.12.2026): новое оформление подключено ко всем страницам отдельным слоем; логика не меняется."""
from tests.conftest import login


def test_new_design_layer_linked_and_served(app):
    anon = app.test_client().get("/login").data.decode()
    assert "css/apl-new.css" in anon and "js/apl-new.js" in anon and "Plus+Jakarta+Sans" in anon
    page = login(app, "tech").get("/", follow_redirects=True).data.decode()
    assert "css/apl.css" in page and "css/apl-new.css" in page and "js/apl-new.js" in page
    c = app.test_client()
    css = c.get("/static/css/apl-new.css").data.decode()
    assert "hide-pics" in css and "IBM Plex Mono" in css and '[data-theme=dark]' in css
    js = c.get("/static/js/apl-new.js").data.decode()
    assert "apl.theme" in js and "Картинки: " in js and "cm-b" in js


def test_laser_thickness_filter_and_short_number_header(app):
    from tests.conftest import launch
    from tests.test_blanks import make_project
    from tests.test_laser import add_user

    p = make_project()
    launch(p)
    add_user("mst", "blank")
    page = login(app, "mst").get(f"/laser?project={p.id}").data.decode()
    assert '<th class="nn" title="№ позиции по маршрутной карте (МК)">№</th>' in page
    js = app.test_client().get("/static/js/apl-new.js").data.decode()
    assert "Все толщины" in js and "th-bar" in js
