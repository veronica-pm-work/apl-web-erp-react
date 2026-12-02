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
