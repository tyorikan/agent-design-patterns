# PROD-09: Calibrated Decision & Confidence-Gated Routing パターン

## 概念

**Calibrated Decision & Confidence-Gated Routing(校正済み多軸判定と信頼度ゲート分岐)** は、固定候補からの振り分け・リスク検知・順序スコア評価に汎用生成モデル(JSON 出力＋パース)を使う代わりに、**単一パスの校正済み分類器(出力トークン 0)** を `BaseClassifier` 抽象越しに配置し、**決定論プリフィルタ → 3 値信頼度・マージンゲート → 主応答 1 本＋副作用シンク動的 Fan-Out → Fail-Closed 退避**で制御フローを確定させるデザインパターンです。

生成モデルにラベル文字列を吐かせるだけの分岐では、出力トークンによる遅延・コスト増に加え、「迷っているのに 1 ラベルを断定する」「1 問ごとに複数回呼び出す」「拒否応答やエッジ漏れで実行時に落ちる」といった事故が起きます。本パターンでは、モデル側には**校正済み確率分布の算出**だけを任せ、閾値・マージン・二峰性検知・保留・Fail-Closed・副次アラート発火はすべて決定論のコード境界で強制します。

```mermaid
flowchart LR
    In["入力 / セッション状態"] --> Pre["1. 決定論プリフィルタ<br/>(空入力・上限超過・確定数値)"]
    Pre -->|"ルール確定 (0 ドル)"| Det["即時分岐 / 人間エスカレーション"]
    Pre -->|"意味的判断のみ"| Cls["2. 単一パス多軸分類器<br/>(BaseClassifier 抽象 / 出力 0)<br/>Choice + Binary + Score<br/>(AuditedRetryingClassifier 経由)"]
    Cls --> Gate["3. 信頼度・マージンゲート<br/>(主ルートと副次アラートを独立評価)"]
    Gate -->|"p1 >= 閾値 かつ<br/>p1 - p2 >= マージン"| Primary["主応答ブランチ (1 本のみ出力)<br/>billing / technical / cancellation / compliance"]
    Gate -->|"other / 低信頼 /<br/>狭マージン / Score 高分散"| Clarify["保留・確認 (1 本のみ出力)<br/>clarify_or_escalate"]
    Gate -->|"独立した副次シグナル<br/>(主分岐が保留でも発火)"| Sink["副作用シンク (出力なし None)<br/>urgent_alert_sink / compliance_alert_sink"]
    Gate -->|"Refusal / 回答欠損"| Safe["Fail-Closed (DEFAULT_ROUTE)<br/>human_escalation"]
```

---

## いつ使うか

### 適している場合
- 問い合わせ振り分け、意図分類、ツール実行前の補助リスク判定、RAG の証拠十分性判定、メモリ書き込み判定など、**あらかじめ定義された候補集合から選ぶ判断**を低遅延・低コストに実行したい場合
- 同一の長文入力やマルチモーダル入力に対して、**複数の独立した軸(例: 部門・緊急度・法務確認要否・不満度・範囲外)を 1 回の prefill パスで同時に評価**したい場合(Decisions API は 1 リクエスト 1〜1,000 問)
- 曖昧な境界ケースや分布が割れた入力を無理に自動処理せず、**上位モデルや人間確認へ安全に保留**したい場合
- 分類器バックエンドを `BaseClassifier` インターフェースで抽象化し、専用分類モデル・汎用 `LlmClassifier`・オフラインテスト用フェイクを差し替えたい場合

### 不向きな場合・できないこと
- **理由文・批評・思考プロセスは生成できない**: 専用分類モデルは出力トークン 0・Thinking 非対応です。「改善ループを続けるか」の判定ゲートには使えても、「どこをどう直すべきか」の批評文生成には汎用生成モデルが必要です。
- **決定論ルールの代替にはならない**: 金額上限、日付期限、正規表現、必須フィールドの有無などコードで 100% 確定できる判定は、分類器を呼ばずに前段の純粋 Python コードで処理してください。
- **単独のセキュリティ境界にできない**: 確率的分類器は敵対的テキスト(プロンプトインジェクション)の影響を受けます。高リスク操作(返金・削除・権限変更・外部送信)の最終防波堤は、決定論の拒否/承認リスト・累積閾値・冪等台帳(`PROD-02`)およびセッション束縛隔離(`PROD-03`)に残し、分類器は補助シグナル(advisory)としてのみ併用してください。
- **ADK 2.17.1 の `google.adk.labs.classifiers` と `gemini-decision-2` は実験的 / Preview**:
  - `gemini-decision-2` は Preview 提供であり、**SLA なし**、**単一リージョン(例: `asia-northeast1`)非対応**(`global` / `us` / `eu` のみ)、**データレジデンシー保証なし**(`us` / `eu` や Priority PayGo を含む)。
  - **マルチモーダル入力のゼロデータ保持(ZDR)非対応**: 画像・音声の派生トークンはプロジェクト単位で最大 24 時間インメモリキャッシュされます(`disableCache` 非対応。テキストのみのリクエストは影響なし)。
  - **Context Caching・CMEK・ITAR/IL5・Batch inference・Provisioned Throughput・Count Tokens API・Tuning は非対応**。
  - 厳格なデータレジデンシーや GA の SLA が必須の環境では、`BaseClassifier` の実装を GA の `LlmClassifier` へ差し替えて同じポリシー層を利用できます。
- **既定閾値はそのまま本番に使えない**: `DecisionThresholds` の値は出発点に過ぎません。モデルバージョン更新時(`gemini-decision-1` → `2` 等)を含め、必ずホールドアウトのラベル付きデータで閾値を再較正してください。

---

## 既存パターンとの責務比較

| パターン | 主な役割 | 出力 | 信頼度・保留制御 | 本パターン(`PROD-09`)との使い分け |
|---|---|---|---|---|
| `p08_coordinator` | 自由会話・ツール呼び出し込みの動的委譲 | テキスト / ツール呼出 | なし(生成モデル任せ) | 固定カテゴリへの初段振り分けは `PROD-09`、対話を跨ぐ自由な委譲は `p08` |
| `p05` / `p06` / `p07` | 生成・批評・反復改善ループ | 批評テキスト / 改訂案 | なし | 「続行/終了」の判定ゲートのみ `PROD-09` に置換可能。批評文生成は生成モデルが必須 |
| `prod02` / `prod03` | 冪等承認・累積上限・テナント隔離・検疫 | 決定論的許可/拒否 | 100% 決定論 | **ハード境界**は `PROD-02/03`、`PROD-09` は前段の**ソフト補助ゲート** |
| `prod04_model_cascade` | 軽量モデル**出力後**の品質審査＋Rogan–Gladen 補正 | 二値判定＋`rationale` | 二値 `all(...)` | `PROD-04` の審査器を `BaseClassifier` に置き換え可能(ただし失敗理由文は生成モデルが必要) |
| `cli02_evaluation_gate` | CI/CD でのオフライン品質回帰検知 | 採点結果＋理由 | カテゴリ別閾値 | 大量スクリーニングは `PROD-09`、失敗理由の人間レビューには生成モデル審査を併用 |

---

## 実装上の 4 つの重要ポイント(ADK 2.17.1 検証済みの落とし穴)

### 1. 動的 Fan-Out は「主応答 1 本＋副作用シンク(`return None`)」
ADK 2.17.1 の `Workflow` で `route_fn` が `["billing", "compliance"]` のような `list` を返す場合、以下の制約があります。
- 複数の終端ノードが出力を返すと、`WorkflowConfigurationError` (`multiple terminal nodes produced output`) で失敗します。
- かといって単純に `JoinNode` で合流すると、`JoinNode._requires_all_predecessors = True` のため **2 本中 1 本だけ発火した回に後続ノードがエラーも出さず未実行**になります。

本パターンでは、主応答ブランチ(`billing` / `technical` / `clarify_or_escalate` 等)の 1 本だけが文字列を返し、並行発火する `urgent_alert_sink` / `compliance_alert_sink` は `return None` で状態・通知のみを行う設計としています。また並列実行時の状態競合を避けるため、シンクごとに独立したキー(`alert:urgent_sent` / `alert:compliance_sent`)へ書き込みます。

### 2. 主分岐の曖昧性と副次アラートは独立評価する
たとえば「担当者は親切だが本番障害が続いており解約したい」という入力では、部門確率が `technical` と `cancellation` に割れて主分岐が `clarify_or_escalate` へ保留されても、`is_urgent` は高確率になります。`policy.py` の `evaluate_triage_routing` では副次アラートを主分岐の早期判定より**先に独立計算**し、保留時でも緊急・コンプライアンス通知を取りこぼさない構造にしています。

### 3. `Score` の `confidence` は順序一致マージン(二峰性で急落)
順序スコア(`Score`, レベル数 `K`: `0..K-1`)の `confidence` は最頻レベル確率ではなく、期待値まわりの集中度を示す順序一致マージンで表現されます。

$$
\text{ordinal\_agreement\_margin} = 1 - \frac{2 \cdot \mathbb{E}[|Y - \text{score}|]}{K - 1} \in [0, 1]
$$

確率が `0` と `K - 1` に真っ二つに割れると `0.0` に近づき、`argmax` だけでは見抜けない二峰性や敵対的入力による分布崩壊を検知できます。ADK の `ScoreAnswer` には `variance` フィールドがないため、`compute_score_stats` で `probabilities` から分散と順序一致マージンを算出します。

### 4. `RefusalAnswer`・認証・監査・リトライの空白を埋める
- **`RefusalAnswer` 回避**: 単一 `question` / `route_question` で拒否応答が返ると `WorkflowDataError` で停止します。本パターンでは `questions` + `route_fn`(`None` 返却) + `DEFAULT_ROUTE` で `human_escalation` へ Fail-Closed 退避します。
- **`BasePlugin` 非経由の補完**: `ClassifierNode` は `BaseNode` のため、`BasePlugin` の `before_model_callback` / `after_model_callback` は呼ばれず(`on_event_callback` のみ)、Preview 環境では `response.model_version` も `None` で返り、組み込みリトライもありません。`AuditedRetryingClassifier`(Decorator)で本文非記録の監査ログ(`configured_model`, `endpoint_location`, 遅延, 試行回数)と一時障害(ネットワーク/タイムアウト/HTTP 429・5xx)のみの指数バックオフ再試行を実装しています。
- **`vertexai=True` の明示**: `GeminiDecisionsClassifier` は `vertexai` を省略し環境変数に API キーが存在すると、`GOOGLE_GENAI_USE_ENTERPRISE=true` でも Developer API へ暗黙フォールバックします。`build_default_classifier` では `vertexai=True` と `{"global", "us", "eu"}` を明示指定・検証します。
- **隔離ツールゲート**: `build_isolated_tool_gate_callback` は、決定論の拒否リスト・確認済み状態・強制確認/読取専用リストを先に評価し、分類器へは未信頼の会話履歴や過去ツール出力を除外した `{"tool_call": {"name", "description", "args"}}` のみを渡します。

---

## 応用ユースケースの広がり(同一パターンの横展開)

| 応用先 | 質問構成 | 閾値・ガードの要点 |
|---|---|---|
| 意図・モデル・ツールルーティング | `Choice`(明示 `"other"` 含む) + `Binary` 補助フラグ | 最大確率＋マージン＋`"other"` で上位モデル/人間へ保留 |
| 多軸ルーブリック審査 | `Score` + `Binary` を 1 リクエストへ集約 | 高分散・低 `confidence` だけ人間または上位審査器へ送る |
| 根拠検証(RAG グラウンディング) | 検索結果＋回答案を共有入力、主張ごとに `Binary` | 1 問 = 1 主張へ分解し、合計 1,000 問 / 256K トークン以内に分割 |
| コンテキスト内ランキング | クエリ＋候補 `N` 件を共有入力、候補ごとに `Binary` / `Score` | 離散ラベルではなく連続確率 `probability` / `score` で降順ソート |
| 反復検索(Agentic RAG)の早期停止 | `evidence_sufficient` (`Binary`) + `next_action` (`Choice`) | 偽の早期停止を防ぐ高閾値(例: `0.80〜0.90`)＋**決定論の `max_hops` 上限必須** |
| メモリ書込・矛盾検知ゲート | `worth_saving` (`Binary`) + `contradicts_existing` (`Binary`) | 汚染防止のため書込閾値は厳しめ(例: `0.75`)、境界矛盾は生成モデルへ委譲 |

---

## 料金と Context Caching の損益分岐(公開定価)

[Gemini platform モデル料金](https://cloud.google.com/model-garden/pricing)(無料枠控除前のグロス定価、USD)における `gemini-decision-2` (Preview) の位置づけです。共有入力は 1 リクエストにつき 1 回課金され、出力トークン課金はなく、256K トークンまで長文プレミアムもありません。

- **Standard PayGo**: `global` **\$0.10 / 1M 入力トークン**、Non-global(`us` / `eu`) **\$0.11 / 1M 入力トークン**
- **Priority PayGo**: `global` **\$0.18 / 1M 入力トークン**、Non-global(`us` / `eu`) **\$0.198 / 1M 入力トークン**
- **注意(キャッシュ損益分岐)**: `gemini-decision-2` は Context Caching 非対応のため、長大な固定コンテキストを毎回 1 問だけ繰り返す用途ではキャッシュ読込対応モデル(`gemini-4-hydrogen` キャッシュ読込 \$0.075 / 1M 等)と単価が逆転する場合があります。1 回のリクエストに複数質問をまとめ、各質問の `instructions` を簡潔に保つことで共有 prefill の効果が最大化します。

---

## 実行方法

```bash
# 1. 単体・インプロセス ADK 結合テスト (外部 API 通信なし)
.venv/bin/pytest tests/unit/test_production_patterns.py -k "Prod09" -v

# 2. デモ実行 (Part 1 オフライン検証 + Part 2 実モデル結合)
GOOGLE_CLOUD_PROJECT=your-project-id PYTHONPATH=. .venv/bin/python production_patterns/prod09_calibrated_decision_routing/demo.py
```

---

## 次のステップ

→ **[Production Patterns 一覧に戻る](../README.md)**: 全 9 つの本番運用デザインパターンの全体像と組み合わせ方を確認する

---

## Links and References

* Gemini Decisions API 概要: https://docs.cloud.google.com/gemini/platform/models/capabilities/decisions
* Gemini Decisions API 開発者ガイド: https://docs.cloud.google.com/gemini/platform/models/capabilities/decisions/developer-guide
* Gemini Decision 2 モデルページ: https://docs.cloud.google.com/gemini/platform/models/gemini/decision
* Gemini platform モデル料金: https://cloud.google.com/model-garden/pricing
* ADK `GeminiDecisionsClassifier` ガイド: https://adk.dev/agents/models/classifiers/gemini-decisions/
* ADK Classifiers 概要: https://adk.dev/agents/models/classifiers/
