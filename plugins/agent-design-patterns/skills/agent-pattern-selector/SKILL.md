---
name: agent-pattern-selector
description: >-
  Selects the minimal, appropriate AI agent architecture from 26 design patterns
  across orchestration (Track 1), development lifecycle (Track 2), and production
  hardening (Track 3). AI エージェントの設計・デザインパターン選定・構成比較・
  シングル/ワークフロー/マルチエージェントの選び方に使う。Use when designing a
  new AI agent, choosing topologies, combining production safety patterns, or
  evaluating architecture tradeoffs. Don't use for framework-specific SDK syntax
  (use adk-implementation) or code-only security audits (use pattern-code-reviewer).
---

# AI Agent Pattern Selector (全 26 パターン選定ガイド)

要件から過不足のない最小限のデザインパターン組み合わせを選定するスキルです。特定のベンダーやフレームワークに依存しない抽象アーキテクチャとして設計判断を行います。

## 1. 最初に確認する 4 つの評価軸

パターンを選ぶ前に、対象ワークロードを以下の 4 軸で分類します。

| 評価軸 | 確認する問い | 設計への影響 |
|---|---|---|
| **タスク構造** | 手順は事前に固定できるか、それとも動的判断が必要か | 固定できるなら LLM ルーティングを使わず決定論ワークフローを選ぶ |
| **副作用とリスク** | 参照専用か、決済・更新・外部送信を伴うか | 副作用があるなら `PROD-01` / `PROD-02` / `PROD-03` を最初から組み込む |
| **品質・遅延・コスト** | 低遅延優先か、高難度推論が必要か、日次コスト上限はあるか | `PROD-04`(カスケード) / `PROD-06`(圧縮・予算) / `PROD-08`(AI Gateway) / `PROD-09`(校正済み分岐)で制御する |
| **運用・組織境界** | 単一チーム内か、複数エージェント・外部連携・継続改定があるか | `CLI-01〜04`(仕様・評価ゲート・A2A・RAG 分離) / `PROD-07`(知識ガバナンス)を選ぶ |

## 2. 3 ステップ選定フロー

### Step 1: 制御フローを選ぶ (Track 1: オーケストレーション 13 パターン)

```text
手順を事前定義できるか?
├─ Yes (決定論ワークフロー優先)
│   ├─ 単一エージェント + 少数ツールで十分 -> Lv.1 Single / Lv.2 ReAct
│   ├─ 固定順序の多段階処理 -> Lv.3 Sequential
│   ├─ 独立タスクの並列集約 -> Lv.4 Parallel (Join 同期必須)
│   ├─ 品質基準到達まで反復 -> Lv.5 Loop / Lv.6 Review & Critique / Lv.7 Iterative Refinement
│   └─ 重要判断で人間承認を挟む -> Lv.11 Human-in-the-Loop
└─ No (動的オーケストレーション)
    ├─ 固定候補への初段振り分け・信頼度保留(出力 0 で高速) -> PROD-09 Calibrated Decision Routing
    ├─ 専門領域への自由な 1 段委譲 -> Lv.8 Coordinator
    ├─ 多層タスク分解・統括 -> Lv.9 Hierarchical
    ├─ 複数専門家の合議収束 -> Lv.10 Swarm
    └─ 計画・生成・検証の自律コード生成ループ -> Agentic Pipeline (PGE)
```

詳細は [references/orchestration.md](./references/orchestration.md) を参照してください。

### Step 2: 開発・公開ライフサイクルを揃える (Track 2: 4 パターン)

- 仕様書と設定を分離管理したい -> **`CLI-01` Spec-Driven Agent**
- プロンプト・モデル変更の退行を CI で自動遮断したい -> **`CLI-02` Evaluation Gate**
- 他チーム・他基盤のエージェントへ標準公開したい -> **`CLI-03` A2A Interoperability**
- 検索バックエンドを抽象化し、推論とセッション実行基盤を分離したい -> **`CLI-04` Grounded RAG & Runtime Separation**

詳細は [references/lifecycle.md](./references/lifecycle.md) を参照してください。

### Step 3: 本番の安全性・信頼性・コスト統制を上乗せする (Track 3: 9 パターン)

| 本番で防ぎたい事故 | 採用するパターン |
|---|---|
| 不正入力での無駄推論・業務上限違反・無限ループ | **`PROD-01` Contract-Based Execution** |
| リトライ/再開時の二重決済・少額分割による承認回避 | **`PROD-02` Idempotent Tool & Approval Gate** |
| テナント横断漏洩・間接プロンプトインジェクション・緊急時の暴走 | **`PROD-03` Guardrails & Context Isolation** |
| 全件上位モデル利用による高コスト・高遅延・審査誤差 | **`PROD-04` Model Cascade** |
| 口頭だけの完了報告(実状態未更新)・確率的ばらつきの見逃し | **`PROD-05` Outcome State Evaluation** |
| 巨大ツール出力による二次的トークン膨張・推論費暴走 | **`PROD-06` Context Compaction & Budget Guard** |
| 未検証・廃止済み知識の誤参照・アドホック SQL の集計誤り | **`PROD-07` Governed Knowledge & Attested Computation** |
| 複数エージェント間のトークン枠独占・鍵分散・単一障害点 | **`PROD-08` AI Gateway Mediation** |
| 生成モデル任せの分岐コスト・曖昧入力の誤断定・動的 Fan-Out の競合 | **`PROD-09` Calibrated Decision & Confidence-Gated Routing** |

詳細は [references/production.md](./references/production.md) を参照してください。

## 3. 代表的な組み合わせレシピ (最小構成の目安)

- **社内規定 Q&A (参照専用)**: `Lv.1 Single` + `CLI-04`(検索抽象化) + `CLI-02`(二値評価ゲート) + `PROD-03`(テナント隔離・検疫)
- **返金・発注など状態変更ボット**: `Lv.3 Sequential` または `Lv.1` + `PROD-01`(入出力契約) + `PROD-02`(冪等台帳＋単発/累積承認) + `PROD-03`(隔離＋Kill-Switch) + `PROD-05`(状態一致＋`pass^k`)
- **大規模マルチテナント推論基盤**: 上記に加えて `PROD-04`(カスケード) + `PROD-06`(圧縮・予算遮断) + `PROD-08`(AI Gateway 統制)
- **問い合わせトリアージ・多軸自動振り分け**: `PROD-09`(決定論プリフィルタ＋校正済み分岐＋副作用シンク) + `PROD-02`(高リスク操作の承認・冪等台帳) + `PROD-03`(隔離・検疫)
- **ガバナンス重視の業務指標・規定参照**: `PROD-07`(OKF 鮮度/信頼ティア/非 LLM 検証計算) + `PROD-03`(隔離) + `CLI-02`(評価ゲート)

## 4. 過剰設計を防ぐ原則

- 単一エージェント + 決定論コードで解ける課題にマルチエージェントを導入しない。
- 各パターンの「不向きな場合・できないこと」を設計書へ明記し、足りない防御は隣接パターンまたはインフラ層(DB RLS・Secret Manager・ネットワーク制御)で補完する。
