"""Link automatic reminders to their maintenance schedule (#72)

Adds the columns a schedule needs to raise one reminder per service cycle,
and the ones a reminder needs to be due at an odometer reading. All nullable:
existing reminders stay date reminders. The schedule link carries no database
constraint here because SQLite cannot add one to an existing table; the ORM
clears it when a schedule is deleted.

Revision ID: b9e1f4a2c7d0
Revises: d31b64f7a205
Create Date: 2026-12-08
"""
from alembic import op
import sqlalchemy as sa

revision = 'b9e1f4a2c7d0'
down_revision = 'd31b64f7a205'
branch_labels = None
depends_on = None


def _columns():
    return {
        'reminders': [
            sa.Column('maintenance_schedule_id', sa.Integer(), nullable=True),
            sa.Column('due_odometer', sa.Float(), nullable=True),
            sa.Column('due_by_date', sa.Boolean(), nullable=True),
        ],
        'maintenance_schedules': [
            sa.Column('reminded_key', sa.String(length=64), nullable=True),
        ],
    }


def upgrade():
    inspector = sa.inspect(op.get_bind())
    for table, columns in _columns().items():
        existing = {c['name'] for c in inspector.get_columns(table)}
        for column in columns:
            if column.name not in existing:
                op.add_column(table, column)


def downgrade():
    for table, columns in _columns().items():
        for column in columns:
            op.drop_column(table, column.name)
