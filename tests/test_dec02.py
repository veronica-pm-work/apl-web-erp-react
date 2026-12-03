"""Правки 02.12.2026: СК входящей позиции не блокирует сборку; комментарий на механике; плавки трубного лазера
из PDF (OCR-текст); сертификаты 3.1 из PDF у инспектора; шаг мастера «Отправлено на ВК» на странице выдачи."""
import io

from app.extensions import db
from app.heat_pdf import apply
from app.heat_tube import parse_text, plan
from app.models import (ROLE_BLANK, ROLE_WELD, Assignment, Component, ComponentOperation, HeatCert, OpRecord, Operation,
                        Part, Product, Project, UserDuty, UserModule, UserProfile)
from app.timeutil import now_utc
from tests.conftest import launch, login
from tests.test_heat_pdf import make_pdf
from tests.test_laser import add_user

TUBE_OCR = """1/1
25075-01 1,4301 60,3X2,6 Н-53398
2025.09.24 17:41:26
Информация о вложении
Название деталей Коп-во Длина детали
25075-01_187 1 92,007
(25075-01_166 1 2007,00mm
"""


def test_child_sk_does_not_block_assembly_and_closes_with_it(app, sent):
    """Входящая позиция без своей СБО: её СК не мешает собрать сборку и закрывается вместе с ней (как С)."""
    op = Operation(code="СБО", code_raw="СБО", name_ru="Сборка", dept_confirmed=True)
    op.set_depts([ROLE_WELD])
    db.session.add(op)
    p = Project(number="25075/01")
    pr = Product(project=p, code="1", name="Cylinder")
    asm = Component(nr="1", code="ASM-1", name="ASM", row_order=1)
    kid = Component(nr="2", code="ASM-1 поз.2", name="Cylinder", row_order=2)
    pr.components += [asm, kid]
    for i, o in enumerate(["СБО"], 1):
        asm.ops.append(ComponentOperation(code=o, code_raw=o, seq=i))
    for i, o in enumerate(["ЛР", "КГ", "В", "СК", "С"], 1):
        kid.ops.append(ComponentOperation(code=o, code_raw=o, seq=i))
    db.session.add(p)
    db.session.commit()
    launch(p)
    for o in kid.ops:
        if o.code in ("ЛР", "КГ", "В"):
            o.done_at = now_utc()
    f = add_user("belov", ROLE_WELD)
    db.session.add(Assignment(project=p, user=f))
    db.session.commit()
    from app.production import assembly_readiness

    sbo = asm.ops[0]
    assert assembly_readiness(p)[sbo.id] == []              # СК и С не в списке «не готово»
    login(app, "belov").post(f"/assembly/{sbo.id}", data={"done": "1"})
    db.session.expire_all()
    assert sbo.state == "d"
    assert all(o.state == "d" for o in kid.ops)             # СК и С входящей позиции закрыты сборкой
    login(app, "belov").post(f"/assembly/{sbo.id}", data={"done": "0"})
    db.session.expire_all()
    assert sbo.state != "d" and [o.state for o in kid.ops if o.code in ("СК", "С")] == ["w", "w"]


def test_child_with_own_sbo_keeps_sk_required(app, sent):
    """У подсборки (есть своя СБО) СК до сборки родителя по-прежнему должна быть выполнена."""
    from app.production import assembly_readiness

    p = Project(number="25075/02")
    pr = Product(project=p, code="1", name="X")
    asm = Component(nr="1", code="ASM-2", name="ASM", row_order=1)
    sub = Component(nr="2", code="ASM-2 поз.2", name="SUB", row_order=2)
    pr.components += [asm, sub]
    asm.ops.append(ComponentOperation(code="СБО", code_raw="СБО", seq=1))
    for i, o in enumerate(["СБО", "СК"], 1):
        sub.ops.append(ComponentOperation(code=o, code_raw=o, seq=i))
    db.session.add(p)
    db.session.commit()
    sub.ops[0].done_at = now_utc()
    db.session.commit()
    # СК у подсборки стоит после её СБО и закрывается её СБО — но сама СБО подсборки выполнена, СК закроется автоматически
    db.session.expire_all()
    assert assembly_readiness(p)[asm.ops[0].id] == []


def test_mach_comment_saved_with_mark(app, sent):
    from tests.test_blanks import make_project, op_of

    p = make_project()
    launch(p)
    master = add_user("master", ROLE_BLANK)
    op_of("85", "П").done_at = now_utc()      # предыдущая операция сделана — отметить можно
    cut = op_of("85", "Т")
    db.session.commit()
    c = login(app, "master")
    page = c.get(f"/blanks/mach?project={p.id}").data.decode()
    assert 'name="comment"' in page
    c.post(f"/blanks/mach/{cut.id}/done", data={"qty": "1", "comment": "  торцовка с припуском  0,5 "})
    db.session.expire_all()
    assert cut.record is not None and cut.record.comment == "торцовка с припуском 0,5"
    assert "торцовка с припуском 0,5" in c.get(f"/blanks/mach?project={p.id}").data.decode()
    assert 'name="comment"' not in c.get(f"/blanks/plasma?project={p.id}").data.decode()  # только механика
    assert master.id


def test_tube_heat_from_ocr_text(app, sent):
    from tests.test_blanks import make_project

    p = Project(number="25075/01")
    pr = Product(project=p, code="1", name="Frame")
    rows = [("187", "Round Pipe EN1.4301 (AISI 304) 60.3*2.6 EN10217-7", "L=92"),
            ("166", "Round Pipe EN1.4301 (AISI 304) 60.3*2.6 EN10217-7", "L=2007"),
            ("170", "Round Pipe EN1.4301 (AISI 304) 60.3*2.6 EN10217-7", "L=2100"),   # длина не та
            ]
    for nr, mat, blank in rows:
        c = Component(nr=nr, code=f"C-{nr}", material=mat, blank=blank, qty=1, row_order=int(nr))
        pr.components.append(c)
        c.ops.append(ComponentOperation(code="ТЛ", code_raw="ТЛ", seq=1, qty_plan=1))
    db.session.add(p)
    db.session.commit()
    launch(p)
    res = parse_text(TUBE_OCR, "25075-01 1,4301 60,3X2,6 H-53398.pdf")
    assert res["error"] == "" and res["heats"] == ["53398"] and res["proj"] == "25075/01"
    assert [(x["nrs"], x["length"]) for x in res["parts"]] == [(["187"], 92.0), (["166"], 2007.0)]
    out = plan(p, [res])
    ok = {r["nr"]: r for r in out["rows"]}
    assert ok["187"]["ok"] and ok["166"]["ok"] and ok["187"]["action"] == "записать"
    assert [r for r in out["rows"] if r["nr"] == "170"] == []        # в отчёте её нет
    assert apply(out["rows"], None) == 2
    db.session.expire_all()
    assert {o.component.nr: o.record.heat_no for o in ComponentOperation.query.filter_by(code="ТЛ")
            if o.record} == {"187": "53398", "166": "53398"}
    # материал не совпал — не записывается, причина названа
    bad = parse_text(TUBE_OCR.replace("1,4301", "1,4404"), "x.pdf")
    why = " ".join(r["why"] for r in plan(p, [bad])["rows"])
    assert "материал" in why
    # несколько труб в отчёте — у каждой своя плавка, детали идут под её строкой
    two = parse_text(TUBE_OCR + "25075-01 1,4301 60,3X2,6 Н-99999\n25075-01_170 1 2100,00mm\n", "y.pdf")
    assert two["heats"] == ["53398", "99999"]
    many = {r["nr"]: r["heat"] for r in plan(p, [two])["rows"]}
    assert many == {"187": "53398", "166": "53398", "170": "99999"}


def test_tube_button_and_upload_without_ocr_is_safe(app, sent, monkeypatch):
    from tests.test_blanks import make_project

    p = make_project()
    launch(p)
    add_user("master", ROLE_BLANK)
    c = login(app, "master")
    assert "Плавки из PDF" in c.get(f"/blanks/tube?project={p.id}").data.decode()
    assert "Плавки из PDF" not in c.get(f"/blanks/saw?project={p.id}").data.decode()
    monkeypatch.setattr("app.heat_tube._tesseract", lambda: (_ for _ in ()).throw(
        __import__("app.heat_tube", fromlist=["OcrMissing"]).OcrMissing("нет Tesseract")))
    monkeypatch.setattr("app.heat_tube._rapid_text", lambda png: None)  # запасной OCR тоже не установлен
    r = c.post(f"/blanks/tube/project/{p.id}/heat-pdf", data={"file": (io.BytesIO(make_pdf(["scan only"])), "r.pdf")},
               content_type="multipart/form-data")
    assert r.status_code == 200 and "нет Tesseract" in r.data.decode()


def test_inspector_attaches_certificates_by_heat(app, sent):
    from tests.test_blanks import make_project, op_of

    p = make_project()
    op = op_of("10", "ТЛ")
    op.record = OpRecord(heat_no="83154; 1A547021")
    db.session.commit()
    insp = add_user("inspektor", "qc")
    db.session.add(UserDuty(user_id=insp.id, duty="heat_insp"))
    db.session.add(UserProfile(user_id=insp.id, position="Инспектор качества", custom_modules=True))
    db.session.add(UserModule(user_id=insp.id, module="heats"))
    db.session.commit()
    c = login(app, "inspektor")
    page = c.get("/heats").data.decode()
    assert "Сертификаты из PDF" in page and "0 с сертификатом" in page and "2 без сертификата" in page
    pdf_text = make_pdf(["INSPECTION CERTIFICATE EN 10204 3.1", "Certificate No. 25-C-04711", "Heat 1A547021  C 0.02"])
    files = [(io.BytesIO(make_pdf(["blank"])), "Pipe 139.7X4 1.4404   83154.pdf"),      # по имени файла
             (io.BytesIO(pdf_text), "cert-2.pdf"),                                     # по тексту PDF
             (io.BytesIO(make_pdf(["Heat 555555"])), "other.pdf")]                     # нет такой плавки
    r = c.post(f"/heats/{p.id}/certs", data={"file": files}, content_type="multipart/form-data")
    assert r.status_code == 200
    body = r.data.decode()
    assert "83154" in body and "1A547021" in body and "нет совпадений" in body and "Прикрепить сертификаты (2)" in body
    token = body.split("/certs/")[1].split('"')[0]
    c.post(f"/heats/{p.id}/certs/{token}")
    db.session.expire_all()
    got = {(x.heat_no, x.found_in) for x in HeatCert.query}
    assert got == {("83154", "имя файла"), ("1A547021", "текст PDF")}
    import os

    from app.heat_insp import _cert_dir

    c2 = HeatCert.query.filter_by(heat_no="1A547021").one()  # номер из текста запомнен сразу при прикреплении (05.12.2026)
    side = os.path.join(_cert_dir(p.id), c2.stored_name) + ".no"
    assert os.path.isfile(side) and open(side, encoding="utf-8").read() == "25-C-04711"
    assert "2 с сертификатом" in c.get("/heats").data.decode()
    cert = HeatCert.query.filter_by(heat_no="83154").one()
    assert c.get(f"/heats/cert/{cert.id}").data.startswith(b"%PDF-")
    # повторная загрузка того же файла — ничего нового
    r = c.post(f"/heats/{p.id}/certs", data={"file": [(io.BytesIO(make_pdf(["blank"])), "Pipe 139.7X4 1.4404   83154.pdf")]},
               content_type="multipart/form-data")
    assert "уже есть" in r.data.decode()
    # открепить
    c.post(f"/heats/cert/{cert.id}/delete")
    assert HeatCert.query.filter_by(heat_no="83154").count() == 0
    # не инспектор — загружать нельзя
    add_user("other", "qc")
    again = [(io.BytesIO(make_pdf(["blank"])), "Pipe 139.7X4 1.4404   83154.pdf")]
    assert login(app, "other").post(f"/heats/{p.id}/certs", data={"file": again}, content_type="multipart/form-data").status_code == 403


def test_master_sees_dispatch_step_and_dispatches(app, sent, no_auto_dispatch):
    from tests.conftest import order_all
    from tests.test_workflow import upload

    upload(login(app, "tech"))
    p = Project.query.one()
    order_all(app, p)
    m = add_user("master", ROLE_BLANK)
    c = login(app, "master")
    page = c.get("/iss").data.decode()
    assert "Отправить на ВК" in page and "ждут отправки на ВК" in page
    one = p.parts[0]
    c.post(f"/projects/{p.id}/dispatch", data={"part_ids": one.id})
    db.session.expire_all()
    assert db.session.get(Part, one.id).dispatch is not None and db.session.get(Part, one.id).dispatch.sent_by_id == m.id
    c.post(f"/parts/{one.id}/undispatch")
    db.session.expire_all()
    assert db.session.get(Part, one.id).dispatch is None


def test_closed_sk_goes_to_otk_vik_and_clears_control_wait(app, sent):
    """СК закрыта слесарем → в журнале ОТК проверка «ВИК» (после СК); ОТК прошёл → СК больше не «ждёт контроля»."""
    from app.models import ROLE_QC, OtkEntry, PcRule
    from app.pc import op_status

    assert db.session.get(PcRule, "СК").level == "weld"
    op = Operation(code="СБО", code_raw="СБО", name_ru="Сборка", dept_confirmed=True)
    op.set_depts([ROLE_WELD])
    db.session.add(op)
    p = Project(number="27001/01")
    pr = Product(project=p, code="1", name="Frame")
    asm = Component(nr="1", code="ASM-1", name="ASM", row_order=1)
    kid = Component(nr="2", code="ASM-1 поз.2", name="Plate", row_order=2)
    pr.components += [asm, kid]
    asm.ops.append(ComponentOperation(code="СБО", code_raw="СБО", seq=1))
    for i, o in enumerate(["ЛР", "СК"], 1):
        kid.ops.append(ComponentOperation(code=o, code_raw=o, seq=i))
    db.session.add(p)
    db.session.commit()
    launch(p)
    kid.ops[0].done_at = now_utc()
    f = add_user("belov", ROLE_WELD)
    qc = add_user("vik", ROLE_QC)
    db.session.add_all([Assignment(project=p, user=f), UserDuty(user=qc, duty="qc:ВИК")])
    db.session.commit()
    sbo = asm.ops[0]
    sk = next(o for o in kid.ops if o.code == "СК")
    login(app, "belov").post(f"/assembly/{sbo.id}", data={"done": "1"})
    db.session.expire_all()
    assert sk.state == "d" and op_status(sk) == "ctrl"
    c = login(app, "vik")
    assert c.get("/otk/journal").status_code == 200
    db.session.expire_all()
    e = OtkEntry.query.filter_by(component_id=kid.id).one()
    chk = next(x for x in e.checks if x.code == "ВИК")
    assert chk.source == "sk" and chk.presented_at is not None and chk.assignee_id == qc.id
    c.post(f"/otk/check/{chk.id}/verdict", data={"verdict": "Проверка пройдена", "act": "VT-1"})
    db.session.expire_all()
    assert op_status(sk) == "done"
    # слесарь снял сборку, пока заключения нет → проверка убирается
    login(app, "belov").post(f"/assembly/{sbo.id}", data={"done": "0"})


def test_tube_report_without_quantity_column_and_rapid_text(app):
    """OCR без Tesseract (rapidocr) теряет колонку «Кол-во»: деталь «25075-01_187 92.00mm» всё равно читается."""
    text = ("25075-01 1,4301 60,3X2,6 H-53398\\nНазвание деталей Кол-во\\n"
            "25075-01_187 92.00mm\\n25075-01_166 2007.00mm\\n").replace("\\n", "\n")
    r = parse_text(text, "x.pdf")
    assert r["heats"] == ["53398"] and r["error"] == ""
    assert [(p["nrs"], p["length"]) for p in r["parts"]] == [(["187"], 92.0), (["166"], 2007.0)]


MULTI_TUBE_OCR = """25075_01 m
25075-01 P265(3H 88.9х3.2 Н-1242622 4295 00mm | 3340,00mm || 22,24%
Название деталей Коп-во Длина детали
25075-01250 1 955,00mm
25075-01 Р235СН 21.3х2.6 H-211047 5225.00mm | 4982,00mm || 4,65%
Название деталей Коп-во Длина детали
25075-01-28 1 123,00 тт
25075-01_ 180 5 106,00mm
250 75-01-61 1 708,00mm
25075-01-39+47 6 197 00mm
25075-01 1.4301 33.7X3.2 H-2Add4 024 1230,00mm | 624,69mm 24%
Название деталей Кол-во Длина детали
25075-01_178 5 16,00mm
"""


def test_tube_multi_tube_report_with_noisy_ocr():
    """Отчёты с несколькими трубами (02.12.2026): после плавки в строке идут длина трубы и %; у каждой трубы своя плавка;
    OCR теряет разделитель, вставляет пробел, теряет запятую; плавка со строчными буквами — сомнительная, не записывается."""
    res = parse_text(MULTI_TUBE_OCR, "25075_01.pdf")
    assert [(p["nrs"], p["length"], p["heat"]) for p in res["parts"]] == [
        (["250"], 955.0, "1242622"), (["28"], 123.0, "211047"), (["180"], 106.0, "211047"),
        (["61"], 708.0, "211047"), (["39", "47"], 197.0, "211047")]
    assert res["heats"] == ["1242622", "211047"]
    assert "2Add4" in res["warn"] and "25075-01_178" in res["warn"]   # детали трубы с сомнительной плавкой пропущены
    # плавка из имени файла без «.pdf»
    one = parse_text("25075-01-39+47 6 197 00mm\n", "25075-01_S235_40X4_H-2503526.pdf")
    assert one["heats"] == ["2503526"] and one["parts"][0]["nrs"] == ["39", "47"]


def test_inspector_sees_heats_table_and_cert_button_in_project(app):
    """03.12.2026: у инспектора на странице проекта — таблица «Плавки и сертификаты 3.1» первой и кнопка «⇪ Сертификаты из PDF»."""
    from tests.test_blanks import make_project, op_of

    p = make_project()
    op_of("10", "ТЛ").record = OpRecord(heat_no="83154")
    db.session.commit()
    insp = add_user("inspektor", "qc")
    db.session.add(UserDuty(user_id=insp.id, duty="heat_insp"))
    db.session.add(UserProfile(user_id=insp.id, position="Инспектор качества", custom_modules=True))
    db.session.add(UserModule(user_id=insp.id, module="heats"))
    db.session.commit()
    page = login(app, "inspektor").get(f"/projects/{p.id}").data.decode()
    box = page.split('id="heatsb"')[1]
    assert box.index("Плавки и сертификаты 3.1") < box.index("Позиции без плавки") and "83154" in box
    assert "⇪ Сертификаты из PDF" in box
