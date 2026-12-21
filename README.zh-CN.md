# Resilient HTTP Client

[![CI](https://github.com/elvinyao/httpclient-dev-tools/actions/workflows/ci.yml/badge.svg)](https://github.com/elvinyao/httpclient-dev-tools/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/resilient-http-client)](https://pypi.org/project/resilient-http-client/)
[![Python](https://img.shields.io/pypi/pyversions/resilient-http-client)](https://pypi.org/project/resilient-http-client/)

[English](README.md) | [日本語](README.ja.md) | **简体中文**

面向 Requests 的轻量 retry session factory。

它保持 Requests 原生的 `Session`、`Response` 和异常体系不变，只增加一套保守的
urllib3 重试策略和必填的默认 timeout：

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

这个包只公开三个入口：

```python
from resilient_http_client import Retry, create_retry, create_session
```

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

## 快速开始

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

本项目有意不增加自定义 Client、配置模型、业务异常、attempt 统计、流量控制、
熔断或总 deadline。应用继续使用 Requests 原生的 Session、request 和 Response
API 处理认证、Cookie、redirect、日志和业务异常转换。`headers`、`auth`、
`proxies`、`verify`、`cert`、`trust_env`、`max_redirects` 等配置直接在返回的
`requests.Session` 上设置即可。

收到响应头后、在读取响应体期间发生的错误不会被自动重试，需要由应用层自行处理。
关于重试语义、timeout、异常处理、流式读取和生产环境注意事项，请参阅
[使用指南](docs/zh/usage.md)。

## 本地开发

项目使用 uv 管理依赖和 lockfile：

```bash
uv sync --frozen
uv lock --check
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run mypy src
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
