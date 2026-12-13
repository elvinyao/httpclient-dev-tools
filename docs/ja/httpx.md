# HTTPX バックエンド詳細ガイド

[English](../en/httpx.md) | **日本語** | [简体中文](../zh/httpx.md)

HTTPX バックエンドは同期の `httpx.Client` と非同期の `httpx.AsyncClient` の両方に
対応しています。`httpx-retries` 0.4.6 の標準の `Retry` と `RetryTransport` を
使い、レスポンスをラップせず、HTTPX の例外を Requests の例外や業務例外に変換する
こともありません。

関連ドキュメント：[Requests バックエンド](usage.md)、
[aiohttp バックエンド](aiohttp.md)、[バックエンド比較](comparison.md)

## 1. インストールと公開 API

```bash
pip install 'resilient-http-client[httpx]'
# または
uv add 'resilient-http-client[httpx]'
```

HTTPX の API は独立したサブモジュールにあります。

```python
from resilient_http_client.httpx import (
    Retry,
    create_async_client,
    create_client,
    create_retry,
)
```

- `Retry` は標準の `httpx_retries.Retry` で、`urllib3.util.Retry` ではありません。
- `create_retry()` はよくある用途向けの控えめな方針を作ります。
- `create_client()` は標準の同期 `httpx.Client` を返します。
- `create_async_client()` は標準の非同期 `httpx.AsyncClient` を返します。

ルートパッケージから Retry を import して HTTPX のファクトリに渡さないでください。
ルートの `Retry` は urllib3 のもので型に互換性がなく、ファクトリはコネクション
プールを作る前に分かりやすい `TypeError` を発生させます。

## 2. 推奨する使い方

### 2.1 同期クライアント

```python
import httpx

from resilient_http_client.httpx import create_client, create_retry


def get_user(client: httpx.Client, user_id: str) -> dict:
    try:
        response = client.get(f"/v1/users/{user_id}")
        response.raise_for_status()
        return response.json()
    except httpx.HTTPError:
        # ここで受け取るのは、内部の試行がすべて終わった後の最終的な HTTPX 例外。
        raise


# 起動時に 1 回だけ作り、すべての呼び出しで同じクライアントとプールを使い回す。終了時に閉じる。
with create_client(create_retry(), timeout=(3, 20)) as client:
    client.base_url = "https://api.example.com"
    client.headers["User-Agent"] = "my-service/1.0"

    first = get_user(client, "123")
    second = get_user(client, "456")
```

`base_url`、`headers`、`auth`、`event_hooks` は標準の `httpx.Client` の書き込み
可能な属性です。ファクトリが返した後に直接設定すればよく、ファクトリを迂回する
必要はありません。

### 2.2 非同期クライアント

```python
import httpx

from resilient_http_client.httpx import create_async_client, create_retry


async def get_user(client: httpx.AsyncClient, user_id: str) -> dict:
    try:
        response = await client.get(f"/v1/users/{user_id}")
        response.raise_for_status()
        return response.json()
    except httpx.HTTPError:
        raise


async def main() -> None:
    # 例えば FastAPI の lifespan で 1 回だけ作り、すべてのリクエストで使い回し、
    # アプリケーション終了時に閉じる。
    async with create_async_client(create_retry(), timeout=(3, 20)) as client:
        client.base_url = "https://api.example.com"
        first = await get_user(client, "123")
        second = await get_user(client, "456")
```

同期と非同期のファクトリは同じ Retry 設定を使います。同期のバックオフは現在の
スレッドをブロックし、非同期のバックオフは `asyncio.sleep()` で待つため
イベントループをブロックしません。

## 3. `create_retry()`

ヘルパーのよく使う引数をすべて書くと次のとおりです。

```python
retry = create_retry(
    total=3,
    allowed_methods=frozenset({"GET", "HEAD", "OPTIONS"}),
    status_forcelist=frozenset({429, 500, 502, 503, 504}),
    retry_on_exceptions=(
        httpx.ConnectError,
        httpx.ConnectTimeout,
        httpx.ReadError,
        httpx.ReadTimeout,
        httpx.RemoteProtocolError,
        httpx.ProxyError,
    ),
    backoff_factor=0.5,
    backoff_jitter=1.0,
    max_backoff_wait=60.0,
)
```

ヘルパーは次の値を常に設定します。

```python
respect_retry_after_header = True
```

各引数の意味：

| 引数 | デフォルト | 意味 |
|---|---:|---|
| `total` | `3` | 初回送信後に許可するリトライの合計回数 |
| `allowed_methods` | `GET/HEAD/OPTIONS` | RetryTransport のリトライループに入れるメソッド |
| `status_forcelist` | `429/500/502/503/504` | リトライするレスポンスステータス |
| `retry_on_exceptions` | よくある 6 種類の transport 例外 | リトライする transport 例外 |
| `backoff_factor` | `0.5` | 指数バックオフの係数 |
| `backoff_jitter` | `1.0` | 各バックオフのうちランダム化する割合（`0..1`）。`1.0` は full jitter、`0` で無効 |
| `max_backoff_wait` | `60.0` | 1 回の待ち時間の上限（秒）。指数バックオフと `Retry-After` の両方に効く |

`total=3` は初回送信後に最大 3 回リトライ、つまり最大 4 回送信するという意味です。
論理リクエストはそれぞれ `attempts_made=0` から始まり、あるリクエストで使った
回数が同じクライアントの次のリクエストに影響することはありません。

### 3.1 HTTPX には合計の上限しかない

`httpx_retries.Retry` 0.4.6 には `total` しかなく、urllib3 の `connect`、`read`、
`status`、`other` のような分類ごとの上限はありません。ステータスのレスポンスと
許可したすべての例外が同じ合計の上限を消費するため、「接続のリトライは最大 3 回、
ステータスのリトライは 1 回」のような設定はできません。

分類ごとの上限が必要な場合は、Requests／aiohttp バックエンドを選ぶか、業務層で
明示的な状態機械を実装してください。urllib3 の Retry を HTTPX のファクトリに
渡さないでください。

### 3.2 `allowed_methods` はすべてのリトライを制限する

HTTPX の `RetryTransport` はリトライループに入る前にメソッドを確認します。
そのため `allowed_methods` は次のすべてを制限します。

- ステータスコードのリトライ。
- 接続タイムアウト、DNS 失敗、接続拒否などの接続時の例外のリトライ。
- read タイムアウト、切断、その他設定したすべての transport 例外のリトライ。

デフォルトの方針では、POST は接続前に失敗してもリトライされません。これは
Requests や aiohttp とは異なります。そちらでは urllib3 の connect 分類は
`allowed_methods` の制限を受けません。

httpx-retries 0.4.6 は空集合を上流のデフォルト集合に戻してしまい、リトライの
範囲が意図せず広がるおそれがあるため、ヘルパーは空の `allowed_methods` を拒否
します。すべてのリトライを止めるには次のようにします。

```python
retry = create_retry(total=0)
```

### 3.3 ステータスのリトライを無効にする

ヘルパーは `None` または空集合を「すべての HTTP ステータスのリトライを無効にする」
と解釈します。

```python
retry = create_retry(status_forcelist=())
```

httpx-retries 0.4.6 が空集合を自身のデフォルトのステータス集合に置き換えるのを
防ぐため、内部の方針ではあり得ないステータス値を使ってこの意図を保存しています。

### 3.4 デフォルトでリトライする例外

デフォルトでリトライするもの：

- `httpx.ConnectError`
- `httpx.ConnectTimeout`
- `httpx.ReadError`
- `httpx.ReadTimeout`
- `httpx.RemoteProtocolError`
- `httpx.ProxyError`

リストにない例外、例えば `httpx.WriteError`、`httpx.WriteTimeout`、
`httpx.PoolTimeout`、URL のエラー、プログラム自体の例外はデフォルトでは
リトライしません。HTTPX では TLS や証明書のハンドシェイク失敗がリストにある
`httpx.ConnectError` にラップされることがあり、その場合はリトライされる可能性が
あります。実際に受け取る例外の型で判断してください。範囲を広げる前に、メソッドが
冪等であることとボディを再送できることを確認してください。

```python
retry = create_retry(
    retry_on_exceptions=(
        httpx.ConnectError,
        httpx.ConnectTimeout,
        httpx.ReadError,
        httpx.ReadTimeout,
        httpx.RemoteProtocolError,
        httpx.ProxyError,
        httpx.WriteTimeout,
    ),
)
```

`None` または空集合を明示的に渡すと、すべての transport 例外のリトライを無効に
します。httpx-retries が `None` をより広い上流のデフォルトの例外集合に戻すのを
防ぐためです。

```python
retry = create_retry(retry_on_exceptions=None)
```

これはステータスコードのリトライは止めません。すべてのリトライを止めるには
`total=0` を設定してください。

## 4. バックオフと `Retry-After`

`Retry-After` を除くと、httpx-retries 0.4.6 は次の式を使います。

```text
backoff_factor * 2 ** attempts_made
```

デフォルトの `backoff_factor=0.5` では、最初の 3 回のリトライの計算値は
`1 秒、2 秒、4 秒` です。ヘルパーのデフォルトは `backoff_jitter=1.0`
（full jitter）で、実際の待ち時間は 0 からその値までのランダムな値になり、
多数のインスタンスが同時にリトライするのを防ぎます。`backoff_jitter=0` を渡すと
固定の値になります。ヘルパーはデフォルトで各待ち時間を `max_backoff_wait=60 秒`
に制限します（標準の Retry のデフォルトは 120 秒）。

`respect_retry_after_header=True` の場合、リトライするレスポンスに有効な
`Retry-After` があれば指数バックオフより優先され、こちらも `max_backoff_wait`
の制限を受けます。次の点に注意してください。

- HTTPX はステータスがすでに `status_forcelist` に含まれている場合にだけ
  リトライします。`Retry-After` だけで他のステータスがリトライ対象になることは
  ありません。
- 解析できないヘッダーは warning を記録して指数バックオフに戻り、方針の例外は
  発生しません。
- タイムアウトは同期の待機を途中で打ち切りません。非同期クライアントの待機は
  外側からキャンセルできます。
- 上流が `Retry-After: 3600` を返しても、`max_backoff_wait`（デフォルト 60 秒）
  だけ待ってリトライします。

高度な設定の例：

```python
import httpx

from resilient_http_client.httpx import Retry, create_client


retry = Retry(
    total=5,
    allowed_methods=frozenset({"GET", "HEAD", "OPTIONS"}),
    status_forcelist=frozenset({429, 500, 502, 503, 504}),
    retry_on_exceptions=(
        httpx.ConnectError,
        httpx.ConnectTimeout,
        httpx.ReadError,
        httpx.ReadTimeout,
        httpx.RemoteProtocolError,
        httpx.ProxyError,
    ),
    backoff_factor=0.5,
    backoff_jitter=0.25,
    max_backoff_wait=30,
    respect_retry_after_header=True,
)

with create_client(retry, timeout=(3, 20)) as client:
    response = client.get("https://api.example.com/health")
```

httpx-retries 0.4.6 の `backoff_jitter` は `0` から `1` の割合です。urllib3 の
「ランダムな秒数を加える」という意味とは異なります。

## 5. タイムアウト

ファクトリのシグネチャは次のとおりです。

```python
def create_client(retry, *, timeout, transport=None) -> httpx.Client: ...


def create_async_client(retry, *, timeout, transport=None) -> httpx.AsyncClient: ...
```

`timeout` にはデフォルト値がなく、必ず渡す必要があります。省略するとすぐに
`TypeError` が発生するため、知らないうちに HTTPX 標準の 5 秒のデフォルト
タイムアウトを無効にしてしまうことはありません。

タイムアウトには数値、`httpx.Timeout`、または 2／3／4 要素のタプルを渡せます。
ファクトリはタプルを `httpx.Timeout` の connect/read/write/pool の各項目に
正規化し、それ以外の長さはすぐに `TypeError` にします。

### 5.1 デフォルトと上書き

`timeout=None` を明示すると、HTTPX 標準の 5 秒のデフォルトが無効になり、4 つの
段階すべてに制限がなくなります。本当に無限に待つ必要がある場合だけ使って
ください。

```python
with create_client(create_retry(), timeout=None) as client:
    # connect/read/write/pool のいずれにもタイムアウトがない。
    response = client.get(url)
```

本番環境では明示的に設定してください。

```python
with create_client(create_retry(), timeout=(3, 20)) as client:
    # 2 要素のタプル：connect=3、read=20、write/pool は制限なし。
    normal = client.get(url)

    # リクエスト単位の数値：4 つの段階すべて 5 秒。
    bounded = client.get(url, timeout=5)

    # リクエスト単位で None を明示：4 つの段階すべてタイムアウトなし。
    unbounded = client.get(url, timeout=None)
```

4 つの段階を個別に制御するには標準の型を使います。

```python
timeout = httpx.Timeout(
    connect=3,
    read=20,
    write=10,
    pool=2,
)

with create_client(create_retry(), timeout=timeout) as client:
    response = client.get(url)
```

### 5.2 タイムアウトはリトライ全体のデッドラインではない

HTTPX のタイムアウトは connect、read、write、pool の操作をそれぞれ制限し、
物理的な試行のたびに改めて適用されます。複数の試行、バックオフ、`Retry-After`
は積み重なるため、`timeout=20` でも論理リクエスト全体が 20 秒以内に終わるとは
限りません。

全体の SLA が必要な場合は、上位の層で同期のデッドラインを使うか、非同期の
呼び出しを Python 3.11 以降の `asyncio.timeout()` やフレームワークの
キャンセル機構で囲んでください。Python 3.9/3.10 では `asyncio.wait_for()` を
使えます。どの方法でも、キャンセルした時点で上流の操作がすでに実行されている
可能性を考慮してください。

## 6. ステータスのレスポンスと標準の例外

httpx-retries 0.4.6 には urllib3 の `raise_on_status` がありません。ステータスの
リトライを使い切ると、常に最後の標準の `httpx.Response` が返ります。

```python
with create_client(create_retry(), timeout=(3, 20)) as client:
    response = client.get(url)
    response.raise_for_status()
```

- 400／403 など設定していないステータスはすぐに返ります。
- 429/500/502/503/504 はまずリトライし、使い切ると最後のレスポンスが返ります。
- `response.raise_for_status()` は最終的な 4xx/5xx に対して
  `httpx.HTTPStatusError` を発生させます。
- transport のリトライを使い切ると、最後の標準の HTTPX 例外（例えば
  `httpx.ConnectError` や `httpx.ReadTimeout`）が改めて発生します。

業務層では、最終結果が失敗した場合にだけ 1 回ログを記録できます。

```python
try:
    with create_client(create_retry(), timeout=(3, 20)) as client:
        response = client.get(url)
        response.raise_for_status()
except httpx.HTTPStatusError as error:
    status = error.response.status_code
    # 最終的なステータスに応じて業務例外に変換する。
    raise
except (httpx.TimeoutException, httpx.NetworkError):
    # 内部の transport の試行はすべて終わっている。
    raise
except httpx.HTTPError:
    raise
```

## 7. リダイレクト

HTTPX のクライアントはデフォルトで `follow_redirects=False` です。Requests や
aiohttp がデフォルトで自動的に追従するのとは異なります。

```python
with create_client(create_retry(), timeout=(3, 20)) as client:
    response = client.get(url, follow_redirects=True)
```

リダイレクトは HTTPX のクライアント層が管理し、物理リクエスト内部の Retry の
`total` は消費しません。自動リダイレクトを有効にすると、各リダイレクトの段が
新しい transport のリクエストになり、それぞれ完全なリトライの上限を持つため、
合計の送信回数は `total + 1` を大きく超えることがあります。途中のレスポンスは
`response.history` にあります。

## 8. ストリーミングとボディの再送

HTTPX は明示的なストリームのコンテキストを使います。

```python
with create_client(create_retry(), timeout=(3, 20)) as client:
    with client.stream("GET", download_url) as response:
        response.raise_for_status()
        for chunk in response.iter_bytes():
            process(chunk)
```

非同期版は `async with client.stream(...)` と `async for` を使います。

`RetryTransport` が見られるのは、transport がレスポンスヘッダーを返す前の例外
だけです。ヘッダーが返った後、`.read()`、`.iter_bytes()`、非同期のボディ読み込み
中に起きたタイムアウト、リセット、途中切断は透過的にリトライされません。
コンテキストマネージャーがレスポンスを閉じるか、接続をプールに戻します。

RetryTransport は同じ `httpx.Request` を再送します。bytes や JSON などバッファ
済みのボディは通常再送できますが、ジェネレーター、イテレーター、ファイル
ストリーム、その他のストリーミングアップロードはすでに消費されている可能性が
あり、再送できるとは限りません。POST/PUT/PATCH/DELETE のリトライを許可する前に、
次のすべてを確認してください。

1. 相手側の操作が冪等である、または安定した冪等キーを使っている。
2. すべての試行でボディの内容が完全に同じで、再度読める。
3. 初回のリクエストが実行されたのにレスポンスが失われた場合でも、もう一度送って
   問題ない。

## 9. クライアントとコネクションプールのライフサイクル

デフォルトでは、ファクトリを呼ぶたびに新しいクライアント、`RetryTransport`、
下層の HTTP transport、コネクションプールが作られます。デフォルトのファクトリ
呼び出し同士が Cookie、認証、コネクションプール、クローズ状態を共有することは
ありません。

```python
with create_client(create_retry(), timeout=(3, 20)) as client:
    first = client.get(first_url)
    second = client.get(second_url)
```

同じクライアント内の複数のリクエストはクライアントの状態とプールを共有しますが、
リトライの回数は論理リクエストごとに独立しています。接続は再利用されることも
あれば、切れた後に次の試行で新しく作られることもあります。

非同期クライアントは必ず閉じてください。

```python
async with create_async_client(create_retry(), timeout=(3, 20)) as client:
    response = await client.get(url)
```

小さなリクエストのたびにクライアントを作らないでください。明確な業務呼び出し、
ワーカー、アプリケーションのライフタイムの中で使い回し、スレッド、タスク、
イベントループに関する HTTPX 自身の制約に従ってください。

### 9.1 標準の transport を渡す

プロキシ、TLS/mTLS、HTTP/2、接続数の上限、UDS、ローカルアドレスなどの低レベル
の設定は `transport=` で渡せます。ファクトリはそれを `RetryTransport` で 1 層だけ
包みます。

```python
import httpx

from resilient_http_client.httpx import create_client, create_retry


transport = httpx.HTTPTransport(
    proxy="http://proxy.example.com:8080",
    verify=True,
    limits=httpx.Limits(max_connections=50),
)

with create_client(
    create_retry(),
    transport=transport,
    timeout=(3, 20),
) as client:
    response = client.get("https://api.example.com/health")
```

非同期のファクトリには `httpx.AsyncHTTPTransport` を渡します。受け付けるのは
まだラップされていない同期／非同期の標準 transport だけです。型が違う場合や、
すでに `RetryTransport` である場合は、リトライが二重になるのを防ぐためすぐに
`TypeError` を発生させます。

transport の所有権は返されたクライアントに移り、クライアントを閉じると一緒に
閉じられます。そのため同じ transport を複数のファクトリに渡したり、クライアントが
生きている間に自分で閉じたりしないでください。

> **環境変数のプロキシ：** ファクトリは独自の `RetryTransport` を HTTPX の
> クライアントに渡す必要があるため、HTTPX のクライアント層による
> `HTTP_PROXY`／`HTTPS_PROXY` の自動マウントは効きません。プロキシが必要な場合は
> 上の例のように `HTTPTransport(proxy=...)` を明示的に作ってください。これは
> HTTPTransport の証明書の環境変数など、その他の `trust_env` の挙動を無効にする
> ものではありません。

ファクトリは `base_url`、デフォルトのヘッダー／認証／Cookie、イベントフックなどの
クライアント層の引数を受け取りませんが、いずれも返された標準クライアントの
書き込み可能な属性なので、作成後に直接設定してください。

```python
client = create_client(create_retry(), timeout=(3, 20))
client.base_url = "https://api.example.com"
client.headers["Authorization"] = f"Bearer {token}"
client.event_hooks["response"] = [log_response]
```

## 10. 本番環境チェックリスト

- `[httpx]` extra をインストールし、Retry を `resilient_http_client.httpx` から
  import している。
- タイムアウトを明示的に設定し、それが全体のデッドラインではないことを理解して
  いる。
- `total` しかなく分類ごとの上限がないことを受け入れている。
- `allowed_methods` が接続とステータスの両方のリトライを制限することを確認して
  いる。
- 最終的なレスポンスで `raise_for_status()` を呼ぶか、ステータスを明示的に確認
  している。
- 指数バックオフ、`Retry-After`、`max_backoff_wait` による待ち時間を把握して
  いる。
- ストリーミングのレスポンスは必ずコンテキストマネージャーの中で読み切るか
  閉じている。
- リトライする書き込みリクエストは冪等キーを使い、ボディを本当に再送できる。
- 環境変数のプロキシに頼っている場合は、プロキシを設定した標準の transport を
  明示的に渡すように変えている。
- 非同期アプリケーションは `create_async_client()` を使い、イベントループの中で
  同期クライアントを実行していない。
