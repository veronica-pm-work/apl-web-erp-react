"""Сквозной прогон «как человек» (04.12.2026): от открытия заказа до архива, несколько сценариев.

Это НЕ набор мелких проверок: каждый сценарий проходит реальные кнопки (HTTP) в порядке цепочки, с выключенными
тестовыми сокращениями (авто-выдача в производство, авто-«отправлено на ВК» выключены). Сбои не прерывают прогон —
копятся в `REPORT`, в конце печатается отчёт и сравнивается с ожиданием «все работы закрыты, всё в архиве».
Запуск: python -m pytest tests/test_e2e_lifecycle.py -s -q
"""
import io
import json

from openpyxl import Workbook

from app.extensions import db
from app.models import (ROLE_BLANK, ROLE_DESIGN, ROLE_MARKETING, ROLE_PM, ROLE_SVAR, ROLE_TECHHEAD, ROLE_WELD,
                        Assignment, Component, ComponentOperation, Itp, Project, Setting, User, UserRole)
from tests.conftest import make_xlsx

REPORT: list = []   # (сценарий, шаг, что не так)

# маршрут: у каждой позиции — типичная цепочка работ участков
ROUTE = [
    ["S-1", "Сборка горелки", None, "", 1, 1],
    ["", "", 1, "СБО", 0, 1], ["", "", 2, "СК", 0, 1], ["", "", 3, "ВИК", 0, 1],
    ["S-1 поз.1", "Лист", None, "", 2, 2],
    ["", "", 1, "ЛР", 0, 2], ["", "", 2, "В", 0, 2], ["", "", 3, "С", 0, 2],
    ["S-1 поз.2", "Пруток", None, "", 2, 2],
    ["", "", 1, "П", 0, 2], ["", "", 2, "Т", 0, 2], ["", "", 3, "С", 0, 2],
    ["S-1 поз.3", "Труба", None, "", 2, 2],
    ["", "", 1, "ТЛ", 0, 2], ["", "", 2, "С", 0, 2],
    ["S-1 поз.4", "Лист с ДСЦ", None, "", 2, 2],
    ["", "", 1, "ЛР", 0, 2], ["", "", 2, "ДСЦ", 0, 2],
    ["S-1 поз.5", "Деталь ВК", None, "", 2, 2],
    ["", "", 1, "ВК(ЛР)", 0, 2], ["", "", 2, "ОТК(ВК)", 0, 2],
]


def _user(name, role, head_role=None):
    u = User(username=name, role=role, full_name=name)
    u.set_password("password123")
    db.session.add(u)
    db.session.flush()
    if head_role:
        db.session.add(UserRole(user_id=u.id, role_code=head_role))
    db.session.commit()
    return u


def step(scn, name, fn):
    """Выполнить шаг; любое исключение / AssertionError — в отчёт, прогон идёт дальше."""
    try:
        r = fn()
        if r not in (None, True):
            REPORT.append((scn, name, str(r)))
        return r
    except Exception as e:  # noqa: BLE001
        REPORT.append((scn, name, f"{type(e).__name__}: {str(e)[:220]}"))
        return None


class Cl:
    """Клиент-обёртка: после каждого POST забирает flash-сообщения (отказы сервера приходят как 302 + danger)."""

    def __init__(self, c):
        self.c = c

    def get(self, *a, **k):
        return self.c.get(*a, **k)

    def post(self, *a, **k):
        r = self.c.post(*a, **k)
        with self.c.session_transaction() as ss:
            fl = ss.pop("_flashes", [])
        r.flashes = fl
        return r


def login(app, name):  # noqa: F811  (перекрывает импорт: клиент с перехватом flash)
    from tests.conftest import login as _l

    return Cl(_l(app, name))


def ok(resp, codes=(200, 302)):
    if resp.status_code not in codes:
        return f"HTTP {resp.status_code}"
    bad = [m for cat, m in getattr(resp, "flashes", []) if cat in ("danger", "warning")]
    return "; ".join(bad)[:240] if bad else None


def catalog():
    """Справочник работ как у технолога: кто какую работу закрывает."""
    from app.models import ROLE_QC, ROLE_STORE, Operation
    for code, depts in (("СБО", [ROLE_WELD]), ("СК", [ROLE_WELD]), ("С", [ROLE_WELD]), ("ВИК", [ROLE_QC]),
                        ("ДСЦ", [ROLE_QC]), ("ПК", [ROLE_STORE])):
        o = Operation(code=code, code_raw=code, name_ru=code)
        o.set_depts(depts)
        db.session.add(o)
    db.session.commit()


PROBES: list = []   # (после какого шага, какие напоминания сработали бы через 10 дней бездействия)


PROBE_ON = [False]


def probe(label, days=10):
    if not PROBE_ON[0]:
        return

    """Имитация «никто ничего не сделал ещё N дней»: прогоняем все напоминания с now=+N дн., записываем письма,
    затем удаляем созданные строки, чтобы не портить дальнейший прогон."""
    from datetime import timedelta

    from app.models import Notification
    from app.timeutil import now_utc
    from app.itp import empty_reminders, pm_reminders, release_reminders, svar_reminders, wps_reminders
    from app.notifications import otk_reminders
    from app.planning import plan_reminders
    from app.shipping import photo_reminders
    from app.stall import run as stall_run

    from app.models import ItpMail
    before = {n.id for n in Notification.query}
    before_m = {m.id for m in ItpMail.query}
    now = now_utc() + timedelta(days=days)
    for f in (otk_reminders, plan_reminders, photo_reminders, wps_reminders, empty_reminders, svar_reminders,
              pm_reminders, release_reminders, stall_run):
        try:
            f(now)
        except Exception as e:  # noqa: BLE001
            REPORT.append(("probe", label, f"{f.__name__}: {type(e).__name__}: {str(e)[:120]}"))
    new = Notification.query.filter(~Notification.id.in_(before)).all() if before else Notification.query.all()
    new_m = ItpMail.query.filter(~ItpMail.id.in_(before_m)).all() if before_m else ItpMail.query.all()
    kinds = sorted({n.kind.split(":")[0] if not n.kind.startswith("stall") else ":".join(n.kind.split(":")[:2]) for n in new}
                   | {"itp:" + (":".join(m.kind.split(":")[:2]) if m.kind.startswith("stall") else m.kind.split(":")[0]) for m in new_m})
    PROBES.append((label, kinds))
    for n in list(new) + list(new_m):
        db.session.delete(n)
    db.session.commit()


def setup_people(app):
    catalog()
    for k in ("NOTIFY_DESIGN_HEAD", "NOTIFY_TECHHEAD", "NOTIFY_SVAR", "NOTIFY_MASTER", "NOTIFY_LEAD", "NOTIFY_PM",
              "NOTIFY_STORE", "NOTIFY_QC", "NOTIFY_SUPPLY"):
        db.session.add(Setting(key=f"mail.{k}", value=f"{k.lower()}@apl.ee"))
    db.session.commit()
    u = {"mkt": _user("mkt", ROLE_MARKETING), "pm": _user("pm", ROLE_PM), "dhead": _user("dhead", ROLE_DESIGN, "design_head"),
         "des": _user("des", ROLE_DESIGN), "th": _user("th", ROLE_TECHHEAD), "sv1": _user("sv1", ROLE_SVAR),
         "fit": _user("fit", ROLE_WELD), "lead1": _user("lead1", "lead"), "master": _user("master", ROLE_BLANK)}
    return u


def open_order(app, u, number, kind="andritz"):
    mkt, pm, dh, des, th = (login(app, n) for n in ("mkt", "pm", "dhead", "des", "th"))
    scn = f"order {number}"
    step(scn, "маркетинг открывает заказ", lambda: ok(mkt.post("/itp/new", data={"number": number, "title": "Burner",
                                                                                 "customer": "Andritz", "cust_kind": kind})))
    i = Itp.query.filter_by(number=number).one()
    step(scn, "маркетинг назначает РП", lambda: ok(mkt.post(f"/itp/{i.id}/team", data={"role_key": "pm", "user_id": u["pm"].id})))
    data = json.loads(i.data)
    data["sections"][0]["items"][0]["act"] = "Проверка чертежей"
    data["sections"][0]["items"][0]["pur"] = "H"
    step(scn, "РП заполняет ITP", lambda: ok(pm.post(f"/itp/{i.id}/data", data=json.dumps(data), content_type="application/json")))
    probe("0a заказ открыт, РП назначен, ITP не передан в КО")
    step(scn, "РП передаёт чертежи КО", lambda: ok(pm.post(f"/itp/{i.id}/hand", data={"to": "design"})))
    probe("0b чертежи у КО; руководитель КО не назначил конструктора")
    step(scn, "КО назначает конструктора", lambda: ok(dh.post(f"/itp/{i.id}/team", data={"role_key": "design", "user_id": u["des"].id})))
    probe("0c конструктор назначен; «Чертежи проработаны» не нажато")
    step(scn, "конструктор «чертежи проработаны»", lambda: ok(des.post(f"/itp/{i.id}/design-done")))
    probe("0d чертежи проработаны; главный технолог не назначил технолога")
    tech = User.query.filter_by(username="tech").one()
    step(scn, "главный технолог назначает технолога", lambda: ok(th.post(f"/itp/{i.id}/team", data={"role_key": "tech", "user_id": tech.id})))
    return i


def upload_route(app, i, frac="01", rows=None):
    t = login(app, "tech")
    r = t.post("/import", data={"file": (make_xlsx(rows or ROUTE, project=f"{i.number}/{frac}"), "r.xlsx")},
               content_type="multipart/form-data")
    token = r.headers["Location"].rsplit("/", 1)[-1]
    t.post(f"/import/{token}/confirm", data={"mode": "add", "itp_id": i.id, "designer_id": ""})
    db.session.expire_all()
    return Project.query.filter_by(number=f"{i.number}/{frac}").first()


def ops_of(p):
    return [o for pr in p.products for c in pr.components for o in c.ops]


def op(p, code_comp, code):
    return next(o for o in ops_of(p) if o.component.code == code_comp and o.code == code)


def run_full(app, u, number="26150", skip_wps=False):
    """Сценарий A: полный путь заказа — все кнопки по порядку."""
    scn = f"A:{number}"
    probe("0 заказ открыт (до назначений)")
    i = open_order(app, u, number)
    probe("1 заказ открыт, чертежи у КО/ТО пройдены, технолог назначен — маршрутка не загружена")
    p = upload_route(app, i)
    probe("2 маршрутка загружена, «Чертежи выданы» не нажато")
    if p is None:
        REPORT.append((scn, "загрузка маршрутки", "проект не создан"))
        return None, i
    t, master, lead, fit, sv = (login(app, n) for n in ("tech", "master", "lead1", "fit", "sv1"))
    sup, store, qc = login(app, "supply"), login(app, "store"), login(app, "qc")
    step(scn, "инженер по сварке записывается на изделие", lambda: ok(sv.post(f"/itp/{i.id}/product-team/{p.id}", data={"role_key": "svar"})))
    step(scn, "мастер не видит проект до выдачи", lambda: None if "S-1" not in master.get(f"/blanks").data.decode() else "мастер видит невыданный проект")
    step(scn, "технолог выдаёт чертежи в производство", lambda: ok(t.post(f"/projects/{p.id}/release")))
    probe("3 выдано в производство; снабжение не заказало ВК")
    step(scn, "снабжение: «Заказано» всё", lambda: ok(sup.post(f"/projects/{p.id}/order", data={"all": "1", "at": "2026-12-03T08:00", "expected": "2026-12-10"})))
    step(scn, "руководитель производства назначает бригаду", lambda: ok(lead.post(f"/itp/{i.id}/brigade/{p.id}", data={"add": u["fit"].id})))
    probe("4 снабжение заказало; бригады/запуска нет")
    step(scn, "мастер: отправить в производство", lambda: ok(master.post(f"/blanks/launch/{p.id}")))
    probe("5 запущено мастером; «Отправлено на ВК» нет, участки не отмечены")
    step(scn, "мастер: «Отправлено на ВК»", lambda: ok(master.post(f"/projects/{p.id}/dispatch", data={"all": "1"})))
    probe("6 отправлено на ВК; склад не принял")
    db.session.expire_all()
    vk = [x.id for x in p.parts]
    step(scn, "склад принимает ВК", lambda: ok(store.post(f"/projects/{p.id}/receive", data={"part_ids": vk, "at": "2026-12-03T09:00"})))
    probe("7 склад принял; ОТК не проверил ВК")
    step(scn, "ОТК проверяет ВК", lambda: ok(qc.post(f"/projects/{p.id}/inspect", data={"no_protocol": "1", "part_ids": vk, "at": "2026-12-03T10:00"})))
    probe("7b проверено ОТК; мастер не выдал ВК в бригаду")
    step(scn, "мастер выдаёт ВК в бригаду", lambda: ok(master.post(f"/projects/{p.id}/issue", data={"all": "1", "at": "2026-12-03T11:00"})))
    probe("8 ВК проверено и выдано; журнал WPS не готов")
    if not skip_wps:
        wb = Workbook()
        wb.active.append(["WPS No", "Process", "Material"])
        wb.active.append(["WPS-01", "135", "S355"])
        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        step(scn, "сварщик загружает WPS", lambda: ok(sv.post(f"/wps/{p.id}/upload", data={"file": (buf, "wps.xlsx")}, content_type="multipart/form-data")))
        step(scn, "сварщик: «Журнал WPS готов»", lambda: ok(sv.post(f"/itp/{i.id}/wps/{p.id}")))
    # участки: лазер, вальцы, пила, токарная, трубный лазер
    laser = _user(f"laser{number}", ROLE_BLANK)
    from app.models import UserModule, UserProfile
    db.session.add(UserProfile(user_id=laser.id, position="Лазер", custom_modules=True))
    for m in ("laser",):
        db.session.add(UserModule(user_id=laser.id, module=m))
    db.session.commit()
    lz = login(app, laser.username)
    for comp in ("S-1 поз.1", "S-1 поз.4"):
        o = op(p, comp, "ЛР")
        step(scn, f"лазер: {comp}", lambda o=o: ok(lz.post(f"/laser/{o.id}/cut", data={"qty": "2"})))
    for sid, comp, code in (("roll", "S-1 поз.1", "В"), ("saw", "S-1 поз.2", "П"), ("mach", "S-1 поз.2", "Т"), ("tube", "S-1 поз.3", "ТЛ")):
        o = op(p, comp, code)
        step(scn, f"участок {sid}: {comp} {code}", lambda o=o, sid=sid: ok(master.post(f"/blanks/{sid}/{o.id}/done", data={"qty": "2"})))
    return p, i


def finish_assembly_and_rest(app, u, p, i, scn):
    from app.models import OtkEntry
    fit, master, qc = login(app, "fit"), login(app, "master"), login(app, "qc")
    probe("9 участки сделаны; ДСЦ/ВИК никто не предъявил в журнал ОТК")
    qc.get("/otk/journal")  # журнал строит строки при открытии
    db.session.expire_all()
    ents = OtkEntry.query.all()
    for e in ents:
        step(scn, f"мастер предъявляет в журнал {e.component.code}", lambda e=e: ok(master.post(f"/otk/{e.id}/present", data={"qty": e.component.qty or 1})))
    probe("10 предъявлено мастером; ОТК не дал заключение")
    db.session.expire_all()
    for e in OtkEntry.query.all():
        for c in e.checks:
            step(scn, f"ОТК заключение {e.component.code}/{c.code}", lambda c=c: ok(qc.post(f"/otk/check/{c.id}/verdict", data={"verdict": "Проверка пройдена", "act": "A-1"})))
    probe("11 ОТК закрыл; сборка и СК не отмечены")
    db.session.expire_all()
    asm = op(p, "S-1", "СБО")
    step(scn, "слесарь: «Сделано» СБО", lambda: ok(fit.post(f"/assembly/{asm.id}", data={"done": "1"})))
    probe("12 сборка сделана; СК не отмечена")
    db.session.expire_all()
    o = op(p, "S-1", "СК")
    step(scn, "слесарь: СК", lambda: ok(fit.post(f"/extra/{o.id}", data={"done": "1"})))
    probe("13 всё сделано; не упаковано/не отгружено")
    return None


def left_undone(p):
    db.session.expire_all()
    from app.summary import project_stats

    return [(o.component.code, o.code) for o in ops_of(p) if o.state != "d"], project_stats()[p.id]


def test_scenario_a_full_path(app, sent, no_auto_release, no_auto_dispatch):
    PROBE_ON[0] = True
    u = setup_people(app)
    p, i = run_full(app, u)
    assert p is not None
    finish_assembly_and_rest(app, u, p, i, "A:26150")
    undone, st = left_undone(p)
    print("\n[A] не закрыты после всех шагов:", undone)
    print("[A] stats: laser", st.laser, "other", st.other, "qc", st.qc, "work_done", st.work_done, "completed", st.completed)
    # отгрузка
    mkt = login(app, "mkt")  # число изделий в заказе знает маркетинг (04.12.2026) — без него заказ сам не закрывается
    step("A:26150", "маркетинг указывает число изделий", lambda: ok(mkt.post(f"/itp/{i.id}/head", data={
        "title": i.title, "customer": i.customer, "cust_kind": i.cust_kind, "n_products": "1"})))
    ship = login(app, "master")
    step("A:26150", "упаковано", lambda: ok(ship.post(f"/ship/{p.id}/pack")))
    step("A:26150", "отгружено", lambda: ok(ship.post(f"/ship/{p.id}/ship", data={"on": "2026-12-04", "doc_no": "CMR-1"})))
    undone, st = left_undone(p)
    print("[A] после отгрузки: completed", st.completed, "shipped", st.shipped)
    db.session.expire_all()
    print("[A] заказ закрыт автоматически:", db.session.get(Itp, i.id).closed_at is not None)
    assert not undone and db.session.get(Itp, i.id).closed_at is not None
    assert not [r for r in REPORT if r[0].startswith("A")]
    print("\nЗАМЕРЫ «никто не отреагировал 10 дней» (какие письма-напоминания сработали бы):")
    for lab, kinds in PROBES:
        print("  ", lab, "->", kinds or "НИЧЕГО")
    gaps = [lab for lab, kinds in PROBES if not lab.startswith("0 ") and not (set(kinds) - {"plan_missing"})]
    assert not gaps, f"шаги без напоминания: {gaps}"  # сторож шагов покрывает каждый шаг цепочки
    print("\nОТЧЁТ СБОЕВ:")
    for r in REPORT:
        print(" -", r)


def _summary(tag, p, i):
    undone, st = left_undone(p)
    db.session.expire_all()
    print(f"[{tag}] открытые работы: {undone or 'нет'}; work_done={st.work_done} completed={st.completed} "
          f"shipped={st.shipped} заказ закрыт={db.session.get(Itp, i.id).closed_at is not None}")


def test_scenario_b_skips(app, sent, no_auto_release, no_auto_dispatch):
    """«WPS не нужен» вместо журнала WPS и «Упаковка и отгрузка не нужны» вместо отгрузки."""
    PROBE_ON[0] = False
    u = setup_people(app)
    p, i = run_full(app, u, "26151", skip_wps=True)
    th, pm = login(app, "th"), login(app, "pm")
    step("B", "главный технолог: WPS не нужен", lambda: ok(th.post(f"/itp/{i.id}/wps-skip")))
    finish_assembly_and_rest(app, u, p, i, "B")
    mkt = login(app, "mkt")
    step("B", "маркетинг указывает число изделий", lambda: ok(mkt.post(f"/itp/{i.id}/head", data={
        "title": i.title, "customer": i.customer, "cust_kind": i.cust_kind, "n_products": "1"})))
    step("B", "РП: упаковка и отгрузка не нужны", lambda: ok(pm.post(f"/itp/{i.id}/ship-skip")))
    _summary("B", p, i)
    assert db.session.get(Itp, i.id).closed_at is not None and not [r for r in REPORT if r[0] == "B"]
    for r in REPORT:
        if r[0] == "B":
            print("  сбой:", r)


def test_scenario_c_route_changed_midway(app, sent, no_auto_release, no_auto_dispatch):
    """Технолог загружает изменённую маршрутку, когда всё уже сделано: добавилась новая работа."""
    PROBE_ON[0] = False
    u = setup_people(app)
    p, i = run_full(app, u, "26152")
    finish_assembly_and_rest(app, u, p, i, "C")
    _summary("C до изменения", p, i)
    rows = [r[:] for r in ROUTE]
    k = next(n for n, r in enumerate(rows) if r[0] == "S-1 поз.3")
    rows.insert(k + 3, ["", "", 3, "ПК", 0, 2])  # у поз.3 после «С» появилась покупная операция
    upload_route(app, i, rows=rows)
    db.session.expire_all()
    _summary("C после новой работы в маршрутке", p, i)
    store = login(app, "store")
    new = [o for o in ops_of(p) if o.code == "ПК"]
    print("[C] новая работа ПК:", [(o.component.code, o.state) for o in new])
    if new:
        step("C", "склад закрывает новую ПК", lambda: ok(store.post(f"/store/buy/{new[0].id}", data={"done": "1"})))
    _summary("C после закрытия ПК", p, i)
    assert not [o for o in ops_of(p) if o.state != "d"]
    for r in REPORT:
        if r[0] == "C":
            print("  сбой:", r)


def test_scenario_e_close_with_open_works(app, sent, no_auto_release, no_auto_dispatch):
    """Заказ закрыт кнопкой, пока работы не сделаны; затем «вернуть в работу»."""
    PROBE_ON[0] = False
    u = setup_people(app)
    p, i = run_full(app, u, "26153")  # участки сделаны, журнал/сборка — нет
    pm = login(app, "pm")
    from app.models import UserDuty
    it = _user("it_s", "it")
    db.session.add(UserDuty(user_id=it.id, duty="super"))
    db.session.commit()
    its = login(app, "it_s")
    assert pm.post(f"/itp/{i.id}/close", data={"reason": "x"}).status_code == 403  # РП закрыть кнопкой не может
    assert its.post(f"/itp/{i.id}/close").flashes[0][0] == "danger"               # без причины — нельзя
    step("E", "IT (суперпользователь) закрывает заказ кнопкой", lambda: ok(its.post(f"/itp/{i.id}/close", data={"reason": "тест"}), codes=(200, 302)) and None)
    _summary("E после закрытия кнопкой", p, i)
    master = login(app, "master")
    o = op(p, "S-1", "СБО")
    r = login(app, "fit").post(f"/assembly/{o.id}", data={"done": "1"})
    print("[E] слесарь отмечает СБО в закрытом заказе ->", r.status_code, [m for _, m in getattr(r, "flashes", [])])
    assert "Заказ закрыт" in "".join(m for _, m in r.flashes)
    assert login(app, "master").post(f"/blanks/saw/{op(p, 'S-1 поз.2', 'П').id}/done", data={"qty": "1"}).status_code in (302, 403)
    step("E", "РП возвращает свой заказ в работу", lambda: ok(pm.post(f"/itp/{i.id}/close", data={"undo": "1"})))
    assert db.session.get(Itp, i.id).closed_at is None
    _summary("E после «вернуть в работу»", p, i)
    for r in REPORT:
        if r[0] == "E":
            print("  сбой:", r)
