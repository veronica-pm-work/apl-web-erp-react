"""NDT: одинаковый модуль у инспектора по сварке и конструктора; загрузка Excel к части проекта; сверка с маршрутом."""
import io
from pathlib import Path

from openpyxl import Workbook

from app.extensions import db
from app.models import ROLE_DESIGN, ROLE_SVAR, Component, ComponentOperation, NdtFile, Product, Project
from tests.conftest import login
from tests.test_laser import add_user

REAL = Path(__file__).resolve().parents[2] / "files" / "26098-01" / "26098.01 NDT.xlsx"


def ndt_xlsx(order="26098.01"):
    wb = Workbook()
    ws = wb.active
    ws.append(["", "", f"Order No: {order}", "", "Serial No.:", "Joint coeff.: 0,85", "", "", "QSP 07.04.F2"])
    ws.append(["", "", "Client:", "ANDRITZ"])
    ws.append([])
    ws.append(["Weld No.", "Drawing No.", "Description", "", "", "", "VT-100%", "", "REMARKS"])
    ws.append(["", "", "", "", "", "", "PT/MT", "RT/UT"])
    ws.append([1, "ASM-1", "Flange and tube", "", "", "", 1, "-"])
    ws.append([2, "ASM-2", "Plate and tube", "", "", "", 1, 1])
    ws.append([3, "NOPE-9", "Unknown", "", "", "", "-", "-"])
    ws.append([4])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def make_project():
    p = Project(number="26098/01")
    pr = Product(project=p, code="X", name="Burner")
    for nr, code, ops in (("1", "ASM-1", ["СБО", "СК", "ДСЦ"]), ("2", "ASM-2", ["СБО", "СК"])):
        c = Component(nr=nr, code=code, name="Assembly", qty=1, row_order=int(nr))
        pr.components.append(c)
        for i, o in enumerate(ops, 1):
            c.ops.append(ComponentOperation(code=o, code_raw=o, seq=i, qty_plan=1))
    db.session.add(p)
    db.session.commit()
    return p


def test_ndt_upload_and_check(app, sent):
    p = make_project()
    add_user("svar", ROLE_SVAR)
    kon_user = add_user("kon", ROLE_DESIGN)
    add_user("kon2", ROLE_DESIGN)
    svar, kon = login(app, "svar"), login(app, "kon")
    # конструктор видит только изделия, где он конструктор (24.11.2026)
    assert "26098/01" not in kon.get("/ndt").data.decode() and kon.get(f"/ndt/{p.id}").status_code == 403
    from app.models import ProductDesigner

    p.products[0].designer_link = ProductDesigner(user=kon_user)
    db.session.commit()
    assert "26098/01" not in login(app, "kon2").get("/ndt").data.decode()
    page = svar.get("/ndt").data.decode()
    assert "26098/01" in page and "Загрузить NDT" in page and "NDT — контроль швов" in page
    svar.post(f"/ndt/{p.id}/upload", data={"file": (ndt_xlsx(), "ndt.xlsx")}, content_type="multipart/form-data")
    nf = NdtFile.query.one()
    assert nf.order_no == "26098.01" and len(nf.welds) == 3 and nf.uploaded_by.username == "svar"
    # конструктор видит то же самое и тоже может загрузить
    page = kon.get(f"/ndt/{p.id}").data.decode()
    assert "PT/MT ✓" in page              # ASM-1: PT -> ДСЦ в маршруте
    assert "PT/MT: нужна ДСЦ / МПД" in page and "RT/UT: нужна ГАМ / УЗК" in page   # ASM-2: работ контроля нет
    assert "нет в составе" in page        # NOPE-9
    assert "нет контроля в маршруте: 2" in kon.get("/ndt").data.decode()
    kon.post(f"/ndt/{p.id}/upload", data={"file": (ndt_xlsx("26099.01"), "ndt2.xlsx")},
             content_type="multipart/form-data", follow_redirects=True)
    assert NdtFile.query.count() == 2 and '<b>Прежние загрузки</b><span class="mu">1</span>' in kon.get(f"/ndt/{p.id}").data.decode()
    # остальные модуль не видят
    assert login(app, "tech").get("/ndt").status_code == 403
    assert login(app, "tech").post(f"/ndt/{p.id}/upload").status_code == 403
    # удаление проекта удаляет и NDT
    login(app, "tech").post(f"/projects/{p.id}/delete")
    assert NdtFile.query.count() == 0


def test_real_ndt_file():
    import pytest

    if not REAL.exists():
        pytest.skip("образец NDT не найден")
    from app.ndt import parse_ndt

    d = parse_ndt(open(REAL, "rb"))
    assert d["order_no"] == "26098.01" and len(d["welds"]) == 9 and d["welds"][0]["drawing"] == "703865042"
    assert d["meta"]["Серийный №"] == "" and d["meta"]["Клиент"] == "ANDRITZ"


def test_ndt_note_on_project_page(app, sent):
    """Главное из NDT (коэффициент шва, стандарты, уровень качества) видно на странице проекта как комментарий."""
    import json

    from app.models import NdtFile, Project, User

    p = Project(number="26300/01")
    db.session.add(p)
    db.session.add(NdtFile(project=p, original_name="n.xlsx", stored_name="x.xlsx", order_no="26300.01",
                           uploaded_by=User.query.filter_by(username="tech").one(),
                           meta=json.dumps({"Коэфф. сварного шва": "0,85", "Стандарты": "EN 13445"}, ensure_ascii=False)))
    db.session.commit()
    page = login(app, "tech").get(f"/projects/{p.id}").data.decode()
    assert 'class="box ndt-note"' in page and "0,85" in page and "EN 13445" in page


def test_ndt_not_needed(app, sent):
    """«NDT не нужен»: проект уходит из «Ждут NDT»; «NDT нужен» возвращает; загрузка NDT снимает отметку."""
    from app.models import ROLE_SVAR, NdtSkip, Product, Project

    add_user("svar1", ROLE_SVAR)
    p = Project(number="26700/01")
    p.products.append(Product(code="X", name="Frame"))
    db.session.add(p)
    db.session.commit()
    c = login(app, "svar1")
    assert "Ждут NDT (1)" in c.get("/ndt").data.decode()
    c.post(f"/ndt/{p.id}/skip")
    page = c.get("/ndt").data.decode()
    assert db.session.get(NdtSkip, p.id) is not None and "Ждут NDT (0)" in page and "NDT не нужен</span>" in page
    c.post(f"/ndt/{p.id}/skip", data={"undo": "1"})
    assert db.session.get(NdtSkip, p.id) is None and "Ждут NDT (1)" in c.get("/ndt").data.decode()
