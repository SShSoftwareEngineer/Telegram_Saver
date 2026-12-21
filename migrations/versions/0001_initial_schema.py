"""
Initial schema: the tables as they were before the migrations (created by `create_all`)

Начальная схема: таблицы в том виде, в каком они были до миграций (созданные через `create_all`)

Revision ID: 0001
Revises: 
Create Date: 2026-11-27 15:41:34.213957
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic / идентификаторы ревизии, используются Alembic
revision = '0001'
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('dialog_types',
    sa.Column('dialog_type_id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(), nullable=False),
    sa.PrimaryKeyConstraint('dialog_type_id'),
    sa.UniqueConstraint('name')
    )
    with op.batch_alter_table('dialog_types', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_dialog_types_dialog_type_id'), ['dialog_type_id'], unique=False)

    op.create_table('file_types',
    sa.Column('file_type_id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(), nullable=False),
    sa.Column('alt_text', sa.String(), nullable=False),
    sa.Column('default_ext', sa.String(), nullable=False),
    sa.Column('sign', sa.String(), nullable=False),
    sa.PrimaryKeyConstraint('file_type_id'),
    sa.UniqueConstraint('name')
    )
    with op.batch_alter_table('file_types', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_file_types_file_type_id'), ['file_type_id'], unique=False)

    op.create_table('tags',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('usage_count', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('tags', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_tags_id'), ['id'], unique=False)

    op.create_table('dialogs',
    sa.Column('dialog_id', sa.Integer(), nullable=False),
    sa.Column('title', sa.Text(), nullable=False),
    sa.Column('dialog_type_id', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['dialog_type_id'], ['dialog_types.dialog_type_id'], ),
    sa.PrimaryKeyConstraint('dialog_id')
    )
    with op.batch_alter_table('dialogs', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_dialogs_dialog_id'), ['dialog_id'], unique=True)

    op.create_table('message_groups',
    sa.Column('grouped_id', sa.String(), nullable=False),
    sa.Column('date', sa.DateTime(timezone=True), nullable=False),
    sa.Column('html', sa.Text(), nullable=True),
    sa.Column('plain_text', sa.Text(), nullable=True),
    sa.Column('truncated_text', sa.Text(), nullable=True),
    sa.Column('sender_id', sa.Integer(), nullable=True),
    sa.Column('selected', sa.Boolean(), nullable=False),
    sa.Column('dialog_id', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['dialog_id'], ['dialogs.dialog_id'], ),
    sa.PrimaryKeyConstraint('grouped_id')
    )
    with op.batch_alter_table('message_groups', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_message_groups_grouped_id'), ['grouped_id'], unique=True)

    op.create_table('files',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('message_id', sa.Integer(), nullable=False),
    sa.Column('file_path', sa.String(), nullable=False),
    sa.Column('size', sa.Integer(), nullable=True),
    sa.Column('grouped_id', sa.String(), nullable=False),
    sa.Column('file_type_id', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['file_type_id'], ['file_types.file_type_id'], ),
    sa.ForeignKeyConstraint(['grouped_id'], ['message_groups.grouped_id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('file_path')
    )
    with op.batch_alter_table('files', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_files_id'), ['id'], unique=False)

    op.create_table('message_group_tag_links',
    sa.Column('message_group_id', sa.String(), nullable=False),
    sa.Column('tag_id', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['message_group_id'], ['message_groups.grouped_id'], ),
    sa.ForeignKeyConstraint(['tag_id'], ['tags.id'], ),
    sa.PrimaryKeyConstraint('message_group_id', 'tag_id')
    )


def downgrade() -> None:
    op.drop_table('message_group_tag_links')
    with op.batch_alter_table('files', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_files_id'))

    op.drop_table('files')
    with op.batch_alter_table('message_groups', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_message_groups_grouped_id'))

    op.drop_table('message_groups')
    with op.batch_alter_table('dialogs', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_dialogs_dialog_id'))

    op.drop_table('dialogs')
    with op.batch_alter_table('tags', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_tags_id'))

    op.drop_table('tags')
    with op.batch_alter_table('file_types', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_file_types_file_type_id'))

    op.drop_table('file_types')
    with op.batch_alter_table('dialog_types', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_dialog_types_dialog_type_id'))

    op.drop_table('dialog_types')
