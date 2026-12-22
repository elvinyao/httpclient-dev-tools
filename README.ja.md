# Resilient HTTP Client

[![CI](https://github.com/elvinyao/httpclient-dev-tools/actions/workflows/ci.yml/badge.svg)](https://github.com/elvinyao/httpclient-dev-tools/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/resilient-http-client)](https://pypi.org/project/resilient-http-client/)
[![Python](https://img.shields.io/pypi/pyversions/resilient-http-client)](https://pypi.org/project/resilient-http-client/)

[English](README.md) | **日本語** | [简体中文](README.zh-CN.md)

Requests で HTTP API を確実に呼び出すための部品です。互いに独立した 2 つの層から
選べます。

| やりたいこと | 使うもの | ドキュメント |
| --- | --- | --- |
| リトライ、ログ、構造化された例外を備えた、スレッドセーフな REST API クライアントを作る | `BaseApiClient`、`RetryPolicy` | [API クライアントガイド](docs/ja/api-client.md) |
| リトライ付きの標準 `requests.Session` を使う | `create_retry()`、`create_session()` | [利用ガイド](docs/ja/usage.md) |

## API クライアント

サービスごとに `BaseApiClient` を 1 回継承し、1 つのインスタンスを全スレッドで共有
します。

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

- 2、4、8 秒と jitter を待って最大 3 回リトライし、`Retry-After` にも従います。
- `429`、`500`、`502`、`503`、`504` と接続の切断でリトライするのは `GET`、`HEAD`、
  `OPTIONS` だけです。書き込みは、確実にサーバーへ届いていない場合だけ再送します。
  呼び出しごとに `retry=True` で変更できます。
- スレッドごとに専用の `requests.Session` を使います。
- リトライは `resilient_http_client.<service_name>` に記録します。logger を渡す必要は
  ありません。
- リトライしても失敗した場合は `ApiClientError` のサブクラスを送出します。

[examples/service_clients.py](examples/service_clients.py) に Jira、Confluence、
Mattermost のクライアント例があります。コピーして調整してください。

## セッションファクトリ

`create_session()` は Requests 標準の `Session`、`Response`、例外の型をそのまま使い、
控えめな urllib3 のリトライ方針と必須のデフォルトタイムアウトだけを加えます。

- 初回送信の後、最大 3 回までリトライします。
- ステータスと read のリトライは、デフォルトでは `GET`、`HEAD`、`OPTIONS`
  のみです。接続段階の失敗はリクエスト送信前に起きるため、メソッドを問わず
  リトライ対象になります。
- リトライ対象のステータスは `429`、`500`、`502`、`503`、`504` です。
- 係数 `0.5` の指数バックオフにランダムな jitter を加え、`Retry-After` にも
  従います。1 回の `Retry-After` の待ち時間はデフォルトで最大 60 秒に抑えられる
  ため、上流のヘッダー 1 つでワーカーが何時間も止まることはありません。
- `create_session()` を呼ぶたびに、独立した `requests.Session` と専用の
  `HTTPAdapter` コネクションプールを作ります。
- `timeout` は必須のキーワード専用引数です。正の数値または `(connect, read)`
  タプル（どちらか一方は `None` 可）を渡します。本当にタイムアウトが不要な場合
  だけ `timeout=None` を明示的に渡してください。省略すると `TypeError` に
  なります。

## インストール

```bash
pip install resilient-http-client
# または
uv add resilient-http-client
```

まだ PyPI に公開されていないバージョンを使う場合は、GitHub からタグまたは
コミットを固定してインストールします。

```bash
uv add 'resilient-http-client @ git+https://github.com/elvinyao/httpclient-dev-tools@<tag-or-commit>'
```

Python 3.9 以上に対応しています（CI で 3.9〜3.13 をテスト）。

## セッションファクトリのクイックスタート

以下の例は短くするためにリクエストを 1 回だけ送っています。実際のサービスでは、
起動時にセッションを 1 回だけ作り、すべての呼び出しで使い回し、終了時に閉じて
ください。呼び出しごとに作り直すと TCP と TLS のハンドシェイクを毎回やり直す
ことになり、コネクションプールの意味がなくなります。完全な書き方は利用ガイドの
`get_user()` の例を参照してください。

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

詳細：[利用ガイド](docs/ja/usage.md)

## 設計上の範囲

このパッケージには、特定サービス専用のクライアント、流量制御、サーキットブレーカー、
非同期対応は含まれません。

セッションファクトリでは、ベース URL、ログ、例外の変換、全体のデッドラインも
アプリケーション側で扱います。`headers`、`auth`、`proxies`、`verify`、`cert`、
`trust_env`、`max_redirects` などは、返された `requests.Session` に直接設定して
ください。このセッションでは、レスポンスヘッダーを受け取った後、ボディの読み込み中に
起きたエラーは自動リトライされません。リトライの仕組み、
タイムアウト、例外処理、ストリーミング、本番運用での注意点は
[利用ガイド](docs/ja/usage.md)を参照してください。

## ローカル開発

依存関係と lockfile は uv で管理しています。

```bash
uv sync --frozen
uv lock --check
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv build
```

自動修正とフォーマット：

```bash
uv run ruff check . --fix
uv run ruff format .
```

テストはローカルの HTTP サーバーを使い、インターネットには接続しません。
リリース手順は [RELEASING.md](RELEASING.md)、変更履歴は
[CHANGELOG.md](CHANGELOG.md) を参照してください。

## ライセンス

[MIT](LICENSE)
