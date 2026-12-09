"""Record an outreach attempt without closing the case."""

import sqlalchemy as sa
from alembic import op

revision = "0002_outreach"
down_revision = "0001_m1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("cases", sa.Column("last_outreach", sa.Text()))
    op.execute("GRANT UPDATE (last_outreach) ON cases TO tendr_api")


def downgrade() -> None:
    op.drop_column("cases", "last_outreach")
