"""add oidc_sub to users

Revision ID: d5e6f7a8b9c1
Revises: c4d5e6f7a8b0
Create Date: 2026-12-16

"""
from alembic import op
import sqlalchemy as sa


revision = 'd5e6f7a8b9c1'
down_revision = 'c4d5e6f7a8b0'
branch_labels = None
depends_on = None

INDEX = 'ix_users_oidc_sub'


def upgrade():
    # Startup schema recovery may already have added the column, so check first.
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if 'users' not in inspector.get_table_names():
        return
    columns = {c['name'] for c in inspector.get_columns('users')}
    if 'oidc_sub' not in columns:
        with op.batch_alter_table('users', schema=None) as batch_op:
            batch_op.add_column(sa.Column('oidc_sub', sa.String(length=255), nullable=True))
    indexes = {i['name'] for i in sa.inspect(bind).get_indexes('users')}
    if INDEX not in indexes:
        op.create_index(INDEX, 'users', ['oidc_sub'], unique=True)


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if 'users' not in inspector.get_table_names():
        return
    indexes = {i['name'] for i in inspector.get_indexes('users')}
    if INDEX in indexes:
        op.drop_index(INDEX, table_name='users')
    columns = {c['name'] for c in inspector.get_columns('users')}
    if 'oidc_sub' in columns:
        with op.batch_alter_table('users', schema=None) as batch_op:
            batch_op.drop_column('oidc_sub')
