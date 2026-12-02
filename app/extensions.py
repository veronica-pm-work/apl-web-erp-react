"""Расширения Flask, создаются один раз и подключаются в create_app()."""
from flask_login import LoginManager
from flask_migrate import Migrate
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect

db = SQLAlchemy()
login_manager = LoginManager()
csrf = CSRFProtect()
migrate = Migrate()  # миграции схемы (Alembic, 24.11.2026): новые КОЛОНКИ существующих таблиц — только через миграции
