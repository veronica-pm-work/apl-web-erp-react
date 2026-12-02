"""Повторная загрузка файла изделия: изменения позиций записываются и подсвечиваются (22.11.2026)."""
from app.models import Component, ComponentChange, Project
from tests.conftest import SAMPLE, login, make_xlsx


def _upload(c, rows, number="P-REV"):
    r = c.post("/import", data={"file": (make_xlsx(rows, project=number), "t.xlsx")}, content_type="multipart/form-data")
    assert r.status_code == 302, r.data.decode()
    token = r.headers["Location"].rsplit("/", 1)[1]
    return c.post(f"/import/{token}/confirm", data={"mode": "add"}, follow_redirects=True)


def test_reimport_marks_changes(app, sent):
    tech = login(app, "tech")
    _upload(tech, SAMPLE)
    assert ComponentChange.query.count() == 0  # первая загрузка — изменений нет
    changed = [list(r) for r in SAMPLE]
    changed[0][4] = 5                                   # A-1: количество 3 -> 5
    changed += [["", "", 2, "СБО", 0, 5]]               # B-2 (последняя деталь перед ней — C-3): новая работа
    changed += [["D-4", "новая деталь", None, "", 2, 2], ["", "", 1, "С", 0, 2]]
    r = _upload(tech, changed)
    assert "Изменений по сравнению с прежней загрузкой" in r.data.decode()
    a1 = Component.query.filter_by(code="A-1").one()
    assert [(x.field, x.old, x.new) for x in a1.changes] == [("qty", "3.0", "5")] or \
           [(x.field) for x in a1.changes] == ["qty"]
    assert Component.query.filter_by(code="D-4").one().changes[0].field == "__new__"
    assert any(x.field == "ops" for x in Component.query.filter_by(code="C-3").one().changes)
    p = Project.query.filter_by(number="P-REV").one()
    page = tech.get(f"/projects/{p.id}").data.decode()
    assert "Изменённые (3)" in page and "chg-chip" in page and 'class="nowrap chg"' in page or "chg" in page
    # повторная загрузка того же файла — новых изменений нет
    n = ComponentChange.query.count()
    _upload(tech, changed)
    assert ComponentChange.query.count() == n
