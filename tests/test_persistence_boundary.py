import subprocess
import sys
import textwrap

import pytest


def test_import_and_adapter_construction_do_not_create_resources():
    pytest.importorskip("sqlalchemy")
    code = textwrap.dedent(
        """
        import sqlalchemy
        import sqlalchemy.ext.asyncio as asynchronous

        def forbidden(*args, **kwargs):
            raise AssertionError('Adapter must not own engines or connections')

        sqlalchemy.create_engine = forbidden
        asynchronous.create_async_engine = forbidden
        from contador.persistence.sqlalchemy import SqlAlchemyBookkeeper
        adapter = SqlAlchemyBookkeeper(None)
        assert adapter is not None
        """
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=10
    )
    assert result.returncode == 0, result.stderr
