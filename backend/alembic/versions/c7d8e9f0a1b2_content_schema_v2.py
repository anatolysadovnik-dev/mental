"""content schema v2 (стандарт VERGE 2.0)

Revision ID: c7d8e9f0a1b2
Revises: a1b2c3d4e5f7
Create Date: 2026-11-30

Схема контента v2 (content/SCHEMA-v2.md, задача #34) живёт рядом с v1 — ни одна
существующая строка не меняется:
  * modules: schema_version (1 по умолчанию), source, program_test, blocks;
  * module_weeks.blocks, module_days.task_steps/blocks — доп. блоки и задание из шагов;
  * audio_assets.script — сценарий аудио для записи;
  * text_variants.parts — текстовая практика по частям для пары дней;
  * selfcheck_results.answers — ответы на вопросы недели (v2 хранит ответы, без зон);
  * program_test_results — ответы на входной/финальный тест программы.
"""
from alembic import op
import sqlalchemy as sa

revision = "c7d8e9f0a1b2"
down_revision = "a1b2c3d4e5f7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("modules") as b:
        b.add_column(sa.Column("schema_version", sa.Integer(), nullable=False, server_default="1"))
        b.add_column(sa.Column("source", sa.JSON(), nullable=True))
        b.add_column(sa.Column("program_test", sa.JSON(), nullable=True))
        b.add_column(sa.Column("blocks", sa.JSON(), nullable=True))
    with op.batch_alter_table("module_weeks") as b:
        b.add_column(sa.Column("blocks", sa.JSON(), nullable=True))
    with op.batch_alter_table("module_days") as b:
        b.add_column(sa.Column("task_steps", sa.JSON(), nullable=True))
        b.add_column(sa.Column("blocks", sa.JSON(), nullable=True))
    with op.batch_alter_table("audio_assets") as b:
        b.add_column(sa.Column("script", sa.Text(), nullable=True))
    with op.batch_alter_table("text_variants") as b:
        b.add_column(sa.Column("parts", sa.JSON(), nullable=True))
    with op.batch_alter_table("selfcheck_results") as b:
        b.add_column(sa.Column("answers", sa.JSON(), nullable=True))

    op.create_table(
        "program_test_results",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("enrollment_id", sa.Integer(), sa.ForeignKey("enrollments.id"), nullable=False),
        sa.Column("kind", sa.String(length=8), nullable=False),
        sa.Column("answers", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("enrollment_id", "kind", name="uq_program_test_result_kind"),
    )
    op.create_index("ix_program_test_results_enrollment_id", "program_test_results", ["enrollment_id"])


def downgrade() -> None:
    op.drop_index("ix_program_test_results_enrollment_id", table_name="program_test_results")
    op.drop_table("program_test_results")
    with op.batch_alter_table("selfcheck_results") as b:
        b.drop_column("answers")
    with op.batch_alter_table("text_variants") as b:
        b.drop_column("parts")
    with op.batch_alter_table("audio_assets") as b:
        b.drop_column("script")
    with op.batch_alter_table("module_days") as b:
        b.drop_column("blocks")
        b.drop_column("task_steps")
    with op.batch_alter_table("module_weeks") as b:
        b.drop_column("blocks")
    with op.batch_alter_table("modules") as b:
        b.drop_column("blocks")
        b.drop_column("program_test")
        b.drop_column("source")
        b.drop_column("schema_version")
