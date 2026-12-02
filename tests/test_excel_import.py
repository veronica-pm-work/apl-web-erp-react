import pytest

from app.excel_import import ExcelFormatError, norm, parse_workbook
from tests.conftest import make_xlsx


def test_norm_handles_case_spaces_dots_and_latin():
    assert norm("Кол. план") == norm("Кол.план.") == norm("кол.ПЛАН")
    assert norm("OTK ") == norm("ОТК")


def test_parser_finds_only_parts_with_otk(sample_xlsx):
    r = parse_workbook(sample_xlsx)
    assert [(p.drawing, p.qty) for p in r.parts] == [("A-1", 3.0), ("C-3", 7.0)]
    assert r.header_row == 4 and r.parts_total == 3
    # A-1: «Кол.план» = 0 -> количество из «Кол.изд.»; C-3 — взято из «Кол.план»
    assert any("A-1" in w and "Кол.изд." in w for w in r.warnings)


def test_duplicate_drawings_are_summed():
    rows = [["X", "", None, "", 2, 0], ["", "", 1, "ВК(ЛР)", 0, 0], ["X", "", None, "", 4, 0], ["", "", 1, "ВК(ЛР)", 0, 0]]
    r = parse_workbook(make_xlsx(rows))
    assert [(p.drawing, p.qty) for p in r.parts] == [("X", 6.0)]
    assert any("X" in w and "сложены" in w for w in r.warnings)


def test_missing_column_gives_clear_error():
    from openpyxl import Workbook
    import io
    wb = Workbook()
    wb.active.append(["Код изд.", "Код"])  # нет «Кол.план.»
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    with pytest.raises(ExcelFormatError) as e:
        parse_workbook(buf)
    assert "Кол.план." in str(e.value)
