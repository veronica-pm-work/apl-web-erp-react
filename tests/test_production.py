"""Загрузка проекта в базу из любого из трёх файлов: изделие, позиции, операции, исходный файл."""
import io
from pathlib import Path

import pytest

from app.extensions import db
from app.models import Component, ComponentOperation, Part, Product, Project, ProjectFile
from app.production_import import parse_production
from tests.conftest import login
from tests.test_route_import import ROUTE, route_xlsx

FILES = Path(__file__).resolve().parents[2] / "files"
ROUTE_FILE = FILES / "Маршрут по операциям 3 (1).xlsx"
COMP_FILE = FILES / "Маршрут по компонентам.xlsx"
CTRL_FILE = FILES / "Контроль производства 2.xlsx"
need = pytest.mark.skipif(not (ROUTE_FILE.exists() and COMP_FILE.exists() and CTRL_FILE.exists()),
                          reason="образцы в ../files не найдены")


def upload(client, path_or_buf, name="f.xlsx"):
    data = path_or_buf.read_bytes() if isinstance(path_or_buf, Path) else path_or_buf.getvalue()
    r = client.post("/import", data={"file": (io.BytesIO(data), name)}, content_type="multipart/form-data")
    assert r.status_code == 302, r.data.decode()
    assert client.get(r.headers["Location"]).status_code == 200
    return client.post(r.headers["Location"] + "/confirm", data={"mode": "add"})


@need
def test_three_formats_are_recognised():
    comp = parse_production(io.BytesIO(COMP_FILE.read_bytes()))
    assert comp.fmt == "components" and comp.project_hint == "26108/01" and comp.technologist == "Veronica Baranova"
    assert len(comp.components) == 90                     # строка самого изделия (уровень 0) не позиция
    p4 = next(c for c in comp.components if c["nr"] == "4")
    assert [(o["seq"], o["code"]) for o in p4["ops"]] == [(1, "ЛР"), (2, "Ф"), (3, "В"), (4, "С")]
    assert p4["weight"] == 163.1 and p4["blank"] == "3760.4*1990" and p4["level"] == 4

    ctrl = parse_production(io.BytesIO(CTRL_FILE.read_bytes()))
    assert ctrl.fmt == "control" and ctrl.project_hint == "26121/01" and ctrl.header["Партнер"] == "Valmet Technologies Oy"
    p4 = next(c for c in ctrl.components if c["nr"] == "4")
    tl = p4["ops"][0]
    assert (tl["seq"], tl["code"], tl["qty_fact"], tl["worker"]) == (1, "ТЛ", 1.0, "BARYSHEVSKA INNA")

    route = parse_production(io.BytesIO(ROUTE_FILE.read_bytes()))
    assert route.fmt == "route" and len(route.components) == 63 and route.parts == []


@need
def test_route_then_components_merge_into_one_product(app, sent):
    tech = login(app, "tech")
    upload(tech, ROUTE_FILE, "Маршрут по операциям 3 (1).xlsx")
    project = Project.query.filter_by(number="26108/01").one()
    product = Product.query.one()
    assert (product.code, product.partner, product.ship_date) == ("56020074", "Andritz AB", "04.12.2026")
    assert len(product.components) == 63 and Part.query.count() == 0   # ОТК нет — приёмка пустая
    assert ComponentOperation.query.count() == 171  # 7+11+40+4+2+63+10+3+12+9+8+2 по операциям файла

    upload(tech, COMP_FILE, "Маршрут по компонентам.xlsx")            # то же изделие -> дополняется
    db.session.expire_all()
    assert Product.query.count() == 1 and Component.query.count() == 90
    p4 = Component.query.filter_by(nr="4", code="26108.01.01.01.00.01").one()
    assert [o.code for o in p4.ops_sorted] == ["ЛР", "Ф", "В", "С"]     # порядок из «Маршрута по компонентам»
    assert len(p4.ops) == 4 and p4.weight == 163.1 and p4.level == 4
    assert ProjectFile.query.count() == 2

    page = tech.get(f"/projects/{project.id}").data.decode()
    assert "1400-900-2000 Scrubber" in page and "NOZZLE BANK HEADER" in page
    assert "№ компонента" in page and "№ чертежа" in page and "Только сборки СБО (10)" in page
    assert "Заготовка" in page and "Все работы" in page and "0 из 198" in page  # ход проекта: 171 работа + 27 ПК покупных
    assert "Исходные файлы" not in page and "Заказ партнера" not in page and "1tk / 1kg" not in page


@need
def test_control_file_keeps_fact_from_file(app, sent):
    tech = login(app, "tech")
    upload(tech, CTRL_FILE, "Контроль производства 2.xlsx")
    tl = (ComponentOperation.query.join(Component).filter(Component.nr == "4", ComponentOperation.code == "ТЛ").one())
    assert tl.qty_fact == 1 and tl.fact_worker == "BARYSHEVSKA INNA" and tl.done_by_id is None and tl.state == "d"


@need
def test_summary_and_export(app, sent):
    tech, store = login(app, "tech"), login(app, "store")
    upload(tech, COMP_FILE, "Маршрут по компонентам.xlsx")
    upload(tech, CTRL_FILE, "Контроль производства 2.xlsx")
    page = tech.get("/").data.decode()
    # заказ раскрывается до частей; лазерная резка и остальные операции считаются по работам из БД
    assert "Заказ 26108" in page and "Заказ 26121" in page and "26121/01" in page
    assert "0 из 198" in page  # «Все работы» 26108: ЛР 40 + остальные 158 (131 + 27 покупных ПК по «Типу»)
    assert "6 из 27" in page   # 24.11.2026: + 3 С после выполненных ТЛ закрыты по факту; 26121: ЛР 4 + остальные 23, из них 3 ТЛ выполнены (из файла)
    projects = tech.get("/projects").data.decode()
    assert 'type="file"' in projects and "1400-900-2000 Scrubber" in projects and "Upper Frame" in projects

    pid = Project.query.filter_by(number="26108/01").one().id
    r = tech.get(f"/export?project={pid}")
    assert r.status_code == 200 and r.data[:2] == b"PK"
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(r.data))
    # одна часть проекта — в оформлении «Контроля производства»: позиция, под ней её работы по порядку
    ws = wb.worksheets[0]
    assert ws.cell(3, 1).value == "Рабочий проект (не закончен)" and ws.cell(12, 7).value == "Дата"
    rows = list(ws.iter_rows(min_row=13, values_only=True))
    i = next(k for k, r in enumerate(rows) if r[1] == "4")
    assert [r[4] for r in rows[i + 1:i + 5]] == ["ЛР", "Ф", "В", "С"]
    assert sum(1 for r in rows if r[2]) == 90                 # 90 позиций (строки с «Код изд.»)
    assert tech.get("/export").status_code == 200              # все незавершённые
    assert store.get("/export").status_code == 403            # выгрузка — тем, кто видит «Сводную»


def test_qc_parts_go_to_coop_and_files_are_protected(app, sent):
    tech, store = login(app, "tech"), login(app, "store")
    upload(tech, route_xlsx(ROUTE), "route.xlsx")
    project = Project.query.one()
    assert sorted(p.drawing_no for p in project.parts) == ["D-16", "D-5"]  # D-7 — только ОТК, не деталь ВК
    assert len(Product.query.one().components) == 6
    f = ProjectFile.query.one()
    r = tech.get(f"/files/{f.id}/download")
    assert r.status_code == 200 and r.data[:2] == b"PK" and "attachment" in r.headers["Content-Disposition"]
    assert store.get(f"/files/{f.id}/download").status_code == 403
    assert "1400-900-2000 Scrubber" not in store.get(f"/projects/{project.id}").data.decode()  # маршрут — не кладовщику
    tech.post(f"/projects/{project.id}/delete")
    assert Product.query.count() == 0 and Component.query.count() == 0 and ProjectFile.query.count() == 0
