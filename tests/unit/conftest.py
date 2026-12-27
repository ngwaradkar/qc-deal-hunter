"""Unit tests never open a scan browser: a missing stand-in must fail, not visit a live site."""
import pytest

from scanner.browser import BrowserSession


@pytest.fixture(autouse=True)
def no_live_browser(monkeypatch):
    def refuse(self):
        raise AssertionError("a unit test tried to start a real scan browser")
    monkeypatch.setattr(BrowserSession, "start", refuse)
