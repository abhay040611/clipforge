"""edit job kind

Revision ID: c32fb2721519
Revises: 673c2b1ece91
Create Date: 2026-11-28 10:49:57.910689

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c32fb2721519'
down_revision: Union[str, Sequence[str], None] = '673c2b1ece91'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint(op.f("ck_jobs_kind"), "jobs", type_="check")
    op.create_check_constraint("kind", "jobs", "kind IN ('ingest', 'analyze', 'moments', 'edit', 'render', 'export')")


def downgrade() -> None:
    op.execute("DELETE FROM jobs WHERE kind = 'edit'")
    op.drop_constraint(op.f("ck_jobs_kind"), "jobs", type_="check")
    op.create_check_constraint("kind", "jobs", "kind IN ('ingest', 'analyze', 'moments', 'render', 'export')")
