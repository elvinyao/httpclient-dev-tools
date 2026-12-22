# 利用ガイド

[English](../en/usage.md) | **日本語** | [简体中文](../zh/usage.md)

このガイドは `create_retry()` と `create_session()` を使う開発者向けです。REST API 用の
クライアントクラスを作る場合は [API クライアントガイド](api-client.md)を参照して
ください。ここでは 0.6.0 の設定方法、実際のリトライの仕組み、タイムアウト、例外処理、
本番運用での注意点を説明します。

## 1. このライブラリの役割

ここで扱うのは Requests と urllib3 の `Retry` の間にある薄いファクトリ層で、
次の 3 つからなります。

```python
from resilient_http_client import Retry, create_retry, create_session
```

- `Retry`：標準の `urllib3.util.Retry`。高度な設定に直接使えます。
- `create_retry()`：よく使う少数の引数から、控えめなリトライ方針を作ります。
- `create_session()`：新しい `requests.Session` を作り、HTTP と HTTPS に Retry を
  マウントし、セッションのデフォルトタイムアウトを設定します（`timeout` は必須の
  キーワード専用引数です）。

この層は、ベース URL、業務例外、ログ、流量制御、全体のデッドライン、
ステータスコードごとに異なるリトライ回数は扱いません。ベース URL、例外、ログは
`BaseApiClient` が提供します。それ以外は別のコンポーネントで実装してください。
同期的な Requests の用途を対象としています。asyncio アプリケーションから呼ぶ場合の注意点はよくある質問を
参照してください。

## 2. インストール

PyPI からインストールします。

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

ローカルのソースと合わせて開発する場合は、アプリケーション側からローカルパスを
追加できます。

```bash
uv add --editable /path/to/httpclient-dev-tools
```

Python 3.9 以上に対応しています。

## 3. 推奨する最小構成

```python
import requests

from resilient_http_client import create_retry, create_session


retry = create_retry()

try:
    with create_session(retry, timeout=(3, 20)) as session:
        response = session.get("https://api.example.com/v1/users/123")
        response.raise_for_status()
        user = response.json()
except requests.RequestException as error:
    # ログ、アラート、縮退運転、または業務例外への変換。
    raise
```

ここでは次の 4 つが起きています。

1. `create_retry()` はデフォルトで最大 3 回リトライします。リダイレクトを
   考えなければ、1 つの HTTP リクエストは最大 4 回送信されます。
2. `(3, 20)` は物理的な各試行の接続タイムアウトと読み取りタイムアウトです。
3. ステータスのリトライを使い切ると、デフォルトでは最後のレスポンスが返ります。
   4xx/5xx で `HTTPError` が発生するのは、アプリケーションが
   `response.raise_for_status()` を呼んだときだけです。
4. `with` を抜けるとセッションとコネクションプールが閉じられます。

`retry` と `timeout` はどちらも `create_session()` の必須引数です。呼び出し側から
見えないデフォルトのリトライ方針や無制限のタイムアウトをライブラリが隠し持つことは
ありません。

## 4. `create_retry()` の引数

ヘルパーをすべての引数付きで呼ぶと次のようになります。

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

各引数の意味：

| 引数 | デフォルト | 意味 |
|---|---:|---|
| `total` | `3` | 初回送信後に許可するリトライの合計回数。すべての分類に共通の上限 |
| `connect` | `None` | DNS 失敗、接続拒否、接続タイムアウトなど接続段階のエラーの上限 |
| `read` | `None` | リクエスト送信後、レスポンスヘッダーを受け取るまでの read／プロトコルエラーの上限 |
| `status` | `None` | リトライ対象の HTTP ステータスの上限 |
| `other` | `0` | 上記に当てはまらないエラーの上限。予期しないリトライを避けるため、デフォルトでは即停止 |
| `allowed_methods` | `GET/HEAD/OPTIONS` | ステータスと read のリトライを許可する HTTP メソッド |
| `status_forcelist` | `429/500/502/503/504` | メソッドが許可されている場合にリトライするステータスコード |
| `backoff_factor` | `0.5` | 指数バックオフの係数 |
| `backoff_max` | `30.0` | 1 回の指数バックオフの待ち時間の上限（秒） |
| `backoff_jitter` | `0.5` | 0 以外のバックオフごとに 0〜この秒数のランダムな時間を加える。`0` で無効 |
| `retry_after_max` | `60` | 1 回の `Retry-After` の待ち時間の上限（秒）。これを超える値はこの上限まで切り詰める |
| `raise_on_status` | `False` | ステータスのリトライを使い切ったとき、`RetryError` を発生させず最後のレスポンスを返す |

`connect=None`、`read=None`、`status=None` は「その分類に個別の上限を設けない」
という意味で、無制限のリトライではありません。いずれも `total=3` の範囲内です。

`create_retry()` は呼ぶたびに独立した標準の Retry オブジェクトを返します。Retry は
実行時にイミュータブルに更新されます。urllib3 は論理リクエストごとに独立した
history を持つ新しいオブジェクトを作るため、あるリクエストで使った回数が次の
リクエストに持ち越されることはありません。

### 4.1 リトライ回数の数え方

`total` はリトライの回数で、初回送信は含みません。

| `total` | 最大リトライ回数 | リダイレクト 1 段あたりの最大送信回数 |
|---:|---:|---:|
| `0` | 0 | 1 |
| `1` | 1 | 2 |
| `3` | 3 | 4 |

この送信回数には、Requests の自動リダイレクトで新たに発生するリクエストは
含まれません。リダイレクトの各段がそれぞれリトライを行えるため、複数回
リダイレクトする `session.get()` は表より多く送信することがあります。

分類ごとの上限と `total` は同時に効き、先に使い切った方でリトライが止まります。
例えば次の設定では、

```python
retry = create_retry(
    total=5,
    connect=3,
    read=1,
    status=2,
)
```

- 接続エラーが続く場合は最大 3 回リトライします。
- read エラーが続く場合は最大 1 回リトライします。
- リトライ対象のステータスが続く場合は最大 2 回リトライします。
- 種類の違う失敗が混ざっても、合計で最大 5 回までです。

urllib3 の Retry では「500 は 2 回、429 は 5 回」のようにステータスごとの回数は
設定できません。どうしても必要な場合は、上位の層で明示的な状態機械を作り、
重複送信と全体のデッドラインに十分注意してください。

### 4.2 デフォルトでリトライされる失敗

| 失敗または結果 | デフォルトでリトライ | `allowed_methods` の制限 |
|---|---:|---:|
| DNS 失敗、接続拒否、接続タイムアウト | する（`connect`／`total` の範囲内） | 受けない |
| プロキシへの接続失敗 | する（対応する接続分類と `total` の範囲内） | 受けない |
| レスポンスヘッダー受信前の read タイムアウト、接続リセット、相手側の早期切断 | する（`read`／`total` の範囲内） | 受ける |
| `429/500/502/503/504` のレスポンス | する（`status`／`total` の範囲内） | 受ける |
| その他の一般的な 4xx（`400/401/403/404` など） | しない | 該当なし |
| リストにない 5xx（`501/505` など） | しない | 該当なし |
| TLS/SSL などの other エラー | `other=0` のためデフォルトではしない | 該当なし |
| ヘッダー受信後、ボディ読み込み中のタイムアウト、リセット、途中切断 | しない | 該当なし |

接続の失敗はリクエストがサーバーに届く前に起きるため、`allowed_methods` の
制限を受けません。つまりデフォルトの方針でも、POST が接続段階で失敗すれば
リトライされることがあります。POST のステータスと read の失敗はデフォルトでは
リトライされません。

read の失敗は、サーバーがすでにリクエストを受け取って処理した後に起きる場合が
あります。書き込み系のメソッドを `allowed_methods` に加えるのは、相手側の操作が
冪等で、リクエストボディを再送できる場合だけにしてください。

> **注意：** `create_retry()` は `allowed_methods` のメソッド名を大文字に
> 正規化します。単一の文字列やバイト列（`str`、`bytes`、`bytearray`）を
> 渡すと `TypeError`、空のコレクション（`set()` や `()` など）を渡すと
> `ValueError` が発生します。すべての HTTP メソッドを明示的に許可したい場合は
> `allowed_methods=None` を渡し、デフォルト（`GET`、`HEAD`、`OPTIONS`）を使う
> 場合は引数を省略してください。特定のリトライを止めるには、`read`、`status`、
> `status_forcelist`、`total` を設定します。
>
> 標準の `urllib3.util.Retry(...)` を直接組み立てる場合は注意してください。
> urllib3 では `allowed_methods=None` だけでなく空のコレクションも
> 「すべての HTTP メソッドを許可する」と解釈され、小文字のメソッド名も自動で
> 大文字化されません。

### 4.3 指数バックオフ

urllib3 の底は常に 2 で、`backoff_factor` は指数ではなく係数です。
`Retry-After` と jitter を除くと、連続したエラーの後の待ち時間はおおよそ次の
とおりです。

```text
backoff_factor * 2 ** (連続エラー回数 - 1)
```

1 回目のリトライは通常待ちません。デフォルトの `backoff_factor=0.5` で 3 回
続けてリトライすると、待ち時間はおよそ `0 秒、1〜1.5 秒、2〜2.5 秒` です。
ヘルパーのデフォルト `backoff_jitter=0.5` は、多数のインスタンスが同じ瞬間に
リトライしないよう、0 以外のバックオフごとに 0〜0.5 秒のランダムな時間を
加えます。`backoff_jitter=0` を渡すと `0 秒、1 秒、2 秒` に固定されます。実際の
所要時間には DNS、接続、送信、読み取り、サーバーの応答時間も含まれます。

### 4.4 `Retry-After`

`create_retry()` は常に `respect_retry_after_header=True` を設定します。対象の
レスポンスでは、urllib3 は通常の指数バックオフの代わりにサーバーの
`Retry-After` に従って待ちます。

特に次の点に注意してください。

- 有効な `Retry-After` 付きの `413`、`429`、`503` はリトライの対象になり得ます。
  そのため、デフォルトの `status_forcelist` に 413 が含まれていなくても、この
  ヘッダー付きの 413 はリトライされることがあります。
- `Retry-After` による待機は接続／読み取りタイムアウトの制限を受けません。
- ヘルパーのデフォルトは `retry_after_max=60` です。上流が
  `Retry-After: 3600` を返しても 60 秒だけ待ってリトライし、例外は発生しません。
  標準の urllib3 Retry の上限は 21600 秒（6 時間）なので、Retry を直接作る場合は
  自分で設定してください。切り詰めた後のリトライで再び 429 が返ることもあり、
  その場合は通常のステータスのルールで扱われ、回数を使い切ると最後の
  レスポンスが返ります。
- 解析できない `Retry-After` は無視されず、Requests の標準の
  `requests.exceptions.InvalidHeader` が発生します。

60 秒でも長すぎる場合は、より小さい `retry_after_max` を渡すか、標準の Retry を
`respect_retry_after_header` を無効にして作ってください。1 回の業務呼び出しの
合計時間を厳密に制御したい場合は、さらに上位の層で全体のデッドラインを実装する
必要があります。

## 5. よく使う Retry の設定

### 5.1 リトライとバックオフを減らす

```python
retry = create_retry(
    total=2,
    status=2,
    backoff_factor=0.2,
)
```

### 5.2 リトライを無効にしてセッションファクトリだけ使う

```python
retry = create_retry(total=0)

with create_session(retry, timeout=(3, 20)) as session:
    response = session.get(url)
```

### 5.3 冪等キー付き POST のステータスリトライを許可する

サーバーが冪等キーを明確にサポートし、ボディを再送できる場合だけ、この設定に
してください。

```python
retry = create_retry(
    allowed_methods=frozenset({"GET", "HEAD", "OPTIONS", "POST"}),
)

with create_session(retry, timeout=(3, 20)) as session:
    response = session.post(
        "https://api.example.com/v1/payments",
        headers={"Idempotency-Key": operation_id},
        json={"amount": 1000, "currency": "JPY"},
    )
    response.raise_for_status()
```

冪等キーは、同じ論理操作のすべての試行で同じ値にする必要があります。リトライの
たびに新しいキーを生成しないでください。

### 5.4 標準 Retry の高度な引数を使う

ヘルパーは意図的によく使う引数だけを扱います。ヘルパーにない引数が必要な場合は、
公開している標準の Retry を直接使ってください。

```python
from resilient_http_client import Retry, create_session


retry = Retry(
    total=5,
    connect=5,
    read=2,
    redirect=0,
    status=3,
    other=0,
    allowed_methods=frozenset({"GET", "HEAD", "OPTIONS"}),
    status_forcelist=frozenset({429, 500, 502, 503, 504}),
    backoff_factor=0.5,
    backoff_max=10.0,
    backoff_jitter=0.25,
    respect_retry_after_header=True,
    retry_after_max=30,
    raise_on_status=False,
)

with create_session(retry, timeout=(3, 20)) as session:
    response = session.get(url)
```

`create_session()` は渡された Retry をラップも変更もしません。

## 6. `create_session()` とセッションのライフサイクル

Python 3.9 互換の書き方でのシグネチャは次のとおりです。

```python
def create_session(
    retry: Retry,
    *,
    timeout: Optional[Union[float, tuple[Optional[float], Optional[float]]]],
) -> requests.Session: ...
```

`timeout` にはデフォルト値がなく、必ず渡す必要があります。省略すると、無限に
待つかもしれないセッションを黙って作る代わりに、すぐに `TypeError` が発生します。
本当にタイムアウトが不要な場合は `timeout=None` と書いてください。`retry` と
`timeout` はどちらもファクトリ呼び出し時に即座に検証されます（7.2 節参照）。

呼ぶたびに次のものが作られます。

- 新しいセッション。
- `http://` 用と `https://` 用の 2 つの新しい HTTPAdapter。
- それらのアダプターが管理する新しいコネクションプール。

別々の `create_session()` 呼び出しが Cookie、ヘッダー、認証、フック、アダプター、
コネクションプールを共有することはありません。1 つ目のセッションを閉じても
2 つ目には影響しません。

```python
first = create_session(retry, timeout=(3, 20))
second = create_session(retry, timeout=(3, 20))

assert first is not second

first.close()
try:
    response = second.get(url)
finally:
    second.close()
```

ライフサイクルは `with` で管理することを勧めます。

```python
with create_session(retry, timeout=(3, 20)) as session:
    first = session.get("https://api.example.com/v1/first")
    first.raise_for_status()

    second = session.get("https://api.example.com/v1/second")
    second.raise_for_status()
```

同じ `with` 内のリクエストは意図的にセッションの状態とコネクションプールを共有し、
同じオリジンへの空き TCP 接続を再利用することがあります。セッションは 1 本の TCP
接続に固定されるわけではなく、接続が切れた後はリトライで古い接続を捨てて新しく
接続できます。

1 つのセッションを無秩序に複数スレッドで共有したり、シリアライズして別の
プロセスに渡したりしないでください。通常は、ワーカーごと、または範囲が明確な
業務呼び出しごとに、自分のセッションを作って閉じるべきです。

## 7. タイムアウトの設定と本当の意味

### 7.1 セッションのデフォルトとリクエスト単位の上書き

```python
with create_session(create_retry(), timeout=(3, 20)) as session:
    # timeout を省略：セッションのデフォルト (3, 20) を使う。
    normal = session.get("https://api.example.com/normal")

    # 値を明示：このリクエストだけ上書きする。
    fast = session.get(
        "https://api.example.com/fast",
        timeout=(1, 5),
    )

    # None を明示：このリクエストだけタイムアウトを無効にする。
    unbounded = session.get(
        "https://api.example.com/long-running",
        timeout=None,
    )
```

片方だけ `None` のタプルで接続または読み取りのどちらか一方だけを制限できます。
`(3, None)` は接続 3 秒・読み取り制限なし、`(None, 20)` は接続制限なし・読み取り
20 秒になります。

```python
with create_session(create_retry(), timeout=(3, None)) as session:
    response = session.get("https://api.example.com/slow-stream")

with create_session(create_retry(), timeout=(None, 20)) as session:
    response = session.get("https://api.example.com/slow-connect")
```

まとめ：

| セッションの作り方 | リクエストでの書き方 | 結果 |
|---|---|---|
| `create_session(retry)` | — | `TypeError`：ファクトリの `timeout` は必須 |
| `create_session(retry, timeout=None)` | `timeout` を省略 | Requests は接続／読み取りタイムアウトを設定せず、無限に待つ可能性がある |
| `create_session(retry, timeout=(3, 20))` | `timeout` を省略 | `(3, 20)` を使う |
| `create_session(retry, timeout=(3, None))` | `timeout` を省略 | 接続 3 秒、読み取りタイムアウトなし |
| `create_session(retry, timeout=(None, 20))` | `timeout` を省略 | 接続タイムアウトなし、読み取り 20 秒 |
| `create_session(retry, timeout=(3, 20))` | `timeout=5` | このリクエストは接続・読み取りとも 5 秒 |
| 同上 | `timeout=(1, 10)` | このリクエストは接続 1 秒、読み取り 10 秒 |
| 同上 | `timeout=(None, 20)` | このリクエストは接続タイムアウトなし、読み取り 20 秒 |
| 同上 | `timeout=None` | このリクエストはタイムアウトなし |

`session.send(prepared_request, ...)` を直接使う場合も、省略、上書き、`None` の
明示について同じルールに従います。

本番環境で `timeout=None` を使うことは通常勧めません。Requests の接続／読み取り
タイムアウトを意図的に設定せず、無限に待つ可能性を受け入れる一部の操作にだけ
向いており、通常の API 呼び出しのデフォルトにすべきではありません。

### 7.2 ファクトリ呼び出し時のバリデーション

`create_session()` は設定ミスを初回リクエストまで先送りせず、セッション作成時に
`retry` と `timeout` を即座に検証します。

- `retry` は `urllib3.util.Retry` のインスタンスである必要があります。それ以外の
  値を渡すと `TypeError` が発生します。
- `timeout` は `None`、有限かつ正の `int`/`float`、または各要素が `None` か
  有限かつ正の `int`/`float` である 2 要素タプル `(connect, read)` である必要が
  あります。
- `timeout` を省略した場合、`bool` や未対応の型（文字列や `urllib3.util.Timeout`
  など）を渡した場合、長さが 2 でないタプルを渡した場合は `TypeError` が発生
  します。
- 数値（またはタプル要素）が `<= 0`、`NaN`、`inf`／`-inf`（または `float` に
  変換できない巨大な整数）の場合は `ValueError` が発生します。

`session.get()`、`session.request()`、`session.send()` にリクエスト単位で渡す
`timeout=...` はファクトリによる追加検証を行わず、そのまま Requests に渡されます。

### 7.3 タイムアウトは全体のデッドラインではない

- 数値は接続と読み取りの両方に使われます。
- タプルは `(接続タイムアウト, 読み取りタイムアウト)` の順で、どちらか一方を
  `None` にできます。
- タイムアウトは物理的な各リトライ試行に個別に適用されます。
- 読み取りタイムアウトは、読み込み中にソケットがデータを待つ時間の上限であり、
  レスポンスボディ全体をダウンロードする時間ではありません。
- バックオフの待機、`Retry-After`、複数回の試行は 1 つのタイマーを共有しません。

そのため、

```python
retry = create_retry(total=3, backoff_factor=0.5)
```

と `timeout=(3, 20)` を組み合わせても、呼び出しが 23 秒以内に終わるわけでは
ありません。最大 4 回の送信それぞれの接続／読み取りの待ち時間、バックオフ、
`Retry-After` が積み重なり、合計は 23 秒を大きく超えることがあります。

決まった SLA 内で呼び出しを終える必要がある場合は、業務層で全体のデッドラインを
追加し、キャンセルやタイムアウトの後に無意味なリトライが続かないようにして
ください。

## 8. HTTP ステータスと例外処理

このライブラリは Requests 標準のレスポンスと例外をそのまま使い、業務例外は
定義しません。

### 8.1 `raise_on_status=False` での推奨フロー

```python
with create_session(create_retry(), timeout=(3, 20)) as session:
    response = session.get(url)
    response.raise_for_status()
```

- 400 や 403 などリトライ対象外のステータスは、すぐにレスポンスが返ります。
- 503 などリトライ対象のステータスは、まず方針が許す範囲でリトライします。
- リトライ対象のステータスを使い切ると、最後のレスポンスが返ります。
- `response.raise_for_status()` は最終的な 4xx/5xx に対して
  `requests.exceptions.HTTPError` を発生させます。
- 1xx、2xx、3xx は `raise_for_status()` ではエラーになりません。

この形にすると、アプリケーションは最終的なステータスコードに基づいてログと
業務例外への変換を 1 か所で行えます。

### 8.2 `raise_on_status=True`

```python
retry = create_retry(raise_on_status=True)
```

この場合、ステータスのリトライを使い切ると通常 `session.get()` の中で
`requests.exceptions.RetryError` が直接発生し、呼び出し側は最後のレスポンスを
受け取れないことがあります。最終的な 4xx/5xx に応じて例外を変換したい場合は、
デフォルトの `False` のままの方が簡単です。

### 8.3 transport、方針、リダイレクトの例外

transport が失敗した場合、呼び出し側には通常使える HTTP レスポンスがなく、
`session.get()` がすでに例外を発生させているため `response.raise_for_status()`
も実行されません。よくある transport 例外：

- `requests.exceptions.ConnectTimeout`
- `requests.exceptions.ConnectionError`
- `requests.exceptions.ReadTimeout`
- `requests.exceptions.ProxyError`
- `requests.exceptions.SSLError`

方針やリダイレクトでも `session.get()` が失敗することがあります。

- `requests.exceptions.RetryError`
- `requests.exceptions.TooManyRedirects`

ステータスのリトライを使い切って発生する `RetryError` は、複数の HTTP
レスポンスを受け取った後に起きることがあります。`TooManyRedirects` も一連の
リダイレクトレスポンスを受け取ったことを意味します。これらは接続エラーでは
ないので、transport 例外と同じ扱いでよいとは限りません。

URL の設定ミスでは `MissingSchema`、`InvalidSchema`、`InvalidURL` が発生する
こともあります。いずれも `requests.exceptions.RequestException` の系統なので、
境界の層ではまず `RequestException` をまとめて捕捉し、必要に応じて細かく
分けられます。

### 8.4 アプリケーションで最終的な失敗を記録して例外を変換する

次は一例です。最終的な 5xx は critical、最終的な 4xx は error として記録し、
接続失敗とタイムアウトもシステムエラーとして扱います。分類は業務の意味に
合わせて調整してください。401、403、404、429 はシステムによって意味が異なります。

```python
import logging

import requests


logger = logging.getLogger(__name__)


class BusinessApiError(Exception):
    pass


class SystemApiError(Exception):
    pass


def get_user(session: requests.Session, user_id: str) -> dict:
    try:
        response = session.get(f"https://api.example.com/v1/users/{user_id}")
        response.raise_for_status()
        return response.json()
    except requests.HTTPError as error:
        status = error.response.status_code if error.response is not None else None

        if status is not None and 400 <= status < 500:
            logger.error(
                "Upstream rejected the request",
                extra={"status_code": status},
                exc_info=True,
            )
            raise BusinessApiError(f"upstream returned HTTP {status}") from error

        logger.critical(
            "Upstream server failed after retries",
            extra={"status_code": status},
            exc_info=True,
        )
        raise SystemApiError(f"upstream returned HTTP {status}") from error
    except (requests.Timeout, requests.ConnectionError) as error:
        logger.critical(
            "Upstream connection failed after retries",
            exc_info=True,
        )
        raise SystemApiError("upstream is unavailable") from error
    except requests.RequestException as error:
        logger.error("Unexpected HTTP client error", exc_info=True)
        raise SystemApiError("HTTP request failed") from error
```

`get_user()` は毎回セッションを作るのではなく、呼び出し側からセッションを
受け取ります。ワーカーやリクエストのバッチの開始時に
`with create_session(create_retry(), timeout=(3, 20)) as session:` で 1 回だけ
作り、複数の呼び出しで同じコネクションプールを使い回してください。呼び出しごとに
セッションを作ると、TCP と TLS のハンドシェイクを毎回やり直すことになります。

このコードは内部のリトライがすべて終わった後に、最終的な失敗を 1 回だけ記録する
ため、試行ごとに業務アラートが出ることはありません。認証情報や個人情報の漏えいを
防ぐため、URL のクエリ全体、Authorization／Cookie ヘッダー、リクエストボディ、
上限なしのレスポンスボディはログに直接書かないでください。

## 9. リダイレクト

`create_retry()` の `redirect=0` が止めるのは、urllib3 の Retry 層での
リダイレクトの数え上げです。Requests は自分のルールでリダイレクトを処理します。

```python
with create_session(create_retry(), timeout=(3, 20)) as session:
    response = session.get(
        "https://api.example.com/start",
        allow_redirects=False,
    )
```

- `allow_redirects=False` でこのリクエストの自動リダイレクトを止めます。
- `session.max_redirects` で Requests のリダイレクト上限を設定します。
- 発生したリダイレクトは `response.history` で確認できます。
- Requests のリダイレクトは urllib3 の Retry history には数えられません。
- 本プロジェクトはオリジンをまたぐリダイレクトを特に禁止しません。

リクエストに機密性の高い認証情報が含まれる場合は、リダイレクト時に Requests が
ヘッダー、認証、メソッドをどう扱うかを理解したうえで、セキュリティ要件の高い
場面では自動リダイレクトを止めるか、リダイレクト先のオリジンを検証してください。

## 10. `stream=True` とレスポンスボディ

デフォルトの `stream=False` では、Requests は返す前にボディを読み込みます。
`stream=True` の場合は、セッションを閉じる前にボディを最後まで読み切るか、
レスポンスを閉じる必要があります。

```python
with create_session(create_retry(), timeout=(3, 20)) as session:
    with session.get(
        "https://api.example.com/large-file",
        stream=True,
    ) as response:
        response.raise_for_status()
        for chunk in response.iter_content(chunk_size=64 * 1024):
            if chunk:
                process(chunk)
```

レスポンスを読み切りも閉じもしないと、接続がすぐにプールに戻らず、接続の再利用が
少しずつ損なわれます。

urllib3 がレスポンスヘッダーを受け取ってボディの読み込みに入った後は、
タイムアウト、リセット、ボディの途中切断が起きても HTTPAdapter のリトライには
戻りません。`stream=False` では `session.get()` がレスポンスを返す前に例外が
発生することがあり、`stream=True` では通常アプリケーションが `iter_content()`、
`iter_lines()`、`response.raw` を読むときに発生します。途中で失敗した場合は
アプリケーションが自分で処理し、最初から再ダウンロードするか、Range で続きから
取得するか、諦めるかを決める必要があります。

## 11. リクエストボディは安全に再送できるか

本プロジェクトはボディが再送可能かどうかを確認しません。次のようなボディは
リトライ時にすでに消費されている可能性があります。

- ジェネレーターやイテレーター
- 先頭に巻き戻していないファイルオブジェクト
- ストリーミングアップロード
- 動的に生成され、毎回内容が変わるデータ

ボディを再度読めたとしても、書き込み操作を安全にリトライできるのはサーバー側が
冪等な場合だけです。POST、PUT、PATCH、DELETE のリトライを有効にする前に、次の
すべてを満たしていることを確認してください。

1. 操作自体が冪等である、またはサーバーが信頼できる冪等キーを提供している。
2. すべての試行で同じ冪等キーを使う。
3. ボディを巻き戻せる、または同じ内容を確実に作り直せる。
4. 初回のリクエストは成功したがクライアントがレスポンスを受け取れなかった場合に、
   もう一度送信しても業務上問題ない。

## 12. Requests 標準のセッション機能を使う

`create_session()` は `requests.Session` を返すので、ヘッダー、認証、Cookie、TLS、
プロキシは Requests の API をそのまま使います。

```python
with create_session(create_retry(), timeout=(3, 20)) as session:
    session.headers.update(
        {
            "Accept": "application/json",
            "User-Agent": "inventory-app/1.0",
        }
    )
    session.auth = ("user", "password")
    session.verify = "/path/to/ca-bundle.pem"
    session.trust_env = False
    session.max_redirects = 10

    response = session.get("https://api.example.com/v1/inventory")
    response.raise_for_status()
```

本プロジェクトは `HTTPAdapter` 標準のプールのデフォルト値（ホストごとに最大 10
接続）を使います。マルチスレッドのサービスでより大きなプールが必要な場合は、
同じ Retry で新しいアダプターをマウントし直してください。ファクトリのデフォルト
タイムアウトには影響しません。

```python
from requests.adapters import HTTPAdapter

retry = create_retry()
with create_session(retry, timeout=(3, 20)) as session:
    adapter = HTTPAdapter(max_retries=retry, pool_connections=20, pool_maxsize=50)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
```

## 13. 本番環境チェックリスト

リリース前に次の項目を確認することを勧めます。

- セッションまたは各リクエストにタイムアウトを明示的に設定している。
- `total` と分類ごとの上限が、呼び出しチェーン全体の SLA に合っている。
- バックオフと `Retry-After` による最長の待ち時間を把握している。
- `allowed_methods` には、業務上本当に安全で冪等なメソッドだけが入っている。
- リトライする書き込み操作は安定した冪等キーを使い、ボディを再送できる。
- `raise_on_status=False` の場合、呼び出し側が確実に `raise_for_status()` を
  呼ぶか、`response.status_code` を明示的に確認している。
- `stream=True` のレスポンスは必ず読み切るか閉じている。
- 最終的な失敗を記録し、業務に必要な例外に変換している。ログに機密データが
  漏れない。
- セッションのライフサイクルが明確で、スレッドやプロセスをまたぐグローバルな
  シングルトンにしていない。
- 業務で流量制御、サーキットブレーカー、全体のデッドラインが必要な場合は、
  この層の外で実装している。

## 14. よくある質問

### 同じセッションの 2 つ目のリクエストは、1 つ目で使ったリトライ回数を引き継ぎますか？

いいえ。2 つの論理リクエストはコネクションプールを共有しますが、urllib3 は
リクエストごとに独立した Retry history を持ちます。

### リトライは必ず同じ TCP 接続を使いますか？

とは限りません。使える接続は再利用されることがあり、切れた接続は捨てられて、
次の試行で新しく接続することがあります。

### 500 を受け取ったのに例外が発生しないのはなぜですか？

デフォルトが `raise_on_status=False` だからです。ステータスのリトライが終わると
最後のレスポンスが返るので、`response.raise_for_status()` を呼ぶか、自分で
ステータスを確認してください。

### 接続に失敗した POST がリトライされるのはなぜですか？

接続の失敗はリクエストが送信される前に起きるため、`allowed_methods` の制限を
受けません。POST のステータスと read のリトライはデフォルトで無効です。

### タイムアウトは 20 秒なのに、呼び出し全体が 20 秒を超えたのはなぜですか？

読み取りタイムアウトは各試行の読み取り待ちに対する制限で、すべての試行、
バックオフ、`Retry-After` を合わせた全体のデッドラインではありません。

### 429 と 500 で異なるリトライ回数を設定できますか？

urllib3 の Retry はステータスごとの回数を直接サポートしていません。必要な場合は
業務層で明示的な状態機械を実装してください。

### asyncio から直接呼べますか？

勧めません。Requests、urllib3 のリトライ、バックオフの待機はすべてイベント
ループを同期的にブロックします。このライブラリは同期的な Requests の用途だけを
対象としています。asyncio アプリケーションから呼ぶ必要がある場合は、同期
呼び出し全体をワーカースレッド（例：`asyncio.to_thread()`）で実行するか、
非同期ネイティブの HTTP クライアントライブラリを使ってください。

### このライブラリに流量制御やサーキットブレーカーはありますか？

ありません。コネクションプールは QPS 制限、同時実行数の制限、トークンバケット、
サーキットブレーカーではありません。これらは別のコンポーネントを使ってください。
