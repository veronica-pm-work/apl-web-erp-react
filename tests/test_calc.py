"""«Калькулятор технолога» (27.11.2026): формулы — по числовым примерам книги С. Гаврилова; права — только лично."""
import math

import pytest

from app.calc import cone, pipe_branch, pipe_cut, rect_round
from app.extensions import db
from app.models import ROLE_TECH, UserExtra, UserModule
from tests.conftest import login
from tests.test_laser import add_user


def val(res, label):
    return float(next(v for lab, v, _ in res["rows"] if lab.startswith(label)))


def test_cone_book_example():  # «Расчёты конструктору», с. 206: Don 1000, Dvn 500, H 700, 2 сегмента
    r = cone(1000, 500, 700, 0, 2)
    assert abs(val(r, "Большой радиус") - 1486.607) < 0.01 and abs(val(r, "Малый радиус") - 743.303) < 0.01
    assert abs(val(r, "Полный угол") - 121.0811) < 1e-3 and abs(val(r, "Угол сегмента") - 60.5406) < 1e-3


def test_pipe_cut_book_example():  # с. 192: D 1000, 30°: Ut 60° → X 523,5988, Y 144,3376
    curve = pipe_cut(1000, 30, 0, 0, n=72)["cut"][0][2:][::-1]
    assert abs(curve[12][0] - 523.5988) < 1e-3 and abs(curve[12][1] - 144.3376) < 1e-3
    assert abs(curve[24][1] - 433.0127) < 1e-3


def test_rect_round_and_branch_geometry():
    poly = rect_round(600, 400, 300, 400, 0, 8)["cut"][0]
    assert [round(math.dist(poly[i], poly[i + 1]), 3) for i in range(5)] == [200, 600, 400, 600, 200]
    r90 = pipe_branch(219.1, 114.3, 90, 150, 0)
    assert abs(val(r90, "Отверстие в основной: вдоль") - 114.3) < 0.01
    r45 = pipe_branch(219.1, 114.3, 45, 150, 0)
    assert abs(val(r45, "Отверстие в основной: вдоль") - 114.3 / math.sin(math.radians(45))) < 0.01


def test_calc_visible_only_personally(app):
    u = add_user("tech2", ROLE_TECH)
    c = login(app, "tech2")
    assert c.get("/calc").status_code == 403  # отделу не дан
    assert "Калькулятор технолога" not in c.get("/").data.decode()
    db.session.add(UserExtra(user_id=u.id))  # IT: «Индивидуальные» — отдел + отмеченные лично
    db.session.add(UserModule(user_id=u.id, module="calc"))
    db.session.commit()
    page = c.get("/calc/cone?D1=1000&D2=500&H=700&s=0&n=2").data.decode()
    assert "1486.607" in page and "calc-svg" in page
    assert c.get("/calc/pipe_cut?D=abc").status_code == 200  # ошибка ввода — сообщение, не падение
    d = c.get("/calc/rect_round.dxf?A=600&B=400&D=300&H=400&s=0&n=8")
    assert d.status_code == 200 and b"LWPOLYLINE" in d.data


def test_cone_ecc_matches_cone_and_dxf_check(app):
    from app.calc import cone_ecc

    r0 = cone_ecc(1000, 500, 700, 0, 0, 0, 0, 1, 0)
    assert r0["rows"][0][1] == r0["rows"][1][1] == "743.30"  # Tx = 0 — как «Усечённый конус»
    r = cone_ecc(1000, 500, 700, 200, 50, 50, 0, 2, 0)
    assert len(r["cut"]) == 4  # 2 сегмента + 2 пояска
    import io

    from tests.test_laser_dxf import dxf_bytes

    u = add_user("tech3", ROLE_TECH)
    db.session.add(UserExtra(user_id=u.id))
    db.session.add(UserModule(user_id=u.id, module="calc"))
    db.session.commit()
    c = login(app, "tech3")
    page = c.post("/calc/dxf", data={"file": [(io.BytesIO(dxf_bytes(300, 200, 20)), "pos50_plate_4шт.dxf")]},
                  content_type="multipart/form-data").data.decode()
    assert "dxf-svg" in page and "300.0 × 200.0" in page and 'value="4"' in page and 'data-area="593' in page
    assert "Цена 1 шт" not in page and "<option value=\"50\">50</option>" in page  # проверка — без цены; толщины
    pr = c.post("/calc/price", data={"file": [(io.BytesIO(dxf_bytes(300, 200, 20)), "pos50_plate_4шт.dxf")]},
                content_type="multipart/form-data").data.decode()
    assert "Цена 1 шт" in pr and "Excel для заказчика" in pr
    token = pr.split("/calc/price/")[1].split(".xlsx")[0]
    form = {"pm": "Плазма", "pmat": "S235", "s": "8", "dens": "7.85", "pkg": "1.2", "prate": "60", "pv": "3000",
            "ppt": "0.3", "pw": "25", "psc": "0.2", "pex": "0", "pmu": "15", "pmin": "5", "pvat": "24", "q0": "4"}
    x = c.post(f"/calc/price/{token}.xlsx", data=form)
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(x.data))
    ws = wb["Предложение"]
    assert ws["E8"].value == 4 and ws["F8"].value == 6.68 and ws["G8"].value == "=E8*F8" and len(wb.sheetnames) == 1
    x2 = c.post(f"/calc/price/{token}.xlsx", data={**form, "internal": "1"})
    assert len(load_workbook(io.BytesIO(x2.data)).sheetnames) == 2
    # способ CypNest: 3,729 кг · (1,25·1,2 − 0,25·0,2) = 5,407 €; рез 3 × 0,10 + 1,1489 м × 1,00 = 1,449; × 1,15 = 7,885
    x3 = c.post(f"/calc/price/{token}.xlsx", data={**form, "method": "cyp", "pcp": "0.10", "pcm": "1.00"})
    assert load_workbook(io.BytesIO(x3.data))["Предложение"]["F8"].value == 7.89


def test_shape_catalog(app):
    from app.models import ShapeCatalog

    u = add_user("tech4", ROLE_TECH)
    db.session.add(UserExtra(user_id=u.id))
    db.session.add(UserModule(user_id=u.id, module="calc"))
    db.session.commit()
    c = login(app, "tech4")
    page = c.get("/calc/catalog").data.decode()
    assert ShapeCatalog.query.count() == 181 and "Переход прямоугольник → круг" in page and "✓ Усечённый конус" in page
    it = ShapeCatalog.query.filter_by(lib="AirSel", code="BFU90").one()
    c.post(f"/calc/catalog/{it.id}", data={"need": "1", "note": "для вентиляции 26120"})
    db.session.expire_all()
    assert it.need and it.note == "для вентиляции 26120"
    assert "BFU90" in c.get("/calc/catalog?f=need").data.decode()
    assert c.get("/calc/catalog?lib=DomeSel").data.decode().count('<tr id="s') == 6


def test_nesting_sheets_and_bars(app):
    import io

    pytest.importorskip("ironnest")

    from app.nesting import linear, parse_lines
    from tests.test_laser_dxf import dxf_bytes

    L = linear(parse_lines("1102 4 поз.85\n475x10\n2500;3\n6100 1"), 6000, 3, 10)
    assert L["n_bars"] == 3 and len(L["too_long"]) == 1
    assert sum(len(b["cuts"]) for b in L["bars"]) == 17
    u = add_user("tech5", ROLE_TECH)
    db.session.add(UserExtra(user_id=u.id))
    db.session.add(UserModule(user_id=u.id, module="calc"))
    db.session.commit()
    c = login(app, "tech5")
    page = c.post("/calc/nest?m=sheet", data={"size": "3000 × 1500", "gap": "10", "rot": "4", "file": [
        (io.BytesIO(dxf_bytes(300, 200, 20)), "pos50_20шт.dxf"), (io.BytesIO(dxf_bytes(1400, 1400, 1140)), "flange_x2.dxf")]},
        content_type="multipart/form-data").data.decode()
    assert "nest-svg" in page and "лист(ов) 3000 × 1500" in page and "не поместилось" not in page
    token = page.split("/calc/nest/")[1].split(".dxf")[0]
    assert b"LWPOLYLINE" in c.get(f"/calc/nest/{token}.dxf").data
    bar = c.post("/calc/nest?m=bar", data={"stock": "6000", "kerf": "3", "trim": "0", "lines": "1102 4\n475x10"}).data.decode()
    assert "хлыст(ов) × 6000" in bar and "nest-bar" in bar
