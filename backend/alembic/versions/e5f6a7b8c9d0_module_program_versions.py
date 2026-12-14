"""версии программы: modules.program_code, modules.serves_new; v1 ANX/BOUND/REAL → *_V1 (#35)

Revision ID: e5f6a7b8c9d0
Revises: c7d8e9f0a1b2
Create Date: 2026-12-11

Версия контента программы — отдельная запись modules, чтобы начатые маршруты не переключались
посреди прохождения:
  * program_code — канонический код программы (content/programs.yaml), его видят клиенты;
  * serves_new — запись отдаётся новым зачислениям и показывается в каталоге (выставляет загрузчик
    контента по реестру; у существующих true).

По схеме (content/SCHEMA-v2.md) код модуля v2 равен коду программы, поэтому действующие v1-записи
ANX, BOUND, REAL переезжают на коды ANX_V1, BOUND_V1, REAL_V1, а освободившиеся коды займёт v2:
  1. строка modules копируется под новым кодом (program_code = прежний код);
  2. на неё переносятся недели, маркеры, аудио/тексты (коды ассетов получают сегмент `_V1_`,
     имена файлов не меняются), переводы, маршруты (enrollments) и дневник;
  3. итоговый продукт и постмодуль v1 удаляются — загрузчик пересоздаёт их из YAML;
  4. направления интейка временно смотрят на *_V1 и перепривязываются загрузчиком;
  5. старая строка удаляется — код освобождён, v2 создаст загрузчик на старте.
Ничего пользовательского не удаляется. Записи с другой схемой, чем v1, не трогаются.
"""
from alembic import op
import sqlalchemy as sa

revision = "e5f6a7b8c9d0"
down_revision = "c7d8e9f0a1b2"
branch_labels = None
depends_on = None

V1_PROGRAMS = ("ANX", "BOUND", "REAL")

# таблицы, у которых module_code — «дочерний» контент или данные пользователя: просто перепривязываем
REPOINT = ("module_weeks", "markers", "audio_assets", "text_assets", "module_translations",
           "enrollments", "journal_entries", "intake_directions")
# производный от YAML контент с первичным ключом module_code: удаляем, загрузчик создаст заново
DERIVED = ("final_product_template_translations", "final_product_templates",
           "postmodule_config_translations", "postmodule_config")


def _move_v1_rows() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    cols = [c["name"] for c in insp.get_columns("modules")]
    tables = set(insp.get_table_names())
    for code in V1_PROGRAMS:
        new = f"{code}_V1"
        row = bind.execute(sa.text("SELECT schema_version FROM modules WHERE code = :c"), {"c": code}).first()
        if row is None or row[0] != 1:
            continue
        if bind.execute(sa.text("SELECT 1 FROM modules WHERE code = :c"), {"c": new}).first():
            continue
        select_cols = ", ".join(":new" if c == "code" else c for c in cols)
        bind.execute(sa.text(f"INSERT INTO modules ({', '.join(cols)}) SELECT {select_cols} FROM modules WHERE code = :old"),
                     {"new": new, "old": code})
        bind.execute(sa.text("UPDATE modules SET program_code = :p, serves_new = :t WHERE code = :c"),
                     {"p": code, "t": True, "c": new})
        for t in DERIVED:
            if t in tables:
                bind.execute(sa.text(f"DELETE FROM {t} WHERE module_code = :c"), {"c": code})
        for t in REPOINT:
            if t in tables:
                bind.execute(sa.text(f"UPDATE {t} SET module_code = :new WHERE module_code = :old"),
                             {"new": new, "old": code})
        for t in ("audio_assets", "text_assets"):
            if t in tables:
                bind.execute(sa.text(f"UPDATE {t} SET code = replace(code, :a, :b) WHERE module_code = :c"),
                             {"a": f"_{code}_", "b": f"_{code}_V1_", "c": new})
        bind.execute(sa.text("DELETE FROM modules WHERE code = :c"), {"c": code})


def upgrade() -> None:
    with op.batch_alter_table("modules") as b:
        b.add_column(sa.Column("program_code", sa.String(length=16), nullable=True))
        b.add_column(sa.Column("serves_new", sa.Boolean(), nullable=False, server_default="1"))
    op.execute("UPDATE modules SET program_code = code WHERE program_code IS NULL")
    _move_v1_rows()


def downgrade() -> None:
    bind = op.get_bind()
    moved = bind.execute(sa.text("SELECT code FROM modules WHERE code IN ('ANX_V1', 'BOUND_V1', 'REAL_V1')")).fetchall()
    if moved:
        raise RuntimeError(
            "downgrade невозможен: v1-записи переименованы в *_V1, а их маршруты и дневник ссылаются на новые "
            "коды. Для отката верните БД из дампа, снятого до деплоя (restore.sh).")
    with op.batch_alter_table("modules") as b:
        b.drop_column("serves_new")
        b.drop_column("program_code")
