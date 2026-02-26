"""Tests for beacon_sdk.scope module."""

from __future__ import annotations

import asyncio

from beacon_sdk.scope import (
    Scope,
    get_current_scope,
    pop_scope,
    push_scope,
    set_tag,
    set_user,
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


class TestSetUser:
    def test_sets_user_on_active_scope(self):
        scope = Scope(trace_id="t1")
        token = push_scope(scope)
        try:
            set_user("123")
            assert get_current_scope().user == {"id": "123"}
        finally:
            pop_scope(token)

    def test_noop_without_scope(self):
        # Should not raise
        set_user("123")
        assert get_current_scope() is None

    def test_overwrites_previous_user(self):
        scope = Scope(trace_id="t1")
        token = push_scope(scope)
        try:
            set_user("1")
            set_user("2")
            assert get_current_scope().user["id"] == "2"
        finally:
            pop_scope(token)


class TestSetTag:
    def test_sets_tag_on_active_scope(self):
        scope = Scope(trace_id="t1")
        token = push_scope(scope)
        try:
            set_tag("env", "production")
            assert get_current_scope().tags == {"env": "production"}
        finally:
            pop_scope(token)

    def test_noop_without_scope(self):
        set_tag("env", "production")
        assert get_current_scope() is None

    def test_multiple_tags(self):
        scope = Scope(trace_id="t1")
        token = push_scope(scope)
        try:
            set_tag("env", "prod")
            set_tag("region", "us-east")
            assert get_current_scope().tags == {"env": "prod", "region": "us-east"}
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
