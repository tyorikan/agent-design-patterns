# 本番プラットフォーム制約・運用落とし穴リファレンス

デザインパターンを実クラウド環境へ展開する際、見落としやすいプラットフォーム制約をまとめています。

## 1. 外部スクリーニング基盤 (Model Armor 等) 併用時の制約

- **`function_response` (ツール結果)は検査対象外**: `ModelArmorPlugin` は直近のユーザー入力とモデル応答のみを検査し、ツール戻り値は検査しません。外部テキスト由来の間接プロンプトインジェクション防御は、必ず `after_tool_callback` の検疫またはゲートウェイ層スクリーニングで補完してください。
- **リージョン機能差 (東京リージョン既定データレジデンシー)**: `asia-northeast1` の既定モードでは Responsible AI・SDP・Prompt Injection / Jailbreak に限定され、Malicious URL・CSAM・Topic・Multilingual・Image・Virus スキャンは非対応です。要件に応じてリージョン選定または代替検査を設計してください。
- **段階導入とフロントエンド防御**: 初手からブロックを有効化せず、`INSPECT_ONLY` で誤検知率(False Positive)を測定した上で `INSPECT_AND_BLOCK` へ移行します。あわせて UI 層では HTML/Markdown サニタイズと CSP(`Content-Security-Policy`)を適用し、出力中の画像 URL やスクリプト経由の持ち出しを防ぎます。

## 2. 永続セッションにおける HITL 承認の制約

- **ADK `Tool Confirmation` の永続セッション非互換**: `FunctionTool(..., require_confirmation=...)` は `DatabaseSessionService` や `VertexAiSessionService` などの永続セッションバックエンドでは動作しません。
- **本番での代替設計**: プロセス再起動や複数インスタンスを跨いで承認待ちを維持する場合は、`Workflow` の中断・再開(`RequestInput`)、または外部 ACID DB 上の承認チケットテーブル(承認者ロール・有効期限・ステータス管理)へ切り替えてください。
- **`ResumabilityConfig` の検証**: 実験的機能フラグを伴う再開機構を採用する場合は、必ず本番と同一の永続セッション実装で中断→再起動→再開の統合テストを実施してください。

## 3. トレース本文秘匿とオンライン評価のトレードオフ

- **本番デフォルト(秘匿)**: すべてのコンテナ・Compose・`.env` テンプレートでは、会話本文や PII の平文露出を防ぐため、既定で以下を設定します。
  - `ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS=false`
  - `OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=NO_CONTENT`
- **オンライン評価とのトレードオフ**: 自動オンライン評価で入出力本文の収集が必要な場合のみ、`OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT` を `EVENT_ONLY` へ切り替えます。その前に、出力先ログの最小権限 IAM と保持期間(TTL)・削除手順を確定してください。

## 4. インフラ層での防御境界 (DB RLS・Secret Manager・セッション TTL)

- **DB 側 Row-Level Security (RLS)**: アプリ層のセッション束縛制御に加え、DB 側でもテナント境界を強制します。

```sql
ALTER TABLE tenant_invoices ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation_policy ON tenant_invoices
  USING (tenant_id = current_setting('app.tenant_id', true));
```

- **シークレット管理**: API キーや DB 資格情報はコード・平文環境変数に直書きせず、Secret Manager(`SecretManagerServiceClient` / `access_secret_version`)経由で実行時に取得し、参照専用・更新系でサービスアカウントを分離します。
- **セッション・メモリ TTL**: 永続セッションや長期メモリには有効期限(TTL)とユーザー削除要求に応じた削除手順を必ず設計します。

## 5. 校正済み分類器 (Decisions API / ADK `ClassifierNode`) の制約

- **Preview / 実験的ステータス**: `gemini-decision-2` は Preview 提供(SLA なし)、ADK の `google.adk.labs.classifiers` は実験的機能(`UserWarning` 送出)です。厳格な SLA やデータレジデンシーが必須の本番では `BaseClassifier` を GA の `LlmClassifier` 等へ差し替えます。
- **リージョン・データ保持の制約**: Preview で利用可能なのは `global` / `us` / `eu` のみで、`asia-northeast1` 等の単一リージョンは `HTTP 404` になります。`us` / `eu`(Priority PayGo 含む)でも Preview 中はデータレジデンシー保証がありません。またマルチモーダル入力の派生トークンは最大 24 時間インメモリキャッシュされ、ゼロデータ保持(ZDR)非対応です(テキストのみは対象外)。
- **Context Caching 非対応と損益分岐**: Context Caching・CMEK・Batch inference・Provisioned Throughput・Count Tokens API・Thinking・理由文生成は非対応です。長大な固定コンテキストを毎回 1 問だけ投げる用途ではキャッシュ読込対応モデルと単価が逆転し得るため、1 リクエスト 1〜1,000 問の共有 prefill にまとめて使います。
- **単独セキュリティ境界にしない**: 敵対的テキストで特に順序スコア(`Score`)の確率分布が崩れる場合があるため、不可逆操作の最終認可は必ず決定論ルール・人間承認(`PROD-02`)・セッション束縛隔離(`PROD-03`)で強制します。
