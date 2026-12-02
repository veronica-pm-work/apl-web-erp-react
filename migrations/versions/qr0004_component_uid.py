"""Индивидуальный номер детали для QR-наклейки (03.12.2026): component.uid (уникальный, пустой у старых позиций —
присваивается при первом открытии карточки детали).

Новая колонка существующей таблицы — миграцией. Повторно безопасна.

Revision ID: qr0004
Revises: mach0003
Create Date: 2026-12-03
"""
import sqlalchemy as sa
from alembic import op

revision = "qr0004"
down_revision = "mach0003"
branch_labels = None
depends_on = None


def _cols(table):
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def _idx(table):
    return {i["name"] for i in sa.inspect(op.get_bind()).get_indexes(table)}


def upgrade():
    if "uid" not in _cols("component"):
        with op.batch_alter_table("component") as b:
            b.add_column(sa.Column("uid", sa.String(16), nullable=True))
    if "ix_component_uid" not in _idx("component"):
        op.create_index("ix_component_uid", "component", ["uid"], unique=True)


def downgrade():
    if "ix_component_uid" in _idx("component"):
        op.drop_index("ix_component_uid", table_name="component")
    if "uid" in _cols("component"):
        with op.batch_alter_table("component") as b:
            b.drop_column("uid")
