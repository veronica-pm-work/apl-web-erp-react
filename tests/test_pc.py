"""Производственный контроль и самоконтроль (24.11.2026): самоконтроль — отметка «выполнено» (без лишних действий),
вторая отметка — только если IT включил уровень; несоответствие — категория, описание, «фото есть», письмо получателям;
«Вызвать ОТК»; испытания предъявляются в журнал QSP сами; история; отмена с причиной."""
from app.extensions import db
from app.models import (ROLE_BLANK, ROLE_WELD, Assignment, Component, ComponentOperation, NcCategory, Nonconformity,
                        OtkEntry, PcMark, PcRule)
from app.timeutil import now_utc
from tests.conftest import launch, login
from tests.test_blanks import make_project, op_of
from tests.test_laser import add_user


def _assembly(p):
    c = Component(nr="200", code="ASM-200", name="Рама", qty=1, row_order=200)
    for i, o in enumerate(["СБО", "СК", "ИГ"], 1):
        c.ops.append(ComponentOperation(code=o, code_raw=o, seq=i, qty_plan=1))
    p.products[0].components.append(c)
    db.session.commit()
    return c


def test_defaults_self_control_only_and_nc_mail(app, sent):
    app.config["NOTIFY_SVAR"] = "svar@apl.ee"
    p = make_project()
    launch(p)
    _assembly(p)
    add_user("master", ROLE_BLANK)
    m = login(app, "master")
    # по умолчанию вторых отметок нет — «Мои проверки» пусты; 6 категорий несоответствий
    assert NcCategory.query.count() == 6 and db.session.get(PcRule, "СБО").level == ""
    assert db.session.get(PcRule, "Т").level == "" and db.session.get(PcRule, "СК").level == "weld"  # 100% ВИК сварки
    page = m.get("/pc").data.decode()
    assert "Ждущих вашей отметки проверок нет" in page
    # самоконтроль = отметка «выполнено»: в истории — сама
    op = op_of("111", "ЛР")
    op.done_at, op.done_by = now_utc(), op.done_by
    db.session.commit()
    hist = m.get(f"/pc?t=history&project={p.id}").data.decode()
    assert "самоконтроль: Выполнено + номер плавки" in hist
    # несоответствие: категория, описание, фото есть -> письмо получателям категории
    cat = NcCategory.query.filter_by(name="Дефект сварного шва").one()
    c = Component.query.filter_by(code="ASM-200").one()
    m.post("/pc/nc", data={"component_id": c.id, "category_id": cat.id, "description": "пора в шве", "photo": "1"})
    n = Nonconformity.query.one()
    assert n.photo and n.category.name == "Дефект сварного шва"
    assert any(to == "svar@apl.ee" and "несоответствие" in s for to, s, _ in sent)
    assert "пора в шве" in m.get("/pc?t=nc").data.decode()
    m.post(f"/pc/nc/{n.id}/close", data={"note": "зачищено, переварено"})
    assert db.session.get(Nonconformity, n.id).closed_at is not None


def test_it_enables_control_level_confirm_cancel_and_sequence(app, sent):
    p = make_project()
    launch(p)
    add_user("master", ROLE_BLANK)
    m = login(app, "master")
    # IT включил для ЛР «контроль мастера» — после «выполнено» задача у мастера, следующий участок ждёт контроля
    r = db.session.get(PcRule, "ЛР")
    r.level, r.label = "master", "Заготовка проверена"
    db.session.commit()
    op = op_of("111", "ЛР")
    op.done_at, op.qty_fact = now_utc(), op.qty_plan
    db.session.commit()
    page = m.get("/pc").data.decode()
    assert "703793619" in page and "Заготовка проверена" in page
    roll = m.get(f"/blanks/roll?project={p.id}").data.decode()
    assert "ЛР — контроль" in roll
    m.post(f"/pc/op/{op.id}/confirm")
    mark = PcMark.query.one()
    assert mark.by.username == "master" and mark.label == "Заготовка проверена"
    assert "ЛР — контроль" not in m.get(f"/blanks/roll?project={p.id}").data.decode()
    # отмена — только с причиной, запись остаётся
    r = m.post(f"/pc/mark/{mark.id}/cancel", data={"reason": ""}, follow_redirects=True).data.decode()
    assert "только с причиной" in r
    m.post(f"/pc/mark/{mark.id}/cancel", data={"reason": "не та деталь"})
    assert db.session.get(PcMark, mark.id).cancelled_reason == "не та деталь"
    assert "отменено: не та деталь" in m.get(f"/pc?t=history&project={p.id}").data.decode()
    # «Подтвердить всё»
    m.post("/pc/confirm-all", data={"project_id": p.id})
    assert PcMark.query.filter_by(cancelled_at=None).count() == 1


def test_weld_selective_by_controller_or_engineer(app, sent):
    """Сварка (СК): визуальный контроль сварки сварочным контролёром ВСЕГДА (100%, держит этап, 24.11.2026); прихватка —
    выборочно; контролёра нет — инженер по сварке."""
    from app.models import ROLE_SVAR, UserDuty

    p = make_project()
    launch(p)
    c = _assembly(p)
    add_user("svar", ROLE_SVAR)
    sk = next(o for o in c.ops if o.code == "СК")
    sk.done_at = now_utc()
    db.session.commit()
    page = login(app, "svar").get("/pc").data.decode()
    assert "ASM-200" in page and "Визуальный контроль сварки выполнен (100%)" in page
    from app.pc import op_status

    assert op_status(sk) == "ctrl"                                   # 100% — пока не проверено, этап держит
    login(app, "svar").post(f"/pc/op/{sk.id}/confirm")
    db.session.expire_all()
    assert op_status(sk) == "done"
    assert PcMark.query.one().level == "weld"
    # появился сварочный контролёр — инженеру выборочные проверки больше не показываются
    ctrl = add_user("wctrl", ROLE_SVAR)  # сварочный контролёр — сотрудник сварочного отдела с отметкой IT
    db.session.add(UserDuty(user_id=ctrl.id, duty="weld_ctrl"))
    ssk = ComponentOperation(code="ССК", code_raw="ССК", seq=4, qty_plan=1, done_at=now_utc())
    c.ops.append(ssk)
    db.session.commit()
    assert "Сборка под сварку проверена" not in login(app, "svar").get("/pc").data.decode()
    assert "Сборка под сварку проверена" in login(app, "wctrl").get("/pc").data.decode()


def test_call_otk_and_tests_auto_presented(app, sent):
    p = make_project()
    launch(p)
    c = _assembly(p)
    slesar = add_user("slesar", ROLE_WELD)
    db.session.add(Assignment(project=p, user=slesar))
    db.session.commit()
    # бригадир сомневается — «Вызвать ОТК»: габаритный контроль, сразу предъявлен
    login(app, "slesar").post("/otk/add", data={"component_id": c.id, "kinds": ["ОТК"], "present": "1",
                                                "comment": "сомнение по размеру 1200"})
    e = Component.query.filter_by(code="ASM-200").one().otk_entry
    dim = next(x for x in e.checks if x.code == "ОТК")
    assert dim.presented_at is not None and dim.comment == "сомнение по размеру 1200"
    # испытание ИГ (25.11.2026): предыдущая работа (СК) выполнена — проверка в журнале QSP предъявлена сама;
    # «Принято» ОТК закроет саму работу ИГ
    sk = next(o for o in c.ops if o.code == "СК")
    sk.done_at = now_utc()
    db.session.commit()
    login(app, "qc").get("/otk/journal")
    db.session.expire_all()
    e = OtkEntry.query.filter_by(component_id=c.id).one()
    assert next(x for x in e.checks if x.code == "ИГ").presented_at is not None
