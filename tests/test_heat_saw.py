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


def test_scan_from_project_page_only_that_project(app, tmp_path):
    """Кнопка в карточке части проекта: ищется только её заказ; после записи — возврат в этот проект."""
    p = make_saw_project()
    other = Project(number="25200/1")
    pr = Product(project=other, code="1", name="X")
    c2 = Component(nr="5", code="X-5", material="Round Bar EN1.4404 d40", blank="L=100", qty=1, row_order=5)
    pr.components.append(c2)
    c2.ops.append(ComponentOperation(code="П", code_raw="П", seq=1, qty_plan=1))
    db.session.add(other)
    db.session.commit()
    launch(other)
    add_user("master", ROLE_BLANK)
    c = login(app, "master")
    (tmp_path / "s.pdf").write_bytes(make_pdf(["25105/1.2 193 E221488", "25200/1 5 CH-11111"]))
    c.post("/blanks/saw/heat-dir", data={"path": str(tmp_path)})
    page = c.get(f"/blanks/saw?project={p.id}").data.decode()
    assert "⟳ Плавки из сканов" in page
    html = c.post(f"/blanks/saw/project/{p.id}/heat-scan").data.decode()
    assert "E221488" in html and "CH-11111" not in html and "25105/1.2" in html
    token = re.search(r"heat-scan/([0-9a-f]{32})", html).group(1)
    vals = re.findall(r'name="confirm" value="([^"]+)"', html)
    r = c.post(f"/blanks/saw/heat-scan/{token}", data={"confirm": vals})
    assert r.status_code == 302 and f"project={p.id}" in r.headers["Location"]
    assert op_of("193").record.heat_no == "E221488"


def test_table_lines_by_columns_and_fuzzy_order():
    """Рукописная таблица: рамки распознавания → строки «заказ позиции плавка»; склеенная ячейка делится, «153159» — две позиции,
    заказ с ошибками находится только в режиме одного проекта."""
    from app.heat_saw import candidates, table_lines

    W, H = 3508, 2480

    def it(t, x, y, w=150):
        return (t, x, y, x + w, y + 60)

    items = [it("25075/01", 1030, 1000, 330), it("22 113", 1400, 1000), it("587006", 1750, 1000),
             it("25075/01", 1030, 1100, 330), it("112152758EK467", 1440, 1100, 300),
             it("85075707", 1030, 1200, 330), it("153159", 1400, 1200), it("E220346", 1750, 1200),
             it("25096/01", 1030, 1300, 330), it("61", 1400, 1300), it("310315", 1750, 1300)]
    lines = table_lines(items, W, H)
    assert lines == ["25075/01 22,113 587006", "25075/01 112,152,758 EK467", "85075707 153,159 E220346",
                     "25096/01 61 310315"]
    exact = candidates([{"name": "s", "lines": lines}], {"25075/01": None})
    fz = candidates([{"name": "s", "lines": lines}], {"25075/01": None}, fuzzy=True)
    assert len(fz) == len(exact) + 1 and any(c["doubt"] and c["pos"] == "153,159" for c in fz)


def test_misread_position_is_matched_by_one_digit_diameter_and_length(app):
    """«22,413», «758»: позиции нет → подбираются позиции с отличием в одну цифру, где сходится диаметр и длина не больше остатка."""
    from app.heat_saw import plan

    op = Operation(code="П", code_raw="П", name_ru="Пила", dept_confirmed=True)
    op.set_depts([ROLE_BLANK])
    db.session.add(op)
    p = Project(number="25075/01")
    pr = Product(project=p, code="1", name="Burner")
    for nr, mat, blank in (("22", "Round Bar EN1.4301 d25", "L=100"), ("113", "Round Bar EN1.4301 d25", "L=420"),
                           ("213", "Round Bar EN1.4301 d40", "L=300"), ("158", "Round Bar EN1.4301 d50", "L=900"),
                           ("152", "Round Bar EN1.4301 d50", "L=900"), ("112", "Round Bar EN1.4301 d50", "L=900")):
        c = Component(nr=nr, code=f"S-{nr}", material=mat, blank=blank, qty=1, row_order=int(nr))
        pr.components.append(c)
        c.ops.append(ComponentOperation(code="П", code_raw="П", seq=1, qty_plan=1))
    db.session.add(p)
    db.session.commit()
    launch(p)
    lines = ["1.4301 25075/01 22,413 587006 § Ф25 § 3000", "4301 25075/01 112,152,758 EK467 § Ф50 § 1000"]
    rows = plan([{"name": "s.pdf", "lines": lines}], "25075/01")["rows"]
    got = {(r["heat"], r["nr"]) for r in rows if r["suggest"]}
    assert ("587006", "22") in got and ("587006", "113") in got and ("587006", "213") not in got  # d25 ≠ d40
    assert ("EK467", "112") in got and ("EK467", "152") in got and ("EK467", "158") in got
    assert not any(r["nr"] in ("413", "758") for r in rows)
    assert any("подобрана" in r["why"] for r in rows if r["nr"] == "113")


def test_tube_scan_from_folder_finds_files_in_subfolders(app, tmp_path):
    """Трубный лазер: «⟳ Плавки из папки» ищет файлы раскроя этой части проекта (.yxy / PDF) и в подпапках."""
    from app.heat_tube import scan_paths

    p = Project(number="25075/01")
    sub = tmp_path / "2025" / "okt"
    sub.mkdir(parents=True)
    (sub / "25075-01 tubes.pdf").write_bytes(b"%PDF-")
    (tmp_path / "25097-05.pdf").write_bytes(b"%PDF-")
    (tmp_path / "x.txt").write_bytes(b"1")
    assert [x.split("/")[-1] for x in scan_paths(str(tmp_path), p)] == ["25075-01 tubes.pdf"]
    (tmp_path / "any.yxy").write_bytes(b"PK")
    (sub / "25075-01 tubes.pdf").unlink()
    assert [x.split("/")[-1] for x in scan_paths(str(tmp_path), p)] == ["any.yxy"]  # по имени нет — все .yxy


def test_tube_folder_buttons_and_save(app, tmp_path):
    from tests.test_blanks import make_project

    p = make_project()
    launch(p)
    add_user("master", ROLE_BLANK)
    c = login(app, "master")
    assert c.post("/blanks/tube/heat-dir", data={"path": str(tmp_path)}).status_code == 302
    assert "Плавки из папки" in c.get(f"/blanks/tube?project={p.id}").data.decode()
    r = c.post(f"/blanks/tube/project/{p.id}/heat-scan")
    assert r.status_code == 302  # в папке нет файлов — сообщение и возврат


def test_photo_of_sheet_is_read_and_listed_in_folder(app, tmp_path, monkeypatch):
    """Фото листа (jpg) лежит в той же папке со сканами: читается по колонкам; нет таблицы — понятная ошибка."""
    from PIL import Image

    from app import heat_saw
    from app.heat_saw import parse_scan, scan_paths

    (tmp_path / "shift.jpg").write_bytes(b"")
    Image.new("RGB", (3000, 2000), "white").save(tmp_path / "shift.jpg")
    (tmp_path / "a.pdf").write_bytes(b"%PDF-")
    (tmp_path / "n.txt").write_text("x")
    assert [x.split("/")[-1] for x in scan_paths(str(tmp_path))] == ["a.pdf", "shift.jpg"]

    def box(t, x, y, w):
        return ([[x, y], [x + w, y], [x + w, y + 60], [x, y + 60]], t, 0.9)

    rows = []
    for k, (o, pz, h) in enumerate((("25075/01", "22,113", "587006"), ("25075/01", "230", "562934"), ("25096/01", "61", "310315"))):
        y = 700 + k * 95
        rows += [box(o, 800, y, 280), box(pz, 1150, y, 140), box(h, 1450, y, 220)]
    monkeypatch.setattr(heat_saw, "_rapid_engine", lambda: (lambda arr: (rows, None)))
    got = parse_scan(str(tmp_path / "shift.jpg"), "shift.jpg")
    assert got["error"] == "" and got["lines"][0].startswith("25075/01 22,113 587006")
    monkeypatch.setattr(heat_saw, "_rapid_engine", lambda: (lambda arr: ([], None)))
    assert "не найдена таблица" in parse_scan(str(tmp_path / "shift.jpg"), "shift.jpg")["error"]


def test_folder_form_inside_project_page_saves_and_returns(app, tmp_path):
    from tests.test_blanks import make_project

    p = make_project()
    launch(p)
    add_user("master", ROLE_BLANK)
    c = login(app, "master")
    for sid in ("tube", "saw"):
        page = c.get(f"/blanks/{sid}?project={p.id}").data.decode()
        assert 'name="project_id"' in page and "Сохранить папку" in page
        r = c.post(f"/blanks/{sid}/heat-dir", data={"path": str(tmp_path), "project_id": p.id})
        assert r.status_code == 302 and f"project={p.id}" in r.headers["Location"]
        assert str(tmp_path) in c.get(f"/blanks/{sid}?project={p.id}").data.decode()


def test_folder_button_visible_even_without_folder_and_warns(app):
    from tests.test_blanks import make_project

    p = make_project()
    launch(p)
    add_user("master", ROLE_BLANK)
    c = login(app, "master")
    assert "⟳ Плавки из папки" in c.get(f"/blanks/tube?project={p.id}").data.decode()
    assert "⟳ Плавки из сканов" in c.get(f"/blanks/saw?project={p.id}").data.decode()
    r = c.post(f"/blanks/tube/project/{p.id}/heat-scan", follow_redirects=True)
    assert "не задана" in r.data.decode()


def test_saw_files_chosen_by_user_photo_and_pdf(app, tmp_path):
    """«⇪ Плавки из фото / PDF»: файлы выбирает человек; только заказ этой части проекта; запись по галочке, возврат в проект."""
    import io

    p = make_saw_project()
    add_user("master", ROLE_BLANK)
    c = login(app, "master")
    assert "⇪ Плавки из фото / PDF" in c.get(f"/blanks/saw?project={p.id}").data.decode()
    pdf = make_pdf(["25105/1.2 193 E221488", "25200/1 5 CH-11111"])
    r = c.post(f"/blanks/saw/project/{p.id}/heat-files", data={"file": [(io.BytesIO(pdf), "s.pdf"), (io.BytesIO(b"x"), "n.txt")]},
               content_type="multipart/form-data")
    html = r.data.decode()
    assert "E221488" in html and "CH-11111" not in html and "не PDF и не фото" in html
    token = re.search(r"heat-scan/([0-9a-f]{32})", html).group(1)
    vals = re.findall(r'name="confirm" value="([^"]+)"', html)
    r = c.post(f"/blanks/saw/heat-scan/{token}", data={"confirm": vals})
    assert r.status_code == 302 and f"project={p.id}" in r.headers["Location"]
    assert op_of("193").record.heat_no == "E221488"
    assert c.post(f"/blanks/saw/project/{p.id}/heat-files", data={}).status_code == 302


def test_stud_bolt_no_heat():
    """Шпилька Stud bolt: плавка не требуется, поле на пиле неактивно, в «нет плавки» не считается."""
    from types import SimpleNamespace as NS

    from app.profiles import is_stud_bolt

    assert is_stud_bolt(NS(name="Stud bolt", material="Stud bolt M12 A2 DIN975 (DIN976)"))
    assert is_stud_bolt(NS(name="Stad bolt", material="Stud bolt M12 A2 DIN975 (DIN976)"))
    assert not is_stud_bolt(NS(name="Shaft", material="Round bar EN1.4301 (AISI 304) d20h9 EN10088-3"))
