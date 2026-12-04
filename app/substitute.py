"""Замещение на время отсутствия (04.12.2026, решение владельца): IT назначает заместителя, логины не меняются.

На срок замещения заместитель под своим логином работает ПО РОЛИ отсутствующего: ему переходят `User.role`, роль в отделе,
подгруппа, «свои закладки» и обязанности. Роль в программе проверяется в сотне мест по полю `role`, поэтому передаётся
сама роль, а не права по отдельности. Собственная роль заместителя сохраняется (UserSubstitute.saved) и возвращается сама:
по окончании срока, кнопкой «Вернуть сейчас» или при ближайшей проверке (раз в час, при входе, на странице IT).
Отметки в программе пишутся на имя заместителя (видно, кто на самом деле нажал). Личные «скрытые модули» /
«только смотреть» (Setting mod.off.* / mod.ro.*) не передаются.

Нельзя: заместить суперпользователя или сотрудника IT, назначить заместителем IT / суперпользователя, назначить того, кто
уже замещает или уже замещается (цепочек нет), пересечь сроки у одного заместителя.
"""
import json
from datetime import date

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user

from .extensions import db
from .menu import module_required
from .models import (ROLE_IT, User, UserDuty, UserExtra, UserModule, UserOrg, UserProfile, UserRole, UserSubstitute)
from .timeutil import now_utc, to_local

bp = Blueprint("subst", __name__, url_prefix="/admin")


def today() -> date:
    return to_local(now_utc()).date()


# ---------------------------------------------------------------- передача и возврат роли

def _snapshot(u: User) -> dict:
    ur = db.session.get(UserRole, u.id)
    org = db.session.get(UserOrg, u.id)
    prof = db.session.get(UserProfile, u.id)
    return {"role": u.role, "user_role": ur.role_code if ur else None,
            "org": {"is_head": org.is_head, "subgroup_id": org.subgroup_id} if org else None,
            "profile": {"custom_modules": prof.custom_modules} if prof else None,
            "extra": db.session.get(UserExtra, u.id) is not None,
            "modules": [m.module for m in UserModule.query.filter_by(user_id=u.id)],
            "duties": [d.duty for d in UserDuty.query.filter_by(user_id=u.id)]}


def _write(u: User, s: dict) -> None:
    """Записать пользователю роль и закладки по снимку s (из _snapshot)."""
    u.role = s["role"]
    UserRole.query.filter_by(user_id=u.id).delete()
    if s["user_role"]:
        db.session.add(UserRole(user_id=u.id, role_code=s["user_role"]))
    UserOrg.query.filter_by(user_id=u.id).delete()
    if s["org"]:
        db.session.add(UserOrg(user_id=u.id, is_head=s["org"]["is_head"], subgroup_id=s["org"]["subgroup_id"]))
    prof = db.session.get(UserProfile, u.id)
    if s["profile"] is not None:
        if prof is None:
            db.session.add(UserProfile(user_id=u.id, custom_modules=s["profile"]["custom_modules"]))
        else:
            prof.custom_modules = s["profile"]["custom_modules"]
    elif prof is not None:
        prof.custom_modules = False
    UserExtra.query.filter_by(user_id=u.id).delete()
    if s["extra"]:
        db.session.add(UserExtra(user_id=u.id))
    UserModule.query.filter_by(user_id=u.id).delete()
    for m in s["modules"]:
        db.session.add(UserModule(user_id=u.id, module=m))
    UserDuty.query.filter_by(user_id=u.id).delete()
    for d in s["duties"]:
        db.session.add(UserDuty(user_id=u.id, duty=d))
    db.session.flush()


def check(absent: User, deputy: User, starts: date, ends: date, ignore_id=None) -> str:
    """Текст ошибки или пустая строка."""
    if absent is None or deputy is None:
        return "Выберите отсутствующего и заместителя."
    if absent.id == deputy.id:
        return "Заместитель не может быть тем же человеком."
    if ends < starts:
        return "Дата окончания раньше даты начала."
    for u in (absent, deputy):
        if u.role == ROLE_IT or u.is_super:
            return f"{u.display_name}: сотрудника IT и суперпользователя не замещают и не назначают заместителем."
    live = UserSubstitute.query.filter(UserSubstitute.state.in_(("plan", "active")))
    if ignore_id:
        live = live.filter(UserSubstitute.id != ignore_id)
    for s in live:
        if deputy.id in (s.deputy_id, s.absent_id):
            return f"{deputy.display_name} уже участвует в замещении (до {s.ends_on.strftime('%d.%m.%Y')}) — цепочек не делаем."
        if absent.id == s.deputy_id:
            return f"{absent.display_name} сам замещает другого — цепочек не делаем."
        if absent.id == s.absent_id and not (ends < s.starts_on or starts > s.ends_on):
            return f"{absent.display_name} уже замещают в эти даты."
    return ""


def apply(sub: UserSubstitute) -> None:
    deputy, absent = sub.deputy, sub.absent
    sub.saved = json.dumps(_snapshot(deputy))
    _write(deputy, _snapshot(absent))
    sub.state = "active"


def restore(sub: UserSubstitute) -> None:
    if sub.state == "active":
        _write(sub.deputy, json.loads(sub.saved or "{}"))
    sub.state, sub.ended_at = "done", now_utc()


def tick(now=None) -> int:
    """Начать наступившие и закончить истёкшие замещения. → сколько изменено."""
    d = to_local(now or now_utc()).date()
    n = 0
    for s in UserSubstitute.query.filter(UserSubstitute.state.in_(("plan", "active"))).order_by(UserSubstitute.id):
        if s.state == "active" and s.ends_on < d:
            restore(s)
            n += 1
        elif s.state == "plan" and s.starts_on <= d:
            if s.ends_on < d:  # срок прошёл, не начавшись
                s.state, s.ended_at = "done", now_utc()
            elif not check(s.absent, s.deputy, s.starts_on, s.ends_on, ignore_id=s.id):
                apply(s)
            else:
                continue
            n += 1
    if n:
        db.session.commit()
    return n


def active_for(user) -> UserSubstitute | None:
    """Действующее замещение, в котором user — заместитель (для полосы вверху страницы)."""
    return UserSubstitute.query.filter_by(deputy_id=user.id, state="active").first()


def banner_context() -> dict:
    if not current_user.is_authenticated:
        return {}
    s = active_for(current_user)
    return {"subst_banner": s} if s is not None else {}


# ---------------------------------------------------------------- страница IT

@bp.route("/substitutes", methods=["GET", "POST"])
@module_required("subst")
def index():
    tick()
    if request.method == "POST":
        try:
            starts = date.fromisoformat(request.form.get("starts") or today().isoformat())
            ends = date.fromisoformat(request.form.get("ends") or "")
        except ValueError:
            flash("Укажите даты начала и окончания.", "danger")
            return redirect(url_for("subst.index"))
        absent = db.session.get(User, request.form.get("absent", type=int) or 0)
        deputy = db.session.get(User, request.form.get("deputy", type=int) or 0)
        err = check(absent, deputy, starts, ends)
        if err:
            flash(err, "danger")
            return redirect(url_for("subst.index"))
        s = UserSubstitute(absent=absent, deputy=deputy, starts_on=starts, ends_on=ends, created_by=current_user,
                           note=" ".join((request.form.get("note") or "").split())[:200])
        db.session.add(s)
        db.session.flush()
        if starts <= today():
            apply(s)
        db.session.commit()
        flash(f"{deputy.display_name} замещает {absent.display_name} {'с ' + starts.strftime('%d.%m.%Y') if s.state == 'plan' else 'сейчас'}"
              f" до {ends.strftime('%d.%m.%Y')}. Пусть заместитель войдёт заново.", "success")
        return redirect(url_for("subst.index"))
    users = User.query.order_by(User.full_name, User.username).all()
    rows = UserSubstitute.query.order_by(UserSubstitute.id.desc()).limit(100).all()
    return render_template("admin_substitutes.html", users=users, rows=rows, today=today())


@bp.post("/substitutes/<int:sub_id>/end")
@module_required("subst")
def end(sub_id):
    s = db.get_or_404(UserSubstitute, sub_id)
    if s.state in ("plan", "active"):
        restore(s)
        db.session.commit()
        flash(f"Замещение закончено: {s.deputy.display_name} снова работает по своей роли. Пусть войдёт заново.", "success")
    return redirect(url_for("subst.index"))
