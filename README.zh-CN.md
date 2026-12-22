# Resilient HTTP Client

[![CI](https://github.com/elvinyao/httpclient-dev-tools/actions/workflows/ci.yml/badge.svg)](https://github.com/elvinyao/httpclient-dev-tools/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/resilient-http-client)](https://pypi.org/project/resilient-http-client/)
[![Python](https://img.shields.io/pypi/pyversions/resilient-http-client)](https://pypi.org/project/resilient-http-client/)

[English](README.md) | [日本語](README.ja.md) | **简体中文**

基于 Requests 可靠调用 HTTP API 的基础组件。提供两层互相独立的能力，按需选用：

| 需求 | 使用 | 文档 |
| --- | --- | --- |
| 线程安全的 REST API 客户端类，带重试、日志和结构化异常 | `BaseApiClient`、`RetryPolicy` | [API 客户端指南](docs/zh/api-client.md) |
| 带重试的原生 `requests.Session` | `create_retry()`、`create_session()` | [使用指南](docs/zh/usage.md) |

## API 客户端

每个服务继承一次 `BaseApiClient`，所有线程共用一个实例：

```python
from requests.auth import HTTPBasicAuth

from resilient_http_client import ApiClientError, ApiNotFoundError, BaseApiClient


class JiraClient(BaseApiClient):
    service_name = "jira"

    def get_issue(self, key):
        return self.request_json("GET", f"/rest/api/2/issue/{key}")


jira = JiraClient("https://example.com/jira", auth=HTTPBasicAuth("user", "password"))

try:
    issue = jira.get_issue("OPS-42")
except ApiNotFoundError:
    issue = None
except ApiClientError as error:
    print(error.status_code, error.attempts, error)
    raise
```

- 最多重试 3 次，等待 2、4、8 秒并加 jitter，遵循 `Retry-After`。
- 只有 `GET`、`HEAD`、`OPTIONS` 会在 `429`、`500`、`502`、`503`、`504` 和连接中断时
  重试。写操作只有在确定没有到达服务端时才会重发，除非该次调用传了 `retry=True`。
- 每个线程使用自己的 `requests.Session`。
- 重试日志写入 `resilient_http_client.<service_name>`，不需要传入 logger。
- 重试后仍然失败时，抛出 `ApiClientError` 的子类。

[examples/service_clients.py](examples/service_clients.py) 提供 Jira、Confluence 和
Mattermost 的客户端示例，可复制后修改。

## Session factory

`create_session()` 保持 Requests 原生的 `Session`、`Response` 和异常体系不变，只增加
一套保守的 urllib3 重试策略和必填的默认 timeout：

- 首次发送失败后最多重试 3 次。
- 默认 status 和 read retry 只允许 `GET`、`HEAD`、`OPTIONS`；连接阶段失败发生
  在请求发送前，不受此限制。
- 默认重试状态码为 `429`、`500`、`502`、`503`、`504`。
- 默认指数退避系数为 `0.5`，带随机 jitter，并遵循 `Retry-After`；单次
  `Retry-After` 等待默认最多 60 秒，避免上游一个 header 卡住 worker 数小时。
- 每次调用 `create_session()` 都会创建独立的 `requests.Session` 和各自的
  `HTTPAdapter` 连接池。
- `timeout` 是必填的 keyword-only 参数：传入正数或 `(connect, read)` 元组
  （其中一项可为 `None`）；确实不需要超时时显式传 `timeout=None`。漏传会立即
  抛出 `TypeError`。

## 安装

```bash
pip install resilient-http-client
# 或
uv add resilient-http-client
```

需要尚未发布到 PyPI 的版本时，从 GitHub 安装并固定到 tag 或 commit：

```bash
uv add 'resilient-http-client @ git+https://github.com/elvinyao/httpclient-dev-tools@<tag-or-commit>'
```

支持 Python 3.9 及以上版本（CI 覆盖 3.9 到 3.13）。

## Session factory 快速开始

下面的示例为了简短只发一次请求。真实服务应在启动时创建一次 Session，在多次 API
调用间复用，退出时关闭；每次调用都新建会反复做 TCP 和 TLS 握手，连接池也就失去
作用。完整写法见使用指南中的 `get_user()` 示例。

```python
import requests

from resilient_http_client import create_retry, create_session


try:
    with create_session(create_retry(), timeout=(3, 20)) as session:
        response = session.get("https://api.example.com/health")
        response.raise_for_status()
        data = response.json()
except requests.RequestException:
    # 记录最终失败、转换业务异常或执行降级。
    raise
```

详细说明：[使用指南](docs/zh/usage.md)。

## 设计边界

本包不包含针对具体服务的客户端、流量控制、熔断和异步支持。

Session factory 还把 base URL、日志、异常转换和总 deadline 留给应用处理。
`headers`、`auth`、`proxies`、`verify`、`cert`、`trust_env`、`max_redirects` 等配置
直接在返回的 `requests.Session` 上设置即可。它创建的 Session 收到响应头后，在读取
响应体期间发生的错误不会被自动重试。关于重试语义、timeout、异常处理、流式读取和生产环境注意事项，请参阅
[使用指南](docs/zh/usage.md)。

## 本地开发

项目使用 uv 管理依赖和 lockfile：

```bash
uv sync --frozen
uv lock --check
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv build
```

自动修复和格式化：

```bash
uv run ruff check . --fix
uv run ruff format .
```

测试使用本地 HTTP server，不访问公网。发布步骤见 [RELEASING.md](RELEASING.md)，
变更记录见 [CHANGELOG.md](CHANGELOG.md)。

## 许可证

[MIT](LICENSE)
