# aiohttp バックエンド詳細ガイド

[English](../en/aiohttp.md) | **日本語** | [简体中文](../zh/aiohttp.md)

aiohttp バックエンドは標準の `aiohttp.ClientSession` を返し、aiohttp（3.12 以上）
のクライアントミドルウェアで非同期のリトライを行います。方針はルートパッケージと
同じ `urllib3.util.Retry` を使うため、よく使う引数や分類ごとの上限は Requests
バックエンドと同じです。実際の I/O、レスポンス、例外、リダイレクトは aiohttp
標準の挙動のままです。

関連ドキュメント：[Requests バックエンド](usage.md)、
[HTTPX バックエンド](httpx.md)、[バックエンド比較](comparison.md)

## 1. インストールと公開 API

```bash
pip install 'resilient-http-client[aiohttp]'
# または
uv add 'resilient-http-client[aiohttp]'
```

```python
from resilient_http_client.aiohttp import Retry, create_retry, create_session
```

- `Retry` は `urllib3.util.Retry` です。
- `create_retry()` はルートパッケージの Requests 用ヘルパーと同じ関数です。
- `create_session()` は独自のサブクラスではなく、標準の `aiohttp.ClientSession`
  を返します。

公開 API は意図的に小さくしています。ミドルウェアは実装の詳細であり、
アプリケーションから直接 import しないでください。

## 2. 推奨する使い方

`ClientSession` は実行中のイベントループの中で作り、`async with` で閉じる必要が
あります。

```python
import aiohttp

from resilient_http_client.aiohttp import create_retry, create_session


async def get_user(session: aiohttp.ClientSession, user_id: str) -> dict:
    try:
        async with session.get(f"v1/users/{user_id}") as response:
            response.raise_for_status()
            return await response.json()
    except aiohttp.ClientError:
        # ここで受け取るのは、内部のリトライが終わった後の最終的な aiohttp 例外。
        raise


async def main() -> None:
    # 起動時に 1 回だけ作り、すべての呼び出しで同じセッションとプールを使い回す。終了時に閉じる。
    async with create_session(
        create_retry(),
        timeout=(3, 20),
        base_url="https://api.example.com/",
        headers={"User-Agent": "my-service/1.0"},
    ) as session:
        first = await get_user(session, "123")
        second = await get_user(session, "456")
```

`timeout` と `middlewares` 以外のキーワード引数は、`create_session()` がそのまま
`aiohttp.ClientSession` に渡します。例えば `base_url`、`headers`、`connector`、
`trust_env`、`trace_configs` です。`middlewares` はリトライのミドルウェアを
置き換えてしまうため拒否します。

バックオフは `asyncio.sleep()` で待つため、イベントループをブロックしません。
現在のタスクをキャンセルすると待機は通常どおり中断され、ミドルウェアが
キャンセルの例外を握りつぶすことはありません。

## 3. Retry の方針

aiohttp は Requests バックエンドのヘルパーをそのまま使います。

```python
retry = create_retry(
    total=3,
    connect=None,
    read=None,
    status=None,
    other=0,
    allowed_methods=frozenset({"GET", "HEAD", "OPTIONS"}),
    status_forcelist=frozenset({429, 500, 502, 503, 504}),
    backoff_factor=0.5,
    backoff_max=30.0,
    backoff_jitter=0.5,
    retry_after_max=60,
    raise_on_status=False,
)
```

ヘルパーは次の値を常に設定します。

```python
redirect = 0
respect_retry_after_header = True
```

| 引数 | デフォルト | 意味 |
|---|---:|---|
| `total` | `3` | すべての分類に共通のリトライの上限 |
| `connect` | `None` | 接続段階のエラーの上限 |
| `read` | `None` | 接続後、レスポンスヘッダーが返るまでのエラーの上限 |
| `status` | `None` | リトライ対象のステータスの上限 |
| `other` | `0` | その他のエラーの上限。デフォルトではリトライしない |
| `allowed_methods` | `GET/HEAD/OPTIONS` | read とステータスのリトライを許可するメソッド |
| `status_forcelist` | `429/500/502/503/504` | 強制的にリトライするステータスコード |
| `backoff_factor` | `0.5` | urllib3 の指数バックオフの係数 |
| `backoff_max` | `30.0` | 1 回の指数バックオフの待ち時間の上限（秒） |
| `backoff_jitter` | `0.5` | 0 以外のバックオフごとに 0〜この秒数のランダムな時間を加える。`0` で無効 |
| `retry_after_max` | `60` | 1 回の `Retry-After` の待ち時間の上限（秒） |
| `raise_on_status` | `False` | ステータスの上限を使い切ったとき最後のレスポンスを返す |

`connect/read/status=None` は分類ごとの個別の上限を追加しないという意味で、
無制限のリトライではありません。いずれも `total=3` の範囲内です。`total=3` は
初回送信後に最大 3 回リトライ、つまり最大 4 回送信するという意味です。

論理リクエストごとに、元の方針から独立したイミュータブルな Retry／history の
状態が作られます。同じセッションで 1 つのリクエストが使った回数が次のリクエストに
影響することはなく、渡した `retry.history` が変更されることもありません。

### 3.1 aiohttp の例外と urllib3 の分類の対応

ミドルウェアは対応付けた例外を上限の計算にだけ使い、アプリケーションには元の
aiohttp 例外を発生させます。

| aiohttp の失敗 | Retry の分類 | デフォルトでリトライ | `allowed_methods` の制限 |
|---|---|---:|---:|
| `ConnectionTimeoutError`、通常の `ClientConnectorError`（DNS、接続拒否など） | connect | する | 受けない |
| 接続後の `ClientConnectionError`（切断、一部のプロトコル／read エラー） | read | する | 受ける |
| TLS、証明書、フィンガープリントのエラー | other | しない（`other=0`） | 該当なし |
| `ClientPayloadError` | other | しない（`other=0`） | 該当なし |
| その他の `ClientError` | other | しない（`other=0`） | 該当なし |

接続の失敗はリクエストが送信される前に起きたとみなされるため、メソッドが POST
でも `connect` の上限の範囲でリトライされることがあります。HTTPX バックエンドは
異なり、メソッドの制限が POST の接続リトライを止めます。

read の失敗は、サーバーがすでにリクエストを処理した後に起きる場合があります。
デフォルトでは POST の read／ステータスのリトライは行いません。相手側の操作が
冪等で、ボディを再送できる場合にだけ書き込み系のメソッドを加えてください。

> **urllib3 の仕様：** `allowed_methods=None` も空集合も「すべてのメソッドを
> 許可する」という意味で、「メソッドのリトライを止める」ではありません。
> すべてのリトライを止めるには `total=0` を、ある種類だけ止めるには対応する
> 分類の上限やステータスの集合を設定してください。

### 3.2 aiohttp 自身の追加の接続リトライ

aiohttp は一部の冪等なリクエストについて、持続接続で 1 回だけ透過的にリトライ
します。それがミドルウェアの外側にあると、Retry の方針全体が最初からやり直しに
なる可能性があります。ファクトリはこの追加のリトライを無効にし、`total` と
分類ごとの上限が正確に保たれるようにしています。アプリケーションから見える
リトライ回数は、渡した方針だけで決まります。

## 4. ステータスのレスポンス、バックオフ、`Retry-After`

デフォルトのステータスの挙動：

- `429/500/502/503/504` は、メソッドが許可されていればリトライします。
- 通常の 400/401/403/404 と、集合にない 5xx はすぐに返ります。
- `raise_on_status=False` の場合、ステータスの上限を使い切ると最後の標準の
  `aiohttp.ClientResponse` が返ります。
- アプリケーションが `response.raise_for_status()` を呼ぶと、最終的な 4xx/5xx
  で `aiohttp.ClientResponseError` が発生します。

```python
async with create_session(create_retry(), timeout=(3, 20)) as session:
    async with session.get(url) as response:
        response.raise_for_status()
        payload = await response.json()
```

Retry を `raise_on_status=True` で作った場合、リトライ対象のステータスを使い
切るとミドルウェアが aiohttp の `response.raise_for_status()` を直接呼ぶため、
発生するのはやはり `aiohttp.ClientResponseError` で、urllib3 の
`MaxRetryError` がアプリケーションに漏れることはありません。このオプションで、
リトライ対象外の通常の 400 が自動的に例外になるわけではありません。呼び出し側は
引き続き最終的なステータスを 1 か所で確認してください。

### 4.1 指数バックオフ

aiohttp は urllib3 で待ち時間を計算し、`asyncio.sleep()` で非同期に待ちます。
デフォルトの `backoff_factor=0.5`、`backoff_jitter=0.5` で 3 回続けてリトライ
すると、待ち時間はおよそ `0 秒、1〜1.5 秒、2〜2.5 秒` です。`backoff_jitter=0`
を渡すと `0 秒、1 秒、2 秒` に固定されます。`backoff_max`、`backoff_jitter`、
`retry_after_max` はいずれも `create_retry()` に直接渡せます。

### 4.2 `Retry-After`

`respect_retry_after_header=True` の場合、ミドルウェアは urllib3 が解析した
待ち時間を優先します。

- urllib3 のルールに従い、`Retry-After` によって `413`、`429`、`503` は
  `status_forcelist` に含まれていなくてもリトライ対象になることがあります。
- メソッドが `allowed_methods` で許可されている必要があるのは同じです。
- 待機は接続／読み取りタイムアウトの制限を受けません。標準の
  `ClientTimeout(total=...)` を使う場合は、aiohttp の total タイムアウトが論理
  リクエスト全体に効き、この待機も中断できます。
- ヘルパーのデフォルトは `retry_after_max=60` で、これを超える値は例外を出さずに
  60 秒に切り詰められます。標準の Retry を直接作る場合、urllib3 のデフォルトの
  上限は 21600 秒（6 時間）なので、自分で設定してください。
- 解析できないヘッダー（例えば `"1.5"`）は `Retry-After` がないものとして扱い、
  指数バックオフを使います。urllib3 の `InvalidHeader` が呼び出し側に発生する
  ことはありません。同じ状況で Requests バックエンドは
  `requests.exceptions.InvalidHeader` を発生させます。

## 5. タイムアウトの対応

ファクトリは Requests 形式のよく使う値を受け付けます。

```python
def create_session(retry, *, timeout, **session_kwargs) -> aiohttp.ClientSession: ...
```

`timeout` にはデフォルト値がなく、必ず渡す必要があります。省略するとすぐに
`TypeError` が発生します。

### 5.1 ファクトリの引数

| ファクトリの `timeout` | 作られる `aiohttp.ClientTimeout` |
|---|---|
| `None` | `total/connect/sock_connect/sock_read` がすべて `None` |
| `5` | `connect=5`、`sock_connect=5`、`sock_read=5`、`total=None` |
| `(3, 20)` | `connect=3`、`sock_connect=3`、`sock_read=20`、`total=None` |
| `(None, 20)` | ソケットの読み取りだけを制限 |
| `(3, None)` | 接続段階だけを制限 |
| `aiohttp.ClientTimeout(...)` | そのまま使い、標準のすべての項目に対応 |

`timeout=None` を明示すると、aiohttp 標準のデフォルト（total 5 分、ソケット接続
30 秒）を上書きし、タイムアウトを一切設定しません。本当に無限に待つ必要がある
場合だけ使い、本番環境では具体的な値を渡してください。

Requests 形式の数値やタプルでは、`None` 以外の各値は有限で 0 より大きい数で
ある必要があります。bool、0、負の数、NaN、無限大はセッションを作る前に拒否され
ます。これにより、aiohttp が 0 や負の数を「その段階のタイムアウトなし」と解釈
するのを防ぎます。aiohttp の高度な仕様をそのまま使いたい場合は、標準の
`aiohttp.ClientTimeout` を渡してください。ファクトリはそのまま保持します。

`connect` はプールの接続を待つ時間と新しく接続する時間の両方を含み、ファクトリは
同じ値を `sock_connect` にも設定します。`sock_read` は 2 回のソケット読み取りの
間の待ち時間の上限で、ダウンロード全体の時間ではありません。これらの接続／読み
取りの制限は物理的な各リトライ試行に適用され、複数の試行とバックオフを 1 つの
タイマーにまとめるものではありません。

### 5.2 リクエスト単位の上書きは aiohttp 標準のルールに従う

ファクトリが受け付ける `(connect, read)` のタプルはセッションの作成専用です。
リクエスト単位の `timeout=` は aiohttp 標準の API が解釈するため、このタプルを
直接渡すことはできません。

```python
async with create_session(create_retry(), timeout=(3, 20)) as session:
    # 省略：セッションの connect/read の設定を使う。
    normal = await session.get(url)

    # リクエスト単位の数値は、ミドルウェアのリトライのループ全体にかかる
    # 累積の total タイムアウトで、connect/read それぞれ 5 秒ではない。
    bounded = await session.get(url, timeout=5)

    # 細かい上書きには ClientTimeout を使う。
    custom = await session.get(
        url,
        timeout=aiohttp.ClientTimeout(
            total=30,
            connect=2,
            sock_connect=2,
            sock_read=10,
        ),
    )

    # リクエスト単位で None を明示すると、そのリクエストのタイムアウトを無効にする。
    unbounded = await session.get(url, timeout=None)

    normal.release()
    bounded.release()
    custom.release()
    unbounded.release()
```

通常の業務コードでは、レスポンスごとに `async with` を使うことを勧めます。上の例で
`release()` を明示しているのは、上書きの書き方をまとめて見せるためだけです。

### 5.3 aiohttp では本当の total タイムアウトを設定できる

ファクトリの数値と 2 要素のタプルは、Requests の connect/read に近づけるため
意図的に `total=None` にしています。論理リクエスト全体を制限したい場合は標準の
オブジェクトを渡します。

```python
timeout = aiohttp.ClientTimeout(
    total=30,
    connect=3,
    sock_connect=3,
    sock_read=10,
)

async with create_session(create_retry(), timeout=timeout) as session:
    async with session.get(url) as response:
        response.raise_for_status()
```

aiohttp の `total` は高レベルのリクエスト全体に対する累積の制限で、リトライの
試行、ミドルウェアのバックオフ、リダイレクト、レスポンスボディの読み込みを
すべて含みます。これは Requests／HTTPX のファクトリにはない機能です。

## 6. リダイレクト

aiohttp の GET と通常のリクエストはデフォルトで `allow_redirects=True`、HEAD は
デフォルトで `allow_redirects=False` です。リダイレクトの上限はデフォルトで
`max_redirects=10` です。

```python
async with create_session(create_retry(), timeout=(3, 20)) as session:
    async with session.get(
        url,
        allow_redirects=False,
    ) as response:
        ...
```

`create_retry()` の `redirect=0` が止めるのは urllib3 の Retry 自身による
リダイレクトの数え上げだけで、リダイレクトは引き続き aiohttp が管理します。
リダイレクトの各段は新しい aiohttp のリクエストになり、それぞれ完全なリトライの
上限を持つため、自動リダイレクトによって合計の送信回数が `total + 1` を超える
ことがあります。途中のレスポンスは `response.history` にあります。標準の
`ClientTimeout.total` はリダイレクトのチェーン全体に効きます。

## 7. レスポンスボディ、ストリーミング、再送

aiohttp のレスポンスはデフォルトでボディをストリームとして提供します。レスポンスは
必ず読み込む、解放する、または閉じる必要があります。

```python
async with create_session(create_retry(), timeout=(3, 20)) as session:
    async with session.get(download_url) as response:
        response.raise_for_status()
        async for chunk in response.content.iter_chunked(64 * 1024):
            await process(chunk)
```

ミドルウェアはレスポンスヘッダーを受け取った時点でレスポンスをアプリケーション
に返します。その後の `response.read()`、`response.json()`、`response.content`
の反復中に起きた read タイムアウト、リセット、途中切断は透過的にリトライされ
ません。コンテキストマネージャーが接続の解放やクローズを行います。

ステータスのリトライを行うとき、ミドルウェアは表に出ないレスポンスを先に解放し、
それが長くプールの接続を占有しないようにします。

ミドルウェアは同じ aiohttp のリクエストをもう一度呼び出します。bytes など安定
したバッファ済みのボディは再送できますが、非同期ジェネレーター、ファイル
ストリーム、その他のストリーミングアップロードはすでに消費されている可能性が
あります。POST、PUT、PATCH、DELETE のリトライを有効にする前に、操作が冪等で
あること、安定した冪等キーを使うこと、ボディを繰り返し読めることを確認して
ください。

## 8. 標準の例外と業務例外への変換

transport のリトライを使い切ると、ミドルウェアは urllib3 の対応付けではなく、
最後の元の aiohttp 例外を改めて発生させます。よくある型：

- `aiohttp.ConnectionTimeoutError`
- `aiohttp.ClientConnectorError`
- `aiohttp.ServerDisconnectedError`
- `aiohttp.SocketTimeoutError`
- `aiohttp.ClientSSLError`
- `aiohttp.ClientPayloadError`

URL、リダイレクト、HTTP ステータスのエラーも aiohttp 標準の例外のままです。
例えば `aiohttp.InvalidURL`、`aiohttp.TooManyRedirects`、
`aiohttp.ClientResponseError` です。

```python
try:
    async with create_session(create_retry(), timeout=(3, 20)) as session:
        async with session.get(url) as response:
            response.raise_for_status()
            result = await response.json()
except aiohttp.ClientResponseError as error:
    status = error.status
    # 最終的な HTTP ステータスに応じてログを記録し、業務例外に変換する。
    raise
except (aiohttp.ServerTimeoutError, aiohttp.ClientConnectionError):
    # transport のリトライは終わっている。
    raise
except aiohttp.ClientError:
    raise
```

解析できない `Retry-After` は指数バックオフに戻り、urllib3 の例外は発生しない
ため、`except aiohttp.ClientError` でリトライ層のすべての失敗を捕捉できます。

## 9. セッションとコネクションプールのライフサイクル

`create_session()` は呼ぶたびに独立した標準の ClientSession、コネクター、
コネクションプールを作ります（自分で `connector` を渡した場合はそれを使います）。
別々の呼び出しが Cookie、接続、クローズ状態、リトライの history を共有すること
はありません。

関連する一連のリクエストではセッションを使い回してください。

```python
async with create_session(create_retry(), timeout=(3, 20)) as session:
    async with session.get(first_url) as first:
        first.raise_for_status()
        first_data = await first.json()

    async with session.get(second_url) as second:
        second.raise_for_status()
        second_data = await second.json()
```

同じセッションはコネクションプールを共有しますが、リトライが同じ TCP 接続を
使い続けるとは限りません。切れた接続は捨てられ、新しく作り直されることがあります。

ClientSession は作成したイベントループに結び付いているため、イベントループ、
スレッド、プロセスをまたいで渡さないでください。`await session.close()` を
忘れるとリソースの警告が出て接続がリークします。`async with` を使ってください。

`base_url`、デフォルトのヘッダー、認証、独自のコネクター（接続数、DNS
キャッシュ、TLS）、`trust_env`、`trace_configs` などの ClientSession の
コンストラクター引数は、`create_session()` にキーワード引数として渡せば、
そのまま `aiohttp.ClientSession` に渡されます。

```python
connector = aiohttp.TCPConnector(limit=50, ttl_dns_cache=300)
async with create_session(
    create_retry(),
    timeout=(3, 20),
    connector=connector,
    trust_env=True,
) as session:
    ...
```

拒否されるのは `middlewares` だけです。リトライのミドルウェアを置き換えてしまう
ためです。

リクエスト単位の `middlewares=` はセッションのミドルウェアを**置き換え**、追加では
ありません。空のタプルを渡すと、意図的にリトライを迂回できます。

```python
async with create_session(create_retry(), timeout=(3, 20)) as session:
    async with session.get(url, middlewares=()) as response:
        # このリクエストは aiohttp 標準の挙動で、本プロジェクトのリトライは行わない。
        ...
```

アプリケーション独自のミドルウェアだけを含むリストを渡しても、リトライは外れます。
本プロジェクトのリトライのミドルウェアは非公開の実装なので、通常の呼び出しでは
この引数を省略してください。独自のミドルウェアを組み合わせる必要がある場合は、
上位の層で順序とリトライの境界を明確に設計してください。

## 10. 本番環境チェックリスト

- `[aiohttp]` extra をインストールし、実行中のイベントループ内でセッションを
  作っている。
- タイムアウトを明示的に設定している。厳密な全体の SLA が必要な場合は
  `ClientTimeout(total=...)` を使っている。
- `total`、`connect`、`read`、`status`、`other` が呼び出しチェーンの上限に
  合っている。
- 接続のリトライが `allowed_methods` の制限を受けないことを理解している。
- 最終的なレスポンスで `raise_for_status()` を呼ぶか、`response.status` を明示的に
  確認している。
- バックオフ、`Retry-After`、`retry_after_max` による待ち時間を把握している。
- すべてのレスポンスを読み込む、解放する、または閉じている。
- リトライする書き込み操作は安定した冪等キーを持ち、ボディを本当に再送できる。
- セッションをイベントループをまたいで使わず、終了時に必ず閉じている。
