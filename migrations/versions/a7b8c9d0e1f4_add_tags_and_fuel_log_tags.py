"""Add tags and fuel_log_tags

Tag names (vacation, business, ...) and the join table that puts them on fuel
logs. A fuel log can carry several; existing logs carry none. Tags have no
owner: everyone who can see a fuel log sees the same tags on it. The ``tags``
table is generic so other record types can be tagged later.

Revision ID: a7b8c9d0e1f4
Revises: f9a0b1c2d3e4
Create Date: 2026-12-29
"""
from alembic import op
import sqlalchemy as sa

revision = 'a7b8c9d0e1f4'
down_revision = 'f9a0b1c2d3e4'
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    tables = inspector.get_table_names()

    if 'tags' not in tables:
        op.create_table(
            'tags',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('name', sa.String(length=50), nullable=False),
            sa.Column('name_key', sa.String(length=200), nullable=False),
            sa.Column('created_at', sa.DateTime(), nullable=True),
        )
        op.create_index('ix_tags_name_key', 'tags', ['name_key'], unique=True)

    if 'fuel_log_tags' not in tables:
        op.create_table(
            'fuel_log_tags',
            sa.Column('fuel_log_id', sa.Integer(),
                      sa.ForeignKey('fuel_logs.id', ondelete='CASCADE'), primary_key=True),
            sa.Column('tag_id', sa.Integer(),
                      sa.ForeignKey('tags.id', ondelete='CASCADE'), primary_key=True),
        )
        op.create_index('ix_fuel_log_tags_tag_id', 'fuel_log_tags', ['tag_id'])


def downgrade():
    op.drop_index('ix_fuel_log_tags_tag_id', table_name='fuel_log_tags')
    op.drop_table('fuel_log_tags')
    op.drop_index('ix_tags_name_key', table_name='tags')
    op.drop_table('tags')
