"""Add secondary tank and battery capacity columns to vehicles

Revision ID: f9a0b1c2d3e4
Revises: d5e6f7a8b9c1
Create Date: 2026-12-16
"""
from alembic import op
import sqlalchemy as sa


revision = 'f9a0b1c2d3e4'
down_revision = 'd5e6f7a8b9c1'
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()
    cols = {c['name'] for c in sa.inspect(conn).get_columns('vehicles')}
    with op.batch_alter_table('vehicles', schema=None) as batch_op:
        for col in ('secondary_tank_capacity', 'secondary_battery_capacity'):
            if col not in cols:
                batch_op.add_column(sa.Column(col, sa.Float(), nullable=True))


def downgrade():
    with op.batch_alter_table('vehicles', schema=None) as batch_op:
        batch_op.drop_column('secondary_battery_capacity')
        batch_op.drop_column('secondary_tank_capacity')
