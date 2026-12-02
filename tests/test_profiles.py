"""«▦ Материал» трубного лазера и пилы: правило зажима Ø220 (app/profiles.py)."""
from app.extensions import db
from app.models import Component, ComponentOperation, Product, Project
from app.profiles import classify
from tests.conftest import launch, login
from tests.test_laser import add_worker


def test_classify_chuck_rule():
    st = lambda m: classify(m)["station"]  # noqa: E731
    assert st("Round Pipe EN1.4301 (AISI 304) 219.1*4 EN10217-7") == "tube"
    assert st("Round Pipe EN1.4301 (AISI 304) 273*4 EN10217-7") == "saw"        # больше Ø220
    assert st("Round Pipe EN1.4404 (AISI 316L) 15*1.5 EN10217-7") == "saw"      # меньше Ø20
    assert st("Square pipe EN1.4307 (AISI 304L) 60*60*4 EN10088-2") == "tube"
    assert st("Square pipe EN1.4307 200*200*6") == "saw"                        # диагональ 283
    assert st("Angle bar EN1.4301 (AISI 304) 50*50*6") == "tube"                # уголок, не пруток
    assert st("Beam UPA (UAP)120 EN1.4307(AISI304L)") == "tube"
    assert st("Beam IPE200 S235JR") == "saw"                                    # 200×100 -> Ø224
    for bar in ("Round bar EN1.4301 (AISI 304) d80 EN10088-3", "Flat bar EN1.4307 (AISI 304L) 6*120",
                "Square bar EN1.4404 (AISI 316L) 50*50", "Stud bolt M10 A2 DIN975 (DIN976)"):
        assert st(bar) == "saw"
    assert classify("Plate EN1.4301 (AISI 304) s3") is None


def _project():
    p = Project(number="26200/01")
    pr = Product(project=p, code="1", name="Frame", partner="X")
    data = [("1", "Round Pipe EN1.4301 (AISI 304) 48.3*2 EN10217-7", "ТЛ"),
            ("2", "Round Pipe EN1.4301 (AISI 304) 273*4 EN10217-7", "ТЛ"),      # по маршруту ТЛ, но не входит
            ("3", "Round bar EN1.4301 (AISI 304) d20 EN10088-3", "П"),
            ("4", "Square pipe EN1.4307 (AISI 304L) 60*60*4 EN10088-2", "П"),    # по маршруту П, но входит
            ("5", "Plate EN1.4301 (AISI 304) s3", "ТЛ")]
    for nr, mat, code in data:
        c = Component(nr=nr, code=f"D{nr}", material=mat, blank="L=500", qty=1, row_order=int(nr))
        c.ops.append(ComponentOperation(code=code, code_raw=code, seq=1, qty_plan=1))
        pr.components.append(c)
    db.session.add(p)
    db.session.commit()
    launch(p)
    return p


def test_tube_and_saw_material_lists(app, sent):
    p = _project()
    add_worker("tube", "tube")
    add_worker("saw", "saw")
    tube = login(app, "tube")
    page = tube.get(f"/blanks/tube?project={p.id}").data.decode()
    assert "▦ Материал" in page and page.index("готово") < page.index("▦ Материал")  # кнопка после «готово»
    page = tube.get(f"/blanks/tube?project={p.id}&view=mat").data.decode()
    assert "Трубы и профиль в проекте" in page and "← Ведомость" in page
    assert "48.3*2" in page and "60*60*4" in page and "по маршруту П" in page
    assert "273*4" not in page and "d20" not in page and "Plate" not in page
    page = login(app, "saw").get(f"/blanks/saw?project={p.id}&view=mat").data.decode()
    assert "Прутки и профиль в проекте" in page and "d20" in page and "273*4" in page
    assert "не входит в Ø220" in page and "по маршруту ТЛ" in page and "60*60*4" not in page
