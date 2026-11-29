"""po number unique per user

PO numbers come from each customer's own system, so uniqueness is per user, not global.
Downgrade restores the global unique index, so it fails once two users share a PO number;
that refusal is deliberate (merge or renumber those POs first).

Revision ID: 0468d0cc15bf
Revises: 660054e7fc4d
Create Date: 2026-11-29 00:56:26.125561

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
import sqlmodel


# revision identifiers, used by Alembic.
revision: str = '0468d0cc15bf'
down_revision: Union[str, Sequence[str], None] = '660054e7fc4d'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Make po_number unique per user: a plain index for lookups plus a (user_id, po_number) constraint."""
    op.drop_index(op.f('ix_purchase_orders_po_number'), table_name='purchase_orders')
    op.create_index(op.f('ix_purchase_orders_po_number'), 'purchase_orders', ['po_number'], unique=False)
    op.create_unique_constraint('uq_purchase_orders_user_po_number', 'purchase_orders', ['user_id', 'po_number'])


def downgrade() -> None:
    """Restore the global unique index; fails if two users share a PO number."""
    op.drop_constraint('uq_purchase_orders_user_po_number', 'purchase_orders', type_='unique')
    op.drop_index(op.f('ix_purchase_orders_po_number'), table_name='purchase_orders')
    op.create_index(op.f('ix_purchase_orders_po_number'), 'purchase_orders', ['po_number'], unique=True)
