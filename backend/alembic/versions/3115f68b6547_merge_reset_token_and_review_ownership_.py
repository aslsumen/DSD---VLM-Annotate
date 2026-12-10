"""merge reset-token and review-ownership migration heads

Revision ID: 3115f68b6547
Revises: f2a7b3c9d1e4, f3c8b1a6d4e2
Create Date: 2026-12-10 14:38:09.506743

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '3115f68b6547'
down_revision: Union[str, Sequence[str], None] = ('f2a7b3c9d1e4', 'f3c8b1a6d4e2')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    pass


def downgrade() -> None:
    """Downgrade schema."""
    pass
