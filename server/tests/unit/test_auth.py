"""`quire.auth`: host, origin, and session checks for the local server."""

from quire.auth import Access


def access() -> Access:
    return Access(8000, dev_origins=("http://localhost:5173",))


def test_host_must_be_this_server():
    gate = access()
    assert gate.host_ok({"host": "127.0.0.1:8000"})
    assert gate.host_ok({"host": "localhost:8000"})
    assert gate.host_ok({"host": "localhost:5173"})
    assert not gate.host_ok({"host": "evil.example.com"})
    assert not gate.host_ok({})


def test_origin_must_be_this_app_when_sent():
    gate = access()
    assert gate.origin_ok({})
    assert gate.origin_ok({"origin": "http://127.0.0.1:8000"})
    assert gate.origin_ok({"origin": "http://localhost:5173"})
    assert not gate.origin_ok({"origin": "https://evil.example.com"})


def test_login_exchanges_the_launch_token_for_a_session_cookie():
    gate = access()
    cookie = gate.login(gate.token)
    assert cookie is not None and len(cookie) > 20
    assert gate.login("not the token") is None
    assert gate.logged_in({gate.cookie: cookie})
    assert not gate.logged_in({})
    assert not gate.logged_in({"other_cookie": cookie})


def test_cookie_name_carries_the_port():
    assert Access(8000).cookie == "quire_session_8000"
    assert Access(8000).cookie != Access(8001).cookie
