"""
Source chat of the forwarded messages

Чат-источник пересланных сообщений

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-27 18:01:49.600534
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic / идентификаторы ревизии, используются Alembic
revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('message_groups', schema=None) as batch_op:
        batch_op.add_column(sa.Column('source_chat_id', sa.BigInteger(), nullable=True))
        batch_op.add_column(sa.Column('source_chat_title', sa.Text(), nullable=True))



def downgrade() -> None:
    with op.batch_alter_table('message_groups', schema=None) as batch_op:
        batch_op.drop_column('source_chat_title')
        batch_op.drop_column('source_chat_id')

