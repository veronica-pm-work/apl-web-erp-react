"""Плавки пилы из папки со сканами (04.12.2026, app/heat_saw.py): текст скана → строки с нашими заказами → предпросмотр с
галочками → пишутся только отмеченные."""
import re

from app.extensions import db
from app.heat_saw import _proj_regex, candidates, parse_scan
from app.models import ROLE_BLANK, Component, ComponentOperation, Operation, Product, Project
from tests.conftest import launch, login
from tests.test_heat_pdf import make_pdf
from tests.test_laser import add_user


def make_saw_project():
    op = Operation(code="П", code_raw="П", name_ru="Пила", dept_confirmed=True)
    op.set_depts([ROLE_BLANK])
    db.session.add(op)
    p = Project(number="25105/1.2")
    pr = Product(project=p, code="1", name="Tank")
    for nr in ("184", "193", "300"):
        c = Component(nr=nr, code=f"S-{nr}", material="Round Bar EN1.4404 d40", blank="L=1000", qty=1, row_order=int(nr))
        pr.components.append(c)
        c.ops.append(ComponentOperation(code="П", code_raw="П", seq=1, qty_plan=1))
    db.session.add(p)
    db.session.commit()
    launch(p)
    return p


def op_of(nr):
    return ComponentOperation.query.join(Component).filter(Component.nr == nr).one()


def test_project_regex_tolerates_ocr_slash():
    rx = _proj_regex("25105/1.2")
    for s in ("25105/1.2", "2510511.2", "25105 1.2", "25105|1,2"):
        assert rx.search(s), s
    assert not rx.search("251051.25")
    assert _proj_regex("25122/05").search("25122105")


def test_candidates_positions_and_heat(app):
    p = make_saw_project()
    parsed = [{"name": "a.pdf", "lines": ["27.12 1.4404 020", "25105/1.2 193 E221488", "1450",
                                           "2510511.2", "184 566448", "3790", "26001/01 5 CH-1"]}]
    c = candidates(parsed, {"25105/1.2": p})
    assert c[0]["proj"] == "25105/1.2" and c[0]["pos"] == "193" and c[0]["heat"] == "E221488" and not c[0]["doubt"]
    # «2510511.2» (слэш прочитан как 1), позиция и плавка — на следующей строке: берём, с пометкой сомнения
    assert c[1]["pos"] == "" and c[1]["heat"] == "566448" and c[1]["doubt"] == "плавка на другой строке"
    assert len(c) == 2  # заказ 26001/01 в программе без пилы — не кандидат


def test_scan_folder_preview_confirm_and_write(app, tmp_path):
    make_saw_project()
    add_user("master", ROLE_BLANK)
    c = login(app, "master")
    (tmp_path / "27.12-30.12.2025.pdf").write_bytes(make_pdf([
        "27.12 1.4404 020", "25105/1.2 193 E221488", "25105/1.2 184 566448", "25105/1.2 777 AB12345",
        "25122/07 63 CH-23457"]))
    (tmp_path / "bad.pdf").write_bytes(b"not a pdf")
    r = c.post("/blanks/saw/heat-dir", data={"path": str(tmp_path)})
    assert r.status_code == 302
    html = c.get("/blanks/saw").data.decode()
    assert "Плавки из папки (сканы)" in html
    html = c.post("/blanks/saw/heat-scan").data.decode()
    assert "E221488" in html and "566448" in html and "нет позиции Nr ком. 777" in html
    assert "CH-23457" not in html  # заказ 25122/07 в программе без пилы — не показывается
    assert "bad.pdf" in html  # нечитаемый PDF — в отчёте
    assert op_of("193").record is None  # без «да» — не записано
    token = re.search(r"heat-scan/([0-9a-f]{32})", html).group(1)
    vals = re.findall(r'name="confirm" value="([^"]+)"', html)
    assert len(vals) == 2
    c.post(f"/blanks/saw/heat-scan/{token}", data={"confirm": [v for v in vals if v.endswith("E221488")]})
    assert op_of("193").record.heat_no == "E221488"
    assert op_of("184").record is None


def test_scan_without_text_uses_ocr_or_reports_error(app, tmp_path, monkeypatch):
    from app import heat_tube

    (tmp_path / "scan.pdf").write_bytes(make_pdf(["."]))
    monkeypatch.setattr(heat_tube, "_ocr", lambda path: "25105/1.2 193 E221488")
    r = parse_scan(str(tmp_path / "scan.pdf"), "scan.pdf")
    assert r["ocr"] and r["lines"] == ["25105/1.2 193 E221488"]

    def boom(path):
        raise heat_tube.OcrMissing("нет Tesseract")
    monkeypatch.setattr(heat_tube, "_ocr", boom)
    assert "распознать не удалось" in parse_scan(str(tmp_path / "scan.pdf"), "scan.pdf")["error"]
