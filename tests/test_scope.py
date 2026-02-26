"""Tests for beacon_sdk.scope module."""

from __future__ import annotations

import asyncio

from beacon_sdk.scope import (
    Scope,
    get_current_scope,
    pop_scope,
    push_scope,
    set_extra,
)


class TestScopeLifecycle:
    def test_push_and_get(self):
        scope = Scope(trace_id="abc123")
        token = push_scope(scope)
        try:
            assert get_current_scope() is scope
            assert get_current_scope().trace_id == "abc123"
        finally:
            pop_scope(token)

    def test_pop_restores_none(self):
        scope = Scope(trace_id="abc123")
        token = push_scope(scope)
        pop_scope(token)
        assert get_current_scope() is None

    def test_nested_scopes(self):
        outer = Scope(trace_id="outer")
        inner = Scope(trace_id="inner")
        outer_token = push_scope(outer)
        inner_token = push_scope(inner)

        assert get_current_scope().trace_id == "inner"
        pop_scope(inner_token)
        assert get_current_scope().trace_id == "outer"
        pop_scope(outer_token)
        assert get_current_scope() is None

    def test_default_is_none(self):
        assert get_current_scope() is None


class TestSetExtra:
    def test_sets_extras_on_active_scope(self):
        scope = Scope(trace_id="t1")
        token = push_scope(scope)
        try:
            set_extra({"user_id": "123", "project_id": "p1"})
            assert get_current_scope().extras == {"user_id": "123", "project_id": "p1"}
        finally:
            pop_scope(token)

    def test_noop_without_scope(self):
        # Should not raise
        set_extra({"user_id": "123"})
        assert get_current_scope() is None

    def test_merges_not_replaces(self):
        scope = Scope(trace_id="t1")
        token = push_scope(scope)
        try:
            set_extra({"user_id": "42"})
            set_extra({"project_id": "p1"})
            assert get_current_scope().extras == {"user_id": "42", "project_id": "p1"}
        finally:
            pop_scope(token)

    def test_overwrites_existing_key(self):
        scope = Scope(trace_id="t1")
        token = push_scope(scope)
        try:
            set_extra({"user_id": "1"})
            set_extra({"user_id": "2"})
            assert get_current_scope().extras["user_id"] == "2"
        finally:
            pop_scope(token)

    def test_multiple_keys(self):
        scope = Scope(trace_id="t1")
        token = push_scope(scope)
        try:
            set_extra({"env": "prod", "region": "us-east"})
            assert get_current_scope().extras == {"env": "prod", "region": "us-east"}
        finally:
            pop_scope(token)


class TestScopeIsolation:
    async def test_async_task_isolation(self):
        """Scope in one async task should not leak to another."""
        results = {}

        async def task_a():
            scope = Scope(trace_id="task_a")
            token = push_scope(scope)
            await asyncio.sleep(0.01)
            results["a"] = get_current_scope().trace_id
            pop_scope(token)

        async def task_b():
            await asyncio.sleep(0.005)
            results["b"] = get_current_scope()

        await asyncio.gather(task_a(), task_b())
        assert results["a"] == "task_a"
        assert results["b"] is None
