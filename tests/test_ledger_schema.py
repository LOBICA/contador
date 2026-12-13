import io

import pytest


def test_offline_downgrade_cannot_bypass_provenance_guard():
    pytest.importorskip("sqlalchemy")
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    from contador.persistence.migrations import v2

    output = io.StringIO()
    context = MigrationContext.configure(
        dialect_name="postgresql", opts={"as_sql": True, "output_buffer": output}
    )
    with Operations.context(context):
        with pytest.raises(RuntimeError, match="online downgrade"):
            v2.downgrade()
    assert not output.getvalue()
