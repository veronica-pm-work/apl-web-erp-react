"""Карточка заказа (23.11.2026, решение владельца): заказ 26100 = все его изделия (части проекта, маршрутные карты /
BOM: 26100/01, 26100-02, 26100-2.2…), ITP заказа и Progress report — целиком и с разбивкой по изделиям.

Заказ отдельной таблицы не имеет: номер заказа — начало номера части проекта до «/», «-», «.» (как ITP), плюс части,
привязанные к ITP с этим номером. Открывают все, у кого есть карточка проекта или модули ITP / Progress report.
"""
import re

from flask import Blueprint, abort, redirect, render_template, url_for
from flask_login import current_user, login_required

from .menu import can
from .models import Itp, Project

bp = Blueprint("ord", __name__)


def order_base(number: str) -> str:
    """26100/01, 26100-02, 26100-2.2, 26100.01 → 26100."""
    return re.split(r"[/\-.\s]", (number or "").strip())[0] or (number or "")


def split_number(number: str) -> tuple:
    """«26120/01» → («26120», «01»); «26120-2.2» → («26120», «2.2»); «26120» → («26120», «»)."""
    n = (number or "").strip()
    base = order_base(n)
    return base, n[len(base) + 1:].strip() if len(n) > len(base) else ""


def compose_number(order_no: str, frac: str) -> str:
    """Номер изделия: заказ + дробь («26120» + «01» → «26120/01»)."""
    return f"{order_no}/{frac}" if frac else order_no


def order_projects(base: str) -> list:
    """Изделия заказа: части проекта с этим номером заказа и привязанные к ITP заказа."""
    out = {p.id: p for p in Project.query.all() if order_base(p.number) == base}
    itp = Itp.query.filter_by(number=base).first()
    if itp is not None:
        out.update({p.id: p for p in itp.projects})
    return sorted(out.values(), key=lambda p: p.number)


def order_itps(base: str, projects) -> list:
    """ITP заказа: с номером заказа и те, к которым привязаны его изделия (обычно один)."""
    found = {i.id: i for i in Itp.query.filter_by(number=base)}
    for p in projects:
        if p.itp_link is not None:
            found.setdefault(p.itp_link.itp_id, p.itp_link.itp)
    return list(found.values())


def _allowed() -> bool:
    from .views import CARD_MODULES

    return any(can(current_user, m) for m in (*CARD_MODULES, "itp", "prg", "bom"))


@bp.get("/order/<path:base>")
@login_required
def card(base):
    from .blanks import blank_progress
    from .itp import _next_action, visible
    from .production import _otk_progress, assembly_progress
    from .summary import project_stats

    if not _allowed():
        abort(403)
    base = order_base(base)
    main = Itp.query.filter_by(number=base).first()
    if main is not None and can(current_user, "itp") and main in visible(current_user, [main]):
        return redirect(url_for("itp.view", itp_id=main.id))  # карточка заказа = страница заказа (заказ и ITP — одно)
    projects = order_projects(base)
    itps = order_itps(base, projects)
    if not projects and not itps:
        abort(404)
    stats = project_stats()
    seen = visible(current_user, itps)
    rows = []
    for p in projects:
        st = stats[p.id]
        pr = p.products[0] if p.products else None
        rows.append({"p": p, "pr": pr, "itp": p.itp_link.itp if p.itp_link else None, "released": p.release is not None,
                     "launched": p.launch is not None, "brigade": [a.user for a in p.assignments],
                     "deadline": p.work_order.deadline if p.work_order else None, "bom": p.bom is not None,
                     "prog": [("Заготовка", blank_progress(p)), ("Детали ВК", [p.inspected_count, len(p.parts)]),
                              ("Сборки", assembly_progress(p)), ("Проверка ОТК", _otk_progress(p)),
                              ("Все работы", st.work)], "done": st.completed})
    prog = None
    if can(current_user, "prg"):
        from .progress import compute

        main_itp = next((i for i in itps if i.number == base and i in seen), None) or (seen[0] if seen else None)
        if main_itp is not None and main_itp.links:
            prog = {"itp": main_itp, "r": compute(main_itp, "ru")}
    customer = next((i.customer for i in itps if i.customer), "") or next(
        (r["pr"].partner for r in rows if r["pr"] is not None and r["pr"].partner), "")
    return render_template("order.html", base=base, rows=rows, itps=itps, seen=seen, prog=prog, customer=customer,
                           no_itp=[r for r in rows if r["itp"] is None], next_action=_next_action)


def order_link(number: str) -> str:
    return url_for("ord.card", base=order_base(number))
