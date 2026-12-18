---
name: agent-production-hardening
description: >-
  Provides framework-neutral production hardening implementation recipes covering
  PROD-01 through PROD-09: contract execution, idempotent approval gates with
  cumulative anti-splitting, context isolation with kill-switch, model cascade,
  state evaluation, context compaction and budget circuit breakers, governed
  knowledge attestation (OKF v0.3), AI Gateway mediation, and calibrated decision
  routing. 本番化・セキュリティ強化・冪等性・人間承認・ガードレール・緊急停止・
  予算制御・AI Gateway・校正済み確率分岐実装に使う。
  Use when hardening an AI agent for production or implementing safety, reliability,
  or cost controls. Don't use for basic orchestration selection (use
  agent-pattern-selector) or read-only audits (use pattern-code-reviewer).
---

# AI Agent Production Hardening レシピ集 (`PROD-01〜09`)

プロンプトの注意書きではなく、**コード境界・ワークフロー境界・インフラ境界**で本番リスクを封じ込めるための実装パターン集です。

---

## 1. 入出力契約とループ上限 (`PROD-01`)

- **事前契約**: LLM 呼び出し前に Pydantic 等で入力スキーマ・必須項目・業務範囲を検証し、不正入力は推論コスト 0 で即時拒否する。
- **事後契約**: ツール実行や出力の直後に業務不変条件(金額上限・必須フィールド・禁止語)を検証し、違反時は修正フィードバックまたは安全フォールバックへ遷移する。
- **例外捕捉の原則**: 広域の `except Exception` でツール失敗を文字列へ握りつぶさず、想定例外のみを捕捉し構造化エラーとして上位へ伝える。

## 2. 冪等性台帳と多層承認ゲート (`PROD-02`)

At-Least-Once 実行(リトライ・中断再開)でも二重実行と承認回避を起こさない 4 要素を組み合わせます。

1. **決定論的 Idempotency Key**: ランダム UUID を使わず `SHA-256(tenant_id + ":" + operation + ":" + business_key)` から算出する。
2. **ペイロードハッシュ整合性検証**: 同一キー・同一引数なら保存済み結果を `idempotent_replay: true` で返し、同一キー・**異引数**なら `CONFLICT (IDEMPOTENCY_PAYLOAD_MISMATCH)` で拒否する。本番はインメモリではなく ACID DB の `UNIQUE` 制約テーブルを使う。
3. **単発＋累積の二重閾値承認**: 単発上限(例: 100 USD)だけでなく、台帳上の同一テナント確定済み合計との合算が累積上限(例: 150 USD)に達した場合もコード側で承認ゲートを発動し、複数ターンへの少額分割回避を防ぐ。
4. **承認者権限・有効期限検証**: 承認再開前に承認者ロール許可リストと有効期限を検証し、期限超過は `APPROVAL_EXPIRED` / `AUTO_CANCELLED` で自動キャンセルする。

### ツール種別ごとの再試行安全性分類

| 区分 | 例 | 自動再試行 | 必須ガード |
|---|---|---|---|
| 参照専用 (Read-only) | 照会・検索 | 可(指数バックオフ) | タイムアウト上限・レート制限 |
| 状態変更・低リスク | 少額付与・ステータス更新 | 冪等キー付きで可 | 決定論的 `IdempotencyKey` + `payload_hash` |
| 高リスク操作 | 高額返金・本番設定変更・削除 | 不可(承認前は遮断) | 人間承認(ロール・期限検証) + 冪等キー |
| 外部通知・連携 | メール送信・Webhook | 重複防止キー付きのみ可 | 宛先許可リスト + 送信済み台帳 |

## 3. 多層ガードレール・テナント隔離・Kill-Switch (`PROD-03`)

1. **セッション束縛型アクセス制御**: ツール引数に `tenant_id` / `user_id` を絶対に公開しない。認証ミドルウェアがセッション状態に設定した `auth:tenant_id` のみを参照し、未設定時は `PERMISSION_DENIED`(Fail-Closed)を返す。
2. **4 段階ライフサイクル保護**:
   - モデル入力前: 直接インジェクション遮断(LLM 呼び出し自体をスキップ)
   - ツール実行前: **Kill-Switch 判定** ＋ 外部送信先 HTTPS 許可リスト検証
   - ツール実行後: 外部データ(`function_response`)の間接インジェクション検疫 ＋ PII/シークレットマスク
   - モデル出力後: 残存 PII/シークレットの再マスク
3. **Kill-Switch (再デプロイ不要の緊急停止)**: 動的フラグ関数(`kill_switch_fn`)が有効な場合、更新・外部送信ツール(`MUTATING_TOOLS`)のみを `KILL_SWITCH_ACTIVE` (`handoff: "human_ops"`)で遮断し、参照系機能は継続させる。

プラットフォーム固有の制約(Model Armor の非検査領域・ADK Tool Confirmation の永続セッション制約・DB RLS)は [references/platform-caveats.md](./references/platform-caveats.md) を、そのまま流用できる最小実装テンプレートは [references/code-recipes.md](./references/code-recipes.md) を参照してください。

## 4. Model Cascade と審査バイアス補正 (`PROD-04`)

- **決定論 Pre-Gate**: 高リスク分類・機密操作は軽量モデルを通さず直接上位モデルへルーティングする。
- **Fail-Closed 二値審査**: 審査器の出力解析失敗や `unknown` は不合格として扱い、上位モデルへエスカレーションする。
- **Rogan-Gladen 補正**: 審査器の感度(`q1`)・特異度(`q0`)の誤差を補正して真の合格率を推定し、エスカレーション込みの 1 件あたり実質単価で採算を判定する。

## 5. コンテキスト圧縮と予算遮断 (`PROD-06`)

- **大容量ツール出力の退避**: 閾値を超える生 JSON/ログは会話履歴へ直接積まず外部アーティファクトへ退避し、要約＋参照 ID だけを LLM コンテキストへ渡す(`O(D^2)` のトークン膨張を防止)。
- **同期インプロセス予算遮断器**: モデル呼び出し前フックで累積消費トークン/コスト上限を検査し、超過時は実行を安全停止する。あわせて全 API 呼び出しにテナント・用途の請求ラベルを付与する。

## 6. ガバナンス付き知識と検証済み計算 (`PROD-07`)

- **知識ガバナンス (OKF v0.3)**: 参照知識を 1 本の巨大ファイルにせず段階的開示(index → concept)とし、Trust Tier・鮮度(`verified_at` + 有効期限)・廃止(`deprecated` / `superseded_by`)を機械評価する。
- **非 LLM 検証計算 (Attested Computation)**: 数値集計や業務指標は LLM にアドホック SQL を書かせず、承認済みクエリテンプレートを `query_only` 読取専用接続で決定論実行し、検証済み結果のみを回答根拠とする。

## 7. 製品中立 AI Gateway 仲介 (`PROD-08`)

複数エージェント・複数テナントでモデル基盤を共有する場合、推論クライアントの背後にゲートウェイ仲介層を置き、以下の 4 責務をアプリコードから分離する。

1. **資格情報隔離**: プロバイダ API キー・認証情報はゲートウェイ層のみが保持し、アプリへ渡さない。
2. **2 段階トークン基準レート制限**: リクエスト前に入力＋最大出力トークンを予約し、応答後に実測トークンで精算する。優先度(`critical` vs `batch`)で負荷時のシェディングを制御する。
3. **ルーティング戦略の抽象化**: キャッシュ親和性(プレフィックス一致)や負荷・飽和度に基づくバックエンド選定と、再試行可能エラー(429/5xx)のみの自動フェイルオーバーを `RoutingStrategy` インターフェースへ分離する。
4. **統一会計台帳**: テナント・優先度・モデル・実測トークン・遅延を標準属性で記録する。

## 8. 校正済み多軸判定と信頼度ゲート分岐 (`PROD-09`)

固定候補からの振り分けや補助リスク判定に汎用生成モデルの JSON 出力を使わず、出力トークン 0 の単一パス校正済み分類器抽象を配置して以下をコード境界で強制する。

1. **決定論プリフィルタ最優先**: 空入力・文字数上限超過・確定数値ルール(金額閾値など)は分類器を呼ばずに即時分岐する。
2. **3 値信頼度・マージン・分布分散ゲート**: `argmax` を盲信せず、最大確率 `p1`、上位 2 候補マージン `p1 - p2`、明示フォールバックラベル(`other`)、および順序スコアの分散・順序一致マージンで「自動分岐 / 保留・エスカレーション / 範囲外」を切り分ける。閾値はモデル更新のたびにホールドアウトデータで再較正する。
3. **主応答と副次アラートの独立評価**: 緊急通知・コンプライアンス通知などの副次フラグは主分岐の曖昧性より先に独立評価し、主分岐が保留になってもアラートを握り潰さない。動的 Fan-Out では主応答 1 本のみ出力を返し、副次アラートは出力なし(`None`)の副作用シンク(独立した状態キー)にする。
4. **Fail-Closed と履歴隔離**: 拒否応答(`Refusal`)や必須回答欠損・一時障害時は必ず安全側デフォルトルートへ倒す。ツール実行前の補助リスク判定では未信頼の会話履歴・過去ツール出力を除外し、パース済み `tool_call` のみを渡す(最終認可は `PROD-02` / `PROD-03` に残す)。
