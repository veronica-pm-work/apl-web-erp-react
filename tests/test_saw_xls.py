"""«Ведомость пилы (Excel)» (27.11.2026): Excel, перенесённый со сканов → предпросмотр → плавка в ведомость пилы.
Пишутся только проверенные строки; слова в «№ позиции» и чужие марки — не пишутся."""
import io

from openpyxl import Workbook

from app.extensions import db
from app.models import ROLE_BLANK, ROLE_WELD
from tests.conftest import login
from tests.test_blanks import make_project, op_of
from tests.test_laser import add_user

HEAD = ["Скан (файл)", "Стр.", "Дата", "Марка стали", "Материал, размер", "№ заказа", "№ позиции", "№ плавки",
        "Выданный остаток, размер", "Получено на склад, размер", "Место хранения", "Примечание (поля бланка)",
        "Сомнение", "Проверено (ФИО)"]


def xlsx(rows) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.append(HEAD)
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def row(proj, pos, heat, grade="1.4301", checked="Иванов"):
    return ["x.pdf", 1, "20.11.2026", grade, "Ø20", proj, pos, heat, "2620", "500", "Д3", "", "", checked]


def test_saw_excel_preview_and_apply(app):
    make_project()  # 26120/01: позиция 85 — пила (П), 1.4301
    add_user("master", ROLE_BLANK)
    c = login(app, "master")
    data = xlsx([row("26120/01", "85,86", "CH-26714"),             # 85 — запишется; 86 — нет такой позиции
                 row("26120/01", "85", "OTHER1", checked=""),       # не проверено — не пишется
                 row("26120/01", "85", "X1", grade="1.4404"),       # марка не та
                 row("26120/01", "Приспособа", "Z1"),              # не позиция
                 row("26999/01", "5", "Q1"),                        # нет такой части проекта
                 row("26120/01", "111", "L1")])                     # у позиции нет работы пилы
    r = c.post("/blanks/saw/xls", data={"file": (io.BytesIO(data), "pila.xlsx")}, content_type="multipart/form-data")
    html = r.data.decode()
    assert r.status_code == 200 and "Записать плавки (1)" in html
    for why in ("нет позиции Nr ком. 86", "не проверено человеком", "марка: в позиции", "не номер позиции",
                "26999/01 нет в WEB ERP", "нет работы пилы"):
        assert why in html, why
    assert op_of("85", "П").record is None  # без «Записать» ничего не меняется
    token = html.split("/blanks/saw/xls/")[1].split('"')[0]
    c.post(f"/blanks/saw/xls/{token}")
    db.session.expire_all()
    assert op_of("85", "П").record.heat_no == "CH-26714"
    c.post(f"/blanks/saw/xls/{token}")  # повтор — та же плавка второй раз не пишется
    db.session.expire_all()
    assert op_of("85", "П").record.heat_no == "CH-26714"


def test_saw_excel_rights_and_bad_file(app):
    add_user("weld", ROLE_WELD)
    assert login(app, "weld").post("/blanks/saw/xls").status_code == 403
    add_user("master", ROLE_BLANK)
    c = login(app, "master")
    assert "Ведомость пилы (Excel)" in c.get("/blanks/saw").data.decode()
    bad = c.post("/blanks/saw/xls", data={"file": (io.BytesIO(b"no"), "x.xlsx")}, content_type="multipart/form-data")
    assert "не удалось открыть Excel" in bad.data.decode()
    wb = Workbook()
    wb.active.append(["что-то", "ещё"])
    buf = io.BytesIO()
    wb.save(buf)
    r = c.post("/blanks/saw/xls", data={"file": (io.BytesIO(buf.getvalue()), "x.xlsx")},
               content_type="multipart/form-data")
    assert "нет колонок" in r.data.decode()
