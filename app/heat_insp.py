"""«Плавки» — инспектор качества (ОТК) проверяет номера плавок по traceability (24.11.2026): части проектов, сколько
плавок заполнено, выгрузка маршрутки с плавками, отметка «Плавки проверены» (кто, когда, примечание).
Отмечает — пользователь с отметкой IT «инспектор качества (плавки)» (user_duty «heat_insp») или суперпользователь."""
import json
import os
import re
import shutil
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
    rows = []
    for p in Project.query.order_by(Project.number):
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


def cert_number(cert) -> str:
    """Номер сертификата, напечатанный в PDF («Certificate No.», «Zeugnis Nr.» …); не найден — пустая строка.
    Читается из текста PDF и запоминается на время работы программы; скан без текста номера не даёт."""
    key = (cert.id, cert.stored_name)
    if key in _cert_no_cache:
        return _cert_no_cache[key]
    val = ""
    try:
        text = _pdf_text(os.path.join(_cert_dir(cert.project_id), cert.stored_name))
        for rx in _CERT_NO:
            m = rx.search(text)
            if m:
                val = m.group(1).rstrip(".,;:")
                break
    except Exception:  # noqa: BLE001 — нет файла / битый PDF: просто без номера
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
        found = [(h, w) for h, w in match_heats(heats, it["name"], _pdf_text(path)) if (h, it["name"]) not in have]
        if not found:
            continue
        stored = f"{uuid.uuid4().hex}.pdf"
        shutil.copyfile(path, os.path.join(_cert_dir(p.id), stored))
        files += 1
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
