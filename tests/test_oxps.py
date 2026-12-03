"""Отчёты плазмы MGM-PLASMA (.oxps, 03.12.2026): плавка из «Лист-ИД/ИД/сертификат», деталь без Nr ком. — по материалу,
толщине и размерам (предложение подтверждает человек)."""
import io
import re
import zipfile

from app.extensions import db
from app.heat_pdf import apply, parse_oxps, plan
from app.models import ROLE_BLANK, Component, ComponentOperation, Product, Project
from tests.conftest import launch, login
from tests.test_laser import add_user

TEXTS = ["APL\\25105-1.1-4-4307  4x2000x7100mm  426.199kg  17.12.2025 17:15:25  A0403654", "Лист-ИД/ИД/сертификат:",
         "/ 0 / A0403654", "№ черт. / Файл (Директ)XYШтукПлощМассаРас.маc", "1.", "25105-1.1-4", "7053,6", "1980", "1", "13,573"]


def make_oxps(texts=TEXTS) -> bytes:
    page = "<FixedPage>" + "".join(f'<Glyphs UnicodeString="{t.replace("&", "&amp;")}"/>' for t in texts) + "</FixedPage>"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("Documents/1/Pages/1.fpage", page)
    return buf.getvalue()


def _project():
    p = Project(number="25105/1.1")
    pr = Product(project=p, code="1", name="Plate")
    for nr, mat, blank in (("5", "Plate EN1.4307 s4", "7053.6*1980"), ("6", "Plate EN1.4307 s4", "300*200")):
        c = Component(nr=nr, code=f"C-{nr}", material=mat, blank=blank, qty=1, row_order=int(nr))
        pr.components.append(c)
        c.ops.append(ComponentOperation(code="ПЛА", code_raw="ПЛА", seq=1, qty_plan=1))
    db.session.add(p)
    db.session.commit()
    launch(p)
    return p


def test_parse_oxps(tmp_path):
    f = tmp_path / "r.oxps"
    f.write_bytes(make_oxps())
    res = parse_oxps(str(f), "25105-1.1-4-4307.oxps")
    assert res["error"] == "" and res["proj"] == "25105/1.1" and res["thick"] == 4.0 and res["grade"] == "1.4307"
    assert res["heat"] == "A0403654"
    assert res["parts"][0]["dims"] == (7053.6, 1980.0) and res["parts"][0]["nrs"] == ["?"]
    f.write_bytes(b"not a zip")
    assert "не удалось прочитать" in parse_oxps(str(f), "x.oxps")["error"]


def test_plasma_upload_oxps_suggests_by_size_and_writes(app, sent, tmp_path):
    p = _project()
    add_user("master", ROLE_BLANK)
    c = login(app, "master")
    assert "Плавки из файлов" in c.get(f"/blanks/plasma?project={p.id}").data.decode()
    assert "Плавки из файлов" not in c.get(f"/blanks/saw?project={p.id}").data.decode()
    r = c.post(f"/blanks/plasma/project/{p.id}/heat-files", data={"file": (io.BytesIO(make_oxps()), "25105-1.1-4-4307.oxps")},
               content_type="multipart/form-data")
    html = r.data.decode()
    assert r.status_code == 200 and "A0403654" in html and "подходит Nr ком. 5" in html, re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))[-1500:]
    f = tmp_path / "r.oxps"
    f.write_bytes(make_oxps())
    out = plan(p, [parse_oxps(str(f), "r.oxps")], station="plasma")
    sug = [r for r in out["rows"] if r.get("suggest")]
    assert len(sug) == 1 and sug[0]["found_nr"] == "5" and not sug[0]["ok"]
    assert apply(out["rows"], None, confirmed=[f"{sug[0]['op_id']}|A0403654"]) == 1
    db.session.expire_all()
    assert {o.component.nr: o.record.heat_no for o in ComponentOperation.query.filter_by(code="ПЛА") if o.record} == {"5": "A0403654"}
