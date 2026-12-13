# Resilient HTTP Client

[![CI](https://github.com/elvinyao/httpclient-dev-tools/actions/workflows/ci.yml/badge.svg)](https://github.com/elvinyao/httpclient-dev-tools/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/resilient-http-client)](https://pypi.org/project/resilient-http-client/)
[![Python](https://img.shields.io/pypi/pyversions/resilient-http-client)](https://pypi.org/project/resilient-http-client/)

[English](README.md) | [日本語](README.ja.md) | **简体中文**

为 Requests、HTTPX 和 aiohttp 提供轻量的 retry client/session factory。

三个后端都保持各自客户端、Response 和异常体系不变，并提供尽量一致的默认策略：

- 首次发送失败后最多重试 3 次。
- 默认 status/read retry 只允许 `GET`、`HEAD`、`OPTIONS`；Requests/aiohttp 的
  connect retry 是例外，详见后端对比。
- 默认状态码为 `429`、`500`、`502`、`503`、`504`。
- 默认指数退避系数为 `0.5`，带随机 jitter，并处理 `Retry-After`；单次
  `Retry-After` 等待默认最多 60 秒，避免上游一个 header 卡住 worker 数小时。
- 每次 factory 默认都创建独立客户端和连接池；HTTPX 显式注入 transport 时由调用方
  保证不复用。
- `timeout` 是 factory 的必填参数：必须传数值、tuple 或原生 timeout 对象；
  确实不要超时时显式传 `timeout=None`。漏传会立即 `TypeError`。

根包继续保持原来的 Requests API。HTTPX 和 aiohttp 使用独立子模块，避免三个
`Retry` 类型和同名 factory 混在一起：

```python
# Requests
from resilient_http_client import Retry, create_retry, create_session

# HTTPX
from resilient_http_client.httpx import (
    Retry,
    create_async_client,
    create_client,
    create_retry,
)

# aiohttp
from resilient_http_client.aiohttp import Retry, create_retry, create_session
```

## 安装

Requests 后端是基础安装的一部分：

```bash
pip install resilient-http-client
# 或
uv add resilient-http-client
```

按需安装 HTTPX、aiohttp 或全部后端：

```bash
pip install 'resilient-http-client[httpx]'
pip install 'resilient-http-client[aiohttp]'
pip install 'resilient-http-client[all]'
```

需要尚未发布到 PyPI 的版本时，从 GitHub 安装并固定到 tag 或 commit：

```bash
uv add 'resilient-http-client @ git+https://github.com/elvinyao/httpclient-dev-tools@<tag-or-commit>'
```

支持 Python 3.9 及以上版本（CI 覆盖 3.9 到 3.13）。

## 快速开始

下面的示例为了简短只发一次请求。真实服务应在启动时创建一次 Session/Client，
在多次 API 调用间复用，退出时关闭；每次调用都新建会反复做 TCP 和 TLS 握手，
连接池也就失去作用。完整写法见各后端指南中的 `get_user()` 示例。

### Requests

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

详细说明：[Requests 使用指南](docs/zh/usage.md)。

### HTTPX

同步 Client：

```python
import httpx

from resilient_http_client.httpx import create_client, create_retry


try:
    with create_client(create_retry(), timeout=(3, 20)) as client:
        response = client.get("https://api.example.com/health")
        response.raise_for_status()
        data = response.json()
except httpx.HTTPError:
    raise
```

异步 Client 使用同一份策略：

```python
import httpx

from resilient_http_client.httpx import create_async_client, create_retry


async def fetch_health() -> dict:
    try:
        async with create_async_client(
            create_retry(),
            timeout=(3, 20),
        ) as client:
            response = await client.get("https://api.example.com/health")
            response.raise_for_status()
            return response.json()
    except httpx.HTTPError:
        raise
```

详细说明：[HTTPX 使用指南](docs/zh/httpx.md)。

### aiohttp

```python
import aiohttp

from resilient_http_client.aiohttp import create_retry, create_session


async def fetch_health() -> dict:
    try:
        async with create_session(
            create_retry(),
            timeout=(3, 20),
        ) as session:
            async with session.get(
                "https://api.example.com/health",
            ) as response:
                response.raise_for_status()
                return await response.json()
    except aiohttp.ClientError:
        raise
```

详细说明：[aiohttp 使用指南](docs/zh/aiohttp.md)。

## 选择后端前必须知道的差异

相似的 factory 不会掩盖底层库的真实语义：

- Requests 和 aiohttp 使用 `urllib3.util.Retry`，支持 `connect`、`read`、
  `status`、`other` 分类预算；HTTPX 使用 `httpx_retries.Retry`，只有 `total`。
- Requests/aiohttp 的 connect retry 不受 `allowed_methods` 限制；HTTPX 的
  `allowed_methods` 会同时限制状态和所有 transport 异常 retry。
- Requests 和 aiohttp 的 GET 默认自动跟随 redirect（HEAD 默认不跟随）；HTTPX
  默认不跟随。
- 三个后端的 timeout 字段和单次覆盖方式不同。
- 收到响应头后，在消费响应体期间发生的错误都不会被这些 transport/middleware
  自动 retry。

完整矩阵和迁移建议见[三个后端对比](docs/zh/comparison.md)。

## 设计边界

本项目有意不增加自定义 Client、配置模型、业务异常、attempt 统计、
流量控制、熔断或总 deadline。APP 继续使用 Requests、HTTPX、aiohttp 的原生
request/Response API 处理认证、Cookie、redirect、日志和业务异常转换。factory
主要接收 retry 与 timeout；其他配置走各库原生的方式：

- Requests：返回的 Session 可直接改 `headers`、`auth`、`proxies`、`verify`、
  `cert`。
- HTTPX：可选 `transport=` 注入原生底层 transport，用于 proxy、TLS、HTTP/2 或
  连接池；`base_url`、`headers`、`auth`、`event_hooks` 可在返回的 Client 上直接设置。
- aiohttp：其他 `ClientSession` 构造参数（`base_url`、`headers`、`connector`、
  `trust_env`、`trace_configs` 等）原样透传给 `create_session()`。

## 本地开发

项目使用 uv 管理依赖和 lockfile：

```bash
uv sync --all-extras
uv lock --check
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv build
```

自动修复和格式化：

```bash
uv run ruff check . --fix
uv run ruff format .
```

测试使用本地 HTTP server 或受控 transport，不访问公网。发布步骤见
[RELEASING.md](RELEASING.md)，变更记录见 [CHANGELOG.md](CHANGELOG.md)。

## 许可证

[MIT](LICENSE)
