"""«Итоги по материалам»: разбор Excel, загрузка технологом, итоги по группам, кто что видит, сумма у мастера."""
import io

from openpyxl import Workbook

from app.extensions import db
from app.models import ROLE_BLANK, ROLE_LEAD, MaterialFile, MaterialLine, ProjectLaunch, User
from app.materials import amount, group_of, parse_materials
from tests.conftest import login
from tests.test_extra import make_project
from tests.test_laser import add_user


def materials_xlsx(project="26121/02", code="X") -> bytes:
    wb = Workbook()
    ws = wb.active
    for row in (["Aktsiaselts APL Production"], [], ["Итоги по материалам"], [], [f"Код: {code}"],
                ["Наименование: Frame"], [f"Проект: {project}   Партия: 1"], []):
        ws.append(row)
    ws.append(["Код", "Наименование", "Кол.мат.", "Ед.", "Кол.2", "Ед.2", "В произв.", "Атрибут"])
    for r in (["PLP*1.4301*10", "Plate EN1.4301 s10", 76.1548, "kg", 0.9519, "m2", 2788.21, ""],
              ["PLP*1.4404*6", "Plate EN1.4404 s6", 103.0046, "kg", 2.1459, "m2", 19160.81, ""],
              ["PR*1.4301*168.3*4", "Round Pipe 168.3*4", 1.536, "m", 0, None, 1.5, ""],
              ["B*4017*A2*M16*55", "Bolt M16x55", 42, "tk", 0, None, 118, ""],
              ["AAA*TEHNOLOGI*TK*2", "AAA vremennaja", 1, "tk", 0, None, 0, "Tee EN1.4404"],
              ["Всего", None, 0, None, 0, None, 0, None]):
        ws.append(r)
    ws.append([])
    ws.append(["Исполнитель", "Технолог"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_parse_and_groups():
    data = parse_materials(io.BytesIO(materials_xlsx()))
    assert data["header"]["Код"] == "X" and len(data["lines"]) == 5
    assert data["lines"][0]["qty2"] == 0.9519 and data["lines"][0]["unit2"] == "m2"
    assert [group_of(x["code"]) for x in data["lines"]] == ["Лист", "Лист", "Трубы и профиль", "Крепёж",
                                                            "Прочее / покупное"]
    assert amount(1186.7349) == "1 186,7" and amount(0.0345) == "0,035"


def test_upload_tab_and_summary_line(app, sent):
    p = make_project()
    tech = login(app, "tech")
    r = tech.post(f"/projects/{p.id}/materials", data={"file": (io.BytesIO(materials_xlsx()), "m.xlsx")},
                  content_type="multipart/form-data")
    assert r.status_code == 302
    assert MaterialFile.query.count() == 1 and MaterialLine.query.count() == 5
    page = tech.get(f"/projects/{p.id}").data.decode()
    assert ">Материалы" in page and ">Маршрут</a>" in page and 'data-tab="mat"' in page
    assert "179,2 кг" in page and "Лист" in page and "Bolt M16x55" in page   # 76,15 + 103,0 кг листа
    from app.models import ROLE_MARKETING

    add_user("mkt", ROLE_MARKETING)
    page = login(app, "mkt").get(f"/projects/{p.id}").data.decode()
    assert '<details class="box bfold" id="matb">' in page and "Лист 179,2 кг" in page and "Bolt M16x55" in page
    assert 'data-tab="mat"' not in page
    # руководителю производства — ни материалов, ни блока деталей ВК (решение владельца)
    add_user("lead", ROLE_LEAD)
    page = login(app, "lead").get(f"/projects/{p.id}").data.decode()
    assert 'id="matb"' not in page and 'id="vkb"' not in page and 'id="teamb"' in page
    # повторная загрузка того же изделия — действует последний файл, строки не складываются
    tech.post(f"/projects/{p.id}/materials", data={"file": (io.BytesIO(materials_xlsx()), "m2.xlsx")},
              content_type="multipart/form-data")
    assert "179,2 кг" in tech.get(f"/projects/{p.id}").data.decode()
    # другие отделы загрузить не могут
    assert login(app, "lead").post(f"/projects/{p.id}/materials").status_code == 403


def test_master_metal_in_production(app, sent):
    """«Металл в производстве» (мастер): лист / трубы / пруток запущенных проектов; остаток уменьшается по весу
    вырезанных позиций из этого материала (позиция ↔ материал — по «Наименованию мат.»)."""
    from app.models import Component, ComponentOperation

    p = make_project()
    # позиции из листа 1.4301 s10 (материал = наименование в «Итогах»): 2 одинаковые по весу, одна вырезана
    pr = p.products[0]
    for i, done in ((90, True), (91, False)):
        c = Component(nr=str(i), code=f"PL-{i}", name="Plate", qty=1, weight=10.0, row_order=i,
                      material="Plate EN1.4301 s10")
        c.ops.append(ComponentOperation(code="ЛР", code_raw="ЛР", seq=1, qty_plan=1))
        pr.components.append(c)
    db.session.commit()
    tech = login(app, "tech")
    tech.post(f"/projects/{p.id}/materials", data={"file": (io.BytesIO(materials_xlsx()), "m.xlsx")},
              content_type="multipart/form-data")
    master = add_user("master", ROLE_BLANK)
    page = login(app, "master").get("/blanks/metal").data.decode()
    assert "нет запущенных" in page                                             # проект ещё не запущен
    db.session.add(ProjectLaunch(project_id=p.id, launched_by=db.session.get(User, master.id)))
    db.session.commit()
    page = login(app, "master").get("/blanks/metal").data.decode()
    assert "179,2 кг" in page and "Bolt" not in page                            # только лист / трубы / пруток
    op = Component.query.filter_by(code="PL-90").one().ops[0]
    op.done_at = db.func.now()
    db.session.commit()
    page = login(app, "master").get("/blanks/metal").data.decode()
    # лист 1.4301 s10: 76,15 кг, половина веса позиций вырезана → осталось 38,1; всего листа 179,2 - 38,1 = 141,1
    assert "38,1 кг" in page and "141,1 кг" in page
    assert "Материалы запущенных проектов" not in login(app, "master").get("/blanks").data.decode()

def goods_xlsx() -> bytes:
    wb = Workbook()
    ws = wb.active
    for row in (["Aktsiaselts APL Production"], [], ["Товары"], []):
        ws.append(row)
    ws.append(["Код", "Наименование", "Ед.", "Код группы", "Тип", "Вес нетто"])
    for r in (["PLP*1.4301*10", "Plate EN1.4301 s10", "kg", "0105", "01 Tooraine ja materjalid", 1],
              ["S*1.4404*15", "Socket EN1.4404 G1/2", "tk", "2104", "01 Tooraine ja materjalid", 1],
              ["ANDR*INSULFRAX*25*160", "Insulation Insulfrax", "tk", "4902", "07 Postavka zakazchika", 0]):
        ws.append(r)
    ws.append(["Исполнитель", "Технолог"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_goods_catalog_import_and_grouping(app, sent):
    from app.models import ROLE_IT, GoodsItem

    from app.materials import import_goods, parse_goods

    add_user("it", ROLE_IT)
    it = login(app, "it")
    r = it.post("/admin/goods/import", data={"file": (io.BytesIO(goods_xlsx()), "goods.xlsx")},
                content_type="multipart/form-data", follow_redirects=True).data.decode()
    assert "новых — 3" in r and GoodsItem.query.count() == 3
    assert "Socket EN1.4404" in it.get("/admin/goods?q=socket").data.decode()
    # группа — по справочнику: муфта S* (2104) — фитинги, а не крепёж; тип 07 — поставка заказчика
    assert group_of("S*1.4404*15", GoodsItem.query.filter_by(code="S*1.4404*15").one()) == "Фланцы, фитинги"
    assert group_of("ANDR*INSULFRAX*25*160", GoodsItem.query.filter_by(code="ANDR*INSULFRAX*25*160").one()) == "Поставка заказчика"
    # повторная загрузка без одного товара — он помечается неактивным, не удаляется
    st = import_goods(parse_goods(io.BytesIO(goods_xlsx()))[:2])
    assert st["deactivated"] == 1 and GoodsItem.query.count() == 3
    assert login(app, "tech").get("/admin/goods").status_code == 403
