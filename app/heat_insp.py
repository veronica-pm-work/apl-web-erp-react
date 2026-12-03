"""«Плавки» — инспектор качества (ОТК) проверяет номера плавок по traceability (24.11.2026): части проектов, сколько
плавок заполнено, выгрузка маршрутки с плавками, отметка «Плавки проверены» (кто, когда, примечание).
Отмечает — пользователь с отметкой IT «инспектор качества (плавки)» (user_duty «heat_insp») или суперпользователь."""
import json
import os
import re
import shutil
import time
import uuid

from flask import Blueprint, abort, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user

from .extensions import db
from .heats import heat_status
from .menu import module_required
from .models import HeatCert, HeatCheck, Project
from .timeutil import now_utc

bp = Blueprint("heatinsp", __name__)


def may_sign(user) -> bool:
    from .otk import has_duty

    return user.is_super or has_duty(user, "heat_insp")


@bp.get("/heats")
@module_required("heats")
def index():
    from .qsp_migrate import archive_visible_ids, completed_project_ids

    arch = request.args.get("arch") == "1"
    closed, shown = completed_project_ids(), archive_visible_ids()
    from sqlalchemy.orm import selectinload

    from .models import Component, ComponentOperation, Product

    rows = []
    # одной выборкой: проекты → изделия → позиции → работы → записи плавок (раньше — по запросу на каждую строку: ~29 000
    # запросов на 60 проектов, страница считалась секундами; 04.12.2026)
    projects = Project.query.options(selectinload(Project.products).selectinload(Product.components)
                                     .selectinload(Component.ops).selectinload(ComponentOperation.record)
                                     ).order_by(Project.number)
    for p in projects:
        if not p.products or p.release is None:
            continue
        if (p.id in closed) != arch or (arch and p.id not in shown):
            continue
        st = heat_status(p)
        if st["total"]:
            heats = project_heats(p)
            with_cert = {c.heat_no for c in p.heat_certs}
            rows.append((p, {**st, "heats": heats, "cert_have": [h for h in heats if h in with_cert],
                             "cert_n": len(p.heat_certs)}))
    return render_template("heat_insp.html", rows=rows, arch=arch, can_sign=may_sign(current_user))


# ---------------------------------------------------------------- сертификаты 3.1 из PDF (02.12.2026)

def project_heats(project) -> list:
    """Номера плавок части проекта из ведомостей участков (ячейка может содержать несколько через «;»)."""
    seen = []
    for pr in project.products:
        for c in pr.components:
            for o in c.ops:
                if o.record is not None and o.record.heat_no:
                    for h in o.record.heat_no.split(";"):
                        h = h.strip()
                        if h and h not in seen:
                            seen.append(h)
    return seen


def _pdf_text(path: str) -> str:
    """Текст первых страниц PDF (сертификат — текстовый, столбец «Heat»); скан без текста — пустая строка."""
    import pdfplumber

    try:
        with pdfplumber.open(path) as pdf:
            return "\n".join((p.extract_text() or "") for p in pdf.pages[:5])
    except Exception:  # noqa: BLE001 — битый PDF: останется только имя файла
        return ""


_CERT_NO = [
    re.compile(r"(?i)(?:inspection\s+)?certificate\s*(?:no\.?|nr\.?|number|n[°o])\s*[:.\-]?\s*([A-Z0-9][A-Z0-9/._\-]{3,})"),
    re.compile(r"(?i)(?:zeugnis|abnahmepr[uü]fzeugnis|test\s+report|werkszeugnis|сертификат|свидетельство)\s*(?:nr\.?|no\.?|№|number)?\s*[:.\-]?\s*([A-Z0-9][A-Z0-9/._\-]{3,})"),
    re.compile(r"(?i)\b(?:cert\.?|doc\.?)\s*(?:no\.?|nr\.?|№)\s*[:.\-]?\s*([A-Z0-9][A-Z0-9/._\-]{3,})"),
]
_cert_no_cache: dict = {}
_OCR_NO = re.compile(r"(?i)cer\w{2,3}ficate\s*no\W{0,3}\s*([^\n]{4,60})")


def _find_cert_no(text: str, ocr: bool = False) -> str:
    if ocr:  # распознанный скан: «Certificate No: 30000828-4MM-1500MM/2025MTC» — пробелы внутри номера убираем
        m = _OCR_NO.search(text)
        return re.sub(r"\s+", "", m.group(1)).strip(".,;:") if m else ""
    for rx in _CERT_NO:
        m = rx.search(text)
        if m:
            return m.group(1).rstrip(".,;:")
    return ""


def _ocr_cert_no(path: str) -> str:
    """Скан сертификата (в PDF нет текста; страница может быть повёрнута): первая страница распознаётся в четырёх
    поворотах, пока не найдётся «Certificate No». Tesseract, без него — rapidocr (как для отчётов труб)."""
    import subprocess
    import tempfile

    import pypdfium2

    from .heat_tube import OcrMissing, _rapid_text, _tesseract

    try:
        cmd = _tesseract()
    except OcrMissing:
        cmd = ""
    pdf = pypdfium2.PdfDocument(path)
    img = pdf[0].render(scale=300 / 72).to_pil().convert("L")
    with tempfile.TemporaryDirectory() as td:
        for ang in (0, 90, 270, 180):
            png = os.path.join(td, f"r{ang}.png")
            img.rotate(ang, expand=True).save(png)
            text = ""
            if cmd:
                try:
                    text = subprocess.run([cmd, png, "stdout", "-l", "eng", "--psm", "6"], capture_output=True, text=True,
                                          timeout=90, encoding="utf-8", errors="replace").stdout
                except (OSError, subprocess.SubprocessError):
                    text = ""
            if not text:
                text = _rapid_text(png) or ""
            val = _find_cert_no(text, ocr=True)
            if val:
                return val
    return ""


def cert_number(cert, ocr: bool = True, until: float = 0) -> str:
    """Номер сертификата, напечатанный в PDF («Certificate No.», «Zeugnis Nr.» …); не найден — пустая строка.
    Текстовый PDF читается из текста, скан — распознаванием (OCR). Результат запоминается рядом с файлом
    (`<файл>.no`), чтобы не распознавать заново; в БД не пишется.
    ocr=False (страница проекта): берётся только запомненный номер (`<файл>.no`), PDF НЕ открывается вообще — страница
    раньше открывалась 167 с: на каждый сертификат шло распознавание (OCR), а после первого исправления — всё равно
    чтение текста каждого PDF (05.12.2026). until (time.monotonic()) — выгрузки читают PDF не дольше ~40 с за раз. Номер запоминается при прикреплении сертификата и при выгрузке «Сертификаты 3.1»."""
    key = (cert.id, cert.stored_name)
    if key in _cert_no_cache:
        return _cert_no_cache[key]
    path = os.path.join(_cert_dir(cert.project_id), cert.stored_name)
    side = path + ".no"
    val = ""
    try:
        if os.path.isfile(side):
            with open(side, encoding="utf-8") as f:
                val = f.read().strip()
        else:
            if not ocr or (until and time.monotonic() > until):
                return ""  # until — время на чтение вышло (выгрузки): остальные номера прочитает следующая выгрузка; номер не запомнен — читать PDF на странице нельзя; он появится после выгрузки «Сертификаты 3.1»
            text = _pdf_text(path)
            val = _find_cert_no(text) if text.strip() else _ocr_cert_no(path)
            if val:  # пустое не запоминаем: не было OCR / не прочиталось — попробуем снова
                with open(side, "w", encoding="utf-8") as f:
                    f.write(val)
    except Exception:  # noqa: BLE001 — нет файла / битый PDF / нет OCR: просто без номера
        val = ""
    _cert_no_cache[key] = val
    return val


def match_heats(heats, name: str, text: str) -> list:
    """[(плавка, где найдена)] — плавки части проекта, найденные в имени файла или тексте PDF (целое слово)."""
    out = []
    for h in heats:
        if len(h) < 3:
            continue
        pat = re.compile(r"(?<![A-Za-z0-9])" + re.escape(h) + r"(?![A-Za-z0-9])", re.I)
        if pat.search(name):
            out.append((h, "имя файла"))
        elif pat.search(text):
            out.append((h, "текст PDF"))
    return out


def _cert_dir(project_id: int) -> str:
    from .production_store import uploads_dir

    return uploads_dir("heatcert", str(project_id))


@bp.post("/heats/<int:project_id>/certs")
@module_required("heats")
def certs_upload(project_id):
    """«Сертификаты из PDF»: загрузка PDF → предпросмотр (какая плавка найдена в каком файле). Запись — кнопкой."""
    from .production_store import uploads_dir

    if not may_sign(current_user):
        abort(403)
    p = db.get_or_404(Project, project_id)
    files = [f for f in request.files.getlist("file") if f and f.filename]
    if not files:
        flash("Выберите PDF сертификатов.", "warning")
        return redirect(url_for("heatinsp.index"))
    heats = project_heats(p)
    token = uuid.uuid4().hex
    tmp = uploads_dir("heatcert_tmp", token)
    items = []
    for f in files[:100]:
        name = os.path.basename(f.filename.replace("\\", "/"))[:200]
        head = f.stream.read(5)
        f.stream.seek(0)
        if not name.lower().endswith(".pdf") or head != b"%PDF-":
            items.append({"name": name, "stored": "", "found": [], "note": "не PDF"})
            continue
        stored = f"{len(items)}.pdf"
        f.save(os.path.join(tmp, stored))
        text = _pdf_text(os.path.join(tmp, stored))
        items.append({"name": name, "stored": stored, "found": match_heats(heats, name, text),
                      "note": "" if text else "в PDF нет текста — плавка искалась только в имени файла"})
    with open(os.path.join(tmp, "items.json"), "w", encoding="utf-8") as fh:
        json.dump(items, fh, ensure_ascii=False)
    have = {(c.heat_no, c.original_name) for c in p.heat_certs}
    return render_template("heat_certs.html", project=p, token=token, items=items, heats=heats, have=have,
                           n_ok=sum(1 for i in items for h, _ in i["found"] if (h, i["name"]) not in have))


@bp.post("/heats/<int:project_id>/certs/<token>")
@module_required("heats")
def certs_apply(project_id, token):
    """«Прикрепить» после предпросмотра: сопоставление пересчитывается по текущим плавкам."""
    from .production_store import uploads_dir

    if not may_sign(current_user):
        abort(403)
    if not re.fullmatch(r"[0-9a-f]{32}", token):
        abort(404)
    p = db.get_or_404(Project, project_id)
    tmp = uploads_dir("heatcert_tmp", token)
    try:
        with open(os.path.join(tmp, "items.json"), encoding="utf-8") as fh:
            items = json.load(fh)
    except OSError:
        flash("Предпросмотр устарел — загрузите PDF ещё раз.", "warning")
        return redirect(url_for("heatinsp.index"))
    heats = project_heats(p)
    have = {(c.heat_no, c.original_name) for c in p.heat_certs}
    n, files = 0, 0
    for it in items:
        if not it["stored"]:
            continue
        path = os.path.join(tmp, it["stored"])
        text = _pdf_text(path)
        found = [(h, w) for h, w in match_heats(heats, it["name"], text) if (h, it["name"]) not in have]
        if not found:
            continue
        stored = f"{uuid.uuid4().hex}.pdf"
        shutil.copyfile(path, os.path.join(_cert_dir(p.id), stored))
        files += 1
        num = _find_cert_no(text) if text.strip() else ""
        if num:  # номер из текста PDF запоминаем сразу — страница проекта PDF больше не читает (05.12.2026)
            with open(os.path.join(_cert_dir(p.id), stored) + ".no", "w", encoding="utf-8") as fh:
                fh.write(num)
        for h, where in found:
            db.session.add(HeatCert(project_id=p.id, heat_no=h, original_name=it["name"], stored_name=stored,
                                    found_in=where, uploaded_by=current_user))
            n += 1
    db.session.commit()
    shutil.rmtree(tmp, ignore_errors=True)
    flash(f"{p.number}: сертификатов прикреплено к плавкам — {n} (файлов: {files})." if n
          else f"{p.number}: подходящих сертификатов нет — ничего не прикреплено.", "success" if n else "warning")
    return redirect(url_for("heatinsp.index"))


@bp.get("/heats/cert/<int:cert_id>")
@module_required("heats")
def cert_file(cert_id):
    c = db.get_or_404(HeatCert, cert_id)
    path = os.path.join(_cert_dir(c.project_id), os.path.basename(c.stored_name))
    if not os.path.isfile(path):
        abort(404)
    return send_file(path, as_attachment=False, download_name=c.original_name, mimetype="application/pdf")


@bp.post("/heats/cert/<int:cert_id>/delete")
@module_required("heats")
def cert_delete(cert_id):
    """Убрать привязку сертификата к плавке (файл удаляется, когда на него не осталось привязок)."""
    if not may_sign(current_user):
        abort(403)
    c = db.get_or_404(HeatCert, cert_id)
    pid, stored = c.project_id, c.stored_name
    db.session.delete(c)
    db.session.flush()
    if not HeatCert.query.filter_by(project_id=pid, stored_name=stored).count():
        try:
            os.remove(os.path.join(_cert_dir(pid), os.path.basename(stored)))
        except OSError:
            pass
    db.session.commit()
    flash("Сертификат откреплён от плавки.", "success")
    return redirect(url_for("heatinsp.index"))


@bp.post("/heats/<int:project_id>/check")
@module_required("heats")
def check(project_id):
    if not may_sign(current_user):
        abort(403)
    p = db.get_or_404(Project, project_id)
    if request.form.get("undo") == "1":
        if p.heat_check is not None:
            db.session.delete(p.heat_check)
            db.session.commit()
            flash(f"{p.number}: отметка «Плавки проверены» снята.", "success")
        return redirect(url_for("heatinsp.index"))
    if not heat_status(p)["complete"]:
        flash(f"{p.number}: плавки заполнены не у всех позиций — проверять ещё рано.", "warning")
        return redirect(url_for("heatinsp.index"))
    p.heat_check = p.heat_check or HeatCheck()
    p.heat_check.by, p.heat_check.at = current_user, now_utc()
    p.heat_check.note = " ".join((request.form.get("note") or "").split())[:500]
    db.session.commit()
    flash(f"{p.number}: плавки проверены по traceability.", "success")
    return redirect(url_for("heatinsp.index"))
