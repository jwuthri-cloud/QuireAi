"""Access control for a server that only the person at this computer may use.

The server binds 127.0.0.1, but a web page in the same browser can still reach it. Three checks:
  - Host header: must be this server (stops DNS rebinding);
  - Origin header: when a browser sends one, it must be this app (stops other sites' scripts);
  - session cookie: set once from the launch token that `quire` prints (stops other local users).
"""

import secrets
from collections.abc import Mapping


class Access:
    def __init__(self, port: int, dev_origins: tuple[str, ...] = ()) -> None:
        self.token = secrets.token_urlsafe(32)  # in the launch link; exchanged for the cookie
        # A browser keeps cookies per host, not per port. The port in the name keeps the sessions of two
        # servers apart: one on this computer, one on another machine reached through an SSH tunnel.
        self.cookie = f"quire_session_{port}"
        self._session = secrets.token_urlsafe(32)
        self._origins = {f"http://127.0.0.1:{port}", f"http://localhost:{port}", *dev_origins}
        self._hosts = {origin.split("://", 1)[1] for origin in self._origins}

    def host_ok(self, headers: Mapping[str, str]) -> bool:
        return headers.get("host", "") in self._hosts

    def origin_ok(self, headers: Mapping[str, str]) -> bool:
        origin = headers.get("origin")
        return origin is None or origin in self._origins

    def login(self, token: str) -> str | None:
        """The cookie value for a correct launch token, else None."""
        return self._session if secrets.compare_digest(token, self.token) else None

    def logged_in(self, cookies: Mapping[str, str]) -> bool:
        return secrets.compare_digest(cookies.get(self.cookie, ""), self._session)
