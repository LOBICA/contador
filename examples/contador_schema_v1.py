"""Embedding application revision, placed in the application's existing history."""

from contador.persistence.migrations import v1

revision = "client_contador_v1"
down_revision = None  # Set to the embedding application's actual previous revision.
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the frozen library schema within the application's migration context."""
    v1.upgrade()


def downgrade() -> None:
    """Explicitly remove library tables when the application owns that decision."""
    v1.downgrade()
