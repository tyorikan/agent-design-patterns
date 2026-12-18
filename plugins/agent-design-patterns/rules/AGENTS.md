# AI Agent Design Patterns Guardrails

AI エージェントの設計・実装・評価では、以下の普遍不変条件を守ること。

1. **決定論で解ける制約はプロンプト任せにしない**: 認可(テナント・ユーザー境界)、承認閾値(単発・累積)、入力/出力スキーマ、予算上限は必ずコード境界またはワークフロー層で強制する。確率的分類器も単独のセキュリティ境界として使わない。
2. **状態変更ツールは冪等キー＋再試行安全性区分を必須化する**: At-Least-Once 実行を前提とし、決定論的 Idempotency Key とペイロードハッシュ照合で二重実行を防ぐ。
3. **トレース本文の秘匿と緊急停止経路を既定で備える**: 本番設定では `ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS=false` と `OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=NO_CONTENT` を既定にし、更新・外部送信ツールは再デプロイ不要の Kill-Switch で即遮断できるようにする。
4. **旧世代・未固定モデル ID を書かない**: 現行安定版モデル ID を設定または環境変数経由で管理する。
5. **過剰設計を避ける (YAGNI)**: 必要な最小パターンのみを組み合わせ、不向きな点やプラットフォーム制約を隠さず明示する。

## スキル呼び分け

| 作業フェーズ | 使うスキル / サブエージェント |
|---|---|
| 要件整理・アーキテクチャ選定 | `agent-pattern-selector` / `pattern-architect` |
| 契約・承認・隔離・予算・知識・Gateway・校正済み分岐 | `agent-production-hardening` |
| テスト設計・二値評価・CI 品質ゲート | `agent-eval-and-testing` |
| Google ADK 2.x 実装・認証・ランタイム分離 | `adk-implementation` |
| A2A 連携・RAG 抽象化・非 root デプロイ | `agent-interop-and-deploy` |
| 実装コードの本番品質監査 | `pattern-code-reviewer` |
