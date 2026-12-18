---
name: adk-implementation
description: >-
  Implements AI agents with Google Agent Development Kit (ADK) Python 2.x:
  LlmAgent, Workflow graph edges (Sequential, Parallel with JoinNode, conditional
  cycles via @node routers), App(plugins=[...]) cross-cutting BasePlugin hooks,
  ResumabilityConfig, model tiering, and regional/global endpoint separation.
  Google ADK Python 2.x 実装・Workflow 構築・BasePlugin・認証・環境設定に使う。
  Use when writing or refactoring Google ADK Python 2.x code or setting up ADK
  environments. Don't use for framework-agnostic pattern selection (use
  agent-pattern-selector) or A2A/container deployment (use agent-interop-and-deploy).
---

# Google ADK Python 2.x 実装規約スキル

Google ADK Python `2.17+` (`google-adk`) でデザインパターンを安全かつ保守しやすく実装するための規約です。

## 1. 核となる ADK 2.x プリミティブ

1. **宣言的グラフ API (`Workflow`)**:
   - `SequentialAgent` / `ParallelAgent` / `LoopAgent` の代わりに `Workflow(edges=[...])` で直列・並列・条件付きサイクルを統一記述する。
   - **並列 Fan-in の `JoinNode` は必須**: 並列タプル `(a, b)` の直後に `JoinNode` を置かないと、後続ノードがブランチ数だけ重複発火する。
   - **条件付きサイクルは `@node` ルーターで制御**: ADK 2.x では無条件サイクルが禁止されており、`LlmAgent` 自体は `route` を返さない。必ず `@node` 関数で最大反復上限(`MAX_ITERATIONS`)を検査し、`Event(route="continue" | "done")` を返す。
   - **`Workflow` は `BaseNode` サブクラス**: `LlmAgent(sub_agents=[...])` には入れられない。上位の `Workflow` エッジへ接続し、実行は `Runner(node=workflow, ...)` または `Runner(app=app, ...)` を使用する。

```python
from google.adk.workflow import JoinNode, Workflow

pipeline = Workflow(
    name="research_pipeline",
    edges=[("START", (researcher_a, researcher_b), JoinNode(name="join"), synthesizer)],
)
```

2. **横断プラグイン登録は `App(plugins=[...])` を必須化**:
   - 非推奨の `Runner(plugins=...)` ではなく、`App(name=..., root_agent=..., plugins=[...])` へ `BasePlugin` を登録する。配下の全エージェント・全ツール呼び出しに対して 4 フック(`before_model_callback` / `before_tool_callback` / `after_tool_callback` / `after_model_callback`)が迂回不能に適用される。
3. **Thinking Level と型安全性**:
   - `types.GenerateContentConfig(thinking_config=types.ThinkingConfig(thinking_level=types.ThinkingLevel.LOW))` のように Enum を使う(`mypy --strict` 適合)。
   - ツール関数は `ToolContext` を引数に受け取れる。権限識別子(`auth:tenant_id`)は必ず `tool_context.state` から取得し、LLM が渡せるツール引数へ露出させない。
4. **承認ゲートの選択基準**:
   - 単一プロセス・メモリセッションでのデモは `FunctionTool(..., require_confirmation=predicate)` が使える。
   - 永続セッション(`DatabaseSessionService` / `VertexAiSessionService`)を使う本番では `Tool Confirmation` が非対応のため、`Workflow` の `@node(require_confirmation=..., rerun_on_resume=True)` / `RequestInput` または外部 DB 承認テーブルを採用する。
5. **`ClassifierNode` と `BaseClassifier` (`2.17+`, 実験的)**:
   - 単一 `question` / `route_question` は `RefusalAnswer` で `WorkflowDataError` を投げて停止する。本番分岐では必ず `questions={...}` (または `QuestionsProvider`) + `route_fn` (`None` 返却) + `DEFAULT_ROUTE` を使う。
   - `route_fn` が `list` で動的 Fan-Out するとき、複数終端ノードが出力を返すと `WorkflowConfigurationError` になる。また単純に `JoinNode` へ繋ぐと一部ブランチのみ発火した回に後続ノードが無言で未実行になるため、**主応答 1 本のみ出力を返し、副次アラートは `return None` の副作用シンク**にする。
   - `ClassifierNode` は `BaseNode` のため `BasePlugin` の `before_model_callback` / `after_model_callback` を経由せず、Preview 環境では `response.model_version` も `None`、組み込みリトライも無い。監査ログと一時障害リトライは `BaseClassifier` の Decorator で包む。

## 2. モデル階層と環境設定

モデル ID はコードに直書きせず設定クラス・環境変数から注入する。現行の 3 階層構成の例:

| 階層 | 用途 | 推奨環境変数・既定値 |
|---|---|---|
| 標準メイン / 審査 | 汎用ツール実行・二値 Judge | `DEFAULT_MODEL=gemini-4-hydrogen` (`LOW`/`MEDIUM`/`HIGH`/`XHIGH`) |
| 軽量・高速 | カスケード初段・定型分類 | `FAST_MODEL=gemini-3.5-flash-lite` |
| 最上位推論 | 難問エスカレーション・複雑計画 | `ESCALATION_MODEL=gemini-4-carbon` |
| 校正済み分類(Preview) | 単一パス多軸分岐・補助リスク判定(出力 0) | `DECISION_MODEL=gemini-decision-2` (`DECISION_LOCATION=global`) |

認証・エンドポイント分離・トレース秘匿・CLI ツール分離の詳細手順は [references/runtime-and-auth.md](./references/runtime-and-auth.md) を、検証済み実装テンプレート(`Workflow`・`@node` ルーター・`App(plugins=...)`・全イベント収集)は [references/adk-recipes.md](./references/adk-recipes.md) を参照してください。
