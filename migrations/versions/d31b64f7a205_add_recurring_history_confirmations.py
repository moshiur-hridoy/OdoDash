"""Remember accepted past-payment previews until they expire."""
from alembic import op
import sqlalchemy as sa

revision = 'd31b64f7a205'
down_revision = 'c4f7a1d9b802'
branch_labels = None
depends_on = None


def upgrade():
    # Startup schema recovery can create new tables before Alembic runs.
    if not sa.inspect(op.get_bind()).has_table('recurring_history_confirmations'):
        op.create_table(
            'recurring_history_confirmations',
            sa.Column('nonce', sa.String(32), primary_key=True),
            sa.Column('expires_at', sa.DateTime(), nullable=False, index=True),
        )


def downgrade():
    op.drop_table('recurring_history_confirmations')
