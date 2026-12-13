# Resilient HTTP Client

[![CI](https://github.com/elvinyao/httpclient-dev-tools/actions/workflows/ci.yml/badge.svg)](https://github.com/elvinyao/httpclient-dev-tools/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/resilient-http-client)](https://pypi.org/project/resilient-http-client/)
[![Python](https://img.shields.io/pypi/pyversions/resilient-http-client)](https://pypi.org/project/resilient-http-client/)

[English](README.md) | **日本語** | [简体中文](README.zh-CN.md)

Requests、HTTPX、aiohttp 向けの軽量なリトライ付きクライアント／セッション
ファクトリです。

各バックエンドのクライアント、レスポンス、例外の型はそのまま使います。
ファクトリが加えるのはリトライ方針とタイムアウトだけで、デフォルト値は 3 つの
ライブラリでできるだけ揃えています。

- 初回送信の後、最大 3 回までリトライします。
- ステータスと read のリトライは、デフォルトでは `GET`、`HEAD`、`OPTIONS`
  のみです。Requests と aiohttp の接続リトライはこの制限を受けません。詳しくは
  バックエンド比較を参照してください。
- リトライ対象のステータスは `429`、`500`、`502`、`503`、`504` です。
- 係数 `0.5` の指数バックオフにランダムな jitter を加え、`Retry-After` にも
  従います。1 回の `Retry-After` の待ち時間はデフォルトで最大 60 秒に抑えられる
  ため、上流のヘッダー 1 つでワーカーが何時間も止まることはありません。
- ファクトリを呼ぶたびに独立したクライアントとコネクションプールを作ります。
  HTTPX で transport を自分で渡す場合は、それを他で使い回さないでください。
- `timeout` は必須引数です。数値、タプル、またはライブラリ固有のタイムアウト
  オブジェクトを渡します。本当にタイムアウトが不要な場合だけ `timeout=None` を
  明示的に渡してください。省略すると `TypeError` になります。

パッケージのルートは Requests の API を公開します。HTTPX と aiohttp は別の
サブモジュールにあり、3 種類の `Retry` 型と同名のファクトリが混ざらないように
しています。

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

## インストール

Requests バックエンドは基本インストールに含まれます。

```bash
pip install resilient-http-client
# または
uv add resilient-http-client
```

必要に応じて HTTPX、aiohttp、または両方を追加します。

```bash
pip install 'resilient-http-client[httpx]'
pip install 'resilient-http-client[aiohttp]'
pip install 'resilient-http-client[all]'
```

まだ PyPI に公開されていないバージョンを使う場合は、GitHub からタグまたは
コミットを固定してインストールします。

```bash
uv add 'resilient-http-client @ git+https://github.com/elvinyao/httpclient-dev-tools@<tag-or-commit>'
```

Python 3.9 以上に対応しています（CI で 3.9〜3.13 をテスト）。

## クイックスタート

以下の例は短くするためにリクエストを 1 回だけ送っています。実際のサービスでは、
起動時にセッション／クライアントを 1 回だけ作り、すべての呼び出しで使い回し、
終了時に閉じてください。呼び出しごとに作り直すと TCP と TLS のハンドシェイクを
毎回やり直すことになり、コネクションプールの意味がなくなります。完全な書き方は
各バックエンドのガイドにある `get_user()` の例を参照してください。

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
    # 最終的な失敗を記録する、業務例外に変換する、または縮退運転する。
    raise
```

詳細：[Requests ガイド](docs/ja/usage.md)

### HTTPX

同期クライアント：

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

非同期クライアントも同じ方針を使います。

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

詳細：[HTTPX ガイド](docs/ja/httpx.md)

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

詳細：[aiohttp ガイド](docs/ja/aiohttp.md)

## バックエンドを選ぶ前に知っておくべき違い

ファクトリの形が似ていても、下のライブラリの実際の挙動は隠しません。

- Requests と aiohttp は `urllib3.util.Retry` を使い、`connect`、`read`、
  `status`、`other` の分類ごとの上限を持てます。HTTPX は `httpx_retries.Retry`
  を使い、上限は `total` だけです。
- Requests／aiohttp の接続リトライは `allowed_methods` の制限を受けません。
  HTTPX の `allowed_methods` はステータスとすべての transport 例外のリトライを
  制限します。
- Requests と aiohttp は GET のリダイレクトにデフォルトで追従します（HEAD は
  追従しません）。HTTPX はデフォルトで追従しません。
- タイムアウトの項目とリクエスト単位の上書き方法は 3 つで異なります。
- レスポンスヘッダーを受け取った後、ボディの読み込み中に起きたエラーは、
  どのバックエンドでも自動リトライされません。

完全な比較表と移行のポイントは[バックエンド比較](docs/ja/comparison.md)を
参照してください。

## 設計上の範囲

このプロジェクトは、独自クライアント、設定モデル、業務例外、試行回数の統計、
流量制御、サーキットブレーカー、全体のデッドラインを意図的に持ちません。
認証、Cookie、リダイレクト、ログ、業務例外への変換は、Requests、HTTPX、aiohttp
の標準のリクエスト／レスポンス API でそのまま行います。ファクトリが受け取るのは
主にリトライ方針とタイムアウトで、それ以外は各ライブラリの標準の方法で設定します。

- Requests：返されたセッションの `headers`、`auth`、`proxies`、`verify`、
  `cert` を直接変更します。
- HTTPX：プロキシ、TLS、HTTP/2、コネクションプールには `transport=` で標準の
  transport を渡します。`base_url`、`headers`、`auth`、`event_hooks` は返された
  クライアントに直接設定できます。
- aiohttp：その他の `ClientSession` の引数（`base_url`、`headers`、
  `connector`、`trust_env`、`trace_configs` など）は `create_session()` が
  そのまま渡します。

## ローカル開発

依存関係と lockfile は uv で管理しています。

```bash
uv sync --all-extras
uv lock --check
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv build
```

自動修正とフォーマット：

```bash
uv run ruff check . --fix
uv run ruff format .
```

テストはローカルの HTTP サーバーか制御された transport を使い、インターネットには
接続しません。リリース手順は [RELEASING.md](RELEASING.md)、変更履歴は
[CHANGELOG.md](CHANGELOG.md) を参照してください。

## ライセンス

[MIT](LICENSE)
