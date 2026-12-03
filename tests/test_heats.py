"""Плавки (24.11.2026): «Плавки: N из M заполнено» на странице проекта, список позиций без плавки, кнопка «Выгрузить
маршрутку с плавками» только когда заполнены все, одно письмо технологу изделия и руководителю проекта."""
import io

from openpyxl import load_workbook

from app.extensions import db
from app.heats import heat_status
from app.models import ROLE_BLANK, ROLE_PM, Component, ComponentOperation, OpRecord, ProjectMember, User, UserContact
from tests.conftest import login
from tests.test_blanks import make_project, op_of
from tests.test_laser import add_user


def test_heats_status_export_and_one_mail(app, sent):
    p = make_project()
    # сборка и покупная — плавка не нужна
    pr = p.products[0]
    asm = Component(nr="1", code="ASM-1", name="Сборка", row_order=1)
    asm.ops.append(ComponentOperation(code="СБО", code_raw="СБО", seq=1))
    buy = Component(nr="2", code="BOLT", name="Болт", row_order=2)
    buy.ops.append(ComponentOperation(code="ПК", code_raw="ПК", seq=1))
    pr.components += [asm, buy]
    tech = User.query.filter_by(username="tech").one()
    pm = add_user("pm", ROLE_PM)
    db.session.add(ProjectMember(project=p, role_key="pm", user=pm))
    db.session.add_all([UserContact(user_id=tech.id, email="tech.me@apl.ee"), UserContact(user_id=pm.id, email="pm.me@apl.ee")])
    db.session.commit()
    p.files  # noqa: B018 — технолог изделия = загрузивший; в тесте его нет — добавим как команду
    db.session.add(ProjectMember(project=p, role_key="tech", user=tech))
    db.session.commit()

    st = heat_status(p)
    assert (st["filled"], st["total"]) == (0, 3) and not st["complete"]
    t = login(app, "tech")
    page = t.get(f"/projects/{p.id}").data.decode()
    assert "Плавки: 0 из 3 заполнено" in page and "703793619 поз.2" in page and "ASM-1" not in page.split("heatsb")[1][:4000]
    assert "disabled" not in page.split("heatsb")[1].split("</summary>")[0]   # 03.12.2026: выгрузка доступна всегда
    assert t.get(f"/projects/{p.id}/route-heats").status_code == 200

    # две плавки внесены, третья — через ведомость трубного лазера (рабочий участка)
    for nr, code, heat in (("111", "ЛР", "H-1"), ("85", "П", "H-2")):
        db.session.add(OpRecord(op=op_of(nr, code), heat_no=heat))
    db.session.commit()
    assert not any("плавок" in s for _, s, _ in sent)
    from tests.test_blanks import add_worker

    add_worker("tube", "tube")
    add_user("master", ROLE_BLANK)
    login(app, "master").post(f"/blanks/launch/{p.id}")
    login(app, "tube").post(f"/blanks/tube/{op_of('10', 'ТЛ').id}/heat", data={"heat": "H-3"})
    mails = [m for m in sent if "плавок" in m[1]]
    assert len(mails) == 1 and "tech.me@apl.ee" in mails[0][0] and "pm.me@apl.ee" in mails[0][0]
    # повторное сохранение — второго письма нет
    login(app, "tube").post(f"/blanks/tube/{op_of('10', 'ТЛ').id}/heat", data={"heat": "H-3"})
    assert len([m for m in sent if "плавок" in m[1]]) == 1

    page = t.get(f"/projects/{p.id}").data.decode()
    assert "Плавки: 3 из 3 заполнено" in page and "все заполнены" in page
    from app.models import HeatCert

    import os

    from app.heat_insp import _cert_dir

    db.session.add(HeatCert(project_id=p.id, heat_no="H-1", original_name="cert-H1.pdf", stored_name="x"))
    db.session.commit()
    os.makedirs(_cert_dir(p.id), exist_ok=True)
    with open(os.path.join(_cert_dir(p.id), "x.no"), "w", encoding="utf-8") as fh:
        fh.write("25-C-04711")
    r = t.get(f"/projects/{p.id}/route-heats")
    assert r.status_code == 200
    ws = load_workbook(io.BytesIO(r.data)).active
    rows = [[c.value for c in row] for row in ws.iter_rows()]
    head = next(r_ for r_ in rows if r_ and r_[0] == "Nr")
    col = head.index("Номер плавки")
    by_code = {r_[2]: r_[col] for r_ in rows if r_ and r_[2]}
    assert by_code["703793619 поз.2"] == "H-1" and by_code["703862983 поз.7"] == "H-3" and not by_code.get("ASM-1")
    ccol = head.index("Сертификат 3.1")
    cert = {r_[2]: r_[ccol] for r_ in rows if r_ and r_[2]}
    assert cert["703793619 поз.2"] == "25-C-04711" and cert["703862983 поз.7"] == "нет" and not cert.get("ASM-1")
    # мастеру выгрузка не положена (нет Excel / не технолог / не РП)
    assert login(app, "master").get(f"/projects/{p.id}/route-heats").status_code in (403, 302)


def test_heats_certs_table_and_xlsx(app):
    """03.12.2026: на странице проекта — таблица «Плавки и сертификаты 3.1», Excel доступен в любой момент."""
    from app.models import HeatCert

    p = make_project()
    db.session.add(OpRecord(op=op_of("111", "ЛР"), heat_no="H-1"))
    db.session.add(HeatCert(project_id=p.id, heat_no="H-1", original_name="cert H-1.pdf", stored_name="x.pdf"))
    db.session.commit()
    t = login(app, "tech")
    page = t.get(f"/projects/{p.id}").data.decode()
    assert "Плавки и сертификаты 3.1" in page and "cert H-1.pdf" in page
    r = t.get(f"/projects/{p.id}/heats-certs.xlsx")  # плавки внесены не у всех — выгрузка всё равно есть
    assert r.status_code == 200
    rows = [[c.value for c in row] for row in load_workbook(io.BytesIO(r.data)).active.iter_rows()]
    assert rows[0][6:] == ["Номер плавки", "№ сертификата", "Сертификат 3.1 (файл)"]
    assert any(x[6] == "H-1" and x[8] == "cert H-1.pdf" for x in rows)
    assert any(x[6] in (None, "") and x[8] in (None, "") for x in rows[1:])  # позиция без плавки
    add_user("master", ROLE_BLANK)
    assert login(app, "master").get(f"/projects/{p.id}/heats-certs.xlsx").status_code in (403, 302)


def test_cert_number_read_from_pdf_text(app):
    """03.12.2026: колонка «№ сертификата» — номер из текста PDF («Certificate No.», «Zeugnis Nr.»)."""
    import os
    from app.heat_insp import _cert_dir, cert_number
    from app.models import HeatCert
    from tests.test_dec02 import make_pdf

    p = make_project()
    db.session.add(OpRecord(op=op_of("111", "ЛР"), heat_no="H-1"))
    db.session.commit()
    with open(os.path.join(_cert_dir(p.id), "c1.pdf"), "wb") as f:
        f.write(make_pdf(["INSPECTION CERTIFICATE EN 10204 3.1", "Certificate No. 25-C-04711", "Heat H-1"]))
    c = HeatCert(project_id=p.id, heat_no="H-1", original_name="c.pdf", stored_name="c1.pdf")
    db.session.add(c)
    db.session.commit()
    assert cert_number(c) == "25-C-04711"
    page = login(app, "tech").get(f"/projects/{p.id}").data.decode()
    assert "<b>25-C-04711</b>" in page


def test_cert_number_from_scanned_rotated_pdf(app):
    """03.12.2026: сертификат-скан (страница повёрнута, текста нет) — номер читается распознаванием."""
    import os
    import shutil

    import pytest
    from PIL import Image, ImageDraw, ImageFont

    from app.heat_insp import _cert_dir, cert_number
    from app.models import HeatCert

    if not shutil.which("tesseract"):
        pytest.skip("нет Tesseract")
    p = make_project()
    img = Image.new("L", (1700, 1100), 255)
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("DejaVuSans.ttf", 44)
    except OSError:
        pytest.skip("нет шрифта")
    d.text((100, 100), "INSPECTION CERTIFICATE EN 10204 3.1", fill=0, font=font)
    d.text((100, 200), "Certificate No: 30000826-4MM-1500MM/2025MTC", fill=0, font=font)
    d.text((100, 300), "Certificate Date: 26.08.2025", fill=0, font=font)
    img.rotate(-90, expand=True).save(os.path.join(_cert_dir(p.id), "s1.pdf"), "PDF", resolution=150)
    c = HeatCert(project_id=p.id, heat_no="H-1", original_name="s.pdf", stored_name="s1.pdf")
    db.session.add(c)
    db.session.commit()
    num = cert_number(c)  # OCR может ошибиться в отдельном знаке — проверяем начало и конец
    assert num.startswith("30000826-4MM") and num.endswith("MTC")
    assert os.path.isfile(os.path.join(_cert_dir(p.id), "s1.pdf.no"))  # запомнено рядом с файлом


def test_project_page_never_runs_ocr_on_scanned_certs(app, monkeypatch):
    """05.12.2026: страница проекта открывалась 167 с — на каждый сертификат-скан шло распознавание в четырёх поворотах.
    Теперь страница OCR не запускает (номер читается при выгрузке «Сертификаты 3.1» и запоминается рядом с файлом)."""
    import os

    from PIL import Image

    from app import heat_insp
    from app.models import HeatCert

    heat_insp._cert_no_cache.clear()  # кэш номеров общий на процесс: чужие тесты тоже кладут в него (id повторяются)
    p = make_project()
    db.session.add(OpRecord(op=op_of("111", "ЛР"), heat_no="H-1"))
    db.session.commit()
    Image.new("L", (400, 300), 255).save(os.path.join(heat_insp._cert_dir(p.id), "scan_noocr.pdf"), "PDF")
    c = HeatCert(project_id=p.id, heat_no="H-1", original_name="s.pdf", stored_name="scan_noocr.pdf")
    db.session.add(c)
    db.session.commit()
    calls = []
    monkeypatch.setattr(heat_insp, "_ocr_cert_no", lambda path: calls.append(path) or "X-1")
    monkeypatch.setattr(heat_insp, "_pdf_text", lambda path: calls.append(path) or "")
    r = login(app, "tech").get(f"/projects/{p.id}")
    assert r.status_code == 200 and not calls  # ни распознавания, ни чтения PDF
    assert heat_insp.cert_number(c) == "X-1" and len(calls) == 2  # явный вызов (выгрузка): читает текст, затем распознаёт и запоминает
