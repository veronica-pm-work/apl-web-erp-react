"""Формат «Маршрут по операциям»: шапка, операции, детали с ОТК / ОТК(ВК), номер проекта из файла."""
import io
from pathlib import Path

import pytest
from openpyxl import Workbook

from app.excel_import import ExcelFormatError, parse_header_lines, parse_workbook
from app.models import Project
from tests.conftest import login

HEADER = [
    ["Aktsiaselts APL Production"], [None], ["Маршрут по операциям"], [None],
    ["Код: 56020074"],
    ["Наименование: 1400-900-2000 Scrubber"],
    ["Количество: 1tk / 1kg   Вес: 1kg"],
    ["Партнер: Andritz AB"],
    ["Заказ: 26108   Заказ партнера: 4505148139 / SE3   Дата отгрузки: 04.12.2026"],
    ["Проект: 26108/01   Партия: 1   Дата выпуска: 01.12.2026"],
    [None],
]
COLUMNS = ["Код", "Nr ком.", "Код изд.", "Наименование изд.", "Наименование мат.", "Кол.изд.", "Ед.изд.",
           "Заготовка мат.", "Примечание мат.", "Норма мат.", "Кол.net", "Ед.мат.", "Ед.веса изд.", "Мат.", "Работник"]


def route_xlsx(rows, header=HEADER):
    wb = Workbook()
    ws = wb.active
    for r in header:
        ws.append(r)
    ws.append(COLUMNS)
    for r in rows:
        ws.append(r)
    ws.append(["Всего", None, None, None, None, 0])
    ws.append([None])
    ws.append(["Исполнитель", "Veronica Baranova"])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


ROUTE = [
    ["ЛР", None, None, None, None, 3],
    [None, 4, "D-4", "Plate", "Plate s3", 1],
    [None, 5, "D-5", "Plate", "Plate s3", 2],
    ["OTK(ВК)", None, None, None, None, 5],          # латинские O, T, K
    [None, 30, "D-16", "Flange", "Plate s8", 1],
    [None, 84, "D-16", "Flange", "Plate s8", 1],     # тот же чертёж под другим Nr ком.
    [None, 5, "D-5", "Plate", "Plate s3", 3],
    ["ТР", 9, "D-9", "Pipe", "Pipe", 1],             # деталь в строке самой операции
    ["ОТК", 7, "D-7", "Pipe", "Pipe", 2],
]


def test_header_parsed_by_labels():
    h = parse_header_lines(HEADER)
    assert h["Проект"] == "26108/01" and h["Партия"] == "1" and h["Дата выпуска"] == "01.12.2026"
    assert h["Заказ"] == "26108" and h["Заказ партнера"] == "4505148139 / SE3" and h["Дата отгрузки"] == "04.12.2026"
    assert h["Количество"] == "1tk / 1kg" and h["Вес"] == "1kg" and h["Партнер"] == "Andritz AB"
    assert h["Код"] == "56020074" and h["Наименование"] == "1400-900-2000 Scrubber"


def test_route_parts_with_qc_operations():
    r = parse_workbook(route_xlsx(ROUTE))
    assert r.fmt == "route" and r.project_hint == "26108/01"
    assert [op[0] for op in r.operations] == ["ЛР", "OTK(ВК)", "ТР", "ОТК"]
    assert [op[1] for op in r.operations] == [2, 3, 1, 1]
    # D-7 — только простой ОТК: не деталь ВК (24.11.2026)
    assert {(p.drawing, p.qty) for p in r.parts} == {("D-16", 2.0), ("D-5", 3.0)}
    assert any("D-16" in w for w in r.warnings)           # сложено из двух Nr ком.
    assert r.parts_total == 6                              # уникальные (Nr ком., Код изд.)


def test_vk_parts_any_vk_operation_and_material():
    """24.11.2026: деталь ВК — позиция с ЛЮБОЙ работой ВК (кроме ВКО); ВК(ЛР) + ОТК(ВК) у одной позиции — одна
    строка (количество не удваивается); тот же чертёж с другим материалом — отдельная строка."""
    rows = [
        ["ВК(ЛР)", None, None, None, None, 3],
        [None, 1, "K-1", "Plate", "S355 s3", 4],
        [None, 2, "K-2", "Plate", "S355 s3", 1],
        [None, 3, "K-2", "Plate", "AISI304 s3", 2],
        ["ОТК(ВК)", None, None, None, None, 1],
        [None, 1, "K-1", "Plate", "S355 s3", 4],
        ["ВК(Г ЛИСТ)", None, None, None, None, 1],
        [None, 4, "K-4", "Plate", "S355 s5", 5],
        [None, 6, "K-4", "Plate", "S355 s5", 1],
        ["ВКО", 5, "K-5", "Pipe", "Pipe", 7],
        ["ЛР", 8, "K-8", "Plate", "S355 s3", 1],
    ]
    r = parse_workbook(route_xlsx(rows))
    got = {(p.drawing, p.material, p.qty) for p in r.parts}
    assert got == {("K-1", "S355 s3", 4.0), ("K-2", "S355 s3", 1.0), ("K-2", "AISI304 s3", 2.0),
                   ("K-4", "S355 s5", 6.0)}
    assert any("K-2" in w and "разные материалы" in w for w in r.warnings)
    assert any("K-4" in w and "сложены" in w for w in r.warnings)


def test_missing_route_column_gives_clear_error():
    bad = route_xlsx([], header=[["Проект: 1"]])
    wb = Workbook()
    wb.active.append(["Код", "Nr ком.", "Код изд."])     # нет «Кол.изд.»
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    with pytest.raises(ExcelFormatError) as e:
        parse_workbook(buf)
    assert "Кол.изд." in str(e.value) and "Маршрут по операциям" in str(e.value)
    assert parse_workbook(bad).project_hint == "1"


def test_upload_route_takes_project_from_file(app, sent):
    tech = login(app, "tech")
    r = tech.post("/import", data={"file": (route_xlsx(ROUTE), "route.xlsx")}, content_type="multipart/form-data")
    assert r.status_code == 302, r.data.decode()
    page = tech.get(r.headers["Location"]).data.decode()
    assert "26108/01" in page and "Andritz AB" in page and "04.12.2026" in page
    tech.post(r.headers["Location"] + "/confirm", data={"mode": "add"})
    p = Project.query.filter_by(number="26108/01").one()
    assert sorted(x.drawing_no for x in p.parts) == ["D-16", "D-5"]  # D-7 — только ОТК, не деталь ВК


def test_upload_without_project_in_header_is_rejected(app, sent):
    tech = login(app, "tech")
    r = tech.post("/import", data={"file": (route_xlsx(ROUTE, header=[["Код: 1"]]), "r.xlsx")},
                  content_type="multipart/form-data")
    assert r.status_code == 200 and "не найден номер проекта" in r.data.decode()
    assert Project.query.count() == 0


SAMPLE = Path(__file__).resolve().parents[2] / "files" / "Маршрут по операциям 3 (1).xlsx"


@pytest.mark.skipif(not SAMPLE.exists(), reason="образец маршрута не найден")
def test_real_sample_route():
    with SAMPLE.open("rb") as f:
        r = parse_workbook(io.BytesIO(f.read()))
    assert r.fmt == "route" and r.project_hint == "26108/01"
    assert [op[0] for op in r.operations] == ["В", "КГ", "ЛР", "П", "ПТ", "С", "СБО", "СВ", "СК", "Т", "ТЛ", "Ф"]
    assert r.parts_total == 63 and r.parts == []       # в образце нет операций ОТК / ОТК(ВК)
    assert r.header["Партнер"] == "Andritz AB"
