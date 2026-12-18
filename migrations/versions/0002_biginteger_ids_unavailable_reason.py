"""
BigInteger for the Telegram IDs (dialog_id, sender_id, message_id), the column files.unavailable_reason

BigInteger для ID Telegram (dialog_id, sender_id, message_id), столбец files.unavailable_reason

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-27 15:41:56.676727
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic / идентификаторы ревизии, используются Alembic
revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('dialogs', schema=None) as batch_op:
        batch_op.alter_column('dialog_id',
               existing_type=sa.INTEGER(),
               type_=sa.BigInteger(),
               existing_nullable=False)

    with op.batch_alter_table('files', schema=None) as batch_op:
        batch_op.add_column(sa.Column('unavailable_reason', sa.String(), nullable=True))
        batch_op.alter_column('message_id',
               existing_type=sa.INTEGER(),
               type_=sa.BigInteger(),
               existing_nullable=False)

    with op.batch_alter_table('message_groups', schema=None) as batch_op:
        batch_op.alter_column('sender_id',
               existing_type=sa.INTEGER(),
               type_=sa.BigInteger(),
               existing_nullable=True)
        batch_op.alter_column('dialog_id',
               existing_type=sa.INTEGER(),
               type_=sa.BigInteger(),
               existing_nullable=False)



def downgrade() -> None:
    with op.batch_alter_table('message_groups', schema=None) as batch_op:
        batch_op.alter_column('dialog_id',
               existing_type=sa.BigInteger(),
               type_=sa.INTEGER(),
               existing_nullable=False)
        batch_op.alter_column('sender_id',
               existing_type=sa.BigInteger(),
               type_=sa.INTEGER(),
               existing_nullable=True)

    with op.batch_alter_table('files', schema=None) as batch_op:
        batch_op.alter_column('message_id',
               existing_type=sa.BigInteger(),
               type_=sa.INTEGER(),
               existing_nullable=False)
        batch_op.drop_column('unavailable_reason')

    with op.batch_alter_table('dialogs', schema=None) as batch_op:
        batch_op.alter_column('dialog_id',
               existing_type=sa.BigInteger(),
               type_=sa.INTEGER(),
               existing_nullable=False)

