"""Создание трёх стартовых пользователей.

Логины и пароли берутся из .env (TECH_*, STORE_*, QC_*); если пароль не задан — запрашивается.
Запуск:   python seed.py            (существующих пользователей не трогает)
          python seed.py --reset    (сбрасывает пароли существующим)
"""
import argparse
import getpass
import os
import sys

from app import create_app
from app.extensions import db
from app.models import (ROLE_BLANK, ROLE_DESIGN, ROLE_IT, ROLE_LABELS, ROLE_LEAD, ROLE_MECH, ROLE_PM, ROLE_QC,
                        ROLE_STORE, ROLE_SUPPLY, ROLE_SVAR, ROLE_TECH, ROLE_WELD, User, UserModule, UserProfile)

USERS = [  # (роль, префикс переменных в .env, подпись)
    (ROLE_TECH, "TECH", "Технолог"),
    (ROLE_STORE, "STORE", "Кладовщик"),
    (ROLE_QC, "QC", "ОТК"),
]
# Остальные должности из каркаса APL Production — создаются, только если логин задан в .env
OPTIONAL_USERS = [
    (ROLE_PM, "PM"), (ROLE_LEAD, "LEAD"), (ROLE_BLANK, "BLANK"), (ROLE_MECH, "MECH"),
    (ROLE_WELD, "WELD"), (ROLE_SVAR, "SVAR"), (ROLE_IT, "IT"), (ROLE_DESIGN, "DESIGN"),
    (ROLE_SUPPLY, "SUPPLY"),
]
USERS += [(role, prefix, ROLE_LABELS[role]) for role, prefix in OPTIONAL_USERS
          if os.environ.get(f"{prefix}_USERNAME")]
MIN_PASSWORD = 8


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--reset", action="store_true", help="сбросить пароли существующим пользователям")
    args = parser.parse_args()

    app = create_app()
    with app.app_context():
        for role, prefix, label in USERS:
            username = (os.environ.get(f"{prefix}_USERNAME") or input(f"Логин ({label}): ")).strip()
            user = User.query.filter_by(username=username).first()
            if user and not args.reset:
                print(f"[пропуск] {label}: пользователь «{username}» уже есть")
                continue
            password = os.environ.get(f"{prefix}_PASSWORD") or getpass.getpass(f"Пароль ({label}, {username}): ")
            if len(password) < MIN_PASSWORD:
                print(f"Пароль для «{username}» короче {MIN_PASSWORD} символов — пользователь не создан.")
                return 1
            # оператор лазера (MECH) — отдел «Заготовительный участок», лично видит только «Лазерную резку»
            dept = ROLE_BLANK if role == ROLE_MECH else role
            if user is None:
                user = User(username=username, role=dept, full_name=label)
                db.session.add(user)
            user.role = dept
            user.set_password(password)
            if role == ROLE_MECH:
                db.session.flush()
                user.profile = user.profile or UserProfile(user_id=user.id, position=label)
                user.profile.custom_modules = True
                if not any(m.module == "laser" for m in user.own_modules):
                    user.own_modules.append(UserModule(module="laser"))
            print(f"[ок] {label}: «{username}»")
        db.session.commit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
