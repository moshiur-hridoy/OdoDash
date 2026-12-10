"""Add Gotify server address and token to users (#28)

Revision ID: c4d5e6f7a8b0
Revises: b9e1f4a2c7d0
Create Date: 2026-12-10
"""
from alembic import op
import sqlalchemy as sa

revision = 'c4d5e6f7a8b0'
down_revision = 'b9e1f4a2c7d0'
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()
    cols = [c['name'] for c in sa.inspect(conn).get_columns('users')]
    if 'gotify_url' not in cols:
        op.add_column('users', sa.Column('gotify_url', sa.String(length=500), nullable=True))
    if 'gotify_token' not in cols:
        op.add_column('users', sa.Column('gotify_token', sa.String(length=200), nullable=True))


def downgrade():
    op.drop_column('users', 'gotify_token')
    op.drop_column('users', 'gotify_url')
