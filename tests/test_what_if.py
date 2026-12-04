"""«Что если нажмёт не так» (04.12.2026): каждая роль делает неверные действия; сервер должен либо отказать ПОНЯТНЫМ текстом,
либо действие должно быть обратимым. Отчёт: python -m pytest tests/test_what_if.py -s -q
Классы результата: OTKAZ — отказ с объяснением (flash или текст 403); OK+UNDO — принято, отмена проверена;
OK+WARN — принято с предупреждением; SILENT — принято без предупреждения и без отмены (пробел); 403-НЕМОЙ / ERR — пробел."""
from app.extensions import db
from app.models import Itp, Project
from tests.test_e2e_lifecycle import REPORT, login, op, ops_of, open_order, run_full, setup_people, upload_route

ROWS: list = []   # (роль, действие, ожидание, итог, подсказка)


def _classify(r):
    msgs = [(c, m) for c, m in getattr(r, "flashes", [])]
    bad = [m for c, m in msgs if c in ("danger", "warning")]
    good = [m for c, m in msgs if c not in ("danger", "warning")]
    if r.status_code == 403:
        body = r.data.decode("utf-8", "ignore")
        return ("OTKAZ", "403: " + ("текст есть" if "доступ" in body.lower() or "нет прав" in body.lower() or "роль" in body.lower() else "ТЕКСТА НЕТ")) \
            if ("доступ" in body.lower() or "нет прав" in body.lower() or "роль" in body.lower()) else ("403-НЕМОЙ", "страница 403 без объяснения")
    if r.status_code >= 400:
        return ("ERR", f"HTTP {r.status_code}")
    if bad:
        return ("OTKAZ", bad[0][:140])
    if good:
        return ("PRINYATO", good[0][:140])
    if r.status_code == 200:  # страница показала сообщение сама (flash уже съеден при отрисовке)
        import re as _re
        body = r.data.decode("utf-8", "ignore")
        m = _re.search(r'class="flash (danger|warning)"[^>]*>(.*?)</div>', body, _re.S)
        if m:
            return ("OTKAZ", "на странице: " + _re.sub(r"<[^>]+>|\s+", " ", m.group(2)).strip()[:130])
    return ("PRINYATO", "без сообщения")


def W(role, what, expect, fn, undo=None):
    """expect: refuse — должен быть отказ; undo — можно, но обратимо; warn — можно, но с предупреждением."""
    try:
        r = fn()
    except Exception as e:  # noqa: BLE001
        ROWS.append((role, what, expect, "ERR", f"исключение {type(e).__name__}: {str(e)[:80]}"))
        return
    db.session.expire_all()
    cls, hint = _classify(r)
    if cls == "PRINYATO":
        if undo is not None:
            ok_undo = undo()
            cls = "OK+UNDO" if ok_undo else "SILENT"
            hint += " | отмена: " + ("работает" if ok_undo else "НЕ работает")
        elif hint != "без сообщения" and expect == "warn":
            cls = "OK+WARN"
        else:
            cls = "SILENT"
    ROWS.append((role, what, expect, cls, hint))


def test_what_if_every_role(app, sent, no_auto_release, no_auto_dispatch):
    from io import BytesIO

    u = setup_people(app)
    p, i = run_full(app, u, "26400")
    assert p is not None
    i2 = open_order(app, u, "26401")
    p2 = upload_route(app, i2, "01")                      # загружен, не выдан, не запущен
    mkt, pm, des, th, tech, master, lead, fit, sv, sup, store, qc = (
        login(app, n) for n in ("mkt", "pm", "des", "th", "tech", "master", "lead1", "fit", "sv1", "supply", "store", "qc"))
    from app.models import User
    from tests.test_laser import add_user
    it = login(app, add_user("it_wi", "it").username)
    lz_op = op(p, "S-1 поз.1", "ЛР")
    asm = op(p, "S-1", "СБО")
    asm2 = op(p2, "S-1", "СБО")
    saw2 = op(p2, "S-1 поз.2", "П")
    laser2 = op(p2, "S-1 поз.1", "ЛР")
    vk2 = [x.id for x in p2.parts]
    vk = [x.id for x in p.parts]

    # --- маркетинг
    W("маркетинг", "открыть заказ без номера", "refuse", lambda: mkt.post("/itp/new", data={"number": "", "title": "x", "customer": "x", "cust_kind": "andritz"}))
    W("маркетинг", "открыть заказ с уже существующим номером", "refuse", lambda: mkt.post("/itp/new", data={"number": "26400", "title": "x", "customer": "x", "cust_kind": "andritz"}))
    for bad in ("0", "-3", "много"):
        W("маркетинг", f"число изделий в заказе «{bad}»", "refuse", lambda bad=bad: mkt.post(f"/itp/{i.id}/head", data={"title": i.title, "customer": i.customer, "cust_kind": i.cust_kind, "n_products": bad}))
    W("маркетинг", "число изделий 1, а загружено 2 (после второго)", "warn", lambda: mkt.post(f"/itp/{i2.id}/head", data={"title": i2.title, "customer": i2.customer, "cust_kind": i2.cust_kind, "n_products": "0"}))
    # --- РП
    W("РП", "передать чертежи КО второй раз", "warn", lambda: pm.post(f"/itp/{i.id}/hand", data={"to": "design"}))
    W("РП", "нажать «Отгружено» (не его кнопка)", "refuse", lambda: pm.post(f"/ship/{p.id}/ship", data={"reason": "по моему решению"}))
    W("РП", "закрыть заказ (право только у IT)", "refuse", lambda: pm.post(f"/itp/{i.id}/close", data={"reason": "по моему решению"}))
    # --- конструктор
    W("конструктор", "«Чертежи проработаны» второй раз", "warn", lambda: des.post(f"/itp/{i.id}/design-done"))
    W("конструктор", "выдать чертежи в производство (не его кнопка)", "refuse", lambda: des.post(f"/projects/{p2.id}/release"))
    # --- главный технолог
    W("гл. технолог", "назначить технолога повторно", "warn", lambda: th.post(f"/itp/{i.id}/team", data={"role_key": "tech", "user_id": User.query.filter_by(username="tech").one().id}))
    # --- технолог
    W("технолог", "загрузить не Excel (txt)", "refuse", lambda: tech.post("/import", data={"file": (BytesIO(b"hello"), "r.txt")}, content_type="multipart/form-data"))
    from tests.conftest import make_xlsx
    from tests.test_e2e_lifecycle import ROUTE

    def _no_order():
        r = tech.post("/import", data={"file": (make_xlsx(ROUTE, project="26402/01"), "r.xlsx")}, content_type="multipart/form-data")
        tok = r.headers["Location"].rsplit("/", 1)[-1]
        return tech.post(f"/import/{tok}/confirm", data={"mode": "add", "itp_id": "", "designer_id": ""})
    W("технолог", "подтвердить загрузку маршрутки БЕЗ заказа", "refuse", _no_order)
    W("технолог", "нажать «Отгружено» (не его кнопка)", "refuse", lambda: tech.post(f"/ship/{p2.id}/ship", data={"reason": "по моему решению"}))
    W("технолог", "открыть «Пользователи и пароли» (IT)", "refuse", lambda: tech.get("/admin/users"))
    # --- мастер: нарушение порядка цепочки на втором изделии
    W("мастер", "отметить пилу до запуска изделия", "refuse", lambda: master.post(f"/blanks/saw/{saw2.id}/done", data={"qty": "2"}))
    W("мастер", "«Отправить в производство» до выдачи чертежей", "refuse", lambda: master.post(f"/blanks/launch/{p2.id}"))
    W("мастер", "«Отправлено на ВК» до заказа снабжением", "refuse", lambda: master.post(f"/projects/{p2.id}/dispatch", data={"all": "1"}))
    W("мастер", "выдать ВК в бригаду до приёмки и контроля", "refuse", lambda: master.post(f"/projects/{p2.id}/issue", data={"all": "1", "at": "2026-12-03T11:00"}))
    W("мастер", "«Упаковано» при незакрытых работах", "warn", lambda: master.post(f"/ship/{p.id}/pack"))
    W("мастер", "«Отгружено» при незакрытых работах без причины", "refuse", lambda: master.post(f"/ship/{p.id}/ship", data={"doc_no": "CMR-9"}))
    W("мастер", "«Отгрузка не нужна» без причины", "refuse", lambda: master.post(f"/ship/{p.id}/noship", data={}))
    # --- склад / ОТК / снабжение
    W("склад", "принять ВК до «Отправлено на ВК»", "refuse", lambda: store.post(f"/projects/{p2.id}/receive", data={"part_ids": vk2, "at": "2026-12-03T09:00"}))
    W("склад", "принять уже принятое ВК второй раз", "refuse", lambda: store.post(f"/projects/{p.id}/receive", data={"part_ids": vk, "at": "2026-12-03T09:00"}))
    W("ОТК", "проверить ВК до приёмки склада", "refuse", lambda: qc.post(f"/projects/{p2.id}/inspect", data={"no_protocol": "1", "part_ids": vk2, "at": "2026-12-03T10:00"}))
    W("ОТК", "проверить ВК повторно", "refuse", lambda: qc.post(f"/projects/{p.id}/inspect", data={"no_protocol": "1", "part_ids": vk, "at": "2026-12-03T10:00"}))
    W("снабжение", "«Заказано» до выдачи чертежей в производство (второе изделие не выдано)", "refuse",
      lambda: sup.post(f"/projects/{p2.id}/order", data={"all": "1", "at": "2026-12-03T08:00", "expected": "2026-12-10"}))
    W("снабжение", "«Заказано» с датой прихода в далёком прошлом", "refuse",
      lambda: sup.post(f"/projects/{p.id}/order", data={"all": "1", "at": "2026-12-03T08:00", "expected": "2020-01-01"}))
    # --- руководитель производства, слесарь, сварщик
    W("рук. производства", "назначить бригаду несуществующим человеком", "refuse", lambda: lead.post(f"/itp/{i.id}/brigade/{p.id}", data={"add": "99999"}))
    W("рук. производства", "назначить бригаду на невыданное изделие", "refuse", lambda: lead.post(f"/itp/{i2.id}/brigade/{p2.id}", data={"add": u["fit"].id}))
    W("слесарь", "«Сделано» сборки чужой бригады / незапущенной", "refuse", lambda: fit.post(f"/assembly/{asm2.id}", data={"done": "1"}))
    W("слесарь", "«Сделано» сборки, пока нет сварки WPS / работы впереди", "warn", lambda: fit.post(f"/assembly/{asm.id}", data={"done": "1"}),
      undo=None)
    W("слесарь", "снять отметку «Сделано» (отмена)", "undo", lambda: fit.post(f"/assembly/{asm.id}", data={}),
      undo=lambda: next(o for o in ops_of(db.session.get(Project, p.id)) if o.id == asm.id).done_at is None)
    W("слесарь", "открыть администрирование", "refuse", lambda: fit.get("/admin/users"))
    W("сварщик", "записаться на изделие второй раз", "warn", lambda: sv.post(f"/itp/{i.id}/product-team/{p.id}", data={"role_key": "svar"}))
    # --- теперь технолог выдаёт чертежи во втором изделии
    W("технолог", "выдать чертежи в производство", "undo", lambda: tech.post(f"/projects/{p2.id}/release"),
      undo=lambda: bool(db.session.get(Project, p2.id).release))
    W("технолог", "выдать чертежи второй раз", "warn", lambda: tech.post(f"/projects/{p2.id}/release"))
    # --- лазер: числа
    W("лазер", "«Вырезано» отрицательное", "refuse", lambda: master.post(f"/laser/{lz_op.id}/cut", data={"qty": "-1"}))
    W("лазер", "«Вырезано» не число", "refuse", lambda: master.post(f"/laser/{lz_op.id}/cut", data={"qty": "abc"}))
    W("лазер", "«Вырезано» больше плана (999)", "warn", lambda: master.post(f"/laser/{lz_op.id}/cut", data={"qty": "999"}))
    W("лазер", "исправить количество обратно (2)", "undo", lambda: master.post(f"/laser/{lz_op.id}/cut", data={"qty": "2"}),
      undo=lambda: next(o for o in ops_of(db.session.get(Project, p.id)) if o.id == lz_op.id).qty_fact == 2)
    # --- IT
    W("IT", "закрыть заказ без причины", "refuse", lambda: it.post(f"/itp/{i.id}/close", data={"reason": ""}))
    W("IT", "удалить заказ со связанными изделиями", "refuse", lambda: it.post(f"/itp/{i.id}/delete", data={}))

    # --- отчёт
    print("\n\nЧТО ЕСЛИ НАЖМУТ НЕ ТАК — итог по ролям (ожидание → факт)\n")
    gaps = []
    for role, what, expect, cls, hint in ROWS:
        good = (expect == "refuse" and cls == "OTKAZ") or (expect == "undo" and cls == "OK+UNDO") or \
               (expect == "warn" and cls in ("OK+WARN", "OTKAZ", "OK+UNDO"))
        mark = "  ok " if good else "  !! "
        print(f"{mark}[{role}] {what}\n        ожидание: {expect}; факт: {cls} — {hint}")
        if not good:
            gaps.append((role, what, expect, cls, hint))
    print(f"\nВСЕГО {len(ROWS)}, ПРОБЕЛОВ {len(gaps)}")
    assert not [g for g in gaps if g[3] == "ERR"], [g for g in gaps if g[3] == "ERR"]
