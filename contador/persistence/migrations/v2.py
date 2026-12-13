"""Add provenance and query indexes after frozen v1 in the caller's history."""

import sqlalchemy as sa
from alembic import op

KIND_CHECK = "kind IN ('standard', 'opening', 'adjustment', 'reversal')"
LINK_CHECK = (
    "(kind IN ('standard', 'opening') AND related_posting_id IS NULL) OR "
    "(kind IN ('adjustment', 'reversal') AND related_posting_id IS NOT NULL "
    "AND related_posting_id <> posting_id)"
)
OPENING_CHECK = (
    "kind <> 'opening' OR (reference IS NOT NULL AND btrim(reference) <> '')"
)
REVERSAL_INDEX = "contador_one_full_reversal"


def _extend_metadata(postings, lines) -> None:
    """Extend copied current metadata, leaving frozen v1 objects untouched."""
    postings.append_column(
        sa.Column("kind", sa.String(10), nullable=False, server_default="standard")
    )
    postings.append_column(sa.Column("related_posting_id", sa.Uuid(), nullable=True))
    postings.append_column(
        sa.Column(
            "recorded_at",
            sa.DateTime(timezone=True),
            nullable=True,
            server_default=sa.text("clock_timestamp()"),
        )
    )
    for name, condition in (
        ("contador_postings_kind", KIND_CHECK),
        ("contador_postings_link", LINK_CHECK),
        ("contador_postings_opening", OPENING_CHECK),
    ):
        postings.append_constraint(sa.CheckConstraint(condition, name=name))
    postings.append_constraint(
        sa.ForeignKeyConstraint(
            ["book_id", "related_posting_id"],
            ["contador_postings.book_id", "contador_postings.posting_id"],
            name="contador_postings_original",
        )
    )
    sa.Index(
        REVERSAL_INDEX,
        postings.c.book_id,
        postings.c.related_posting_id,
        unique=True,
        postgresql_where=sa.text("kind = 'reversal'"),
    )
    sa.Index(
        "contador_postings_effective",
        postings.c.book_id,
        postings.c.effective_date,
        postings.c.posting_id,
    )
    sa.Index("contador_lines_account", lines.c.book_id, lines.c.account_id)


def upgrade() -> None:
    """Preserve financial rows and unknown legacy recording times during upgrade."""
    op.add_column(
        "contador_postings",
        sa.Column("kind", sa.String(10), nullable=False, server_default="standard"),
    )
    op.add_column(
        "contador_postings", sa.Column("related_posting_id", sa.Uuid(), nullable=True)
    )
    # Add without a default first so historical recording times remain unknown.
    op.add_column(
        "contador_postings",
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.alter_column(
        "contador_postings", "recorded_at", server_default=sa.text("clock_timestamp()")
    )
    for name, condition in (
        ("contador_postings_kind", KIND_CHECK),
        ("contador_postings_link", LINK_CHECK),
        ("contador_postings_opening", OPENING_CHECK),
    ):
        op.create_check_constraint(name, "contador_postings", condition)
    op.create_foreign_key(
        "contador_postings_original",
        "contador_postings",
        "contador_postings",
        ["book_id", "related_posting_id"],
        ["book_id", "posting_id"],
    )
    op.create_index(
        REVERSAL_INDEX,
        "contador_postings",
        ["book_id", "related_posting_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'reversal'"),
    )
    op.create_index(
        "contador_postings_effective",
        "contador_postings",
        ["book_id", "effective_date", "posting_id"],
    )
    op.create_index(
        "contador_lines_account", "contador_lines", ["book_id", "account_id"]
    )


def downgrade() -> None:
    """Refuse loss of opening/correction provenance in an explicit online migration."""
    if op.get_context().as_sql:
        raise RuntimeError("Provenance guard requires an online downgrade.")
    # Hold the migration's DDL lock before inspecting data so concurrent writes
    # cannot add provenance between the check and removal of its columns.
    op.execute(sa.text("LOCK TABLE contador_postings IN ACCESS EXCLUSIVE MODE"))
    if op.get_bind().scalar(
        sa.text(
            "SELECT EXISTS (SELECT 1 FROM contador_postings "
            "WHERE kind <> 'standard' OR related_posting_id IS NOT NULL)"
        )
    ):
        raise RuntimeError("Cannot discard opening or correction provenance.")
    for name in (REVERSAL_INDEX, "contador_postings_effective"):
        op.drop_index(name, table_name="contador_postings")
    op.drop_index("contador_lines_account", table_name="contador_lines")
    for name in (
        "contador_postings_original",
        "contador_postings_opening",
        "contador_postings_link",
        "contador_postings_kind",
    ):
        op.drop_constraint(name, "contador_postings")
    for name in ("recorded_at", "related_posting_id", "kind"):
        op.drop_column("contador_postings", name)
