"""Файлы раскроя CypTube (.yxy, 03.12.2026): трубы с плавками и детали читаются из самого файла, без OCR."""
import io
import zipfile

from app.extensions import db
from app.heat_pdf import apply
from app.heat_tube import parse_yxy, plan
from app.models import ROLE_BLANK, Component, ComponentOperation, Product, Project
from tests.conftest import launch, login
from tests.test_laser import add_user

PORTIONS = """<?xml version="1.0" encoding="utf-8"?>
<Portions>
  <NestPart Handle="1002" Name="25097-01-11"><PackSegments><WorkSeq><Seg Handle="1004"/></WorkSeq></PackSegments></NestPart>
  <NestedTube Handle="1038" Name="25097-01 1.4462 33.4x3.38 H-560964"><PackSegments/></NestedTube>
  <NestPart Handle="1098" Name="25097-01-9"><PackSegments><WorkSeq><Seg Handle="1100"/></WorkSeq></PackSegments></NestPart>
  <NestedTube Handle="1135" Name="25097-01 1.4462 60.33x3.91 H-569126"><PackSegments/></NestedTube>
  <NestedTube Handle="1168" Name="25097-01 1.4462 60.33x3.91 H-277375"><PackSegments/></NestedTube>
</Portions>"""
SEGMENTS = """<?xml version="1.0" encoding="utf-8"?>
<Segments>
  <TubeSegment Handle="1004"><CrossSection SectionClass="Circle" ThickNess="3.38"/></TubeSegment>
  <TubeSegment Handle="1100"><CrossSection SectionClass="Circle" ThickNess="3.91"/></TubeSegment>
</Segments>"""


def make_yxy(portions=PORTIONS, segments=SEGMENTS) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("Portions/content.xml", portions)
        z.writestr("Segments/content.xml", segments)
    return buf.getvalue()


def _project():
    p = Project(number="25097/01")
    pr = Product(project=p, code="1", name="Frame")
    for nr, mat in (("11", "Round Pipe EN1.4462 33.4*3.38 EN10217-7"), ("9", "Round Pipe EN1.4462 60.33*3.91 EN10217-7"),
                    ("40", "Round Pipe EN1.4462 60.33*3.91 EN10217-7")):
        c = Component(nr=nr, code=f"C-{nr}", material=mat, blank="L=500", qty=1, row_order=int(nr))
        pr.components.append(c)
        c.ops.append(ComponentOperation(code="ТЛ", code_raw="ТЛ", seq=1, qty_plan=1))
    db.session.add(p)
    db.session.commit()
    launch(p)
    return p


def test_parse_yxy_tubes_parts_and_heats(tmp_path):
    f = tmp_path / "x.yxy"
    f.write_bytes(make_yxy())
    res = parse_yxy(str(f), "x.yxy")
    assert res["error"] == "" and res["heats"] == ["560964", "569126", "277375"]
    got = {p["nrs"][0]: (p["heat"], p["desc"]) for p in res["parts"]}
    assert got["11"] == ("560964", "1.4462 33.4x3.38")
    assert got["9"] == ("569126; 277375", "1.4462 60.33x3.91")  # две трубы одного размера — обе плавки
    assert all(p["length"] is None for p in res["parts"])


def test_parse_yxy_bad_file(tmp_path):
    f = tmp_path / "x.yxy"
    f.write_bytes(b"not a zip")
    assert "не удалось прочитать" in parse_yxy(str(f), "x.yxy")["error"]
    f.write_bytes(make_yxy(portions="<Portions/>"))
    assert "не найдено ни одной трубы" in parse_yxy(str(f), "x.yxy")["error"]


def test_tube_upload_yxy_preview_and_write(app, sent):
    p = _project()
    add_user("master", ROLE_BLANK)
    c = login(app, "master")
    r = c.post(f"/blanks/tube/project/{p.id}/heat-pdf", data={"file": (io.BytesIO(make_yxy()), "25097-01_X1.yxy")},
               content_type="multipart/form-data")
    html = r.data.decode()
    assert r.status_code == 200 and "560964" in html and "569126; 277375" in html
    out = plan(p, [parse_yxy_from_bytes(make_yxy())])
    assert {r["nr"]: r["ok"] for r in out["rows"]} == {"11": True, "9": True}, [(r["nr"], r["why"]) for r in out["rows"]]  # 40 в файле нет; длина не сверяется
    assert apply(out["rows"], None) == 2
    db.session.expire_all()
    assert {o.component.nr: o.record.heat_no for o in ComponentOperation.query.filter_by(code="ТЛ") if o.record} == {
        "11": "560964", "9": "569126; 277375"}


def parse_yxy_from_bytes(data):
    import tempfile

    with tempfile.NamedTemporaryFile(suffix=".yxy", delete=False) as t:
        t.write(data)
    return parse_yxy(t.name, "25097-01_X1.yxy")
