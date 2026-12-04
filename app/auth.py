"""Вход/выход и проверка ролей на сервере."""
from functools import wraps
from urllib.parse import urlparse

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user

from .extensions import login_manager
from .models import User

bp = Blueprint("auth", __name__)

login_manager.login_view = "auth.login"
login_manager.login_message = "Войдите, чтобы продолжить."
login_manager.login_message_category = "warning"


@login_manager.user_loader
def load_user(user_id):
    from .extensions import db

    return db.session.get(User, int(user_id))


def roles_required(*roles):
    """Пускает только перечисленные роли; иначе 403. Работает на сервере, а не в шаблоне."""

    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if current_user.role not in roles and not current_user.is_super:
                abort(403)
            return view(*args, **kwargs)

        return wrapped

    return decorator


def _is_safe_next(target: str | None) -> bool:
    """Редирект после входа только на внутренний путь (защита от open redirect)."""
    if not target:
        return False
    parsed = urlparse(target)
    return not parsed.scheme and not parsed.netloc and target.startswith("/") and not target.startswith("//")


@bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("main.home"))
    if request.method == "POST":
        from .substitute import tick as subst_tick

        subst_tick()  # замещения: роль заместителя должна быть актуальной в момент входа (04.12.2026)
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user = User.query.filter_by(username=username).first()
        if user and user.check_password(password):
            login_user(user)
            nxt = request.args.get("next")
            return redirect(nxt if _is_safe_next(nxt) else url_for("main.home"))
        flash("Неверный логин или пароль.", "danger")
    return render_template("login.html")


@bp.post("/logout")
@login_required
def logout():
    logout_user()
    return redirect(url_for("auth.login"))
