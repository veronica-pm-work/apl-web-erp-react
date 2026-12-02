"""«Лазер: детали (DXF)» (отдельный модуль lparts): DXF деталей — загрузка, расчёт (длина реза, пробивки, габарит), картинка, ZIP для станка."""
import io
import zipfile

import ezdxf

from app.dxf_view import analyze, folder_name
from app.extensions import db
from app.models import ROLE_WELD, Component, ComponentDxf, DxfDownload
from tests.conftest import login
from tests.test_laser import add_user, add_worker, make_project


def dxf_bytes(w=300, h=200, hole=20, outline=True, label=None):
    doc = ezdxf.new()
    msp = doc.modelspace()
    layer = {"layer": "Outline"} if outline else {}
    msp.add_lwpolyline([(0, 0), (w, 0), (w, h), (0, h)], close=True, dxfattribs=layer)
    if hole:
        msp.add_circle((w / 2, h / 2), hole / 2, dxfattribs=layer)
    # отдельные отрезки, сцепленные концами, — один контур (одна пробивка)
    msp.add_line((10, 10), (40, 10), dxfattribs=layer)
    msp.add_line((40, 10), (40, 30), dxfattribs=layer)
    msp.add_line((40, 30), (10, 10), dxfattribs=layer)
    if label:
        msp.add_mtext(label, dxfattribs={"layer": "Marking"})
    buf = io.StringIO()
    doc.write(buf)
    return buf.getvalue().encode()


def test_analyze(tmp_path):
    p = tmp_path / "a.dxf"
    p.write_bytes(dxf_bytes())
    r = analyze(str(p))
    assert r["error"] == "" and r["pierces"] == 3 and r["bbox_w"] == 300 and r["bbox_h"] == 200
    tri = 30 + 20 + (30 ** 2 + 20 ** 2) ** 0.5
    assert abs(r["cut_len"] - (1000 + 3.14159265 * 20 + tri)) < 0.5
    assert r["svg"].startswith("<svg") and "currentColor" in r["svg"]
    bad = tmp_path / "b.dxf"
    bad.write_bytes(b"not a dxf")
    assert analyze(str(bad))["error"]


def test_upload_view_zip(app, sent):
    p = make_project()
    add_user("master", "blank")
    add_user("welder", ROLE_WELD)
    me = login(app, "master")
    files = [(io.BytesIO(dxf_bytes()), "pos50_26108.01.01.19.21.dxf"),                    # по имени (DXF ANDRITZ)
             (io.BytesIO(dxf_bytes(label="26108/01 \\Ppos=pos.4,  \\Ppcs= 1")), "plate.dxf"),  # по надписи
             (io.BytesIO(dxf_bytes()), "чужой.dxf")]                                            # не нашлась
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w") as z:
        z.writestr("sub/26108.01.01.00.18.dxf", dxf_bytes(w=1400, h=1400, hole=1140))      # по № чертежа, из ZIP
    zbuf.seek(0)
    files.append((zbuf, "pack.zip"))
    resp = me.post(f"/laser/project/{p.id}/dxf", data={"file": files}, content_type="multipart/form-data",
                   follow_redirects=True)
    html = resp.data.decode()
    assert "DXF загружено 3" in html and "чужой.dxf" in html
    assert ComponentDxf.query.count() == 3
    c50 = Component.query.filter_by(nr="50").one()
    assert c50.dxf.pierces == 3 and c50.dxf.bbox_w == 300
    page = me.get(f"/laser/parts?project={p.id}").data.decode()
    assert 'class="dxf-svg"' in page and "1.15 м" in page and "⬇ DXF для станка" in page
    # ведомость «Лазерная резка» не изменилась — там нет DXF
    assert "dxf-svg" not in me.get(f"/laser?project={p.id}").data.decode()
    # один файл
    one = me.get(f"/laser/dxf/{c50.id}")
    assert one.status_code == 200 and b"SECTION" in one.data
    # ZIP: ничего не отмечено → все невырезанные; папки по толщине и марке
    z = me.post(f"/laser/project/{p.id}/dxf.zip", data={"scope": "open"})
    assert z.status_code == 200 and z.mimetype == "application/zip"
    names = zipfile.ZipFile(io.BytesIO(z.data)).namelist()
    assert len(names) == 3
    assert "26108-01 S5 1,4301/pos50_26108.01.01.19.21.dxf" in names
    assert any(n.startswith("26108-01 S3 1,4301 EN10028-7/") for n in names)
    assert DxfDownload.query.one().count == 3
    # отмеченная галочкой — только она
    op50 = [o for o in c50.ops if o.code == "ЛР"][0]
    z1 = me.post(f"/laser/project/{p.id}/dxf.zip", data={"scope": "open", "op": [str(op50.id)]})
    assert zipfile.ZipFile(io.BytesIO(z1.data)).namelist() == ["26108-01 S5 1,4301/pos50_26108.01.01.19.21.dxf"]
    # повторная загрузка заменяет файл позиции, не дублирует
    me.post(f"/laser/project/{p.id}/dxf", data={"file": [(io.BytesIO(dxf_bytes(w=100, h=50, hole=0)),
                                                         "pos50_26108.01.01.19.21.dxf")]},
            content_type="multipart/form-data")
    db.session.expire_all()
    assert ComponentDxf.query.count() == 3 and c50.dxf.bbox_w == 100


def test_dxf_rights(app, sent):
    p = make_project()
    add_user("welder", ROLE_WELD)
    add_worker("laser", "laser")
    w = login(app, "welder")
    assert w.post(f"/laser/project/{p.id}/dxf", data={}).status_code == 403
    assert w.post(f"/laser/project/{p.id}/dxf.zip", data={"scope": "all"}).status_code == 403
    op = login(app, "laser")  # оператор лазера: только своя ведомость, модуль DXF ему не открыт (простая закладка)
    assert op.get(f"/laser/parts?project={p.id}").status_code == 403
    assert "Лазер: детали" not in op.get("/laser").data.decode()
    t = login(app, "tech")  # технолог — модуль открыт по умолчанию, загружает
    r = t.post(f"/laser/project/{p.id}/dxf", data={"file": [(io.BytesIO(dxf_bytes()), "pos50_x.dxf")]},
               content_type="multipart/form-data", follow_redirects=True)
    assert "DXF загружено 1" in r.data.decode() and "Лазер: детали" in r.data.decode()


def test_folder_name():
    from types import SimpleNamespace

    proj = SimpleNamespace(number="26120/01")
    row = {"thick": 5.0, "grade": "1.4301", "standard": "Plate S5 EN10088-2"}
    assert folder_name(proj, row) == "26120-01 S5 1,4301 EN10088-2"
    assert folder_name(proj, {"thick": 2.5, "grade": "S355", "standard": ""}) == "26120-01 S2,5 S355"
