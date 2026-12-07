# Track 2: Agent Lifecycle Patterns (`CLI-01〜04` 詳細)

| ID | パターン | 解決する課題 | コア設計要素 | 併用すべきパターン |
|---|---|---|---|---|
| **CLI-01** | **Spec-Driven Agent** | プロンプトと実装の乖離・暗黙知化 | 仕様書(`.agents-cli-spec.md`)・マニフェスト・構造化エラーを返す決定論ツール | `PROD-01`(契約検証) |
| **CLI-02** | **Evaluation Gate** | プロンプト・モデル更新による品質退行の見逃し | Dev / Holdout 完全分離データセット、観点別二値(Yes/No/Unknown)ルーブリック、カテゴリ別崩壊検知付き CI ゲート(`exit 0/1`) | `PROD-05`(`pass^k` 状態評価) |
| **CLI-03** | **A2A Interoperability** | 他チーム・異フレームワーク間の疎結合連携 | `/.well-known/agent.json` による Agent Card 公開、タスクライフサイクル管理、プロトコル境界での認証 | `PROD-03`(入出力検疫) |
| **CLI-04** | **Grounded RAG & Runtime Separation** | 検索基盤への密結合・推論とセッションのリージョン衝突 | `KnowledgeRetriever` Protocol による依存性逆転、検索 0 件時の推測禁止、推論 `global` とリージョナルセッション分離、非 root コンテナ＋`/healthz`＋トレース本文秘匿 | `PROD-03`(文書 ACL 隔離) |

## 設計チェックポイント

- **CLI-02**: 評価スコアが低くても評価 CLI 自体が `exit 0` を返す実装が多いため、必ず閾値判定ゲートスクリプトで非ゼロ終了(`exit 1`)へ変換し、全体平均の上昇に隠れた特定カテゴリ劣化も遮断する。
- **CLI-04**: 検索抽象化単体では文書ごとの閲覧権限(ACL)は自動継承されないため、認証済みユーザー識別子によるフィルタリングを必須とする。
