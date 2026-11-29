"""contacts and products owned by a user

Contacts and products were shared by every account, so PO matching could link one user's order to
another user's supplier (and its email address) and forecast stock from another user's inventory.
Each row now belongs to one Clerk user, and SKUs are unique per user instead of globally.

Existing rows get the owner of whatever uses them: for contacts, the purchase orders, tasks and sent
messages that point at them; for products, the PO items and impact assessments. A row used by more
than one user, or by none, stops the upgrade with the ids to resolve by hand, rather than guessing an
owner, duplicating it or deleting it.

Downgrade drops the owners and restores the global unique SKU index, so it fails once two users share
a SKU.

Revision ID: 3d96690e00fa
Revises: 0468d0cc15bf
Create Date: 2026-11-29 01:25:35.194840

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
import sqlmodel


# revision identifiers, used by Alembic.
revision: str = '3d96690e00fa'
down_revision: Union[str, Sequence[str], None] = '0468d0cc15bf'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Every (contact id, owner) pair implied by what points at a contact.
CONTACT_USERS = """
    SELECT supplier_id AS row_id, user_id FROM purchase_orders
    UNION SELECT t.party_id, po.user_id FROM tasks t
        JOIN shipments s ON s.id = t.shipment_id JOIN purchase_orders po ON po.id = s.po_id
        WHERE t.party_id IS NOT NULL
    UNION SELECT m.recipient_id, po.user_id FROM messages_sent m
        JOIN shipments s ON s.id = m.shipment_id JOIN purchase_orders po ON po.id = s.po_id
        WHERE m.recipient_id IS NOT NULL
"""

# Every (product id, owner) pair implied by what points at a product.
PRODUCT_USERS = """
    SELECT i.product_id AS row_id, po.user_id FROM po_items i JOIN purchase_orders po ON po.id = i.po_id
    UNION SELECT a.product_id, po.user_id FROM impact_assessments a
        JOIN shipments s ON s.id = a.shipment_id JOIN purchase_orders po ON po.id = s.po_id
"""


# Give each row of `table` the one user its usage implies; stop with the offending ids otherwise.
def _backfill_owner(table: str, usage_sql: str) -> None:
    conn = op.get_bind()
    shared = conn.execute(
        sa.text(f"SELECT row_id FROM ({usage_sql}) u GROUP BY row_id HAVING count(DISTINCT user_id) > 1 ORDER BY 1")
    ).scalars().all()
    if shared:
        raise RuntimeError(f"{table} used by more than one user, give each user their own row first: ids {shared}")
    conn.execute(sa.text(f"UPDATE {table} t SET user_id = u.user_id FROM ({usage_sql}) u WHERE u.row_id = t.id"))
    unused = conn.execute(sa.text(f"SELECT id FROM {table} WHERE user_id IS NULL ORDER BY id")).scalars().all()
    if unused:
        raise RuntimeError(f"{table} used by no purchase order, so no owner can be inferred: ids {unused}")


def upgrade() -> None:
    """Add an owner to contacts and products, filled from their usage, and make SKUs unique per user."""
    op.add_column('contacts', sa.Column('user_id', sqlmodel.sql.sqltypes.AutoString(), nullable=True))
    op.add_column('products', sa.Column('user_id', sqlmodel.sql.sqltypes.AutoString(), nullable=True))
    _backfill_owner('contacts', CONTACT_USERS)
    _backfill_owner('products', PRODUCT_USERS)
    op.alter_column('contacts', 'user_id', nullable=False)
    op.alter_column('products', 'user_id', nullable=False)
    op.create_index(op.f('ix_contacts_user_id'), 'contacts', ['user_id'], unique=False)
    op.create_index(op.f('ix_products_user_id'), 'products', ['user_id'], unique=False)
    op.drop_index(op.f('ix_products_sku'), table_name='products')
    op.create_index(op.f('ix_products_sku'), 'products', ['sku'], unique=False)
    op.create_unique_constraint('uq_products_user_sku', 'products', ['user_id', 'sku'])


def downgrade() -> None:
    """Drop the owners and restore the global unique SKU index; fails if two users share a SKU."""
    op.drop_constraint('uq_products_user_sku', 'products', type_='unique')
    op.drop_index(op.f('ix_products_sku'), table_name='products')
    op.create_index(op.f('ix_products_sku'), 'products', ['sku'], unique=True)
    op.drop_index(op.f('ix_products_user_id'), table_name='products')
    op.drop_column('products', 'user_id')
    op.drop_index(op.f('ix_contacts_user_id'), table_name='contacts')
    op.drop_column('contacts', 'user_id')
