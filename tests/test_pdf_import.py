"""Загрузка проекта из PDF «Traceability List» (образец — files/26121-02  Tracebility List.pdf)."""
import io
from pathlib import Path

import pytest

from app.extensions import db
from app.models import ROLE_DESIGN, Component, Part, Product, Project, ProjectFile, User
from app.pdf_import import parse_traceability_pdf
from tests.conftest import login

PDF = Path(__file__).resolve().parents[2] / "files" / "26121-02  Tracebility List.pdf"
pytestmark = pytest.mark.skipif(not PDF.exists(), reason="образец PDF не найден")


def test_parse_sample():
    d = parse_traceability_pdf(PDF.read_bytes())
    assert d.fmt == "trace" and d.project_hint == "26121/02"
    assert d.header["Партнер"] == "VALMET" and d.header["Код"] == "26121.01.01.00.00"
    assert d.header["Наименование"] == "BUNDLE 248" and d.header["Дата отгрузки"] == "02.12.2026"
    assert d.technologist == "Roman Kitajev" and d.header["Технолог"] == "Veronica Baranova"
    assert len(d.components) == 22  # главная сборка (чертёж изделия) с маршрутом СБО… — тоже позиция, как в Excel
    by_code = {c["code"]: c for c in d.components}
    frame = by_code["26121.01.01.01.00"]
    assert frame["ctype"] == "Сборка" and [o["code"] for o in frame["ops"]] == ["СБО", "СК", "С", "АО", "ОК"]
    sheet = by_code["26121.01.01.02.00 поз.1"]
    assert sheet["qty"] == 4 and sheet["blank"] == "1690*428.1" and sheet["cert"] == "78414"
    assert [o["code"] for o in sheet["ops"]] == ["ЛР", "ВК(Кг)", "ОТК(ВК)", "С"]
    assert [o["seq"] for o in sheet["ops"]] == [1, 2, 3, 4]
    assert "Резку на лазере" in sheet["note"]
    # вторая страница тоже прочитана
    assert by_code["26121.01.01.02.00. поз.1"]["name"] == "Заглушки" and by_code["26121.01.01.02.00. поз.1"]["qty"] == 14
    # детали с ОТК(ВК) -> в цепочку кооперации
    assert [p["drawing"] for p in d.parts] == [f"26121.01.01.02.00 поз.{i}" for i in range(1, 6)]


def test_upload_pdf_through_ui(app, sent):
    k = User(username="kons", role=ROLE_DESIGN, full_name="Roman Kitajev")
    k.set_password("password123")
    db.session.add(k)
    db.session.commit()
    tech = login(app, "tech")
    r = tech.post("/import", data={"file": (io.BytesIO(PDF.read_bytes()), "26121-02 Tracebility List.pdf")},
                  content_type="multipart/form-data")
    assert r.status_code == 302, r.data.decode()
    preview = tech.get(r.headers["Location"]).data.decode()
    assert "Traceability List (PDF)" in preview and "VALMET" in preview and "Roman Kitajev" in preview
    assert f'<option value="{k.id}" selected>' in preview            # конструктор из PDF выбран сразу
    tech.post(r.headers["Location"] + "/confirm", data={"mode": "add", "designer_id": str(k.id)})
    p = Project.query.filter_by(number="26121/02").one()
    pr = Product.query.filter_by(project_id=p.id).one()
    assert pr.partner == "VALMET" and pr.name == "BUNDLE 248" and pr.designer.username == "kons"
    assert Component.query.filter_by(product_id=pr.id).count() == 22
    # детали ВК: 5 с ОТК(ВК) + рама (окраска ОК — выполняет подрядчик, 24.11.2026)
    assert sorted(x.drawing_no for x in p.parts) == ["26121.01.01.01.00"] + [f"26121.01.01.02.00 поз.{i}" for i in range(1, 6)]
    f = ProjectFile.query.one()
    assert f.stored_name.endswith(".pdf") and f.fmt == "trace"
    assert tech.get(f"/files/{f.id}/open").mimetype == "application/pdf"
    # лазерная резка разбирает материал из PDF
    from app.production import parse_material
    assert parse_material(Component.query.filter_by(code="26121.01.01.02.00 поз.1").one().material)[1:] == ("1.4307", 1.0)


def test_bad_pdf_rejected(app, sent):
    tech = login(app, "tech")
    r = tech.post("/import", data={"file": (io.BytesIO(b"not a pdf"), "x.pdf")},
                  content_type="multipart/form-data", follow_redirects=True)
    assert "не является PDF" in r.data.decode() and Project.query.count() == 0

REAL = Path(__file__).resolve().parents[2] / "files" / "26098-01"


@pytest.mark.skipif(not REAL.exists(), reason="образец 26098/01 не найден")
def test_real_26098_excel_and_pdf_read_alike():
    """Один проект из двух источников: 377 позиций; Excel — ПК/ПЗ по «Типу», 01900002 = ДСЦ; PDF — все страницы и
    главная сборка."""
    from app.pdf_import import parse_traceability_pdf
    from app.production_import import parse_production

    x = parse_production(open(REAL / "26098.01 маршрут по компонентам.xlsx", "rb")).to_dict()
    p = parse_traceability_pdf((REAL / "25098.01 Маршрут по компонентам.pdf").read_bytes()).to_dict()
    assert len(x["components"]) == len(p["components"]) == 377
    xo = [o["code"] for c in x["components"] for o in c["ops"]]
    # 144 покупных по «Типу» + 6 стандартных (фланцы, пробки: заготовки нет, маршрут с «Т») — как «ПК Т» в PDF
    assert xo.count("ПК") == 150 and xo.count("ПЗ") == 5 and xo.count("ДСЦ") == 7 and "01900002" not in xo
    by_nr = {c["nr"]: [o["code"] for o in c["ops"]] for c in x["components"]}
    assert by_nr["37"] == ["СБО", "СК", "С"] and by_nr["24"] == ["ПК", "Т"]  # «С СК С» у сборки -> «СБО СК С»
    first = next(c for c in p["components"] if c["nr"] == "1")
    assert first["code"] == "703842256" and [o["code"] for o in first["ops"]] == ["СБО", "СК", "С"]
    assert any(c["nr"] == "377" for c in p["components"])
