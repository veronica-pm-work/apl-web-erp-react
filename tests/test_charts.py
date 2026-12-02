"""«Диаграммы» руководителя проекта (22.11.2026): Ганта, готовность по этапам, отклонения, темп и прогноз."""
from datetime import date, timedelta

from app.extensions import db
from app.models import ROLE_MARKETING, ROLE_PM, ProjectMember, ProjectPlan, User
from tests.conftest import login
from tests.test_laser import make_project


def _u(name, role):
    u = User(username=name, role=role, full_name=name.capitalize())
    u.set_password("password123")
    db.session.add(u)
    db.session.commit()
    return u


def test_charts_views_and_access(app):
    p = make_project()  # запущен мастером, работы ЛР
    pm = _u("pm1", ROLE_PM)
    _u("mkt1", ROLE_MARKETING)
    today = date.today()
    for key, d in (("launch", today - timedelta(days=10)), ("blanks", today - timedelta(days=2)),
                   ("ship", today + timedelta(days=20))):
        db.session.add(ProjectPlan(project=p, milestone=key, plan_date=d, set_by=pm))
    db.session.add(ProjectMember(project=p, role_key="pm", user=pm))
    db.session.commit()
    c = login(app, "pm1")
    g = c.get("/charts").data.decode()
    assert "Диаграмма Ганта" in g and "gt-bar" in g and "gt-today" in g and "Мои (1)" in g
    assert "gt-bar late" in g  # заготовка: плановая дата прошла, не выполнена
    st = c.get("/charts?v=stages").data.decode()
    assert "Готовность по этапам" in st and "ch-cell" in st and "Заготовка" in st
    sl = c.get("/charts?v=slip").data.decode()
    assert "sl-bar open" in sl and "идёт" in sl
    pc = c.get("/charts?v=pace").data.decode()
    assert "ch-svg" in pc and "Выполнено работ" in pc
    assert c.get("/charts?v=bad&who=all").status_code == 200
    # 25.11.2026: у руководителя проекта «Диаграммы» — вкладкой в заказе (в меню нет, страница открывается);
    # у маркетинга модуля нет
    assert ">Диаграммы<" not in c.get("/plan").data.decode().split("<main")[0]
    assert login(app, "mkt1").get("/charts").status_code == 403


def test_metrics_view_and_report_sheet2(app):
    import io

    from openpyxl import load_workbook

    p = make_project()
    _u("pm1", ROLE_PM)
    c = login(app, "pm1")
    m = c.get("/charts?v=metrics&who=all").data.decode()
    assert "Метрики" in m and "mx-d" in m and "Детали вырезаны" in m and "Сроки этапов" in m
    wb = load_workbook(io.BytesIO(c.get(f"/ws/report/{p.id}").data))
    assert wb.sheetnames[:2] == ["Статус проекта", "Готовность сборок"] and wb["_data"].sheet_state == "hidden"
    assert len(wb["Готовность сборок"]._charts) >= 1
