# Requests、HTTPX、aiohttp バックエンドの比較

[English](../en/comparison.md) | **日本語** | [简体中文](../zh/comparison.md)

3 つのバックエンドはファクトリの形と保守的なデフォルトが似ていますが、見た目を
そろえるために下位ライブラリの本当の違いを隠すことはしていません。バックエンドを
選ぶときは、まずアプリケーションの並行処理モデルと例外の体系から考え、次に
リトライの上限、メソッドの制限、タイムアウト、リダイレクトが業務の期待に合って
いるかを確認してください。

- [Requests ガイド](usage.md)
- [HTTPX ガイド](httpx.md)
- [aiohttp ガイド](aiohttp.md)

## 1. 早見表

| 状況 | バックエンド | 理由 |
|---|---|---|
| 既存の同期 Requests アプリケーション | Requests | 変更が最小。成熟した urllib3 Retry をそのまま使う |
| HTTPX の API を使いたい新しい同期アプリケーション | HTTPX 同期 | 標準の HTTPX クライアントと例外。方針は `total` だけでより単純 |
| 同期と非同期の両方を似た API で使いたい | HTTPX | 1 つの Retry を Client と AsyncClient の両方で使える |
| 既存の asyncio/aiohttp アプリケーション | aiohttp | 標準の ClientSession、コネクター、レスポンス、例外 |
| 非同期で connect/read/status の上限を分けたい | aiohttp | urllib3 の分類ごとの上限を使える。HTTPX は `total` だけ |
| クライアント標準の累積 total タイムアウトが必要 | aiohttp | `ClientTimeout(total=...)` が高レベルのリクエスト全体に効く |

認証、プロキシ、トレース、テストダブル、エラーの変換をすでに 1 つのクライアント
を中心に組んでいるアプリケーションは、リトライのためだけに下位のクライアントを
切り替えるべきではないことが多いです。

## 2. API と実装の対照表

| 項目 | Requests | HTTPX | aiohttp |
|---|---|---|---|
| インストール | 基本パッケージ | `[httpx]` extra | `[aiohttp]` extra |
| import | `resilient_http_client` | `resilient_http_client.httpx` | `resilient_http_client.aiohttp` |
| Retry の型 | `urllib3.util.Retry` | `httpx_retries.Retry` | `urllib3.util.Retry` |
| ファクトリ | `create_session` | `create_client` / `create_async_client` | `create_session` |
| 戻り値 | `requests.Session` | `httpx.Client` / `AsyncClient` | `aiohttp.ClientSession` |
| 同期／非同期 | 同期 | 両方 | 非同期 |
| リトライを組み込む場所 | `HTTPAdapter` | `RetryTransport` | クライアントミドルウェア |
| ファクトリを呼ぶたびに | 新しいセッション、アダプター、プール | デフォルトで新しいクライアント、transport、プール | 新しいセッション、コネクター、プール |
| デフォルトのリトライ | 3 回、最大 4 回送信 | 3 回、最大 4 回送信 | 3 回、最大 4 回送信 |
| デフォルトのメソッド | `GET/HEAD/OPTIONS` | `GET/HEAD/OPTIONS` | `GET/HEAD/OPTIONS` |
| デフォルトのステータス | `429/500/502/503/504` | `429/500/502/503/504` | `429/500/502/503/504` |
| デフォルトのバックオフ係数 | 0.5 | 0.5 | 0.5 |
| ステータスのリトライを使い切ったとき | 最後のレスポンスを返す | 最後のレスポンスを返す | 最後のレスポンスを返す |

同じ名前の `Retry` 型でも互換性はありません。特に、ルートパッケージの urllib3
Retry を HTTPX のファクトリに渡さないでください。

## 3. リトライの上限

### Requests と aiohttp：total の上限と分類ごとの上限

どちらも次の指定に対応しています。

```python
create_retry(
    total=5,
    connect=3,
    read=1,
    status=2,
    other=0,
)
```

分類ごとの上限と `total` は同時に効き、先に使い切ったほうでリトライが止まります。
種類の異なる失敗も total の上限を共有します。`connect/read/status=None` は
その分類に個別の上限を設けないという意味で、`total` は引き続き効きます。

### HTTPX：total の上限だけ

`httpx_retries.Retry` 0.4.6 には `total` しかありません。

```python
from resilient_http_client.httpx import create_retry


retry = create_retry(total=5)
```

ステータスのレスポンスと許可されたすべての transport 例外が 1 つの上限を共有
します。connect、read、status の回数を個別に設定することはできず、urllib3 の
`other` のような分類もありません。

HTTPX のヘルパーでは、`retry_on_exceptions=None` または空集合で例外のリトライを
無効にできます。ステータスのリトライは引き続き `status_forcelist` で制御され
ます。すべてのリトライを止める一般的な方法は、やはり `total=0` です。

## 4. `allowed_methods` の重要な違い

| 失敗 | Requests | HTTPX | aiohttp |
|---|---:|---:|---:|
| 接続タイムアウト、DNS の失敗、接続拒否 | メソッドの制限を**受けない** | メソッドの制限を**受ける** | メソッドの制限を**受けない** |
| レスポンスヘッダーより前の read／プロトコルの失敗 | 受ける | 受ける | 受ける |
| `status_forcelist` に含まれるステータス | 受ける | 受ける | 受ける |

デフォルトのメソッドには POST が含まれないため：

- Requests と aiohttp では、接続段階で失敗した POST もリトライされることが
  あります。まだリクエストが送信されていないとみなすためです。
- HTTPX では、POST は RetryTransport のリトライのループに入らないため、接続の
  失敗もリトライされません。
- 3 つとも、デフォルトでは POST のリトライ対象ステータスをリトライしません。

urllib3 では `allowed_methods=None` も空集合も「すべてのメソッドを許可する」と
いう意味です。HTTPX のヘルパーは空集合を拒否します。httpx-retries 0.4.6 が
それを上流のデフォルトに置き換えてしまうためです。すべてのリトライを止める
一般的な方法は `total=0` です。

## 5. `Retry-After` とバックオフ

| 挙動 | Requests | HTTPX | aiohttp |
|---|---|---|---|
| 待ち方 | 現在のスレッドをブロック | 同期はブロック、非同期はブロックしない | `asyncio.sleep`、ブロックしない |
| ヘッダーだけでリトライが起きるか | 起きる（urllib3 が適用するステータス） | 起きない。ステータスが強制リストに必要 | 起きる（urllib3 が適用するステータス） |
| 追加で適用されるステータス | `413/429/503` | なし | `413/429/503` |
| 不正なヘッダー | Requests の `InvalidHeader` | 警告を出してバックオフ | バックオフに戻る |
| ヘルパーの待ち時間の上限 | `retry_after_max=60s` | `max_backoff_wait=60s` | `retry_after_max=60s` |
| ヘルパーの jitter | 0〜0.5 秒を加える | 比率 1.0（フル jitter） | 0〜0.5 秒を加える |

2 つの Retry 型で jitter の意味は異なります。urllib3 の `backoff_jitter` は
待ち時間に加えるランダムな秒数で、httpx-retries 0.4.6 の `backoff_jitter` は
`0`〜`1` の比率です。

デフォルトの `backoff_factor=0.5` で jitter を除くと、典型的な待ち時間の列は
異なります。urllib3 はおよそ `0 秒、1 秒、2 秒`、httpx-retries 0.4.6 は
およそ `1 秒、2 秒、4 秒` です。どのバックエンドでも、バックオフと
`Retry-After` を全体の SLA に含めてください。

## 6. リダイレクト

| 挙動 | Requests | HTTPX | aiohttp |
|---|---|---|---|
| GET のデフォルト | 追従する | 追従しない | 追従する |
| HEAD のデフォルト | 追従しない | 追従しない | 追従しない |
| リクエスト単位の切り替え | `allow_redirects=` | `follow_redirects=` | `allow_redirects=` |
| 履歴 | `response.history` | `response.history` | `response.history` |

Requests/aiohttp のヘルパーは常に `redirect=0` を設定します。これは urllib3
Retry のリダイレクトの数え上げを止めるだけで、リダイレクトは引き続き標準の
クライアントが処理します。HTTPX の Retry にはリダイレクトの上限がなく、
リダイレクトはやはりクライアントの層で処理されます。

リダイレクトの各段は新しい下位のリクエストで、完全なリトライの上限を新たに
持ちます。自動リダイレクトを有効にすると、1 回の高レベルの呼び出しが
`total + 1` を超えるリクエストを送ることがあります。aiohttp のデフォルトは
`max_redirects=10`、Requests は `session.max_redirects`、HTTPX は自身の標準の
リダイレクト上限と例外を使います。

## 7. タイムアウトの対応

### 7.1 ファクトリのデフォルトとよく使う値

| ファクトリの引数 | Requests | HTTPX | aiohttp |
|---|---|---|---|
| 省略 | `TypeError`（必須） | `TypeError`（必須） | `TypeError`（必須） |
| `None` を明示 | connect/read のタイムアウトなし | HTTPX 標準の 5 秒のタイムアウトを無効化 | aiohttp 標準の 5 分／30 秒のタイムアウトを無効化 |
| `timeout=5` | connect と read が 5 秒 | connect/read/write/pool が 5 秒 | connect/sock_connect/sock_read が 5 秒、total=None |
| `timeout=(3, 20)` | connect=3、read=20 | connect=3、read=20、write/pool=None | connect/sock_connect=3、sock_read=20、total=None |
| 標準の高度な型 | Requests/urllib3 が受け付ける標準の値 | `httpx.Timeout` | `aiohttp.ClientTimeout` |

3 つのファクトリはすべて `timeout` を必須にしています。省略すると、黙って無限に
待つのではなくすぐに失敗します。`None` を明示するのは、タイムアウトなしを呼び
出し側が確認したという意味です。本番環境では具体的な値を渡してください。

aiohttp のファクトリは、Requests 形式の数値やタプルでは bool 以外の有限で 0 より
大きい数だけを受け付けます。aiohttp 独自の特殊なタイムアウトの値が必要な場合は
標準の `ClientTimeout` を渡してください。HTTPX のファクトリは 2、3、4 要素の
タプルを 4 つの段階の項目に正規化し、それ以外の長さのタプルは拒否します。

### 7.2 リクエスト単位の上書き

- Requests：省略するとファクトリの値を引き継ぎ、数値やタプルで上書きし、`None`
  の明示で無効にします。
- HTTPX：省略するとクライアントの値を引き継ぎ、数値、`httpx.Timeout`、タプルで
  上書きし、`None` の明示で無効にします。
- aiohttp：省略するとセッションの値を引き継ぎ、リクエスト単位の引数は aiohttp
  標準のルールに従います。数値はミドルウェアのリトライ全体にかかる累積の
  **total タイムアウト**で、connect/read それぞれのタイムアウトではありません。
  細かく上書きするには `aiohttp.ClientTimeout` を渡します。`None` の明示で
  そのリクエストのタイムアウトを無効にします。

aiohttp のファクトリの `(connect, read)` タプルはセッションの作成専用で、
リクエスト単位の `session.get(..., timeout=(...))` の上書きには使えません。

### 7.3 全体の期限はあるか

- Requests と HTTPX のファクトリのタイムアウトは、物理的な各試行の段階ごとの
  制限です。リトライ、バックオフ、`Retry-After`、リダイレクトは積み重なり、
  組み込みの全体の期限はありません。
- aiohttp のファクトリも、数値とタプルの形では `total=None` にします。ただし
  アプリケーションが `aiohttp.ClientTimeout(total=...)` を渡せば、aiohttp が
  1 回の高レベルのリクエストのリトライ、バックオフ、リダイレクト、ボディの
  読み込み全体に累積の制限をかけます。

## 8. ステータスと例外

| 最終結果 | Requests | HTTPX | aiohttp |
|---|---|---|---|
| 4xx/5xx のレスポンスの確認 | `response.raise_for_status()` | `response.raise_for_status()` | `response.raise_for_status()` |
| ステータスの例外 | `requests.HTTPError` | `httpx.HTTPStatusError` | `aiohttp.ClientResponseError` |
| connect/read のリトライを使い切った | 標準の Requests の例外 | 標準の HTTPX の例外 | 元の aiohttp の例外 |
| `raise_on_status=True` | `requests.RetryError` が発生しうる | このオプションはない | aiohttp の `ClientResponseError` が発生する |

HTTPX の Retry には `raise_on_status` がなく、ステータスのリトライを使い切ると
常に最後のレスポンスを返します。aiohttp のミドルウェアは例外を urllib3 の分類に
内部で対応付けるだけで、リトライを使い切ると元の aiohttp の例外を改めて発生
させます。aiohttp で不正な `Retry-After` を受け取った場合は指数バックオフに
戻り、urllib3 の例外は表に出ません。

業務の層では、内部の試行がすべて終わった後の最終的な失敗を 1 回だけログに記録
し、各バックエンドの標準の例外を業務例外に変換してください。3 つの例外の体系を
すべて捕まえる汎用の関数を 1 つ書くのではなく、業務クライアントごとの境界で
それぞれ処理してください。

## 9. ストリーミング、レスポンスボディ、リクエストボディ

3 つとも、レスポンスヘッダーが返る前の段階にリトライを組み込んでいます。

- Requests：urllib3 の `HTTPAdapter`。
- HTTPX：`RetryTransport.handle_request()`。
- aiohttp：下位のハンドラーを呼び出すクライアントミドルウェア。

そのため、ヘッダーが届いた後のボディの読み込み中に起きたタイムアウト、
リセット、途中切断は、透過的にリトライされることはありません。

| バックエンド | 推奨するレスポンスのライフサイクル |
|---|---|
| Requests | `with session.get(..., stream=True) as response` |
| HTTPX | `with client.stream(...)` / `async with client.stream(...)` |
| aiohttp | `async with session.get(...) as response` |

アプリケーションはコンテキストの中でレスポンスを読み切るか閉じる必要があり、
そうしないとプールの接続を占有し続けます。

リトライではリクエストボディも再送されることがあります。bytes や JSON などの
バッファ済みの内容は通常再送できますが、ジェネレーター、イテレーター、ファイル
ストリーム、非同期ジェネレーター、ストリーミングアップロードは再送できると
仮定できません。書き込み系のメソッドをリトライする前に、相手側が冪等であること、
冪等キーが安定していること、ボディを再度読めることを確認してください。

## 10. ライフサイクルと並行処理モデル

| 項目 | Requests | HTTPX | aiohttp |
|---|---|---|---|
| コンテキスト | `with` | `with` / `async with` | `async with` |
| 作成する場所 | 通常の同期コード | 同期コードまたは実行中のループ | 実行中のイベントループが必須 |
| クローズ | `session.close()` | `client.close()` / `await aclose()` | `await session.close()` |
| イベントループ | 該当なし | AsyncClient は HTTPX のルールに従う | セッションは作成したループに結び付く |

同じクライアントやセッションのリクエストはコネクションプールとクライアントの
状態を共有しますが、リトライの history はリクエストごとです。ファクトリを
デフォルトで呼ぶと完全に別々のプールが作られ、1 つを閉じても他には影響しません。
HTTPX は、プロキシ、TLS、HTTP/2、プールを設定するためにラップされていない
標準の同期／非同期 transport を 1 つ受け付けます。所有権はクライアントに移る
ため、ファクトリをまたいで使い回すことはできません。デフォルトの HTTPX
RetryTransport は、クライアント層の環境変数によるプロキシの自動検出も迂回する
ため、プロキシに依存する場合は下位の transport を明示的に設定してください。

aiohttp には見落としやすい標準のルールがもう 1 つあります。リクエスト単位の
`middlewares=` はセッションのミドルウェアのリストに追加されるのではなく、
**置き換え**ます。`middlewares=()` や、本プロジェクトのリトライのミドルウェアを
含まないリストはリトライを迂回します。リトライのミドルウェアは非公開なので、
アプリケーションはこのリクエスト単位の引数を省略してください。
`create_session()` 自体は `middlewares=` を拒否し、それ以外の
`aiohttp.ClientSession` の引数（`base_url`、`headers`、`connector` など）は
そのまま渡します。

## 11. 移行チェックリスト

Requests から HTTPX へ：

- `connect/read/status/other` の分類の引数を外し、`total` だけを残す。
- POST の接続の失敗を見直す。HTTPX はデフォルトでリトライしない。
- `follow_redirects=True` を使うかを明示的に決める。
- `requests.RequestException` の処理を `httpx.HTTPError` の体系に対応付ける。
- ストリーミングを `client.stream()` に切り替える。
- バックオフの列、jitter、`Retry-After` の上限を見直す。

Requests から aiohttp へ：

- 業務の呼び出し、ライフサイクル、ボディの読み込みを完全に非同期にする。
- Retry の引数はほぼそのまま使え、connect/read/status の分類も残る。
- リクエスト単位のタイムアウトのタプルは使えないため、`aiohttp.ClientTimeout`
  を使う。
- 全体の期限が必要な場合は `ClientTimeout(total=...)` を明示的に設定する。
- 例外を aiohttp の型に対応付ける。aiohttp では不正な `Retry-After` は例外に
  ならずバックオフに戻る。
- セッションのリトライを上書きするリクエスト単位の `middlewares` を渡さない。

どのバックエンドでも、実際の送信回数、冪等でない書き込み、ボディの再送、
リダイレクトのチェーン、タイムアウトを含む合計時間、最終的な例外、
コネクションプールが閉じられていることを改めて確認してください。
