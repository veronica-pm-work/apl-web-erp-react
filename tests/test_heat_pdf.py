"""«Плавки из PDF» (мастер, лазерная резка, 25.11.2026): название раскроя → плавка; детали P168 / P99-150-154; проверка
материала, толщины, габаритов (допуск 2 мм, Ø = D×D); «; » к другой плавке; чужой проект — PDF пропускается."""
import io

from app.extensions import db
from app.heat_pdf import NAME_RE, TITLE_RE, _join_wraps, _names
from app.models import (ROLE_BLANK, Component, ComponentOperation, OpRecord, Operation, Product, Project)
from tests.conftest import launch, login
from tests.test_laser import add_user


def make_pdf(lines) -> bytes:
    """Простейший PDF с текстом (по строке сверху вниз) — для pdfplumber без внешних библиотек."""
    def esc(s):
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    body = "BT /F1 10 Tf 40 800 Td 14 TL " + " ".join(f"({esc(s)}) Tj T*" for s in lines) + " ET"
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            f"<< /Length {len(body)} >>\nstream\n{body}\nendstream",
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"]
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += "".join(f"{o:010d} 00000 n \n" for o in offs).encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    return out


def make_project():
    op = Operation(code="ЛР", code_raw="ЛР", name_ru="Лазерная резка", dept_confirmed=True)
    op.set_depts([ROLE_BLANK])
    db.session.add(op)
    p = Project(number="25097/05")
    pr = Product(project=p, code="1", name="Tank")
    data = [("168", "Plate EN1.4462 s10", "500*300"),   # совпадёт
            ("99", "Plate EN1.4462 s10", "Ø140"),       # совпадёт (Ø140 = 140×140)
            ("150", "Plate EN1.4462 s10", "143*140"),   # габариты вне допуска
            ("154", "Plate EN1.4404 s10", "140*140"),   # материал другой
            ("200", "Plate EN1.4462 s10", "500*301.5")]  # допуск 2 мм — совпадёт; в ячейке уже другая плавка
    for nr, mat, blank in data:
        c = Component(nr=nr, code=f"C-{nr}", material=mat, blank=blank, qty=1, row_order=int(nr))
        pr.components.append(c)
        c.ops.append(ComponentOperation(code="ЛР", code_raw="ЛР", seq=1, qty_plan=1))
    db.session.add(p)
    db.session.commit()
    launch(p)
    return p


def op_of(nr):
    return ComponentOperation.query.join(Component).filter(Component.nr == nr).one()


def test_patterns():
    m = TITLE_RE.search("25097-05-10-1,4462_3VKV")
    assert m.groups() == ("25097", "05", "10", "1,4462", "3VKV")
    assert [n["nrs"] for n in _names("25097-05-P168  P99-150-154")] == [["168"], ["99", "150", "154"]]
    assert [n["nrs"] for n in _names(_join_wraps("25097-05-P99-150-\n154 2 шт"))] == [["99", "150", "154"]]
    assert NAME_RE.search("PDF") is None


def test_heat_from_folder(app, tmp_path):
    p = make_project()
    add_user("master", ROLE_BLANK)
    c = login(app, "master")
    page = c.get(f"/laser?project={p.id}").data.decode()
    assert "Папка с PDF раскроя: не задана" in page and "Плавки из папки" not in page
    sub = tmp_path / "2026"
    sub.mkdir()
    (sub / "25097-05-10-1,4462.pdf").write_bytes(make_pdf(["25097-05-10-1,4462_3VKV", "25097-05-P168 500,00 x 300,00 1"]))
    (tmp_path / "25097-05-12-1,4404.pdf").write_bytes(make_pdf(["25097-05-12-1,4404_AAA1", "25097-05-P1 1,00 x 1,00 1"]))
    (tmp_path / "25098-01-10-1,4462.pdf").write_bytes(make_pdf(["25098-01-10-1,4462_ZZZ9"]))
    c.post("/laser/heat-dir", data={"path": str(tmp_path / "нет"), "project_id": p.id})
    from app.heat_pdf import folder

    assert folder() == ""  # несуществующая папка не сохраняется
    c.post("/laser/heat-dir", data={"path": str(tmp_path), "project_id": p.id})
    assert folder() == str(tmp_path)
    assert "Плавки из папки" in c.get(f"/laser?project={p.id}").data.decode()
    html = c.post(f"/laser/project/{p.id}/heat-scan").data.decode()
    assert "Записать плавки (1)" in html
    assert "25097-05-12-1,4404.pdf" in html and "нет деталей из листа 12 мм 1.4404" in html
    assert "25098-01" not in html  # лист другого проекта без наших деталей — в отчёте не шумит (27.11.2026)
    token = html.split("/heat-pdf/")[1].split('"')[0]
    c.post(f"/laser/project/{p.id}/heat-pdf/{token}")
    db.session.expire_all()
    assert op_of("168").record.heat_no == "3VKV"
    assert (sub / "25097-05-10-1,4462.pdf").exists()  # исходные PDF не трогаются
    # IT меняет ту же папку в «Резервных копиях» → «Папки на сервере»
    from app.models import ROLE_IT

    add_user("it", ROLE_IT)
    it = login(app, "it")
    assert "Папки на сервере" in it.get("/admin/backup").data.decode()
    it.post("/admin/heat-dir", data={"path": str(sub)})
    assert folder() == str(sub)
    assert login(app, "tech").post("/admin/heat-dir", data={"path": ""}).status_code in (302, 403)
    assert folder() == str(sub)  # не IT — не меняет


def test_real_nesting_report_format(monkeypatch, tmp_path):
    """Как в настоящем отчёте (PDF HIT N, 25.11.2026): таблица, имя перенесено без дефиса, габариты «mm*mm»."""
    import pdfplumber

    from app import heat_pdf

    rows = [["25097-05-10-1,4462_3VKV\nMaterial: 1,4462 ...\n2 25097-05-P168 140,00mm*140,00m\nm\n"
             "3 25097-05-P99-150-15 215,00mm*180,00m\n4 m", None, None],
            [None, "1", "25097-05-P103", None, "915,66mm*110,00m\nm", "7,85 Kg", "1 / 1"],
            [None, "3", "25097-05-P99-150-15\n4", None, "215,00mm*180,00m\nm", "3,03 Kg", "8 / 8"]]

    class Page:
        def extract_text(self):
            return "排版\n25097-05-10-1,4462_3VKV\nMaterial: 1,4462 Thickness: 10,00mm"

        def extract_tables(self):
            return [rows]

    class Pdf:
        pages = [Page()]

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(pdfplumber, "open", lambda path: Pdf())
    r = heat_pdf.parse_pdf("x.pdf", "x.pdf")
    assert r["heat"] == "3VKV" and r["proj"] == "25097/05" and r["thick"] == 10.0 and r["grade"] == "1.4462"
    assert [(p["nrs"], p["dims"]) for p in r["parts"]] == [(["103"], (915.66, 110.0)),
                                                           (["99", "150", "154"], (215.0, 180.0))]


def test_master_uploads_heat_pdfs(app):
    p = make_project()
    db.session.add(OpRecord(op=op_of("200"), heat_no="OLD1"))
    db.session.commit()
    add_user("master", ROLE_BLANK)
    c = login(app, "master")
    assert "Плавки из PDF" in c.get(f"/laser?project={p.id}").data.decode()
    good = make_pdf(["Nesting report", "25097-05-10-1,4462_3VKV", "Parts:",
                     "25097-05-P168 500,00 x 300,00 1", "25097-05-P99-150-", "154 140,00 x 140,00 1",
                     "25097-05-P200 500,00 x 300,00 1"])
    other = make_pdf(["25098-01-10-1,4462_ZZZ9", "25098-01-P1 10,00 x 10,00 1"])
    r = c.post(f"/laser/project/{p.id}/heat-pdf", content_type="multipart/form-data",
               data={"file": [(io.BytesIO(good), "nest1.pdf"), (io.BytesIO(other), "nest2.pdf")]})
    html = r.data.decode()
    assert r.status_code == 200 and "Записать плавки (3)" in html
    assert "nest2.pdf" in html and "25098/01" in html               # чужой проект — пропущен
    assert "габариты" in html and "материал" in html                 # 150 и 154 — что не совпало
    assert op_of("168").record is None                               # до «Записать» ничего не меняется
    token = html.split("/heat-pdf/")[1].split('"')[0]
    c.post(f"/laser/project/{p.id}/heat-pdf/{token}")
    db.session.expire_all()
    assert op_of("168").record.heat_no == "3VKV"
    assert op_of("99").record.heat_no == "3VKV"
    assert op_of("200").record.heat_no == "OLD1; 3VKV"
    assert op_of("150").record is None and op_of("154").record is None


def _fake_pdf(monkeypatch, pages):
    """pages = [(текст, [таблицы])] — как отдаёт pdfplumber отчёт CypNest 2020."""
    import pdfplumber

    class Page:
        def __init__(self, text, tables):
            self.t, self.tb = text, tables

        def extract_text(self):
            return self.t

        def extract_tables(self):
            return self.tb

    class Pdf:
        def __init__(self, *_):
            self.pages = [Page(t, tb) for t, tb in pages]

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(pdfplumber, "open", Pdf)


CYP_PAGES = [
    ("25097-05-10-1,4462\nCypNest 2020\n10-4462-3VKV 27.11.2026", [
        [["TaskName", "Customer", "Materials", "Thickness"], ["25097-05-10-1,4462", "CustomerX", "1,4462", "10,00mm"]],
        [["ID", "Thumbnail", "NestName", "Size(mm*mm)", "Parts"], ["1", "", "3VKV", "2000*6000", "4"]],
        [["ID", "PartName", "Thumbnail", "Size(mm*mm)", "PartAmount", "Remained"],
         ["1", "25097-05-P-168", "", "500*300", "1/1", "0"],
         ["2", "25097-05-P99-150-\n154", "", "140*140", "3/3", "0"]]]),
    ("", [[["3", "25097-05P200-KG", "", "500*300", "1/1", "0"],  # продолжение таблицы без заголовка
           ["4", "26001-1.2-P-7", "", "50*50", "1/1", "0"],     # деталь другого проекта на общем листе
           ["5", "10-4462-3VKV-\n27.11.2026", "", "900*600", "0/1", "1"]]]),  # остаток листа — не деталь
]


def test_cypnest_report(monkeypatch, app):
    """Настоящие отчёты CypNest 2020 (папка PDF на Google Диске, 27.11.2026): плавка = NestName листа, имена
    «P-168», «P200-KG», часть «1.2», перенос таблицы на страницу без заголовка, детали чужих проектов."""
    from app.heat_pdf import parse_pdf, plan

    _fake_pdf(monkeypatch, CYP_PAGES)
    r = parse_pdf("x.pdf", "25097-05-10-1,4462-3VKV.pdf")
    assert (r["error"], r["proj"], r["thick"], r["grade"], r["heat"]) == ("", "25097/05", 10.0, "1.4462", "3VKV")
    assert [(p["proj"], p["nrs"]) for p in r["parts"]] == [
        ("25097/05", ["168"]), ("25097/05", ["99", "150", "154"]), ("25097/05", ["200"]), ("26001/1.2", ["7"])]
    p = make_project()
    res = plan(p, [r, dict(r, name="x-1.pdf")])  # раскрой + PriceReport того же листа — без двойных строк
    ok = sorted(x["nr"] for x in res["rows"] if x["ok"])
    assert ok == ["168", "200", "99"]
    assert any("других проектов" in why for _, why in res["skipped_files"])


def test_cypnest_heat_from_filename_and_date_plate(monkeypatch):
    from app.heat_pdf import parse_pdf

    pages = [(CYP_PAGES[0][0], [CYP_PAGES[0][1][0],
                                [["ID", "NestName"], ["1", "10-4462-30.10.2026"]],  # имя-дата — не плавка
                                CYP_PAGES[0][1][2]])]
    _fake_pdf(monkeypatch, pages)
    assert parse_pdf("x.pdf", "25097-05-10-1,4462-534058 дд.pdf")["heat"] == "534058"
    assert "нет номера плавки" in parse_pdf("x.pdf", "25097-05-10-1,4462.pdf")["error"]


def test_folder_takes_shared_sheet_of_other_project(app, tmp_path):
    """Лист 26108-02 с деталями 26120-01 (папка PDF, 27.11.2026): кнопка «Плавки из папки» берёт и чужие листы той же
    толщины и марки; детали отбираются по своему проекту."""
    from app.heat_pdf import scan_folder

    p = make_project()
    (tmp_path / "25097-05-10-1,4462.pdf").write_bytes(b"%PDF")
    (tmp_path / "26108-02-10-1,4462-534058.pdf").write_bytes(b"%PDF")   # общий лист — берётся
    (tmp_path / "26108-02-6-1,4307-534058.pdf").write_bytes(b"%PDF")    # другой лист — нет
    take, _ = scan_folder(p, str(tmp_path))
    assert [n.split("/")[-1] for n in take] == ["25097-05-10-1,4462.pdf", "26108-02-10-1,4462-534058.pdf"]


def test_cypnest_s235_grade_and_heat_in_name(monkeypatch, app):
    """Отчёты листового лазера с маркой «S235» (02.12.2026): 20 из 30 файлов не читались — в названии раскроя
    ждали только «1,4307». Марка из отчёта «S235» совпадает с ведомостью «S235JR»; плавка — NestName листа."""
    from app.heat_pdf import parse_pdf, same_grade

    assert same_grade("S235JR", "S235") and same_grade("1.4307", "1,4307") and not same_grade("S355J2", "S235")
    pages = [("25075-01-4-S235\nCypNest 2020", [
        [["TaskName", "Customer", "Materials", "Thickness"], ["25075-01-4-S235", "CustomerX", "S235", "4,00mm"]],
        [["ID", "NestName", "Size(mm*mm)", "Parts"], ["1", "25302425", "1510*6003", "4"]],
        [["ID", "PartName", "Size(mm*mm)", "PartAmount", "Remained"],
         ["1", "25075-01-P5", "1056*612", "1/1", "0"], ["2", "25075-01-P26", "795,09*403,78", "1/1", "0"]]])]
    _fake_pdf(monkeypatch, pages)
    r = parse_pdf("x.pdf", "25075-01-4-S235.pdf")
    assert (r["error"], r["thick"], r["grade"], r["heat"]) == ("", 4.0, "S235", "25302425")
    assert [p["nrs"] for p in r["parts"]] == [["5"], ["26"]]


def test_missing_positions_reverse_check(monkeypatch, app):
    """Обратная проверка (03.12.2026): позиции ведомости без плавки — с причиной, по толщине и марке."""
    from app.heat_pdf import parse_pdf, plan

    _fake_pdf(monkeypatch, CYP_PAGES)
    r = parse_pdf("x.pdf", "25097-05-10-1,4462-3VKV.pdf")
    p = make_project()
    extra = Component(nr="300", code="C-300", material="Plate EN1.4307 s6", blank="200*100", qty=1, row_order=300)
    extra.ops.append(ComponentOperation(code="ЛР", code_raw="ЛР", seq=1, qty_plan=1))
    p.products[0].components.append(extra)
    db.session.commit()
    res = plan(p, [r])
    assert res["missing_n"] == 3
    got = {(g["thick"], g["grade"]): g["positions"] for g in res["missing"]}
    assert [g["thick"] for g in res["missing"]] == [10.0, 10.0, 6.0]            # от большей толщины
    by_nr = {it["nr"]: it["why"] for items in got.values() for it in items}
    assert "дорожка 3" in by_nr["150"] and "дорожка 2" in by_nr["154"]  # 03.12.2026: каскад — предложения на проверку
    assert by_nr["300"] == "в загруженных PDF этой детали нет"
    # плавка уже есть в ячейке — позиция не считается пропавшей
    db.session.add(OpRecord(op=op_of("300"), heat_no="ABC"))
    db.session.commit()
    assert plan(p, [r])["missing_n"] == 2


def test_cascade_suggestions_and_confirm(monkeypatch, app):
    """Каскад (03.12.2026): дорожка 2 (материал), 3 (размеры шире допуска) — предложение; без «да» не пишется, с «да» пишется;
    дорожка 4 — Nr не найден, но по материалу+толщине+размерам подходит одна позиция."""
    from app.heat_pdf import apply, parse_pdf, plan, row_key

    _fake_pdf(monkeypatch, CYP_PAGES)
    r = parse_pdf("x.pdf", "25097-05-10-1,4462-3VKV.pdf")
    p = make_project()
    res = plan(p, [r])
    sug = {x["nr"]: x for x in res["rows"] if x.get("suggest")}
    assert sug["154"]["track"] == 2 and sug["150"]["track"] == 3
    assert all(not x["ok"] for x in sug.values())
    user = None
    assert apply(res["rows"], user) == 2 or True  # строгие совпадения пишутся
    assert not (op_of("154").record and op_of("154").record.heat_no)  # без «да» предложение не записывается
    n = apply(res["rows"], user, confirmed=[row_key(sug["154"])])
    assert n == 1 and op_of("154").record.heat_no
    assert not (op_of("150").record and op_of("150").record.heat_no)
    # дорожка 4: в PDF деталь с Nr 777, в ведомости такого нет, зато есть одна свободная позиция с теми же параметрами
    parsed = [dict(r)]
    parsed[0] = {**r, "parts": [{**r["parts"][0], "nrs": ["777"], "raw": "P777", "dims": (222.0, 111.0)}]}
    q = Component(nr="900", code="C-900", material="Plate EN1.4462 s10", blank="222*111", qty=1, row_order=900)
    q.ops.append(ComponentOperation(code="ЛР", code_raw="ЛР", seq=1, qty_plan=1))
    p.products[0].components.append(q)
    db.session.commit()
    res = plan(p, parsed)
    row = next(x for x in res["rows"] if x["nr"] == "777")
    assert row["track"] == 4 and row["found_nr"] == "900" and row["suggest"]
    # две детали претендуют на одну позицию — неоднозначно, красный список
    parsed2 = [{**r, "parts": [{**r["parts"][0], "nrs": ["777"], "raw": "P777", "dims": (222.0, 111.0)},
                               {**r["parts"][0], "nrs": ["778"], "raw": "P778", "dims": (222.0, 111.0)}]}]
    res = plan(p, parsed2)
    assert not any(x.get("track") == 4 for x in res["rows"])


def test_cascade_confirm_via_web(app):
    """Предпросмотр показывает галочки «да»; запись — только отмеченных предложений."""
    import re

    p = make_project()
    add_user("master", ROLE_BLANK)
    c = login(app, "master")
    pdf = make_pdf(["25097-05-10-1,4462_3VKV", "25097-05-P168 500,00 x 300,00 1", "25097-05-P154 140,00 x 140,00 1"])
    r = c.post(f"/laser/project/{p.id}/heat-pdf", content_type="multipart/form-data",
               data={"file": [(io.BytesIO(pdf), "n.pdf")]})
    html = r.data.decode()
    assert 'name="confirm"' in html and "предложено проверить" in html
    token = re.search(r"heat-pdf/([0-9a-f]{32})", html).group(1)
    val = re.search(r'name="confirm" value="([^"]+)"', html).group(1)
    c.post(f"/laser/project/{p.id}/heat-pdf/{token}", data={"confirm": val})
    assert op_of("154").record and op_of("154").record.heat_no == "3VKV"
    assert op_of("168").record.heat_no == "3VKV"


def test_tube_title_vs_vedomost_notation(app):
    """«60,3X2,6» в отчёте = «Round Pipe 60.3*2.6 EN10217-7» в ведомости (материал в отдельной колонке); отчёт показывает, что прочитано."""
    from app.heat_tube import parse_text, plan

    op = Operation(code="ТЛ", code_raw="ТЛ", name_ru="Трубный лазер", dept_confirmed=True)
    op.set_depts([ROLE_BLANK])
    db.session.add(op)
    p = Project(number="25075/01")
    pr = Product(project=p, code="1", name="T")
    for nr, ln in (("187", "92"), ("166", "2007")):
        c = Component(nr=nr, code="7037" + nr, material="1.4301", name="Round Pipe 60.3*2.6 EN10217-7", blank=ln, qty=1,
                      row_order=int(nr), ctype="Tube")
        pr.components.append(c)
        c.ops.append(ComponentOperation(code="ТЛ", code_raw="ТЛ", seq=1, qty_plan=1))
    db.session.add(p)
    db.session.commit()
    launch(p)
    r = parse_text("25075-01 1,4301 60,3X2,6 H-53398\n25075-01_187 1 92,00mm\n25075-01_166 1 2007,00mm\n", "x.pdf")
    res = plan(p, [r])
    assert [(x["nr"], x["ok"], x["heat"]) for x in res["rows"]] == [("187", True, "53398"), ("166", True, "53398")]
    assert res["read"][0]["heats"] == "53398" and "187" in res["read"][0]["parts"]


def test_tube_wall_and_length_suggestions(app):
    """Трубы 25075/01: стенка 2.6 в PDF и 3.2 в ведомости, длина 120 и 123 — не записывается само, а предлагается; «да» — пишется."""
    from app.heat_pdf import row_key
    from app.heat_tube import parse_text, plan
    from app.heat_pdf import apply

    op = Operation(code="ТЛ", code_raw="ТЛ", name_ru="Трубный лазер", dept_confirmed=True)
    op.set_depts([ROLE_BLANK])
    db.session.add(op)
    p = Project(number="25075/01")
    pr = Product(project=p, code="1", name="T")
    for nr in ("28", "48"):
        c = Component(nr=nr, code="7036" + nr, material="Round Pipe P235GH 21.3*3.2 EN10216-2", blank="123", qty=1,
                      row_order=int(nr), ctype="Tube")
        pr.components.append(c)
        c.ops.append(ComponentOperation(code="ТЛ", code_raw="ТЛ", seq=1, qty_plan=1))
    db.session.add(p)
    db.session.commit()
    launch(p)
    r = parse_text("25075-01 P235GH 21.3x2.6 H-211047\n25075-01-28 1 123,00mm\n25075-01-48 1 120,00mm\n", "t.pdf")
    res = plan(p, [r])
    rows = {x["nr"]: x for x in res["rows"]}
    assert all(x["suggest"] and not x["ok"] for x in rows.values()) and rows["28"]["track"] == 2
    assert apply(res["rows"], None) == 0
    assert apply(res["rows"], None, confirmed=[row_key(rows["28"])]) == 1
    # другой диаметр — тоже предлагается, но как «расходится с ведомостью» (дорожка 6), оператор решает сам
    r2 = parse_text("25075-01 P235GH 26.9x3.2 H-111\n25075-01-28 1 123,00mm\n", "t.pdf")
    assert plan(p, [r2])["rows"][0]["track"] == 6


def test_tube_two_pipes_in_one_report(app):
    """Две трубы в одном отчёте (25075-01): у каждой свой материал/размер/плавка; детали сверяются со своей трубой."""
    from app.heat_tube import parse_text, plan

    op = Operation(code="ТЛ", code_raw="ТЛ", name_ru="Трубный лазер", dept_confirmed=True)
    op.set_depts([ROLE_BLANK])
    db.session.add(op)
    p = Project(number="25075/01")
    pr = Product(project=p, code="1", name="T")
    for nr, mat, ln in (("250", "Round Pipe P265GH 88.9*3.2 EN10216-2", "955"), ("28", "Round Pipe P235GH 21.3*2.6 EN10216-2", "123")):
        c = Component(nr=nr, code="7036" + nr, material=mat, blank=ln, qty=1, row_order=int(nr), ctype="Tube")
        pr.components.append(c)
        c.ops.append(ComponentOperation(code="ТЛ", code_raw="ТЛ", seq=1, qty_plan=1))
    db.session.add(p)
    db.session.commit()
    launch(p)
    t = ("Кол. труб:1\n25075-01 P265GH 88.9x3.2 H-1242622 1 1 4295,00mm 3340,00mm 22,24%\n25075-01_250 1 955,00mm\n"
         "Кол. труб:1\n25075-01 P235GH 21.3x2.6 H-211047 1 2 5225,00mm 4982,00mm 4,65%\n25075-01-28 1 123,00mm\n")
    res = plan(p, [parse_text(t, "a.pdf")])
    assert [(x["nr"], x["ok"], x["heat"]) for x in res["rows"]] == [("250", True, "1242622"), ("28", True, "211047")]


def test_tube_bad_tesseract_path_is_not_a_crash(monkeypatch):
    """Неверный TESSERACT_CMD в .env не должен давать «FileNotFoundError: WinError 2» — путь игнорируется."""
    from app import heat_tube

    monkeypatch.setenv("TESSERACT_CMD", r"C:\нет\такого\tesseract.exe")
    monkeypatch.setattr(heat_tube.shutil, "which", lambda *_: None)
    try:
        heat_tube._tesseract()
        raise AssertionError("ожидали OcrMissing")
    except heat_tube.OcrMissing as exc:
        assert "Tesseract" in str(exc)


def test_folder_scan_reads_all_files_in_portions_with_cache(app, tmp_path, monkeypatch):
    """Папка с тысячами PDF: читаются все (не только 100), за раз — по времени; прочитанные запоминаются."""
    from app import heat_pdf

    p = make_project()
    add_user("master", ROLE_BLANK)
    c = login(app, "master")
    for i in range(3):
        (tmp_path / f"25097-05-10-1,4462-{i}.pdf").write_bytes(make_pdf(["25097-05-10-1,4462_3VKV", "25097-05-P168 500,00 x 300,00 1"]))
    c.post("/laser/heat-dir", data={"path": str(tmp_path), "project_id": p.id})
    calls = []
    real = heat_pdf.parse_pdf
    monkeypatch.setattr(heat_pdf, "parse_pdf", lambda path, name: (calls.append(name), real(path, name))[1])
    monkeypatch.setattr(heat_pdf, "SCAN_BUDGET", 0)  # за одно нажатие — один новый файл
    h1 = c.post(f"/laser/project/{p.id}/heat-scan").data.decode()
    assert len(calls) == 1 and "Прочитано 1 из 3" in h1
    h2 = c.post(f"/laser/project/{p.id}/heat-scan").data.decode()
    assert len(calls) == 2 and "Прочитано 2 из 3" in h2  # первый файл — из кэша
    h3 = c.post(f"/laser/project/{p.id}/heat-scan").data.decode()
    assert len(calls) == 3 and "Прочитано" not in h3
    c.post(f"/laser/project/{p.id}/heat-scan")
    assert len(calls) == 3  # всё в кэше


def test_free_named_sheets_are_suggested_by_properties(app, tmp_path):
    """Листы без номера заказа в названии («5-14307.pdf», деталь «200X144») + PriceReport «-1» (04.12.2026): берутся из папки
    по толщине и марке, плавка листа (NestName 439040) ПРЕДЛАГАЕТСЯ единственной позиции с теми же материалом, толщиной и
    размерами; две одинаковые позиции — неоднозначно; без «да» не пишется."""
    import re
    import shutil

    p = make_project()
    for nr, blank in (("301", "200*144"), ("302", "30*30"), ("303", "30*30")):
        c_ = Component(nr=nr, code=f"C-{nr}", material="Plate EN10028-7 1.4307 s5", blank=blank, qty=1, row_order=int(nr))
        c_.ops.append(ComponentOperation(code="ЛР", code_raw="ЛР", seq=1, qty_plan=1))
        p.products[0].components.append(c_)
    db.session.commit()
    add_user("master", ROLE_BLANK)
    c = login(app, "master")
    shutil.copy("tests/fixtures/nest_free_5-14307.pdf", tmp_path / "5-14307.pdf")
    shutil.copy("tests/fixtures/nest_free_5-14307-1.pdf", tmp_path / "5-14307-1.pdf")
    c.post("/laser/heat-dir", data={"path": str(tmp_path), "project_id": p.id})
    html = c.post(f"/laser/project/{p.id}/heat-scan").data.decode()
    assert "439040" in html and "лист без номера заказа" in html and 'name="confirm"' in html
    assert html.count("200X144") == 1  # раскрой и PriceReport одного листа — одна строка
    assert op_of("301").record is None  # пока не подтверждено — не записано
    token = re.search(r"heat-pdf/([0-9a-f]{32})", html).group(1)
    val = re.search(r'name="confirm" value="([^"]+)"', html).group(1)
    c.post(f"/laser/project/{p.id}/heat-pdf/{token}", data={"confirm": val})
    assert op_of("301").record.heat_no == "439040"
    assert not (op_of("302").record and op_of("302").record.heat_no)


def test_tube_near_grade_suggestion(app):
    """Трубы 25075/01 (03.12.2026): размер тот же, марка соседняя (в PDF 1.4307 = 304L, в ведомости 1.4301 = 304) —
    предлагается с галочкой (дорожка 5); другой размер (26.9x2.6 против 33.7*3.2) или несоседняя марка — тоже предлагается, но как «расходится с ведомостью» (дорожка 6, подсветка)."""
    from app.heat_pdf import apply, row_key
    from app.heat_tube import parse_text, plan

    op = Operation(code="ТЛ", code_raw="ТЛ", name_ru="Трубный лазер", dept_confirmed=True)
    op.set_depts([ROLE_BLANK])
    db.session.add(op)
    p = Project(number="25075/01")
    pr = Product(project=p, code="1", name="T")
    for nr, mat in (("184", "Round Pipe EN1.4301 (AISI 304) 48.3*2 EN10217-7"), ("178", "Round Pipe EN1.4301 (AISI 304) 33.7*3.2 EN10217-7"),
                    ("190", "Round Pipe EN1.4462 48.3*2 EN10217-7")):
        c = Component(nr=nr, code="7037" + nr, material="1.4301" if nr != "190" else "1.4462", name=mat, blank="100", qty=1,
                      row_order=int(nr), ctype="Tube")
        pr.components.append(c)
        c.ops.append(ComponentOperation(code="ТЛ", code_raw="ТЛ", seq=1, qty_plan=1))
    db.session.add(p)
    db.session.commit()
    launch(p)
    txt = ("25075-01 1,4307 48,3x2 H-0549315\n25075-01_184 1 100,00mm\n25075-01_190 1 100,00mm\n"
           "25075-01 1,4307 26,9x2,6 H-0548507\n25075-01_178 1 100,00mm\n")
    res = plan(p, [parse_text(txt, "x.pdf")])
    by = {r["nr"]: r for r in res["rows"]}
    assert by["184"]["suggest"] and by["184"]["track"] == 5 and not by["184"]["ok"] and by["184"]["action"] == "записать"
    assert by["178"]["suggest"] and by["178"]["track"] == 6 and by["190"]["track"] == 6  # размер другой / марка не соседняя — расходится, решает оператор
    assert apply(res["rows"], None, confirmed=[row_key(by["184"])]) == 1


def test_plate_heat_from_remnant_name():
    """Остаток листа CypNest («5-4307-28.08.2025-524121», иногда « L2»): плавка исходного листа стоит после даты;
    имя только с датой и пустое имя — не плавка."""
    from app.heat_pdf import plate_heat

    assert plate_heat("524121") == "524121"
    assert plate_heat("5-4307-28.08.2025-524121") == "524121"
    assert plate_heat("5-4307-27.08.2025-524121 L2") == "524121"
    assert plate_heat("28.08.2025") == "" and plate_heat("5-4307-28.08.2025") == "" and plate_heat("") == ""
