"""Tests for the Hub singleton."""

from beacon_sdk.dsn import Dsn
from beacon_sdk.hub import Hub, HubConfig
from tests.conftest import VALID_DSN


def _make_dsn() -> Dsn:
    """Helper to create a parsed DSN for tests."""
    return Dsn.parse(VALID_DSN)


class TestHub:
    """Tests for Hub init/current/reset lifecycle."""

    def test_current_returns_none_before_init(self):
        """Hub.current() returns None when the SDK has not been initialized."""
        assert Hub.current() is None

    def test_init_sets_singleton(self):
        """After Hub.init(), Hub.current() returns the hub instance."""
        dsn = _make_dsn()
        config = HubConfig(service="test-app")
        hub = Hub.init(dsn=dsn, config=config)
        assert Hub.current() is hub

    def test_init_stores_dsn_and_config(self):
        """The hub stores the DSN and config passed to init()."""
        dsn = _make_dsn()
        config = HubConfig(service="my-service")
        hub = Hub.init(dsn=dsn, config=config)
        assert hub.dsn is dsn
        assert hub.config is config
        assert hub.config.service == "my-service"

    def test_reinit_replaces_hub(self):
        """Calling init() twice replaces the previous hub."""
        dsn = _make_dsn()
        first = Hub.init(dsn=dsn, config=HubConfig(service="first"))
        second = Hub.init(dsn=dsn, config=HubConfig(service="second"))
        assert Hub.current() is second
        assert Hub.current() is not first
        assert Hub.current().config.service == "second"

    def test_reset_clears_hub(self):
        """After reset(), current() returns None."""
        dsn = _make_dsn()
        Hub.init(dsn=dsn, config=HubConfig())
        assert Hub.current() is not None
        Hub.reset()
        assert Hub.current() is None
