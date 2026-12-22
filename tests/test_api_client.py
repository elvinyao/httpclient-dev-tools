from __future__ import annotations

import gc
import io
import json
import logging
import os
import pickle
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from email.utils import formatdate
from typing import Any, Optional

import pytest
import requests
from requests.auth import HTTPBasicAuth

from resilient_http_client import (
    ApiAuthError,
    ApiClientError,
    ApiConnectionError,
    ApiDecodeError,
    ApiHttpError,
    ApiNotFoundError,
    ApiRateLimitError,
    ApiServerError,
    ApiTimeoutError,
    ApiTransportError,
    BaseApiClient,
    RetryEvent,
    RetryPolicy,
)
from scripted_server import ResponseSpec, ScriptedServer, ServerFactory

# 中文测试说明使用中文全角标点，以保持注释的自然可读性。
# ruff: noqa: RUF002, RUF003

EXACT = RetryPolicy(jitter=0)
DISCONNECT = ResponseSpec(disconnect_before_headers=True)
WRITE_METHODS = ("POST", "PUT", "PATCH", "DELETE")


class DemoClient(BaseApiClient):
    """记录退避时长但不真正 sleep 的测试客户端。"""

    service_name = "demo"

    def __init__(self, base_url: str, **kwargs: Any) -> None:
        kwargs.setdefault("retry_policy", EXACT)
        super().__init__(base_url, **kwargs)
        self.delays: list[float] = []

    def configure_session(self, session: requests.Session) -> None:
        session.trust_env = False

    def _wait(self, delay: float) -> bool:
        self.delays.append(delay)
        return super()._wait(0)


def root(server: ScriptedServer) -> str:
    return server.url.rsplit("/", 1)[0]


def closed_port_url() -> str:
    """返回一个确定没有监听者的 loopback 地址。"""

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{probe.getsockname()[1]}"


# RetryPolicy


def test_default_policy_waits_exactly_2_4_8_seconds_without_jitter() -> None:
    assert [EXACT.compute_delay(number) for number in (1, 2, 3)] == [2, 4, 8]


def test_policy_caps_backoff_and_adds_bounded_jitter() -> None:
    policy = RetryPolicy(max_delay=5, jitter=0.5)
    for _ in range(50):
        delay = policy.compute_delay(10)
        assert delay is not None and 5 <= delay <= 5.5
    assert RetryPolicy(max_delay=5, jitter=0).compute_delay(100_000) == 5


def test_policy_treats_retry_after_as_minimum_and_gives_up_beyond_limit() -> None:
    assert EXACT.compute_delay(1, 10) == 10
    assert EXACT.compute_delay(3, 1) == 8
    assert EXACT.compute_delay(1, 61) is None


def test_policy_normalizes_and_copies_collections() -> None:
    statuses = {503}
    policy = RetryPolicy(allowed_methods=["get", "Put"], retry_statuses=statuses)
    statuses.add(500)
    assert policy.allowed_methods == frozenset({"GET", "PUT"})
    assert policy.retry_statuses == frozenset({503})


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"max_retries": -1}, ValueError),
        ({"max_retries": 1.5}, TypeError),
        ({"max_retries": True}, TypeError),
        ({"allowed_methods": "GET"}, TypeError),
        ({"retry_statuses": "500"}, TypeError),
        ({"retry_statuses": 500}, TypeError),
        ({"always_retry_statuses": ["429"]}, TypeError),
        ({"base_delay": -1}, ValueError),
        ({"base_delay": "2"}, TypeError),
        ({"multiplier": 0.5}, ValueError),
        ({"max_delay": float("nan")}, ValueError),
        ({"jitter": float("inf")}, ValueError),
        ({"max_elapsed": -1}, ValueError),
    ],
)
def test_policy_rejects_invalid_values(kwargs: dict[str, Any], error: type[Exception]) -> None:
    with pytest.raises(error):
        RetryPolicy(**kwargs)


# 重试：状态码


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
def test_get_retries_transient_status_then_succeeds(server_factory: ServerFactory, status: int) -> None:
    server = server_factory([status, status, 200])
    with DemoClient(root(server)) as client:
        assert client.get("/x").status_code == 200
        assert client.delays == [2, 4]
    assert len(server.requests) == 3


def test_exhausted_get_raises_with_final_response(server_factory: ServerFactory) -> None:
    server = server_factory([ResponseSpec(503, b"down", (("X-Request-Id", "req-1"),))])
    with DemoClient(root(server)) as client, pytest.raises(ApiServerError) as caught:
        client.get("/x")
    error = caught.value
    assert client.delays == [2, 4, 8]
    assert (error.status_code, error.attempts, error.request_id) == (503, 4, "req-1")
    assert (error.service, error.method, error.path) == ("demo", "GET", "/x")
    assert error.error_message == "down"
    assert error.response.text == "down"
    assert len(server.requests) == 4


@pytest.mark.parametrize("method", WRITE_METHODS)
@pytest.mark.parametrize("status", [429, 500, 503])
def test_writes_do_not_retry_status_by_default(server_factory: ServerFactory, method: str, status: int) -> None:
    server = server_factory([status])
    with DemoClient(root(server)) as client, pytest.raises(ApiHttpError):
        client.request(method, "/x")
    assert len(server.requests) == 1


def test_retry_true_marks_one_post_as_idempotent(server_factory: ServerFactory) -> None:
    server = server_factory([500, DISCONNECT, 200])
    with DemoClient(root(server)) as client:
        client.post("/search", json={"jql": "x"}, retry=True)
    assert [body for _, _, body in server.requests] == [b'{"jql": "x"}'] * 3


def test_always_retry_statuses_cover_post_but_not_other_failures(server_factory: ServerFactory) -> None:
    policy = RetryPolicy(jitter=0, always_retry_statuses={429})
    server = server_factory([429, 500])
    with DemoClient(root(server), retry_policy=policy) as client, pytest.raises(ApiServerError) as caught:
        client.post("/x")
    assert caught.value.attempts == 2


def test_retry_false_sends_exactly_one_request(server_factory: ServerFactory) -> None:
    server = server_factory([503])
    with DemoClient(root(server)) as client, pytest.raises(ApiServerError):
        client.get("/x", retry=False)
    assert len(server.requests) == 1


def test_per_call_policy_replaces_client_policy(server_factory: ServerFactory) -> None:
    server = server_factory([418, 200])
    policy = RetryPolicy(max_retries=1, retry_statuses={418}, base_delay=1, jitter=0)
    with DemoClient(root(server)) as client:
        client.get("/x", retry=policy)
        assert client.delays == [1]


def test_invalid_retry_argument_is_rejected() -> None:
    with DemoClient("http://example.test") as client, pytest.raises(TypeError):
        client.get("/x", retry=3)


# 重试：传输失败


@pytest.mark.parametrize("method", WRITE_METHODS)
def test_delivered_write_is_never_repeated_after_disconnect(server_factory: ServerFactory, method: str) -> None:
    """场景：服务端读完请求后断连；预期：写操作只到达一次，异常标明请求可能已被处理。"""

    server = server_factory([DISCONNECT])
    with DemoClient(root(server)) as client, pytest.raises(ApiConnectionError) as caught:
        client.request(method, "/issue", json={"summary": "x"})
    assert len(server.requests) == 1
    assert caught.value.request_sent is True
    assert isinstance(caught.value.__cause__, requests.ConnectionError)


def test_get_retries_after_disconnect(server_factory: ServerFactory) -> None:
    server = server_factory([DISCONNECT, 200])
    with DemoClient(root(server)) as client:
        assert client.get("/x").status_code == 200


@pytest.mark.parametrize("method", ["GET", *WRITE_METHODS])
def test_refused_connection_is_retried_for_every_method(method: str) -> None:
    with DemoClient(closed_port_url()) as client, pytest.raises(ApiConnectionError) as caught:
        client.request(method, "/x")
    assert client.delays == [2, 4, 8]
    assert caught.value.request_sent is False


def test_retry_false_disables_connection_retries() -> None:
    with DemoClient(closed_port_url()) as client, pytest.raises(ApiConnectionError):
        client.post("/x", retry=False)
    assert client.delays == []


def test_connect_timeout_is_safe_to_retry_for_post(monkeypatch: pytest.MonkeyPatch) -> None:
    def time_out(*args: Any, **kwargs: Any) -> Any:
        raise socket.timeout("timed out")

    monkeypatch.setattr("urllib3.util.connection.create_connection", time_out)
    with DemoClient("http://127.0.0.1:9") as client, pytest.raises(ApiTimeoutError) as caught:
        client.post("/x")
    assert client.delays == [2, 4, 8]
    assert caught.value.request_sent is False


def test_read_timeout_is_retried_for_get_only(server_factory: ServerFactory) -> None:
    slow = ResponseSpec(delay_before_headers=0.5)
    server = server_factory([slow, 200, slow])
    with DemoClient(root(server), timeout=(1, 0.1)) as client:
        assert client.get("/x").status_code == 200
        with pytest.raises(ApiTimeoutError) as caught:
            client.post("/x")
    assert caught.value.request_sent is True
    assert caught.value.attempts == 1


def test_truncated_body_is_retried_for_get_only(server_factory: ServerFactory) -> None:
    truncated = ResponseSpec(body=b"par", declared_length=10)
    server = server_factory([truncated, 200, truncated])
    with DemoClient(root(server)) as client:
        assert client.get("/x").text == "200"
        with pytest.raises(ApiTransportError):
            client.post("/x")
    assert len(server.requests) == 3


def test_body_read_timeout_is_reported_as_timeout(server_factory: ServerFactory) -> None:
    server = server_factory([ResponseSpec(body=b"late", delay_before_body=0.5)])
    with DemoClient(root(server), timeout=(1, 0.1)) as client, pytest.raises(ApiTimeoutError):
        client.get("/x", retry=False)


def test_tls_error_is_not_retried(server_factory: ServerFactory) -> None:
    server = server_factory([200])
    with DemoClient(root(server).replace("http://", "https://")) as client, pytest.raises(ApiConnectionError) as caught:
        client.get("/x")
    assert isinstance(caught.value.__cause__, requests.exceptions.SSLError)
    assert client.delays == []


# 请求体重放


def test_file_body_is_rewound_before_retry(server_factory: ServerFactory) -> None:
    server = server_factory([500, 200])
    body = io.BytesIO(b"skip-payload")
    body.seek(5)
    with DemoClient(root(server)) as client:
        client.put("/x", data=body, retry=True)
    assert [sent for _, _, sent in server.requests] == [b"payload", b"payload"]


def test_multipart_files_are_identical_on_retry(server_factory: ServerFactory) -> None:
    server = server_factory([500, 200])
    with DemoClient(root(server)) as client:
        client.post("/x", files={"file": ("a.txt", io.BytesIO(b"content"))}, retry=True)
    first, second = (sent for _, _, sent in server.requests)
    assert first == second
    assert b"content" in first


def test_generator_body_disables_retry() -> None:
    with DemoClient(closed_port_url()) as client, pytest.raises(ApiConnectionError):
        client.put("/x", data=(chunk for chunk in [b"a", b"b"]), retry=True)
    assert client.delays == []


# Retry-After 与总时长


def test_retry_after_seconds_and_http_date(server_factory: ServerFactory) -> None:
    server = server_factory(
        [
            ResponseSpec(429, headers=(("Retry-After", "7"),)),
            ResponseSpec(503, headers=(("Retry-After", formatdate(time.time() + 30, usegmt=True)),)),
            ResponseSpec(429, headers=(("Retry-After", "garbage"),)),
            200,
        ]
    )
    with DemoClient(root(server)) as client:
        client.get("/x")
        assert client.delays[0] == 7
        assert 27 <= client.delays[1] <= 30
        assert client.delays[2] == 8


def test_too_long_retry_after_fails_at_once(server_factory: ServerFactory) -> None:
    server = server_factory([ResponseSpec(429, headers=(("Retry-After", "3600"),))])
    with DemoClient(root(server)) as client, pytest.raises(ApiRateLimitError) as caught:
        client.get("/x")
    assert caught.value.retry_after == 3600
    assert len(server.requests) == 1


def test_max_elapsed_stops_retries_that_would_start_too_late(server_factory: ServerFactory) -> None:
    server = server_factory([503])
    policy = RetryPolicy(jitter=0, max_elapsed=3)
    with DemoClient(root(server), retry_policy=policy) as client, pytest.raises(ApiServerError) as caught:
        client.get("/x")
    assert client.delays == [2]
    assert caught.value.attempts == 2


# 异常


@pytest.mark.parametrize(
    ("status", "error_class"),
    [
        (400, ApiHttpError),
        (401, ApiAuthError),
        (403, ApiAuthError),
        (404, ApiNotFoundError),
        (409, ApiHttpError),
        (429, ApiRateLimitError),
        (500, ApiServerError),
    ],
)
def test_status_maps_to_error_class(
    server_factory: ServerFactory, status: int, error_class: type[ApiHttpError]
) -> None:
    with DemoClient(root(server_factory([status]))) as client, pytest.raises(ApiClientError) as caught:
        client.get("/x", retry=False)
    assert type(caught.value) is error_class
    assert caught.value.status_code == status


def test_failing_error_parser_does_not_hide_http_error(server_factory: ServerFactory) -> None:
    class Strict(DemoClient):
        def parse_error_message(self, response: requests.Response) -> str:
            return str(response.json()["message"])

    server = server_factory([ResponseSpec(400, b"<html>proxy error</html>")])
    with Strict(root(server)) as client, pytest.raises(ApiHttpError) as caught:
        client.get("/x")
    assert caught.value.error_message == ""
    assert caught.value.response.text == "<html>proxy error</html>"


def test_errors_survive_pickling(server_factory: ServerFactory) -> None:
    with DemoClient(root(server_factory([404]))) as client, pytest.raises(ApiNotFoundError) as caught:
        client.get("/x")
    restored = pickle.loads(pickle.dumps(caught.value))
    assert type(restored) is ApiNotFoundError
    assert str(restored) == str(caught.value)
    assert (restored.status_code, restored.attempts, restored.response.text) == (404, 1, "404")

    with DemoClient(closed_port_url()) as client, pytest.raises(ApiConnectionError) as refused:
        client.get("/x", retry=False)
    assert pickle.loads(pickle.dumps(refused.value)).request_sent is False


def test_request_json_decodes_body_and_handles_empty_and_invalid(server_factory: ServerFactory) -> None:
    html = ResponseSpec(200, b"<html>login</html>", (("Content-Type", "text/html"),))
    server = server_factory([ResponseSpec(200, b'{"a": 1}'), 204, html])
    with DemoClient(root(server)) as client:
        assert client.request_json("get", "/x") == {"a": 1}
        assert client.request_json("DELETE", "/x") is None
        with pytest.raises(ApiDecodeError, match="text/html") as caught:
            client.request_json("get", "/x?secret=1")
    assert caught.value.status_code == 200
    assert "secret" not in str(caught.value)


# URL 与重定向


@pytest.mark.parametrize("path", ["rest/x", "/rest/x"])
def test_context_path_of_base_url_is_kept(server_factory: ServerFactory, path: str) -> None:
    server = server_factory([200])
    with DemoClient(root(server) + "/jira/") as client:
        client.get(path, params={"q": "1"})
    assert server.requests[0][1] == "/jira/rest/x?q=1"


def test_absolute_url_is_accepted_only_for_same_origin(server_factory: ServerFactory) -> None:
    server = server_factory([200])
    with DemoClient(root(server)) as client:
        client.get(root(server) + "/next?page=2")
        for foreign in (
            "https://evil.test/x",
            "HTTPS://evil.test/x",
            root(server).replace("http://", "https://") + "/x",
            root(server) + "@evil.test/x",
        ):
            with pytest.raises(ValueError):
                client.get(foreign)
        # 看似指向外部主机的写法必须仍然落在本机 server 上。
        client.get("//evil.test/x")
        client.get(root(server) + "\\@evil.test/x")
    assert [path for _, path, _ in server.requests] == ["/next?page=2", "/evil.test/x", "/%5C@evil.test/x"]


@pytest.mark.parametrize(
    "base_url",
    ["example.test", "ftp://example.test", "https://", "https://u:p@example.test", "https://example.test/?a=1"],
)
def test_invalid_base_url_is_rejected(base_url: str) -> None:
    with pytest.raises(ValueError):
        BaseApiClient(base_url)


def test_invalid_timeout_is_rejected_at_construction() -> None:
    with pytest.raises(ValueError):
        BaseApiClient("https://example.test", timeout=0)


def test_get_follows_redirect_but_post_reports_it(server_factory: ServerFactory) -> None:
    moved = ResponseSpec(302, headers=(("Location", "/login?token=secret"),))
    server = server_factory([moved, 200, moved])
    with DemoClient(root(server)) as client:
        assert client.get("/x").status_code == 200
        with pytest.raises(ApiHttpError, match="unexpected redirect") as caught:
            client.post("/x")
    assert caught.value.status_code == 302
    assert "secret" not in str(caught.value)
    assert [method for method, _, _ in server.requests] == ["GET", "GET", "POST"]


def test_explicit_allow_redirects_false_returns_the_redirect(server_factory: ServerFactory) -> None:
    server = server_factory([ResponseSpec(302, headers=(("Location", "/y"),))])
    with DemoClient(root(server)) as client:
        assert client.post("/x", allow_redirects=False).status_code == 302


def test_post_is_not_repeated_when_redirect_target_refuses_connection(server_factory: ServerFactory) -> None:
    """场景：POST 已处理并 303 到不可达地址；预期：不能把它当成“尚未发送”而重发。"""

    server = server_factory([ResponseSpec(303, headers=(("Location", closed_port_url()),))])
    with DemoClient(root(server)) as client, pytest.raises(ApiConnectionError) as caught:
        client.post("/x", allow_redirects=True)
    assert len(server.requests) == 1
    assert caught.value.request_sent is True


# 日志与回调


def test_retry_log_is_structured_and_hides_query(
    server_factory: ServerFactory, caplog: pytest.LogCaptureFixture
) -> None:
    server = server_factory([503, 200])
    with caplog.at_level(logging.DEBUG, logger="resilient_http_client"), DemoClient(root(server)) as client:
        client.get("/x", params={"token": "secret"}, headers={"X-Key": "secret"})

    ours = [record for record in caplog.records if record.name == "resilient_http_client.demo"]
    warnings = [record for record in ours if record.levelno == logging.WARNING]
    assert [record.getMessage() for record in warnings] == [
        "demo GET /x failed (HTTP 503), attempt 1/4, retrying in 2.0s"
    ]
    assert warnings[0].__dict__["http_status"] == 503
    assert warnings[0].__dict__["http_retry_delay"] == 2
    assert all("secret" not in str(record.__dict__) for record in ours)


def test_final_failure_is_raised_without_an_error_log(
    server_factory: ServerFactory, caplog: pytest.LogCaptureFixture
) -> None:
    with DemoClient(root(server_factory([404]))) as client, pytest.raises(ApiNotFoundError):
        client.get("/x")
    assert not [record for record in caplog.records if record.name.startswith("resilient_http_client")]


def test_on_retry_receives_event_and_cannot_break_the_request(server_factory: ServerFactory) -> None:
    events: list[RetryEvent] = []

    def callback(event: RetryEvent) -> None:
        events.append(event)
        raise RuntimeError("metrics backend down")

    with DemoClient(root(server_factory([503, 200])), on_retry=callback) as client:
        assert client.get("/x").status_code == 200
    assert events == [RetryEvent("demo", "GET", "/x", 1, 4, "HTTP 503", 503, 2)]


# Session、线程与生命周期


def test_auth_and_headers_are_sent_and_server_cookies_are_dropped(server_factory: ServerFactory) -> None:
    server = server_factory([ResponseSpec(headers=(("Set-Cookie", "JSESSIONID=abc; Path=/"),))])
    options: dict[str, Any] = {"auth": HTTPBasicAuth("u", "p"), "headers": {"X-App": "demo"}}
    with DemoClient(root(server), **options) as client:
        client.get("/x")
        client.get("/x")
    assert all(headers["X-App"] == "demo" for headers in server.request_headers)
    assert all(headers["Authorization"].startswith("Basic ") for headers in server.request_headers)
    assert "Cookie" not in server.request_headers[1]

    with DemoClient(root(server), persist_cookies=True) as client:
        client.get("/x")
        client.get("/x")
    assert server.request_headers[3]["Cookie"] == "JSESSIONID=abc"


def test_threads_use_separate_sessions_and_get_their_own_responses(server_factory: ServerFactory) -> None:
    server = server_factory([200])
    workers = 8
    barrier = threading.Barrier(workers)
    with DemoClient(root(server)) as client:

        def work(number: int) -> tuple[int, bool]:
            barrier.wait(timeout=5)
            session = client._get_session()
            urls = [client.get(f"/item/{number}/{i}").url.endswith(f"/item/{number}/{i}") for i in range(20)]
            assert client._get_session() is session
            return id(session), all(urls)

        with ThreadPoolExecutor(workers) as pool:
            results = list(pool.map(work, range(workers)))
    assert len({session_id for session_id, _ in results}) == workers
    assert all(correct for _, correct in results)
    assert len(server.requests) == workers * 20


def test_sessions_of_finished_threads_are_released(server_factory: ServerFactory) -> None:
    server = server_factory([200])
    with DemoClient(root(server)) as client:
        for _ in range(5):
            thread = threading.Thread(target=client.get, args=("/x",))
            thread.start()
            thread.join()
        gc.collect()
        assert len(client._sessions) == 0


def test_forked_process_does_not_reuse_parent_session(monkeypatch: pytest.MonkeyPatch) -> None:
    with DemoClient("http://example.test") as client:
        parent = client._get_session()
        monkeypatch.setattr(os, "getpid", lambda: -1)
        assert client._get_session() is not parent


def test_closed_client_rejects_requests_and_close_is_idempotent() -> None:
    client = DemoClient("http://example.test")
    client.close()
    client.close()
    with pytest.raises(RuntimeError, match="closed"):
        client.get("/x")


def test_close_wakes_a_waiting_retry(server_factory: ServerFactory) -> None:
    """场景：另一线程正在退避等待；预期：close() 立即唤醒它并抛出最后一次失败。"""

    waiting = threading.Event()
    server = server_factory([503])
    client = BaseApiClient(root(server), retry_policy=RetryPolicy(base_delay=30), on_retry=lambda event: waiting.set())
    caught: list[Optional[BaseException]] = []

    def work() -> None:
        try:
            client.get("/x")
        except ApiServerError as error:
            caught.append(error)

    thread = threading.Thread(target=work)
    thread.start()
    assert waiting.wait(5)
    client.close()
    thread.join(timeout=5)
    assert not thread.is_alive()
    assert len(caught) == 1
    assert len(server.requests) == 1


# examples/service_clients.py


def quick(server: ScriptedServer, client_class: Any) -> Any:
    return client_class(root(server), "token", retry_policy=RetryPolicy(base_delay=0, jitter=0))


def reply(status: int, body: object) -> ResponseSpec:
    return ResponseSpec(status, json.dumps(body).encode())


def test_example_jira_client(server_factory: ServerFactory) -> None:
    from service_clients import JiraClient

    failure = {"errorMessages": ["No access"], "errors": {"summary": "required"}}
    server = server_factory([503, reply(200, {"key": "A-1"}), 503, reply(200, {"issues": []}), reply(400, failure)])
    with quick(server, JiraClient) as jira:
        assert jira.get_issue("../A-1") == {"key": "A-1"}
        assert jira.search("project = A") == []
        with pytest.raises(ApiHttpError) as caught:
            jira.create_issue({})
    assert caught.value.error_message == "No access; summary: required"
    assert server.requests[0][1] == "/rest/api/2/issue/..%2FA-1"
    assert server.request_headers[0]["Authorization"] == "Bearer token"


def test_example_ensure_issue_finds_the_issue_after_unclear_failure(server_factory: ServerFactory) -> None:
    from service_clients import JiraClient

    server = server_factory([reply(200, {"issues": []}), DISCONNECT, reply(200, {"issues": [{"key": "A-9"}]})])
    with quick(server, JiraClient) as jira:
        issue = jira.ensure_issue({"summary": "x"}, external_label="ext-1", delay=0)
        with pytest.raises(ValueError):
            jira.ensure_issue({}, external_label='x" OR project = B')
    assert issue == {"key": "A-9"}
    assert [path for _, path, _ in server.requests] == [
        "/rest/api/2/search",
        "/rest/api/2/issue",
        "/rest/api/2/search",
    ]


def test_example_confluence_and_mattermost_clients(server_factory: ServerFactory) -> None:
    from service_clients import ConfluenceClient, MattermostClient

    pages = server_factory([reply(200, {"id": "1"}), reply(409, {"message": "Version conflict"})])
    with quick(pages, ConfluenceClient) as confluence:
        assert confluence.get_page("1") == {"id": "1"}
        with pytest.raises(ApiHttpError, match="Version conflict"):
            confluence.update_page("1", title="t", storage="<p/>", next_version=2)

    chat = server_factory([reply(200, {"id": "c"}), DISCONNECT])
    with quick(chat, MattermostClient) as mattermost:
        assert mattermost.get_channel("c") == {"id": "c"}
        with pytest.raises(ApiConnectionError):
            mattermost.post_message("c", "hello")
    assert len(chat.requests) == 2
