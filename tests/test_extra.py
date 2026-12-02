"""«Дополнительные операции» (С, СВ, СК, ПК, ТР…), автоматическая С при отметке сборки, работы кооперации закрываются
входным контролем, «Архив проектов», должность и «свои закладки» пользователя (IT)."""
from app.extensions import db
from app.models import (ROLE_BLANK, ROLE_IT, ROLE_LEAD, ROLE_MARKETING, ROLE_PM, ROLE_STORE, ROLE_SVAR, ROLE_WELD,
                        Assignment, Component, ComponentOperation, Operation, Part, PartOrder, Product, Project, User)
from tests.conftest import login
from tests.test_laser import add_user


def catalog():
    for code, depts in (("С", [ROLE_WELD]), ("СВ", [ROLE_WELD]), ("СК", [ROLE_WELD]), ("ПК", [ROLE_STORE]),
                        ("ТР", [ROLE_LEAD, ROLE_BLANK]), ("СБО", [ROLE_WELD])):
        op = Operation(code=code, code_raw=code, name_ru=code)
        op.set_depts(depts)
        db.session.add(op)


def make_project():
    catalog()
    p = Project(number="26121/02")
    pr = Product(project=p, code="X", name="Frame", partner="ANDRITZ")
    data = [("2", "26121.01.01.01.00", ["СБО", "СК", "С", "ТР"]), ("3", "26121.01.01.01.00 поз.1", ["ТЛ", "С"]),
            ("8", "26121.01.01.01.00 поз.6", ["ПК"]), ("12", "26121.01.01.01.00 поз.10", ["ЛР", "СВ", "С"]),
            ("14", "26121.01.01.02.00 поз.1", ["ЛР", "ВК(Кг)", "ОТК(ВК)", "С"])]
    for nr, code, ops in data:
        c = Component(nr=nr, code=code, name="Part", qty=1, row_order=int(nr))
        pr.components.append(c)
        for i, o in enumerate(ops, 1):
            c.ops.append(ComponentOperation(code=o, code_raw=o, seq=i, qty_plan=1))
    p.parts.append(Part(drawing_no="26121.01.01.02.00 поз.1", qty_plan=1))
    db.session.add(p)
    db.session.commit()
    return p


def op_of(nr, code):
    return ComponentOperation.query.join(Component).filter(Component.nr == nr, ComponentOperation.code == code).one()


def test_extra_operations_by_department(app, sent):
    p = make_project()
    slesar, other = add_user("slesar", ROLE_WELD), add_user("slesar2", ROLE_WELD)
    add_user("svar", ROLE_SVAR), add_user("lead", ROLE_LEAD), add_user("pm", ROLE_PM)
    db.session.add(Assignment(project=p, user=slesar))
    db.session.commit()
    store = login(app, "store")
    # склад: «Дополнительных операций» нет; покупные (ПК) — своя закладка «Приёмка покупных»
    assert store.get("/extra").status_code == 403
    page = store.get("/store/buy").data.decode()
    assert "26121.01.01.01.00" in page and ">Получено всё</button>" in page
    store.post(f"/store/buy/{op_of('8', 'ПК').id}", data={"done": "1"})
    db.session.expire_all()
    assert op_of("8", "ПК").state == "d" and op_of("8", "ПК").done_by.username == "store"
    assert "<b>ПК</b>" not in login(app, "slesar").get("/extra?f=all").data.decode()  # ПК — не доп. операция
    # инспектор по сварке — только журнал; сварку (СК) отмечает бригада, можно всё по части проекта сразу
    assert login(app, "svar").get("/extra").status_code == 403
    sl = login(app, "slesar")
    sl.post(f"/extra/project/{p.id}/all", data={"code_raw": "СК"})
    db.session.expire_all()
    assert op_of("2", "СК").state == "d"
    assert sl.post(f"/extra/{op_of('2', 'ТР').id}", data={"done": "1"}).status_code == 403  # ТР — мастер
    # слесарь: СВ — ведомость «Сверлильная» (24.11.2026), только проекты своей бригады; в доп. операциях СВ нет
    assert "<b>СВ</b>" not in login(app, "slesar").get("/extra").data.decode()
    from app.models import ProjectLaunch

    db.session.add(ProjectLaunch(project_id=p.id))
    db.session.commit()
    assert p.number in login(app, "slesar").get("/blanks/drill").data.decode()
    assert p.number not in login(app, "slesar2").get("/blanks/drill").data.decode()
    assert login(app, "slesar2").post(f"/blanks/drill/{op_of('12', 'СВ').id}/done", data={"qty": "1"}).status_code == 403
    # ТР (травление) — с 25.11.2026 ведомость «Травление» у мастера; руководитель производства видит «Доп. операции»,
    # РП — нет
    add_user("master", ROLE_BLANK)
    op_of("2", "С").done_at = __import__("app.timeutil", fromlist=["now_utc"]).now_utc()  # перед ТР в маршруте — С
    db.session.commit()
    login(app, "master").post(f"/blanks/pickle/{op_of('2', 'ТР').id}/done", data={"qty": "1"})
    db.session.expire_all()
    assert op_of("2", "ТР").state == "d"
    assert login(app, "lead").get("/extra").status_code == 200 and login(app, "pm").get("/extra").status_code == 403


def test_assembly_closes_fitting_of_its_parts_and_coop_closes_vk(app, sent):
    p = make_project()
    from tests.conftest import parts_ready

    parts_ready(p)
    slesar = add_user("slesar", ROLE_WELD)
    db.session.add(Assignment(project=p, user=slesar))
    db.session.commit()
    c = login(app, "slesar")
    r = c.post(f"/assembly/{op_of('2', 'СБО').id}", data={"done": "1"}, follow_redirects=True).data.decode()
    db.session.expire_all()
    # 24.11.2026: С поз.1 и поз.10 закрылась ещё раньше «по факту» (остальные работы сделаны); у 02.00 поз.1 ВК не
    # пройден — С нет; СК и С сразу за СБО — вместе со сборкой
    assert "Следующие за сборкой СК / С выполнены: 2" in r
    assert op_of("3", "С").state == "d" and op_of("12", "С").state == "d" and op_of("14", "С").state != "d"
    assert op_of("2", "СК").state == "d" and op_of("2", "С").state == "d"
    c.post(f"/assembly/{op_of('2', 'СБО').id}", data={"done": "0"})
    db.session.expire_all()
    assert op_of("2", "С").state != "d" and op_of("3", "С").state == "d"  # С по факту остаётся
    # кооперация: контроль ОТК закрывает ВК(Кг) и ОТК(ВК) позиции -> С «можно изготавливать»
    part = Part.query.one()
    part.order = PartOrder()
    db.session.commit()
    login(app, "store").post(f"/projects/{p.id}/receive", data={"part_ids": [part.id], "at": "2026-11-21T08:00"})
    login(app, "qc").post(f"/projects/{p.id}/inspect", data={"no_protocol": "1", "part_ids": [part.id], "at": "2026-11-21T09:00"})
    db.session.expire_all()
    assert op_of("14", "ВК(Кг)").state == "d" and op_of("14", "ОТК(ВК)").state == "d"
    login(app, "qc").post(f"/parts/{part.id}/uninspect")
    db.session.expire_all()
    assert op_of("14", "ВК(Кг)").state != "d"


def test_project_archive_and_summary(app, sent):
    p = make_project()
    add_user("pm", ROLE_PM)
    add_user("mkt", ROLE_MARKETING)
    for o in ComponentOperation.query:
        o.qty_fact = 1
    part = Part.query.one()
    part.order = PartOrder()
    db.session.commit()
    from app.timeutil import now_utc

    part.received_at = part.inspected_at = now_utc()
    db.session.commit()
    pm = login(app, "tech")  # 25.11.2026: у РП «Сводной» больше нет — сводную смотрит технолог
    # все работы выполнены, но не отгружено — ещё в работе (решение владельца 24.11.2026: архив — после отгрузки)
    page = pm.get("/").data.decode()
    assert "Архив проектов (1)" not in page and "Готов к отгрузке" in page
    from datetime import date

    from app.models import ProjectShipment

    db.session.add(ProjectShipment(project_id=p.id, shipped_on=date.today()))
    db.session.commit()
    page = pm.get("/").data.decode()
    assert "Проектов в работе нет" in page  # у технолога «Архива проектов» нет — ссылки «Архив проектов (1)» тоже
    pm = login(app, "pm")  # архив смотрит РП (у него «Архив заказов» — по ссылке)
    assert "26121/02" in pm.get("/archive").data.decode()
    assert "26121/02" in login(app, "mkt").get("/archive?q=andritz").data.decode()
    assert "ничего не найдено" in pm.get("/archive?q=zzz").data.decode()
    page = pm.get("/archive").data.decode()
    assert "📁 " in page and "Загружен" in page and "Отгружено" in page  # папки по годам, карточки (дата отгрузки)
    assert login(app, "tech").get("/archive").status_code == 403  # технологу архив по умолчанию не нужен


def test_it_sets_position_and_own_modules(app, sent):
    add_user("it", ROLE_IT)
    w = add_user("worker", ROLE_BLANK)
    it = login(app, "it")
    it.post(f"/admin/users/{w.id}", data={"username": "worker", "full_name": "Иван Петров", "role": ROLE_BLANK,
                                          "position": "Оператор пилы", "custom": "1", "modules": ["saw"]})
    db.session.expire_all()
    w = db.session.get(User, w.id)
    assert w.full_name == "Иван Петров" and w.position == "Оператор пилы" and w.custom_modules
    page = it.get("/admin/users").data.decode()
    assert "Оператор пилы" in page and "Пила" in page
    c = login(app, "worker")
    assert c.get("/").headers["Location"] == "/blanks/saw"
    page = c.get("/blanks/saw").data.decode()
    assert "Оператор пилы" in page and "Запуск в производство" not in page
    assert c.get("/laser").status_code == 403
    # всё выключено — ничего не видит
    it.post(f"/admin/users/{w.id}", data={"username": "worker", "full_name": "Иван Петров", "role": ROLE_BLANK,
                                          "custom": "1"})
    assert "пока нет модулей" in login(app, "worker").get("/").data.decode()
    # обратно «как у отдела» — видит модули мастера
    it.post(f"/admin/users/{w.id}", data={"username": "worker", "full_name": "Иван Петров", "role": ROLE_BLANK,
                                          "custom": "0"})
    assert "Запуск в производство" in login(app, "worker").get("/blanks").data.decode()


def test_minimal_menus_overview_and_master_group(app, sent):
    from app.models import ROLE_HR
    from tests.conftest import launch

    p = make_project()
    launch(p)
    add_user("hr", ROLE_HR), add_user("lead", ROLE_LEAD), add_user("master", ROLE_BLANK)
    # координатор производства: одна закладка — обзор, что запущено и на каком этапе
    hr = login(app, "hr")
    assert hr.get("/").headers["Location"] == "/overview"
    page = hr.get("/overview").data.decode()
    assert "26121/02" in page and "в производстве" in page and "Загрузка участков" in page and "Загрузка бригад" in page
    assert "деталей на заготовке" in page and "без бригады" in page
    team = hr.get(f"/projects/{p.id}").data.decode()  # внутри проекта — команда
    assert "Команда проекта" in team and "Руководитель производства" in team and "Мастер заготовительного участка" in team
    assert "Сводная по изделиям" not in page
    # руководитель производства: только «Заказы в работе» — карточки с полосами «Заготовка» и «Сборки»
    lead = login(app, "lead")
    assert lead.get("/").headers["Location"] == "/orders"
    page = lead.get("/orders").data.decode()
    assert "Заготовка" in page and "<span>Сборки</span>" in page and "Сводная по изделиям" not in page
    assert "Применить" not in page and "onchange=\"this.form.submit()\"" in page  # сохраняется сразу, без кнопки
    # мастер: ведомости участков свёрнуты в одну закладку меню
    page = login(app, "master").get("/blanks").data.decode()
    assert '<details class="grp"' in page and "Ведомости участков" in page


def test_archive_year_folders(app, sent):
    """Архив: папка = год загрузки проекта; по умолчанию последний год; поиск — внутри выбранного года."""
    from datetime import datetime

    from app.models import ProjectClosed

    add_user("pm", ROLE_PM)
    for number, year in (("25001/01", 2025), ("26001/01", 2026), ("26002/01", 2026)):
        p = Project(number=number, created_at=datetime(year, 3, 1))
        p.products.append(Product(code=number, name=f"Изделие {number}", partner="ANDRITZ"))
        p.closed = ProjectClosed()
        db.session.add(p)
    db.session.commit()
    pm = login(app, "pm")
    page = pm.get("/archive").data.decode()
    assert "📁 2026" in page and "📁 2025" in page and "26001/01" in page and "25001/01" not in page
    page = pm.get("/archive?year=2025").data.decode()
    assert "25001/01" in page and "26001/01" not in page
    page = pm.get("/archive?year=2026&q=26002").data.decode()
    assert "26002/01" in page and "26001/01" not in page


def test_auto_close_after_sbo_and_fitting_by_fact(app, sent):
    """24.11.2026: СБО «Сделано» закрывает СК и С сразу за ней; любая С закрывается сама, когда остальные работы позиции
    сделаны (и снимается, если работа снова не сделана); СК после СБО ждёт 100% ВИК сварки контролёра."""
    from app.extra import AUTO_REST, close_after_assembly
    from app.pc import op_status
    from app.timeutil import now_utc

    make_project()
    sbo = op_of("2", "СБО")
    sbo.done_at = now_utc()
    assert close_after_assembly(sbo, True) == 2  # СК, С подряд; ТР — нет
    db.session.commit()
    assert op_of("2", "СК").state == "d" and op_of("2", "С").state == "d" and op_of("2", "ТР").state != "d"
    assert op_status(op_of("2", "СК")) == "ctrl"  # сварка ждёт визуального контроля (100%)
    sbo.done_at = None  # отметку сборки сняли — и СК / С за ней снимаются (общее правило auto_rules — при записи)
    close_after_assembly(sbo, False)
    db.session.commit()
    assert op_of("2", "СК").state != "d" and op_of("2", "С").state != "d"
    # по факту: ТЛ сделана → С позиции 3 закрыта сама; снята → снята
    op_of("3", "ТЛ").done_at = now_utc()
    db.session.commit()
    assert op_of("3", "С").state == "d" and op_of("3", "С").fact_worker == AUTO_REST
    op_of("3", "ТЛ").done_at = None
    db.session.commit()
    assert op_of("3", "С").state != "d"
    # позиция 12: ЛР, СВ, С — С только когда сделаны обе
    op_of("12", "ЛР").done_at = now_utc()
    db.session.commit()
    assert op_of("12", "С").state != "d"
    op_of("12", "СВ").done_at = now_utc()
    db.session.commit()
    assert op_of("12", "С").state == "d"

def test_auto_rules_mrk_ssk_kom_upk_ignore(app, sent):
    """25.11.2026: МРК — с предыдущей работой; ССК перед СБО — со СБО; КОМ — со СБО или «Упаковано»; УПК —
    «Упаковано»; «Игнорировать» у IT — выполнено само; С — когда остальное сделано."""
    from app.extra import AUTO_IGN
    from app.models import ProjectShipment, Setting
    from app.timeutil import now_utc

    db.session.add(Setting(key="ops.ignore", value="01900005"))
    db.session.commit()
    p = Project(number="26500/01")
    pr = Product(project=p, code="Y", name="Y")
    for nr, ops in (("1", ["ТР", "МРК", "УПК"]), ("2", ["ССК", "СБО", "КОМ"]), ("3", ["ЛР", "01900005", "С"])):
        c = Component(nr=nr, code=f"Y-{nr}", name="x", qty=1, row_order=int(nr))
        pr.components.append(c)
        for i, o in enumerate(ops, 1):
            c.ops.append(ComponentOperation(code=o, code_raw=o, seq=i, qty_plan=1))
    db.session.add(p)
    db.session.commit()
    assert op_of("3", "01900005").state == "d" and op_of("3", "01900005").fact_worker == AUTO_IGN
    assert op_of("3", "С").state != "d"
    op_of("3", "ЛР").done_at = now_utc()
    db.session.commit()
    assert op_of("3", "С").state == "d"  # ЛР + игнорируемый — сделаны
    op_of("1", "ТР").done_at = now_utc()
    db.session.commit()
    assert op_of("1", "МРК").state == "d" and op_of("1", "УПК").state != "d"
    op_of("1", "ТР").done_at = None
    db.session.commit()
    assert op_of("1", "МРК").state != "d"
    op_of("2", "СБО").done_at = now_utc()
    db.session.commit()
    assert op_of("2", "ССК").state == "d" and op_of("2", "КОМ").state == "d"
    db.session.add(ProjectShipment(project_id=p.id, packed_at=now_utc()))
    db.session.commit()
    assert op_of("1", "УПК").state == "d"


def test_sbo_closes_all_following_sk_c_and_vt_skip(app, sent):
    """25.11.2026: СБО «Сделано» закрывает все СК и С сборки после неё (даже через другие работы); «Контроль сварки (VT)
    не нужен» — СК не ждёт сварочного контролёра."""
    from app.models import VtSkip
    from app.pc import op_status
    from app.timeutil import now_utc

    p = Project(number="26560/01")
    pr = Product(project=p, code="Z", name="Z")
    c = Component(nr="1", code="ASM", name="a", qty=1, row_order=1)
    pr.components.append(c)
    for i, o in enumerate(["СБО", "ДСЦ", "СК", "С", "ТР", "СК", "С"], 1):
        c.ops.append(ComponentOperation(code=o, code_raw=o, seq=i, qty_plan=1))
    db.session.add(p)
    db.session.commit()
    sbo = next(o for o in c.ops if o.code == "СБО")
    sbo.done_at = now_utc()
    db.session.commit()
    assert all(o.state == "d" for o in c.ops if o.code in ("СК", "С"))
    assert next(o for o in c.ops if o.code == "ТР").state != "d"
    sk = next(o for o in c.ops if o.code == "СК")
    assert op_status(sk) == "ctrl"
    p.vt_skip = VtSkip(reason="ложементы")
    db.session.commit()
    assert op_status(sk) == "done"
    sbo.done_at = None
    db.session.commit()
    assert all(o.state != "d" for o in c.ops if o.code in ("СК", "С"))


def test_archive_delete(app, sent):
    """25.11.2026: «удалить из базы» архивный проект — суперпользователь / IT, с вводом номера; не архивный — нельзя."""
    from datetime import date

    from app.models import ROLE_IT, ProjectShipment
    from tests.conftest import login
    from tests.test_laser import add_user

    p = make_project()
    add_user("itx", ROLE_IT)
    it = login(app, "itx")
    assert it.post(f"/archive/{p.id}/delete", data={"confirm": p.number}).status_code == 302
    assert db.session.get(Project, p.id) is not None                 # не в архиве — не удалён
    db.session.add(ProjectShipment(project_id=p.id, shipped_on=date.today()))
    db.session.commit()
    assert login(app, "tech").post(f"/archive/{p.id}/delete", data={"confirm": p.number}).status_code == 403
    it.post(f"/archive/{p.id}/delete", data={"confirm": "нет"})
    assert db.session.get(Project, p.id) is not None                 # номер не тот — не удалён
    it.post(f"/archive/{p.id}/delete", data={"confirm": p.number})
    db.session.expire_all()
    assert db.session.get(Project, p.id) is None


def test_master_closes_marked_positions_and_edge_page(app, sent):
    """25.11.2026: мастер «Закрыть отмеченные» — все невыполненные работы позиций выполнены, «снять» — обратно;
    ведомость «Кромкогиб» с проектом открывается (была ошибка 500)."""
    from app.models import ROLE_BLANK, ProjectLaunch
    from tests.conftest import login
    from tests.test_laser import add_user

    p = make_project()
    db.session.add(ProjectLaunch(project_id=p.id))
    db.session.commit()
    add_user("masterC", ROLE_BLANK)
    m = login(app, "masterC")
    assert m.get(f"/blanks/edge?project={p.id}").status_code in (200, 302)
    page = m.get(f"/projects/{p.id}").data.decode()
    assert "Закрыть отмеченные" in page
    comp = op_of("12", "СВ").component
    m.post(f"/projects/{p.id}/close-ops", data={"cid": [comp.id]})
    db.session.expire_all()
    assert all(o.state == "d" for o in comp.ops)
    m.post(f"/projects/{p.id}/close-ops", data={"cid": [comp.id], "undo": "1"})
    db.session.expire_all()
    assert any(o.state != "d" for o in comp.ops)
    assert login(app, "tech").post(f"/projects/{p.id}/close-ops", data={"cid": [comp.id]}).status_code == 403
