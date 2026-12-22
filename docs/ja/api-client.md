# API クライアントガイド

[English](../en/api-client.md) | **日本語** | [简体中文](../zh/api-client.md)

`BaseApiClient` は REST API クライアントを作るための基底クラスです。サービスごとに
1 回継承し、プロセス全体で 1 つのインスタンスを共有します。URL の組み立て、スレッド
ごとのセッション、リトライ、ログ、例外を担当するので、サブクラスには認証、エラー
メッセージの解析、業務メソッドだけを書きます。

リトライ付きの標準 `requests.Session` だけが必要な場合は
[利用ガイド](usage.md)を参照してください。

## 1. クライアントを作る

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
        # 読み取り専用の POST。この呼び出しは安全にリトライできると宣言する。
        return self.request_json("POST", "/rest/api/2/search", json={"jql": jql}, retry=True)

    def create_issue(self, fields):
        # 冪等ではない。確実に未送信の場合だけ自動でリトライされる。
        return self.request_json("POST", "/rest/api/2/issue", json={"fields": fields})


jira = JiraClient("https://example.com/jira", auth=HTTPBasicAuth("user", "password"))
issue = jira.get_issue("OPS-42")
```

Jira、Confluence、Mattermost の完全な例は
[examples/service_clients.py](../../examples/service_clients.py) にあります。
アプリケーションにコピーして調整してください。パッケージには含まれません。

`request()` と `get()`、`post()`、`put()`、`patch()`、`delete()` は標準の
`requests.Response` を返します。`request_json()` はデコード済みの JSON を返し、
ボディが空の場合は `None` を返します。

## 2. リトライされる条件

デフォルトでは最大 3 回、2 秒、4 秒、8 秒待ってからリトライします。毎回 0〜0.5 秒の
ランダムな jitter が加わります。

| 失敗の種類 | GET / HEAD / OPTIONS | POST / PUT / PATCH / DELETE |
| --- | --- | --- |
| 未送信：DNS の失敗、接続拒否、接続タイムアウト | する | する |
| 処理済みの可能性あり：切断、読み取りタイムアウト、ボディの途中切れ | する | **しない** |
| ステータス 429、500、502、503、504 | する | しない |
| その他の 4xx、TLS エラー、プロキシエラー | しない | しない |

リトライでは毎回まったく同じ内容を送ります。ジェネレーターのように巻き戻せない
ボディを渡した場合、その呼び出しはリトライされません。

`retry` を使うと呼び出しごとに変更できます。

| 値 | 意味 |
| --- | --- |
| `None`（デフォルト） | クライアントの方針を使う |
| `True` | この呼び出しは冪等であると宣言し、GET と同じ条件でリトライする |
| `False` | 1 回だけ送信する。接続の失敗もリトライしない |
| `RetryPolicy(...)` | この呼び出しだけ別の方針を使う |

## 3. `RetryPolicy`

```python
from resilient_http_client import RetryPolicy

policy = RetryPolicy(max_retries=3, retry_statuses={429, 500}, base_delay=2, jitter=0)
```

| 引数 | デフォルト | 効果 |
| --- | --- | --- |
| `max_retries` | `3` | 最初のリクエスト後のリトライ回数 |
| `allowed_methods` | GET、HEAD、OPTIONS | 冪等とみなすメソッド |
| `retry_statuses` | 429、500、502、503、504 | 冪等なメソッドでリトライするステータス |
| `always_retry_statuses` | 空 | POST を含む全メソッドでリトライするステータス |
| `base_delay`、`multiplier` | `2.0`、`2.0` | 最初の待ち秒数と増加倍率 |
| `max_delay` | `30.0` | 1 回の指数バックオフの上限 |
| `jitter` | `0.5` | ランダムに加える待ち時間の上限。`0` なら正確に 2、4、8 秒 |
| `retry_after_max` | `60.0` | 待つ価値があるとみなす `Retry-After` の上限 |
| `max_elapsed` | `120.0` | 合計時間がこれを超える場合は新しいリトライを始めない |

- `Retry-After` は待ち時間の下限です。`retry_after_max` を超える時間を要求された
  場合は、早すぎるリトライをせずにすぐ失敗します。元の値は例外の `retry_after` に
  残ります。
- `max_elapsed` は実行中のリクエストを中断しないため、厳密なデッドラインでは
  ありません。
- `always_retry_statuses={429}` は一括書き込みに向いています。ただし、429 を返した
  リクエストが処理されていないとサーバーが保証している場合に限ります。

## 4. 例外

リトライしても失敗した場合は例外を送出します。エラーオブジェクトを返すことはない
ので、戻り値は必ず成功した結果です。

```text
ApiClientError
├── ApiTransportError        使える HTTP レスポンスがない
│   ├── ApiTimeoutError
│   └── ApiConnectionError
├── ApiHttpError             サーバーがエラーステータスを返した
│   ├── ApiAuthError         401、403
│   ├── ApiNotFoundError     404
│   ├── ApiRateLimitError    429
│   └── ApiServerError       5xx
└── ApiDecodeError           成功したが正しい JSON ではない（ログインページなど）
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

- すべての例外に `service`、`method`、`path`、`attempts`、`status_code`、
  `request_id` があります。
- `ApiHttpError` には `response`、`error_message`、`retry_after` もあります。
- `ApiTransportError.request_sent` が `False` なら、リクエストは確実にサーバーへ
  届いていません。
- 元の Requests の例外は `__cause__` にあります。
- 不正な URL などの引数の誤りは、`ApiClientError` ではなく `ValueError` などの標準の
  例外になります。

書き込みはデフォルトでリダイレクトに従いません。従うと多くの場合 GET に変わって
しまうためです。代わりに `ApiHttpError` を送出します。よくある原因は、`base_url` が
`http://` になっていることや、ログインの期限切れです。

## 5. 冪等でない操作を手動でリトライする

書き込みの結果がわからないときは、前回の試行が成功していないかを確認してから再送
します。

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

Jira の検索インデックスには少し遅れがあるため、重複の可能性は下がりますが、完全には
防げません。

## 6. ログ

logger を渡す引数はありません。各クライアントは
`resilient_http_client.<service_name>` に出力し、レベルと出力先はアプリケーションが
設定します。

```python
logging.basicConfig(level=logging.INFO)
logging.getLogger("resilient_http_client.jira").setLevel(logging.DEBUG)
```

| レベル | 内容 |
| --- | --- |
| `DEBUG` | 受信したすべてのレスポンス |
| `WARNING` | すべてのリトライ。例：`jira GET /rest/api/2/issue/OPS-42 failed (HTTP 503), attempt 1/4, retrying in 2.3s` |

- 最終的な失敗は例外を送出するだけでログには出しません。アプリケーション側で 1 回
  だけ記録できます。
- リトライの記録には `http_service`、`http_method`、`http_path`、`http_status`、
  `http_attempt`、`http_max_attempts`、`http_retry_reason`、`http_retry_delay` が
  付き、JSON ログに利用できます。
- このライブラリのログと例外メッセージには、クエリ、ヘッダー、ボディを含めません。
  ただし `__cause__` の文字列にはクエリが含まれることがあり、`logger.exception()` は
  それを出力します。クエリに秘密情報を入れないでください。

メトリクスやアラートには `on_retry` コールバックを使います。`RetryEvent` を受け取り
ます。

```python
jira = JiraClient(url, on_retry=lambda event: metrics.increment("retry", tags=[event.service]))
```

## 7. スレッドとライフサイクル

- 起動時にサービスごとに 1 つのインスタンスを作り、全スレッドで共有します。各
  スレッドは専用の `requests.Session` を使い、スレッドが終わると解放されます。
- サブクラスでは、リクエストごとのデータを `self` に保存しないでください。
- 独自の `auth` オブジェクトも全スレッドで共有されるため、スレッドセーフにして
  ください。
- 終了時に `close()` を呼ぶか、`with` を使います。実行中のリクエストは完了し、待機中
  のリトライはすぐに止まって最後の失敗を送出し、以後の新しいリクエストは
  `RuntimeError` になります。
- fork した子プロセスでは自動的に新しいセッションを作ります。
- サーバーが設定した Cookie はデフォルトで破棄します。ログインに Cookie が必要な
  場合は `persist_cookies=True` を渡してください。その場合もスレッドごとに分かれます。

## 8. その他の拡張ポイント

| メソッド | 用途 |
| --- | --- |
| `parse_error_message(response)` | エラーレスポンスからメッセージを取り出す。例外が起きても HTTP エラーは報告される |
| `parse_retry_after(response)` | サービスが別のレート制限ヘッダーを使う場合に上書きする |
| `configure_session(session)` | `verify`、`cert`、`proxies` などを設定する。スレッドごとに 1 回呼ばれる |

ページネーションのリンクなどの絶対 URL は、スキーム、ホスト、ポートが `base_url` と
一致する場合だけ受け付けます。認証情報がほかのサーバーに送られることはありません。
外部からの入力をパスに入れるときは、先に `urllib.parse.quote(value, safe="")` で
エスケープしてください。
