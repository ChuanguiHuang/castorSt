"""Exercise the real retry adapter without network access or real waits."""

from io import BytesIO
from unittest.mock import Mock

import pytest
from urllib3.connectionpool import HTTPSConnectionPool
from urllib3.response import HTTPResponse

from backend.app.collectors.cls import client
from backend.app.core import config


def test_history_pause_precedence(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.delenv("CASTOR_CLS_HISTORY_PAUSE", raising=False)
    assert config.history_pause() == 0.2
    (tmp_path / ".env").write_text("CASTOR_CLS_HISTORY_PAUSE=0.4\n")
    assert config.history_pause() == 0.4
    monkeypatch.setenv("CASTOR_CLS_HISTORY_PAUSE", "0.3")
    assert config.history_pause() == 0.3
    for value in ("0", "-1", "inf", "nan", "abc"):
        monkeypatch.setenv("CASTOR_CLS_HISTORY_PAUSE", value)
        with pytest.raises(ValueError):
            config.history_pause()


def simulate(monkeypatch, statuses):
    replies = iter(statuses)
    waits = []

    def respond(self, conn, method, url, **kwargs):
        status, headers = next(replies)
        return HTTPResponse(status=status, headers=headers, retries=kwargs["retries"],
                            body=BytesIO(b'{"errno":0,"data":{"roll_data":[]}}'),
                            preload_content=False)

    monkeypatch.setattr(HTTPSConnectionPool, "_make_request", respond)
    monkeypatch.setattr(client, "sleep", waits.append)
    return waits


def test_429_then_recovery(monkeypatch):
    waits = simulate(monkeypatch, [(429, {}), (429, {"Retry-After": "37"}),
                                   (429, {"Retry-After": "bad"})] + [(200, {})] * 5)
    with client.CLSClient() as session:
        session.trust_env = False
        page = session.fetch_page("all", "", 1797207300)
        assert page.error is None and page.retries == 3
        assert waits == [5, 37, 45]
        for expected in (2, 1, 0.5, 0.25):
            assert session.cooldown == expected
            assert session.fetch_page("red", "red", 1797207300).retries == 0
        assert max(0.2, session.cooldown) == 0.2


def test_persistent_429_returns_failed_page(monkeypatch):
    waits = simulate(monkeypatch, [(429, {})] * 4)
    with client.CLSClient() as session:
        session.trust_env = False
        page = session.fetch_page("all", "", 1797207300)
        assert "429" in page.error and page.retries == 3
        assert waits == [5, 15, 45]


def test_other_errors_keep_transport_policy(monkeypatch):
    fallback = Mock()
    monkeypatch.setattr(client.Retry, "sleep", fallback)
    response = HTTPResponse(status=503)
    client.CLSRetry().sleep(response)
    fallback.assert_called_once_with(response)
