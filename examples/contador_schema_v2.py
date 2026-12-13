"""Embedding application revision following its frozen contador v1 revision."""

from contador.persistence.migrations import v2

revision = "client_contador_v2"
down_revision = "client_contador_v1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add provenance in the application's existing history and transaction."""
    v2.upgrade()


def downgrade() -> None:
    """Apply the guarded online removal of v2 metadata explicitly."""
    v2.downgrade()
