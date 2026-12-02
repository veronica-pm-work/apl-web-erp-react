"""Комментарий работника при отметке «сделано» на механике (02.12.2026): op_record.comment.

Новая колонка существующей таблицы — миграцией. Повторно безопасна: если колонка уже есть (база создана create_all по
новой модели), шаг пропускается.

Revision ID: mach0003
Revises: vk0002
Create Date: 2026-12-02
"""
import sqlalchemy as sa
from alembic import op

revision = "mach0003"
down_revision = "vk0002"
branch_labels = None
depends_on = None


def _cols(table):
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade():
    if "comment" not in _cols("op_record"):
        with op.batch_alter_table("op_record") as b:
            b.add_column(sa.Column("comment", sa.String(300), nullable=False, server_default=""))


def downgrade():
    if "comment" in _cols("op_record"):
        with op.batch_alter_table("op_record") as b:
            b.drop_column("comment")
