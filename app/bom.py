"""«BOM» — список деталей без работ (23.11.2026, решение владельца; образец files/ITP + PROGRES/BOM (1).xlsx).

* Загружают конструкторы и руководитель проекта (`bom.upload`). Колонки: №, DRAWING №, POS., DRW. TITLE,
  TYPE/STANDARD, MATERIAL, S, L, B, QTY TOTAL, LEVEL. Создаётся часть проекта (как маршрутка): изделие → позиции, но
  без работ. BOM привязывается к ITP или «ITP нет» — пустой ITP (как у маршрутки, itp.itp_for_upload).
* «Отправить в технологический отдел» → письмо главному технологу; он назначает технолога (`bom.tech`); технолог
  проставляет работы позициям (`bom.ops`, та же правка, что в маршрутке — production_store.edit_ops).
* «Чертежи выданы в производство» (views.project_release) — только когда у каждой позиции есть хотя бы одна работа.
* Вкладки: «Состав и работы» (с кодом материала из справочника товаров), «Сводная ведомость материала», «Раскрой
  профиля» — расчёт в app/bom_calc.py.
"""
import io
import re

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from openpyxl import load_workbook

from .excel_import import _to_text, norm
from .extensions import db
from .fields import can_edit
from .menu import module_required
from .models import ROLE_DESIGN, ROLE_TECH, BomInfo, Component, Product, Project, User
from .timeutil import now_utc

bp = Blueprint("bom", __name__)

COLS = {"no": ["№", "No", "Nr"], "drawing": ["DRAWING №", "DRAWING NO", "DRAWING"], "pos": ["POS.", "POS"],
        "title": ["DRW. TITLE", "TITLE"], "type": ["TYPE/STANDARD", "TYPE"], "material": ["MATERIAL"],
        "s": ["S"], "l": ["L"], "b": ["B"], "qty": ["QTY TOTAL", "QTY"], "level": ["LEVEL"]}


class BomError(ValueError):
    pass


def _num(v):
    v = (v or "").strip().replace(" ", "").replace(",", ".")
    try:
        return float(v) if v else None
    except ValueError:
        return None


def _fmt(x):
    return f"{x:g}" if x is not None else ""


def parse_bom(stream) -> dict:
    """Excel BOM → {"number": "26121/01", "name": корень, "rows": [{nr, code, name, type, material, s, l, b, qty,
    level, assembly, bought}]}."""
    try:
        wb = load_workbook(stream, read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001
        raise BomError("Файл не читается как Excel (.xlsx).") from exc
    try:
        rows = [[_to_text(v) for v in r] for r in wb.worksheets[0].iter_rows(values_only=True)]
    finally:
        wb.close()
    head = None
    for i, r in enumerate(rows[:30]):
        names = [norm(c) for c in r]
        if norm("DRAWING №") in names or norm("DRAWING") in names:
            head = i
            break
    if head is None:
        raise BomError("Не найдена строка заголовков BOM (колонка «DRAWING №»).")
    names = [norm(c) for c in rows[head]]
    idx = {}
    for key, variants in COLS.items():
        for v in variants:
            if norm(v) in names:
                idx[key] = names.index(norm(v))
                break
    if "drawing" not in idx or "qty" not in idx:
        raise BomError("В BOM нужны колонки «DRAWING №» и «QTY TOTAL».")
    out, root = [], ""
    for r in rows[head + 1:]:
        get = lambda k: (r[idx[k]] if k in idx and idx[k] < len(r) else "").strip()  # noqa: E731
        drw = get("drawing")
        if not drw:
            continue
        title, typ = get("title"), get("type")
        assembly = typ.upper() == "ASSEMBLY"
        s, l_, b = _num(get("s")), _num(get("l")), _num(get("b"))
        bought = not assembly and s is None and l_ is None and b is None
        lv_raw = get("level") or ""
        level = 1 if lv_raw in ("", "0") else len(lv_raw.split(".")) + 1
        pos = get("pos")
        code = drw if assembly or not pos else f"{drw} поз.{pos}"
        if not root and assembly:
            root = title.strip()
        out.append({"nr": get("no") or str(len(out) + 1), "code": code[:120], "name": title.strip()[:300], "type": typ[:300],
                    "material": get("material")[:300], "s": s, "l": l_, "b": b, "qty": _num(get("qty")),
                    "level": level, "assembly": assembly, "bought": bought})
    if not out:
        raise BomError("В BOM нет строк с номером чертежа.")
    first = out[0]["code"].split(" ")[0]
    m = re.match(r"^(\d{4,6})\.(\d{1,3})", first)
    number = f"{m.group(1)}/{m.group(2)}" if m else ""
    return {"number": number, "name": root, "rows": out}


def store_bom(project, data, user) -> int:
    """Позиции BOM в часть проекта: изделие «BOM», позиции без работ (существующие по (№, код) не трогаются)."""
    pr = Product.query.filter_by(project_id=project.id, code="BOM").first()
    if pr is None:
        pr = Product(project=project, code="BOM", name=data["name"][:300])
        db.session.add(pr)
    have = {(c.nr, c.code) for c in pr.components}
    added = 0
    for i, r in enumerate(data["rows"]):
        if (r["nr"], r["code"]) in have:
            continue
        blank = ""
        if r["l"] is not None and r["b"] is not None:
            blank = f"{_fmt(r['l'])}*{_fmt(r['b'])}"
        elif r["l"] is not None:
            blank = f"L={_fmt(r['l'])}"
        ctype = "06 Sborka" if r["assembly"] else ("01 Ostetud" if r["bought"] else "04 Detailid")
        pr.components.append(Component(nr=r["nr"][:20], code=r["code"], name=r["name"], material=r["material"],
                                       mat_note=r["type"], blank=blank[:120], qty=r["qty"], level=r["level"],
                                       ctype=ctype, row_order=i,
                                       note=f"S={_fmt(r['s'])}" if r["s"] is not None else ""))
        added += 1
    return added


# ---------------------------------------------------------------- страницы

def _visible_boms(archived=False):
    """Кто видит BOM (24.11.2026 — как в журнале и NDT): главный технолог — отправленные в ТО; технолог — назначенные
    ему; конструктор — загруженные им и где он конструктор; руководитель КО — все; руководитель проекта — свои и
    ничьи (pm_sees); остальные с модулем — все. BOM в архиве видит только тот, кто его загрузил
    (archived=True — только архив этого пользователя)."""
    q = BomInfo.query.join(Project, Project.id == BomInfo.project_id).order_by(Project.number)
    if archived:
        return [b for b in q if b.project.bom_archive is not None and b.uploaded_by_id == current_user.id]
    return [b for b in q if b.project.bom_archive is None and bom_seen(current_user, b)]


def see_all_grants() -> tuple:
    """Кому IT разрешил видеть все BOM без цепочки (24.11.2026): Setting bom.see_all.depts — коды отделов через запятую,
    bom.see_all.users — id пользователей. Модуль BOM в меню включается отдельно (права отдела / свои закладки)."""
    from .models import Setting

    def get(key):
        s = db.session.get(Setting, key)
        return [x for x in (s.value if s else "").split(",") if x]

    return set(get("bom.see_all.depts")), {int(x) for x in get("bom.see_all.users") if x.isdigit()}


def tech_made(b) -> bool:
    """BOM загрузил технолог или главный технолог (цепочка «вверх» — кнопка «Показать»)."""
    return b.uploaded_by is not None and b.uploaded_by.role in (ROLE_TECH, "techhead")


def bom_seen(user, b) -> bool:
    """Видит ли пользователь BOM (решения владельца 24.11.2026).
    * BOM конструктора / РП (в т.ч. предварительный расчёт РП): главный технолог — только отправленные в ТО; технолог —
      назначенные ему; конструктор — свои; руководитель КО — все; РП — свои и ничьи; остальные с модулем — все.
    * BOM технолога / главного технолога: загрузивший, назначенный технолог и главный технолог — сразу; после «Показать»
      — ещё маркетинг, РП (свои и ничьи), руководитель КО, IT."""
    from .itp import _is_head, pm_sees, project_designer_ids

    if b.uploaded_by_id == user.id:
        return True
    depts, users = see_all_grants()
    if user.role in depts or user.id in users:  # IT: «BOM — кто видит все BOM» («Права доступа»)
        return True
    r = user.role
    if tech_made(b):
        if r == "techhead":
            return True
        if r == ROLE_TECH:
            return b.tech_id == user.id
        if b.project.bom_shown is None:
            return False
        if r == "pm":
            return pm_sees(user, b.project)
        return r in ("marketing", "it") or _is_head(user, ROLE_DESIGN)
    if r == "techhead":
        return bool(b.sent_at)
    if r == ROLE_TECH:
        return b.tech_id == user.id
    if r == ROLE_DESIGN and not _is_head(user, ROLE_DESIGN):
        return user.id in project_designer_ids(b.project)
    if r == "pm":
        return pm_sees(user, b.project)
    return True


def _can_set_tech(b) -> bool:
    """Технолога BOM назначает главный технолог (bom.tech) или руководитель проекта — загрузивший BOM или РП ITP."""
    if not b.sent_at:
        return False
    if can_edit("bom", "tech"):
        return True
    if current_user.role != "pm" or not can_edit("bom", "upload"):
        return False
    itp = b.project.itp_link.itp if b.project.itp_link else None
    pm = itp.member("pm") if itp else None
    return b.uploaded_by_id == current_user.id or (pm is not None and pm.user_id == current_user.id)


def _get(project_id):
    b = db.session.get(BomInfo, project_id)
    if b is None or (b not in _visible_boms() and b not in _visible_boms(archived=True)):
        abort(404 if b is None else 403)
    return b


def _mail(project, kind, to, lid, **ctx):
    from . import notifications
    from .mailtpl import render

    if not to:
        return None
    base = notifications.current_app.config.get("BASE_URL") or request.host_url.rstrip("/")
    subject, body = render(lid, project=project.number, link=f"{base}/bom/{project.id}", **ctx)
    return notifications._send_once(project, kind, to, subject, body)


@bp.get("/bom")
@module_required("bom")
def index():
    from .itp import open_itps, visible

    arch = request.args.get("f") == "arch"
    rows = []
    for b in _visible_boms(archived=arch):
        comps = [c for pr in b.project.products for c in pr.components]
        rows.append({"b": b, "p": b.project, "total": len(comps), "with_ops": sum(1 for c in comps if c.ops)})
    return render_template("bom.html", rows=rows, b=None, can_upload=can_edit("bom", "upload"), arch=arch,
                           n_arch=len(_visible_boms(archived=True)), n_work=len(_visible_boms()),
                           itps=visible(current_user, open_itps()) if can_edit("bom", "upload") else [])


@bp.post("/bom/upload")
@module_required("bom")
def upload():
    from .itp import itp_for_upload, link_project, open_itps, visible

    if not can_edit("bom", "upload"):
        abort(403)
    f = request.files.get("file")
    if not f or not f.filename or not f.filename.lower().endswith(".xlsx"):
        flash("Выберите BOM в формате .xlsx.", "danger")
        return redirect(url_for("bom.index"))
    try:
        data = parse_bom(io.BytesIO(f.read()))
    except BomError as exc:
        flash(f"{f.filename}: {exc}", "danger")
        return redirect(url_for("bom.index"))
    # № изделия = № заказа + дробь (как у маршрутки); пусто — по чертежам (26121.01… → 26121 / 01)
    from .models import BomArchive, Itp
    from .order import compose_number, split_number

    auto_order, auto_frac = split_number(data["number"])
    order_no = " ".join((request.form.get("order_no") or auto_order).split())[:20]
    frac = " ".join((request.form.get("frac") or auto_frac).split()).strip("/-. ")[:20]
    if not order_no:
        flash("Не удалось определить № заказа по чертежам — впишите № заказа и дробь (например 26121 и 01).", "warning")
        return redirect(url_for("bom.index"))
    number = compose_number(order_no, frac)
    project = Project.query.filter_by(number=number).first()
    clash = project is not None and project.bom is None  # изделие уже загрузил технолог маршруткой
    if clash:
        k = 1
        while Project.query.filter_by(number=f"{number} · BOM {k}").first():
            k += 1
        number, project = f"{number} · BOM {k}", None
    choice = "none"
    created = project is None
    if created:
        project = Project(number=number, created_by=current_user)
        db.session.add(project)
        db.session.flush()
        project.bom = BomInfo(uploaded_by=current_user)
        if current_user.role == ROLE_TECH and not clash:
            # 25.11.2026: BOM технолога — тоже черновик: «Отправить руководителю проекта» → «Добавить в заказ»; работы
            # проставляет он сам (технолог BOM — он)
            project.bom.tech_id, project.bom.tech_set_by_id = current_user.id, current_user.id
        if clash:  # BOM в архив — видит только загрузивший
            project.bom_archive = BomArchive(by=current_user)
    n = store_bom(project, data, current_user)
    how = ""
    if project.itp_link is None and not clash:
        found = Itp.query.filter_by(number=order_no).first()
        itp, how = (found, "chosen") if found is not None else itp_for_upload(order_no, choice, current_user)
        link_project(project, itp, current_user, "bom" if how == "chosen" else "template")
    db.session.commit()
    if clash:
        flash(f"Изделие {compose_number(order_no, frac)} уже загружено технологом маршрутной картой — BOM не загружен в "
              f"работу и сохранён в вашем архиве ({number}).", "warning")
        return redirect(url_for("bom.view", project_id=project.id))
    msg = f"BOM {number}: {'загружен' if created else 'дополнен'}, позиций добавлено — {n}."
    if how == "chosen":
        msg += f" Привязан к заказу {project.itp_link.itp.number}."
    elif how == "found":
        msg += f" Заказ {project.itp_link.itp.number} уже был в базе — BOM привязан к нему."
    elif how == "created":
        msg += f" Создан шаблон заказа {project.itp_link.itp.number}."
    if project.itp_link is None:
        msg += " BOM не привязан к заказу — кнопка «Привязать к заказу» на странице BOM."
    if current_user.role == "pm":
        flash(msg + " Дальше — «Отправить в технологический отдел» (вы руководитель проекта — одобрять не нужно).",
              "success")
    else:
        flash(msg + " Дальше — «Отправить руководителю проекта»: он добавит BOM в заказ и передаст в технологический "
                    "отдел. Не нужен — «В архив» или «Удалить» (не отправленный BOM сам уходит в архив через 30 дней).",
              "success")
    return redirect(url_for("bom.view", project_id=project.id))


def _order_pm(b):
    itp = b.project.itp_link.itp if b.project.itp_link else None
    m = itp.member("pm") if itp is not None else None
    return m.user_id if m is not None else None


def is_order_pm(b) -> bool:
    """Руководитель проекта заказа этого BOM (или загрузивший BOM руководитель проекта)."""
    return current_user.role == "pm" and (_order_pm(b) == current_user.id or b.uploaded_by_id == current_user.id)


def can_request(b) -> bool:
    """«Отправить руководителю проекта» — загрузивший конструктор / технолог: BOM привязан к заказу, ещё не в ТО, не
    ждёт решения, не в архиве."""
    p = b.project
    req = p.order_add
    return (b.uploaded_by_id == current_user.id and current_user.role != "pm" and not b.sent_at and p.itp_link is not None
            and p.bom_archive is None and p.release is None and (req is None or req.decision == "reject"))


def can_delete(b) -> bool:
    """«Удалить» BOM: загрузивший (пока не отправлен и не ждёт решения) или руководитель проекта заказа; до выдачи в
    производство."""
    p = b.project
    if p.release is not None:
        return False
    if is_order_pm(b) or current_user.is_super:
        return True
    return b.uploaded_by_id == current_user.id and not b.sent_at and not (p.order_add and p.order_add.pending)


def can_done(b) -> bool:
    """«Сделано» — назначенный технолог BOM или главный технолог, BOM в ТО, до выдачи в производство."""
    return bool(b.sent_at) and b.project.release is None and (
        b.tech_id == current_user.id or current_user.role == "techhead" or current_user.is_super)


@bp.get("/bom/<int:project_id>")
@module_required("bom")
def view(project_id):
    from .itp import open_itps, visible
    from .views import release_blockers

    b = _get(project_id)
    p = b.project
    tab = request.args.get("tab", "list")
    comps = [c for pr in p.products for c in pr.components_sorted]
    from . import bom_calc

    try:
        kerf = max(0.0, min(20.0, float(request.args.get("kerf", 3))))
    except ValueError:
        kerf = 3.0
    codes = {r["c"].id: r for r in bom_calc.rows(p)} if tab == "list" else {}
    is_tech = current_user.role in (ROLE_TECH, "techhead") and can_edit("bom", "ops") and \
        (b.tech_id == current_user.id or current_user.role == "techhead")
    return render_template("bom.html", b=b, p=p, tab=tab, comps=comps, codes=codes, kerf=kerf,
                           summary=bom_calc.summary(p, kerf) if tab == "mat" else None,
                           cuts=bom_calc.cutting(p, kerf) if tab == "cut" else None,
                           # 25.11.2026: в ТО сразу отправляет только руководитель проекта; конструктор / технолог —
                           # «Отправить руководителю проекта» (он «Добавить в заказ»)
                           can_send=is_order_pm(b) and not b.sent_at and p.bom_archive is None,
                           can_request=can_request(b), can_delete=can_delete(b), can_done=can_done(b),
                           order_add=p.order_add,
                           can_archive=p.release is None and not b.sent_at and (
                               b.uploaded_by_id == current_user.id or is_order_pm(b)),
                           can_link=_can_link(b),
                           link_itps=visible(current_user, open_itps()) if _can_link(b) else [],
                           can_tech=_can_set_tech(b), can_show=can_show(b),
                           techs=User.query.filter_by(role=ROLE_TECH).order_by(User.full_name).all(),
                           can_ops=is_tech and p.release is None, can_release=is_tech,
                           blockers=len(release_blockers(p)))


def _can_link(b) -> bool:
    """Привязать BOM к ITP: кто загружает BOM (конструктор, РП) и главный технолог; до выдачи в производство."""
    return b.project.release is None and (can_edit("bom", "upload") or current_user.role == "techhead")


@bp.post("/bom/<int:project_id>/link")
@module_required("bom")
def link(project_id):
    """«Привязать к ITP» (или сменить ITP): выбранный ITP или «ITP нет» — ITP с этим номером, иначе пустой ITP.
    Пустой ITP, от которого BOM отвязали и к которому больше ничего не привязано, удаляется."""
    from .itp import itp_for_upload, link_project, open_itps, visible

    b = _get(project_id)
    if not _can_link(b):
        abort(403)
    p = b.project
    raw = (request.form.get("itp_id") or "").strip()
    if not raw:
        flash("Выберите заказ или «Заказа нет».", "warning")
        return redirect(url_for("bom.view", project_id=p.id))
    choice = "none" if raw == "none" else next((i for i in visible(current_user, open_itps()) if str(i.id) == raw), None)
    if choice is None:
        abort(400)
    old = p.itp_link.itp if p.itp_link else None
    itp, how = itp_for_upload(p.number, choice, current_user)
    if old is not None and old.id == itp.id:
        flash(f"BOM {p.number} уже привязан к заказу {itp.number}.", "warning")
        return redirect(url_for("bom.view", project_id=p.id))
    link_project(p, itp, current_user, "manual")
    db.session.flush()
    if old is not None and old.empty is not None and not old.links:
        db.session.delete(old)  # пустой ITP без маршруток больше не нужен
    db.session.commit()
    extra = {"found": " (заказ с этим номером уже был в базе)", "created": " — создан шаблон заказа"}.get(how, "")
    flash(f"BOM {p.number}: привязан к заказу {itp.number}{extra}.", "success")
    return redirect(url_for("bom.view", project_id=p.id))


@bp.post("/bom/<int:project_id>/send")
@module_required("bom")
def send(project_id):
    """Конструктор / РП: «Отправить в технологический отдел» — письмо главному технологу."""
    from .notifications import recipient

    b = _get(project_id)
    if not (is_order_pm(b) or current_user.is_super):  # 25.11.2026: конструктор — через руководителя проекта
        abort(403)
    if b.project.itp_link is None:
        flash(f"BOM {b.project.number}: сначала привяжите его к заказу.", "warning")
        return redirect(url_for("bom.view", project_id=b.project_id))
    if not b.sent_at:
        from .order_add import approve_self

        approve_self(b.project, "bom", current_user)  # руководитель проекта добавляет в заказ сам
        b.sent_at, b.sent_by = now_utc(), current_user
        if b.project.bom_archive is not None:
            db.session.delete(b.project.bom_archive)
        db.session.commit()
        m = _mail(b.project, "bom_sent", recipient("NOTIFY_TECHHEAD"), "bom_sent",
                  who=current_user.display_name, count=sum(len(pr.components) for pr in b.project.products))
        flash(f"BOM {b.project.number}: отправлен в технологический отдел — главный технолог назначит технолога."
              + (f" Письмо не ушло: {m.error}" if m is not None and m.status != "sent" else ""), "success")
    return redirect(url_for("bom.view", project_id=b.project_id))


def can_show(b) -> bool:
    """«Показать» BOM технолога: загрузивший технолог или главный технолог."""
    return tech_made(b) and b.project.bom_archive is None and (
        b.uploaded_by_id == current_user.id or current_user.role == "techhead")


@bp.post("/bom/<int:project_id>/show")
@module_required("bom")
def show(project_id):
    """«Показать» (undo=1 — «Скрыть»): BOM технолога видят маркетинг, руководители проектов, руководитель КО."""
    from .models import BomShown

    b = _get(project_id)
    if not can_show(b):
        abort(403)
    p = b.project
    if request.form.get("undo"):
        if p.bom_shown is not None:
            db.session.delete(p.bom_shown)
            flash(f"BOM {p.number}: скрыт — видят только технологический отдел.", "success")
    elif p.bom_shown is None:
        p.bom_shown = BomShown(by=current_user)
        flash(f"BOM {p.number}: показан — видят маркетинг, руководители проектов, руководитель КО.", "success")
    db.session.commit()
    return redirect(url_for("bom.view", project_id=p.id))


@bp.post("/bom/<int:project_id>/tech")
@module_required("bom")
def set_tech(project_id):
    """Главный технолог назначает технолога BOM."""
    from .itp import _personal

    b = _get(project_id)
    if not _can_set_tech(b):
        abort(403)
    u = User.query.filter_by(id=request.form.get("user_id", type=int) or -1, role=ROLE_TECH).first()
    if u is None:
        flash("Выберите технолога.", "warning")
        return redirect(url_for("bom.view", project_id=b.project_id, tab="team"))
    b.tech_id, b.tech_set_by_id = u.id, current_user.id
    db.session.commit()
    _mail(b.project, f"bom_tech:{u.id}", _personal(u), "bom_tech", who=u.display_name)
    flash(f"BOM {b.project.number}: технолог — {u.display_name}.", "success")
    return redirect(url_for("bom.view", project_id=b.project_id, tab="team"))


@bp.post("/bom/<int:project_id>/archive")
@module_required("bom")
def archive(project_id):
    """«В архив» (вместо отправки в ТО) — BOM видит только загрузивший; undo=1 — вернуть из архива."""
    from .models import BomArchive

    b = _get(project_id)
    if b.sent_at or b.project.release is not None or not (b.uploaded_by_id == current_user.id or is_order_pm(b)):
        abort(403)  # 25.11.2026: в архив — загрузивший или руководитель проекта заказа
    p = b.project
    if request.form.get("undo"):
        if p.bom_archive is not None:
            db.session.delete(p.bom_archive)
            flash(f"BOM {p.number}: возвращён из архива.", "success")
    elif p.bom_archive is None:
        p.bom_archive = BomArchive(by=current_user)
        flash(f"BOM {p.number}: в архиве — его видите только вы (BOM → «Архив»).", "success")
    db.session.commit()
    return redirect(url_for("bom.view", project_id=p.id))


@bp.post("/bom/<int:project_id>/request")
@module_required("bom")
def request_pm(project_id):
    """Конструктор / технолог: «Отправить руководителю проекта» — он «Добавить в заказ» (25.11.2026)."""
    from .models import BomShown
    from .order_add import request_add

    b = _get(project_id)
    if not can_request(b):
        abort(403)
    p = b.project
    if tech_made(b) and p.bom_shown is None:
        p.bom_shown = BomShown(by=current_user)  # руководитель проекта должен видеть BOM технолога
    request_add(p, "bom", current_user, request.form.get("note", ""))
    db.session.commit()
    flash(f"BOM {p.number}: отправлен руководителю проекта — он добавит его в заказ {p.itp_link.itp.number} и передаст "
          "в технологический отдел.", "success")
    return redirect(url_for("bom.view", project_id=p.id))


@bp.post("/bom/<int:project_id>/done")
@module_required("bom")
def done(project_id):
    """«Сделано» (технолог): у каждой позиции должна быть хотя бы одна работа — тогда BOM становится изделием (ещё не
    выданным в производство); undo=1 — снять (25.11.2026)."""
    from .models import BomDone
    from .views import release_blockers

    b = _get(project_id)
    if not can_done(b):
        abort(403)
    p = b.project
    if request.form.get("undo"):
        if p.bom_done is not None:
            db.session.delete(p.bom_done)
            db.session.commit()
            flash(f"BOM {p.number}: отметка «Сделано» снята.", "success")
        return redirect(url_for("bom.view", project_id=p.id))
    missing = release_blockers(p)
    if missing:
        flash(f"BOM {p.number}: у {len(missing)} позиций нет ни одной работы — «Сделано» нельзя. Позиции: "
              + ", ".join(c.code for c in missing[:8]) + ("…" if len(missing) > 8 else ""), "danger")
        return redirect(url_for("bom.view", project_id=p.id))
    if p.bom_done is None:
        p.bom_done = BomDone(by=current_user)
        db.session.commit()
    flash(f"BOM {p.number}: сделано — работы проставлены у всех позиций; теперь это изделие. В производство — "
          "«Чертежи выданы в производство».", "success")
    return redirect(url_for("bom.view", project_id=p.id))


@bp.post("/bom/<int:project_id>/delete")
@module_required("bom")
def delete(project_id):
    """«Удалить» BOM — исчезает из системы (загрузивший до отправки или руководитель проекта заказа; 25.11.2026)."""
    from .views import delete_project_data

    b = _get(project_id)
    if not can_delete(b):
        abort(403)
    number = b.project.number
    old = b.project.itp_link.itp if b.project.itp_link else None
    delete_project_data(b.project)
    db.session.flush()
    if old is not None and old.empty is not None and not old.links:
        db.session.delete(old)  # пустой шаблон заказа без изделий больше не нужен
    db.session.commit()
    flash(f"BOM {number} удалён.", "success")
    return redirect(url_for("bom.index"))


@bp.post("/bom/<int:project_id>/ops")
@module_required("bom")
def save_ops(project_id):
    """Технолог проставляет работы позициям: поля ops-<id позиции> («ЛР, Г, СБО»); bought=1 — покупным «ПК»."""
    from .production_store import edit_ops

    b = _get(project_id)
    if not (can_edit("bom", "ops") and (b.tech_id == current_user.id or current_user.role == "techhead")):
        abort(403)
    comps = {c.id: c for pr in b.project.products for c in pr.components}
    changed = 0
    if request.form.get("bought") == "1":
        for c in comps.values():
            if (c.ctype or "").startswith("01") and not c.ops:
                changed += edit_ops(c, "ПК", current_user.display_name)["changed"]
    for name, raw in request.form.items():
        m = re.match(r"^ops-(\d+)$", name)
        if m and int(m.group(1)) in comps:
            c = comps[int(m.group(1))]
            if raw.strip() != ", ".join(o.code_raw for o in c.ops_sorted):
                changed += edit_ops(c, raw, current_user.display_name)["changed"]
    db.session.commit()
    flash(f"BOM {b.project.number}: работы сохранены, изменено позиций — {changed}.", "success")
    return redirect(url_for("bom.view", project_id=b.project_id))


@bp.get("/bom/<int:project_id>/xlsx")
@module_required("bom")
def export_xlsx(project_id):
    """Excel: «Сводная ведомость материала» и «Раскрой профиля» (новый файл)."""
    from datetime import date

    from flask import send_file
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    from . import bom_calc

    b = _get(project_id)
    p = b.project
    try:
        kerf = max(0.0, min(20.0, float(request.args.get("kerf", 3))))
    except ValueError:
        kerf = 3.0
    head = PatternFill("solid", fgColor="1F5FA8")
    wb = Workbook()
    ws = wb.active
    ws.title = "Сводная ведомость"
    ws.append([f"Сводная ведомость материала · BOM {p.number}"])
    ws["A1"].font = Font(bold=True, size=13, color="1F5FA8")
    ws.append(["Длина поставки профиля 6 м (деталь длиннее 6 м — 12 м); ширина реза, мм:", kerf])
    ws.append([])
    cols = ["Вид", "Профиль / позиция", "Материал", "Код в справочнике", "Наименование в справочнике", "Ед.", "Нетто",
            "С учётом раскроя", "Масса, кг", "Плотность", "Как посчитано"]
    ws.append(cols)
    for i in range(1, len(cols) + 1):
        c = ws.cell(row=4, column=i)
        c.fill, c.font = head, Font(color="FFFFFF", bold=True)
    for x in bom_calc.summary(p, kerf):
        g = x["goods"]
        ws.append([x["kind"], x["prof"], x["mat"], (g.code + ("" if x["exact"] else " ?")) if g else "",
                   g.name if g else "", x["unit"], round(x["net"], 3), round(x["need"], 3),
                   round(x["kg"], 1) if x["kg"] else None, x.get("rho"),
                   "; ".join(t for t in (x.get("sheet_note"), x.get("formula") or (
                       f"{x['bars']} × {x['stock'] / 1000:g} м" if x.get("bars") else "")) if t)])
    for i, w in enumerate([14, 30, 12, 24, 40, 6, 10, 14, 10, 10, 30], 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws2 = wb.create_sheet("Раскрой профиля")
    ws2.append(["Профиль", "Материал", "Код", "Длина поставки, мм", "№ заготовки", "Детали (длина, мм)", "Остаток, мм"])
    for i in range(1, 8):
        c = ws2.cell(row=1, column=i)
        c.fill, c.font = head, Font(color="FFFFFF", bold=True)
    for g in bom_calc.cutting(p, kerf):
        code = (g["goods"].code + ("" if g["exact"] else " ?")) if g["goods"] else ""
        for n, bar in enumerate(g["bars"], 1):
            ws2.append([g["prof"], g["mat"], code, g["stock"], n, " + ".join(f"{ln:g}" for ln, _ in bar["cuts"]),
                        round(bar["rest"])])
        for ln, cd in g["too_long"]:
            ws2.append([g["prof"], g["mat"], code, g["stock"], "—", f"{ln:g} ({cd}) — длиннее 12 м", None])
    for i, w in enumerate([30, 12, 24, 16, 12, 50, 12], 1):
        ws2.column_dimensions[get_column_letter(i)].width = w
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    name = re.sub(r"[^\w\-]+", "_", f"BOM_{p.number}_material")
    return send_file(buf, as_attachment=True, download_name=f"{name}_{date.today():%Y-%m-%d}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
