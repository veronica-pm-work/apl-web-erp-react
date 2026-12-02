"""Детали ВК партиями (24.11.2026): part.material (деталь = чертёж + материал, уникальность по трём полям),
part_check.qty (сколько штук проверено), part_check.note -> Text (акт ОТК).

Новые таблицы part_receipt, part_reorder, part_issue_lot, part_exclude создаёт db.create_all().
Миграция повторно безопасна: если колонка уже есть (база создана create_all по новым моделям) — шаг пропускается.

Revision ID: vk0002
Revises: base0001
Create Date: 2026-11-24
"""
import sqlalchemy as sa
from alembic import op

revision = "vk0002"
down_revision = "base0001"
branch_labels = None
depends_on = None


def _cols(table):
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def _uniques(table):
    return {u["name"] for u in sa.inspect(op.get_bind()).get_unique_constraints(table)}


def upgrade():
    if "material" not in _cols("part"):
        old = "uq_part_project_drawing" in _uniques("part")
        with op.batch_alter_table("part", recreate="always") as b:
            b.add_column(sa.Column("material", sa.String(200), nullable=False, server_default=""))
            if old:
                b.drop_constraint("uq_part_project_drawing", type_="unique")
            b.create_unique_constraint("uq_part_project_drawing_mat", ["project_id", "drawing_no", "material"])
    if "qty" not in _cols("part_check"):
        with op.batch_alter_table("part_check", recreate="always") as b:
            b.add_column(sa.Column("qty", sa.Float(), nullable=True))
            b.alter_column("note", type_=sa.Text(), existing_type=sa.String(500))


def downgrade():
    with op.batch_alter_table("part_check", recreate="always") as b:
        b.drop_column("qty")
        b.alter_column("note", type_=sa.String(500), existing_type=sa.Text())
    with op.batch_alter_table("part", recreate="always") as b:
        b.drop_constraint("uq_part_project_drawing_mat", type_="unique")
        b.create_unique_constraint("uq_part_project_drawing", ["project_id", "drawing_no"])
        b.drop_column("material")
