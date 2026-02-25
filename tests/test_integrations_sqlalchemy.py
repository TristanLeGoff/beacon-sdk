"""Tests for SQLAlchemy integration."""

from __future__ import annotations

import pytest

from beacon_sdk.breadcrumbs import (
    clear_breadcrumbs,
    get_breadcrumbs,
    start_request_breadcrumbs,
)

# sqlalchemy is optional — skip all tests if not installed
sqlalchemy = pytest.importorskip("sqlalchemy")

from sqlalchemy import create_engine, event, text  # noqa: E402

from beacon_sdk.integrations.sqlalchemy import (  # noqa: E402
    _before_cursor_execute,
    setup,
)


@pytest.fixture()
def _breadcrumb_ctx():
    token = start_request_breadcrumbs()
    yield
    clear_breadcrumbs(token)


@pytest.fixture()
def _sqlalchemy_integration():
    teardown = setup()
    yield
    if teardown:
        teardown()


class TestSQLAlchemyIntegration:
    def test_produces_breadcrumb(self, _breadcrumb_ctx, _sqlalchemy_integration):
        """SQLAlchemy queries produce function breadcrumbs."""
        engine = create_engine("sqlite:///:memory:")
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))

        crumbs = get_breadcrumbs()
        assert len(crumbs) >= 1
        sql_crumbs = [c for c in crumbs if c.message == "SQL query"]
        assert len(sql_crumbs) >= 1
        assert sql_crumbs[0].category == "function"
        assert sql_crumbs[0].level == "info"
        assert "query" in sql_crumbs[0].data
        assert "duration_ms" in sql_crumbs[0].data

    def test_query_truncated(self, _breadcrumb_ctx, _sqlalchemy_integration):
        """Long SQL queries are truncated to 200 characters."""
        engine = create_engine("sqlite:///:memory:")
        long_query = "SELECT " + ", ".join(
            [f"'{i}'" for i in range(500)]
        )
        with engine.connect() as conn:
            conn.execute(text(long_query))

        crumbs = get_breadcrumbs()
        sql_crumbs = [c for c in crumbs if c.message == "SQL query"]
        assert len(sql_crumbs) >= 1
        assert len(sql_crumbs[0].data["query"]) <= 200

    def test_teardown_removes_listeners(self):
        """After teardown, event listeners are removed."""
        teardown = setup()
        assert event.contains(
            sqlalchemy.Engine,
            "before_cursor_execute",
            _before_cursor_execute,
        )
        teardown()
        assert not event.contains(
            sqlalchemy.Engine,
            "before_cursor_execute",
            _before_cursor_execute,
        )
