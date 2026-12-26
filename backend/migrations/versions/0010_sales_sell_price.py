"""Цена продажи из поля sellPrice (Uzum отдаёт её так, а не sellerPrice).

Revision ID: 0010
Revises: 0009
"""
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "UPDATE sales SET seller_price = (raw->>'sellPrice')::bigint "
        "WHERE seller_price = 0 AND raw ? 'sellPrice' AND (raw->>'sellPrice') ~ '^[0-9]+$'"
    )
    # отмены до получения — не возвраты
    op.execute("DELETE FROM sale_returns WHERE sale_id IN (SELECT id FROM sales WHERE status = 'CANCELED')")


def downgrade() -> None:
    pass
