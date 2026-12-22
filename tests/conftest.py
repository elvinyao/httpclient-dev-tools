from __future__ import annotations

from collections.abc import Iterator, Sequence

import pytest

from scripted_server import ScriptedServer, ServerAction, ServerFactory

# ruff: noqa: RUF002


@pytest.fixture
def server_factory(monkeypatch: pytest.MonkeyPatch) -> Iterator[ServerFactory]:
    """提供自动清理的真实 HTTP server，并确保 loopback 请求不经过环境代理。"""

    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    servers: list[ScriptedServer] = []

    def create(actions: Sequence[ServerAction]) -> ScriptedServer:
        server = ScriptedServer(actions).start()
        servers.append(server)
        return server

    yield create

    for server in reversed(servers):
        server.close()
