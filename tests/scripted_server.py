"""测试共用的本地 HTTP server；只监听 loopback，不访问公网。"""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Optional, Union

# ruff: noqa: RUF002, RUF003


@dataclass(frozen=True)
class ResponseSpec:
    """描述本地测试服务器对一次请求采取的确定性动作。"""

    status: int = 200
    body: bytes = b""
    headers: tuple[tuple[str, str], ...] = ()
    delay_before_headers: float = 0
    delay_before_body: float = 0
    disconnect_before_headers: bool = False
    declared_length: Optional[int] = None


ServerAction = Union[int, ResponseSpec]
RecordedRequest = tuple[str, str, bytes]


class QuietThreadingHTTPServer(ThreadingHTTPServer):
    """测试故意制造断连，因此不把预期的 handler 异常输出到 stderr。"""

    daemon_threads = True

    def handle_error(self, request: Any, client_address: Any) -> None:
        return None


class ScriptedServer:
    """真实监听 loopback 的 HTTP server，按顺序执行预设响应。"""

    def __init__(self, actions: Sequence[ServerAction]) -> None:
        if not actions:
            raise ValueError("actions cannot be empty")

        self._actions = tuple(actions)
        self._index = 0
        self._lock = threading.Lock()
        self.requests: list[RecordedRequest] = []
        self.request_headers: list[dict[str, str]] = []
        self._server: Optional[QuietThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    def start(self) -> ScriptedServer:
        """启动服务器；每个实例使用操作系统分配的独立端口。"""

        scripted = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def _respond(self) -> None:
                content_length = int(self.headers.get("Content-Length", "0"))
                request_body = self.rfile.read(content_length) if content_length else b""

                with scripted._lock:
                    scripted.requests.append((self.command, self.path, request_body))
                    scripted.request_headers.append(dict(self.headers.items()))
                    index = min(scripted._index, len(scripted._actions) - 1)
                    action = scripted._actions[index]
                    scripted._index += 1

                if isinstance(action, int):
                    spec = ResponseSpec(status=action, body=str(action).encode("ascii"))
                else:
                    spec = action

                if spec.disconnect_before_headers:
                    # 在收到请求后、发送响应头前关闭连接，稳定模拟 remote reset/disconnect。
                    self.close_connection = True
                    with suppress(OSError):
                        self.connection.shutdown(socket.SHUT_RDWR)
                    self.connection.close()
                    return

                if spec.delay_before_headers:
                    time.sleep(spec.delay_before_headers)

                response_body = b"" if self.command == "HEAD" else spec.body
                declared_length = len(response_body) if spec.declared_length is None else spec.declared_length
                self.send_response(spec.status)
                for name, value in spec.headers:
                    self.send_header(name, value)
                self.send_header("Content-Length", str(declared_length))
                self.end_headers()

                if spec.delay_before_body:
                    time.sleep(spec.delay_before_body)

                if response_body:
                    try:
                        self.wfile.write(response_body)
                        self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError):
                        # read-timeout 用例中的客户端已经主动关闭第一条超时连接。
                        return

                if declared_length > len(response_body):
                    # Content-Length 大于实际 body，并立即送出 EOF，模拟下载中途断线。
                    self.close_connection = True
                    with suppress(OSError):
                        self.connection.shutdown(socket.SHUT_WR)

            do_DELETE = _respond
            do_GET = _respond
            do_HEAD = _respond
            do_OPTIONS = _respond
            do_PATCH = _respond
            do_POST = _respond
            do_PUT = _respond

            def log_message(self, *args: Any) -> None:
                return None

        self._server = QuietThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            kwargs={"poll_interval": 0.01},
            daemon=True,
        )
        self._thread.start()
        return self

    @property
    def url(self) -> str:
        """返回服务器的稳定测试资源 URL。"""

        if self._server is None:
            raise RuntimeError("server has not been started")
        host, port = self._server.server_address
        return f"http://{host}:{port}/resource"

    def close(self) -> None:
        """停止 server 并等待 accept loop 退出，避免测试间泄漏线程或端口。"""

        if self._server is None or self._thread is None:
            return
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)
        self._server = None
        self._thread = None


ServerFactory = Callable[[Sequence[ServerAction]], ScriptedServer]
