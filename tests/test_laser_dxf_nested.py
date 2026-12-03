"""DXF раскроя с несколькими деталями (03.12.2026): разрезание по надписям «pos. N, K pc.», загрузка технологом, карточка детали."""
import io

import ezdxf

from app.dxf_view import match_component, split_nested
from app.extensions import db
from app.models import ROLE_BLANK, Component, ComponentOperation, Operation, Product, Project
from tests.conftest import launch, login


def nested_dxf() -> bytes:
    """Лист S10 с двумя деталями: pos. 129 — прямоугольник с отверстием, pos. 9 — прямоугольник; рядом размеры на слое 0."""
    d = ezdxf.new("R2010")
    d.layers.add("Outline")
    d.layers.add("Marking")
    m = d.modelspace()

    def rect(x0, y0, x1, y1):
        for a, b in (((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))):
            m.add_line(a, b, dxfattribs={"layer": "Outline"})

    rect(0, 0, 200, 100)
    m.add_circle((100, 50), 10, dxfattribs={"layer": "Outline"})
    m.add_mtext("25075/01\\Ppos. 129,\\P1 pc.", dxfattribs={"layer": "Marking", "insert": (20, 80)})
    rect(500, 0, 560, 60)
    m.add_mtext("25075/01\\Ppos. 9,\\P2 pc.", dxfattribs={"layer": "Marking", "insert": (510, 40)})
    m.add_mtext("Plate S10 S235JR", dxfattribs={"layer": "Marking", "insert": (0, 150)})
    buf = io.StringIO()
    d.write(buf)
    return buf.getvalue().encode()


def make():
    op = Operation(code="ЛР", code_raw="ЛР", name_ru="Лазерная резка", dept_confirmed=True)
    op.set_depts([ROLE_BLANK])
    db.session.add(op)
    p = Project(number="25075/01")
    pr = Product(project=p, code="1", name="T")
    for nr in ("129", "9"):
        c = Component(nr=nr, code=f"7037{nr}", material="Plate S235JR s10", blank="200*100", qty=1, row_order=int(nr))
        pr.components.append(c)
        c.ops.append(ComponentOperation(code="ЛР", code_raw="ЛР", seq=1, qty_plan=1))
    db.session.add(p)
    db.session.commit()
    return p


def test_split_nested(tmp_path):
    f = tmp_path / "n.dxf"
    f.write_bytes(nested_dxf())
    parts = {p["pos"]: p for p in split_nested(str(f))}
    assert set(parts) == {"129", "9"} and parts["9"]["qty"] == 2
    g = tmp_path / "one.dxf"
    g.write_bytes(parts["129"]["data"])
    from app.dxf_view import analyze

    a = analyze(str(g))
    assert (a["bbox_w"], a["bbox_h"], a["pierces"]) == (200.0, 100.0, 2) and not a["error"]


def test_technologist_uploads_nested_dxf_and_card(app):
    p = make()
    launch(p)
    t = login(app, "tech")
    r = t.post(f"/projects/{p.id}/dxf", content_type="multipart/form-data",
               data={"file": [(io.BytesIO(nested_dxf()), "25075-01 S10 S235JR EN10025-2.dxf")]})
    assert r.status_code == 302
    c129 = Component.query.filter_by(nr="129").one()
    c9 = Component.query.filter_by(nr="9").one()
    assert c129.dxf and c129.dxf.bbox_w == 200 and c9.dxf and c9.dxf.bbox_w == 60
    assert c129.dxf.filename.startswith("pos129_")
    card = t.get(f"/part/{c129.id}").data.decode()
    assert "Контур DXF" in card and "<svg" in card and "Заменить DXF" in card
    z = t.get(f"/projects/{p.id}/dxf.zip")
    assert z.status_code == 200 and z.data[:2] == b"PK"
    # прямо в карточку: раскрой с несколькими деталями — берётся деталь с её Nr
    r = t.post(f"/part/{c9.id}/dxf", content_type="multipart/form-data",
               data={"file": (io.BytesIO(nested_dxf()), "x.dxf")})
    assert r.status_code == 302 and Component.query.filter_by(nr="9").one().dxf.filename.startswith("pos9_")


def test_match_p_suffix(app):
    p = make()
    from app.production import _laser_rows

    assert match_component("25075-01P129.dxf", "", _laser_rows(p))["comp"].nr == "129"
