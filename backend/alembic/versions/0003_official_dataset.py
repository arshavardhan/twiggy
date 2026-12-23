"""Official Twiggy dataset: price_band, inferred allergens, allergen vocabulary of the source.

The source data names allergens in the singular (peanut, tree_nut). Stored user restrictions written with the
old plural names are renamed so every comparison uses one vocabulary.

Revision ID: 0003
Revises: 0002
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

# sesame / mustard are not recorded by the dataset: stored as "other:<name>" so they are treated as unverifiable
RENAMES = [("peanuts", "peanut"), ("tree_nuts", "tree_nut"), ("sesame", "other:sesame"), ("mustard", "other:mustard")]
COLUMNS = [("profiles", "allergens"), ("carts", "extra_allergens"), ("cart_items", "for_allergens"),
           ("group_items", "allergens")]


def _rename(pairs):
    for table, col in COLUMNS:
        for old, new in pairs:
            op.execute(f"UPDATE {table} SET {col} = array_replace({col}, '{old}', '{new}') "
                       f"WHERE {col} IS NOT NULL AND '{old}' = ANY({col})")


def upgrade() -> None:
    op.add_column("restaurants", sa.Column("price_band", sa.Integer(), nullable=True))
    op.add_column("dishes", sa.Column("inferred_allergens", postgresql.ARRAY(sa.String(40)),
                                      nullable=False, server_default="{}"))
    op.alter_column("profiles", "default_budget", existing_type=sa.Integer(), nullable=True)  # None = no limit
    _rename(RENAMES)


def downgrade() -> None:
    _rename([(n, o) for o, n in RENAMES])
    op.execute("UPDATE profiles SET default_budget = 500 WHERE default_budget IS NULL")
    op.alter_column("profiles", "default_budget", existing_type=sa.Integer(), nullable=False)
    op.drop_column("dishes", "inferred_allergens")
    op.drop_column("restaurants", "price_band")
