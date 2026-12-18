# AI Agent Design Patterns Plugin

AI エージェントの設計・実装・評価・本番ハードニングを一気通貫で支援する **Antigravity / Claude Code 両対応プラグイン** です。

全 26 パターン(オーケストレーション 13 + ライフサイクル 4 + 本番パターン 9)の選定基準、製品中立の本番ハードニング実装レシピ、二値ルーブリック評価ゲート、Google ADK 2.x 実装規約、A2A・コンテナデプロイ手順を Progressive Disclosure 形式で同梱しています。

## インストール方法

### Antigravity CLI (`agy` 1.3.2+)

```bash
agy plugin install https://github.com/tyorikan/agent-design-patterns
```

ローカルチェックアウトから検証・導入する場合:

```bash
agy plugin validate --strict ./plugins/agent-design-patterns
agy plugin install ./plugins/agent-design-patterns
```

### Claude Code (`claude`)

```bash
claude plugin marketplace add tyorikan/agent-design-patterns
claude plugin install agent-design-patterns@tyorikan-agent-patterns
```

## 同梱コンポーネント

### Skills (オンデマンド読込)
- **`agent-pattern-selector`**: 全 26 パターン(Track 1〜3)の選定フローチャート・トレードオフ比較・組み合わせレシピ(`references/` に詳細を分離)
- **`agent-production-hardening`**: `PROD-01〜09`(契約実行・冪等承認＋累積上限・4 フック隔離＋Kill-Switch・モデルカスケード・状態評価・圧縮予算・OKF 知識ガバナンス・AI Gateway・校正済み確率分岐)の実装パターンとプラットフォーム制約
- **`agent-eval-and-testing`**: 4 層テストピラミッド、オフライン決定論テスト、二値 Yes/No ルーブリック、Dev/Holdout 分離、カテゴリ崩壊検知付き `scripts/ci_eval_gate.py`
- **`adk-implementation`**: Google ADK 2.x(`Workflow`・`ClassifierNode`・`App(plugins=[...])`・`BasePlugin`・推論 `global` とリージョナルセッション分離・トレース秘匿デフォルト)の実装規約
- **`agent-interop-and-deploy`**: A2A 相互運用、検索層 `Protocol` 抽象化、非 root `Dockerfile` と `/healthz`、Agent Runtime / Cloud Run デプロイ

### Subagents (Antigravity / Claude Code 共通)
- **`pattern-architect`**: 業務要件・リスク・コスト制約から最小限のパターン構成と実装順序を設計
- **`pattern-code-reviewer`**: 実装済みエージェントコードを読み取り専用で監査し、本番アンチパターンを P0/P1/P2 で報告

### Always-On Rules (Antigravity)
- **`rules/AGENTS.md`**: 5 つの普遍安全不変条件とスキル呼び分け表(約 25 行の軽量構成)
