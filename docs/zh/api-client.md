# API 客户端指南

[English](../en/api-client.md) | [日本語](../ja/api-client.md) | **简体中文**

`BaseApiClient` 是编写 REST API 客户端的基类：每个服务继承一次，整个进程共用一个
实例。它负责 URL 拼接、每线程独立的 Session、重试、日志和异常；子类只写认证、错误
消息解析和业务方法。

如果只需要一个带重试的原生 `requests.Session`，请看[使用指南](usage.md)。

## 1. 编写一个客户端

```python
from requests.auth import HTTPBasicAuth

from resilient_http_client import BaseApiClient


class JiraClient(BaseApiClient):
    service_name = "jira"
    request_id_headers = ("X-AREQUESTID",)

    def parse_error_message(self, response):
        return "; ".join(response.json()["errorMessages"])

    def get_issue(self, key):
        return self.request_json("GET", f"/rest/api/2/issue/{key}")

    def search(self, jql):
        # 只读的 POST：声明本次调用可以安全重试。
        return self.request_json("POST", "/rest/api/2/search", json={"jql": jql}, retry=True)

    def create_issue(self, fields):
        # 非幂等：只有请求确定没发出去时才自动重试。
        return self.request_json("POST", "/rest/api/2/issue", json={"fields": fields})


jira = JiraClient("https://example.com/jira", auth=HTTPBasicAuth("user", "password"))
issue = jira.get_issue("OPS-42")
```

Jira、Confluence 和 Mattermost 的完整示例见
[examples/service_clients.py](../../examples/service_clients.py)，可以直接复制到应用中
修改。它们不随包安装。

`request()` 以及 `get()`、`post()`、`put()`、`patch()`、`delete()` 返回原生
`requests.Response`。`request_json()` 返回解码后的 JSON，空响应体返回 `None`。

## 2. 哪些情况会重试

默认最多重试 3 次，等待 2 秒、4 秒、8 秒，每次再加 0 到 0.5 秒的随机 jitter。

| 失败情况 | GET / HEAD / OPTIONS | POST / PUT / PATCH / DELETE |
| --- | --- | --- |
| 请求没有发出：DNS 失败、拒绝连接、连接超时 | 重试 | 重试 |
| 请求可能已被处理：断连、读取超时、响应体中断 | 重试 | **不重试** |
| 状态码 429、500、502、503、504 | 重试 | 不重试 |
| 其他 4xx、TLS 错误、代理错误 | 不重试 | 不重试 |

每次重试发送的内容完全相同。无法倒回的请求体（例如 generator）会使该次调用不再重试。

单次调用可以用 `retry` 覆盖：

| 取值 | 含义 |
| --- | --- |
| `None`（默认） | 使用客户端的策略 |
| `True` | 声明本次调用是幂等的，按 GET 的规则重试 |
| `False` | 只发送一次，连接失败也不重试 |
| `RetryPolicy(...)` | 本次调用改用另一份策略 |

## 3. `RetryPolicy`

```python
from resilient_http_client import RetryPolicy

policy = RetryPolicy(max_retries=3, retry_statuses={429, 500}, base_delay=2, jitter=0)
```

| 参数 | 默认值 | 作用 |
| --- | --- | --- |
| `max_retries` | `3` | 首次请求之后的重试次数 |
| `allowed_methods` | GET、HEAD、OPTIONS | 视为幂等的方法 |
| `retry_statuses` | 429、500、502、503、504 | 对幂等方法重试的状态码 |
| `always_retry_statuses` | 空 | 对所有方法重试的状态码，包括 POST |
| `base_delay`、`multiplier` | `2.0`、`2.0` | 首次等待秒数和增长倍数 |
| `max_delay` | `30.0` | 单次指数退避上限 |
| `jitter` | `0.5` | 额外随机等待的上限；`0` 得到精确的 2、4、8 秒 |
| `retry_after_max` | `60.0` | 愿意等待的最长 `Retry-After` |
| `max_elapsed` | `120.0` | 超过这个总时长后不再开始新的重试 |

- `Retry-After` 是等待时间的下限。服务端要求的时间超过 `retry_after_max` 时立即失败，
  不会提前重试；异常的 `retry_after` 保留原值。
- `max_elapsed` 不会中断正在进行的请求，因此不是硬性 deadline。
- `always_retry_statuses={429}` 适合批量写入，前提是服务端保证返回 429 时没有处理请求。

## 4. 异常

重试后仍然失败时抛出异常，不返回错误对象，所以拿到的返回值一定是成功结果。

```text
ApiClientError
├── ApiTransportError        没有可用的 HTTP 响应
│   ├── ApiTimeoutError
│   └── ApiConnectionError
├── ApiHttpError             服务端返回错误状态码
│   ├── ApiAuthError         401、403
│   ├── ApiNotFoundError     404
│   ├── ApiRateLimitError    429
│   └── ApiServerError       5xx
└── ApiDecodeError           响应成功但不是合法 JSON，例如登录页
```

```python
try:
    issue = jira.get_issue("OPS-42")
except ApiNotFoundError:
    issue = None
except ApiClientError as error:
    logger.exception("Jira failed: status=%s request_id=%s", error.status_code, error.request_id)
    raise
```

- 所有异常都有 `service`、`method`、`path`、`attempts`、`status_code` 和 `request_id`。
- `ApiHttpError` 另有 `response`、`error_message` 和 `retry_after`。
- `ApiTransportError.request_sent` 为 `False` 时，请求确定没有到达服务端。
- 原始 Requests 异常在 `__cause__` 中。
- 参数错误（例如 URL 不合法）抛出 `ValueError` 等原生异常，不属于 `ApiClientError`。

写操作默认不跟随重定向，因为跟随后通常会变成 GET。遇到重定向时抛出 `ApiHttpError`，
常见原因是 `base_url` 用了 `http://`，或者登录已失效。

## 5. 非幂等操作的手动重试

写操作结果不明时，先查询上一次是否已经成功，再决定是否重发：

```python
def create_once(jira, fields, label):
    for attempt in range(3):
        if attempt:
            time.sleep(5 * attempt)
        found = jira.search(f'labels = "{label}"')["issues"]
        if found:
            return found[0]
        try:
            return jira.create_issue({**fields, "labels": [label]})
        except (ApiTransportError, ApiServerError) as error:
            last_error = error
    raise last_error
```

Jira 的搜索索引略有延迟，所以这种做法只能降低重复的概率，不能完全避免。

## 6. 日志

不需要传入 logger。每个客户端写入 `resilient_http_client.<service_name>`，由应用配置
级别和输出位置：

```python
logging.basicConfig(level=logging.INFO)
logging.getLogger("resilient_http_client.jira").setLevel(logging.DEBUG)
```

| 级别 | 内容 |
| --- | --- |
| `DEBUG` | 每次收到响应 |
| `WARNING` | 每次重试，例如 `jira GET /rest/api/2/issue/OPS-42 failed (HTTP 503), attempt 1/4, retrying in 2.3s` |

- 最终失败只抛异常、不记日志，由应用记录一次，避免重复。
- 重试记录带有 `http_service`、`http_method`、`http_path`、`http_status`、
  `http_attempt`、`http_max_attempts`、`http_retry_reason` 和 `http_retry_delay`
  字段，可用于 JSON 日志。
- 本库的日志和异常消息不包含 query、header 和请求体。但 `__cause__` 的文本可能包含
  query，`logger.exception()` 会输出它，所以不要把密钥放在 query 中。

指标或告警使用 `on_retry` 回调，它会收到一个 `RetryEvent`：

```python
jira = JiraClient(url, on_retry=lambda event: metrics.increment("retry", tags=[event.service]))
```

## 7. 线程安全与生命周期

- 启动时为每个服务创建一个实例，所有线程共用。每个线程使用自己的
  `requests.Session`；线程结束后，它的 Session 会随之释放。
- 子类不要把单次请求的数据存到 `self` 上。
- 自定义的 `auth` 对象由所有线程共用，因此也必须线程安全。
- 退出时调用 `close()`，或使用 `with`。进行中的请求会完成，等待中的重试立即停止并
  抛出最后一次失败，之后的新请求抛出 `RuntimeError`。
- fork 出的子进程会自动创建新的 Session。
- 默认丢弃服务端设置的 Cookie。依赖 Cookie 登录时传 `persist_cookies=True`；此时
  Cookie 仍按线程隔离。

## 8. 其他扩展点

| 方法 | 用途 |
| --- | --- |
| `parse_error_message(response)` | 从错误响应中提取消息；如果抛异常则忽略，不影响 HTTP 错误本身 |
| `parse_retry_after(response)` | 服务端使用其他限流 header 时覆盖 |
| `configure_session(session)` | 设置 `verify`、`cert`、`proxies` 等；每个线程调用一次 |

绝对 URL（例如分页链接）只有与 `base_url` 的协议、主机和端口都相同时才接受，避免把
认证信息发给其他服务器。把外部输入拼进路径时，请先用
`urllib.parse.quote(value, safe="")` 转义。
