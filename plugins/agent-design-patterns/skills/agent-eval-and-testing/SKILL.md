---
name: agent-eval-and-testing
description: >-
  Guides AI agent testing strategy, offline deterministic unit tests, binary
  Yes/No/Unknown LLM-as-a-Judge rubrics, Dev/Holdout dataset separation,
  outcome state evaluation (pass^k), multi-turn adversarial testing, and CI
  quality gates with per-category regression detection. AI エージェントのテスト設計・
  評価データセット・二値ルーブリック・LLM-as-a-Judge・pass^k・CI 品質ゲート構築に使う。
  Use when designing test suites, building evaluation pipelines, fixing flaky LLM
  assertions, or adding release quality gates. Don't use for runtime security
  guardrails (use agent-production-hardening) or architecture selection (use
  agent-pattern-selector).
---

# AI Agent Evaluation & Testing ガイド

非決定的な LLM 出力に対して「何をコードで決定論的に検証し、何を二値評価と CI ゲートで守るか」を定める実装スキルです。

## 1. 4 層テストピラミッド

**鉄則: LLM 出力の文言一致ではなく「不変条件・最終状態・実行経路(トラジェクトリ)」を検証する。**

| 層 | LLM 呼出 | 検証対象 | 実行タイミング |
|---|---|---|---|
| **Lv.1 決定論ユニットテスト** | なし(`ScriptedLlm` / モック) | グラフ構造、契約検証、冪等台帳、隔離、Kill-Switch、複数ターン累積上限 | 毎コミット・PR CI 必須(数秒) |
| **Lv.2 統合テスト** | 実モデル | 出力プロパティ(長さ・JSON 構造)＋トラジェクトリ(到達ノード・ツール呼出) | PR マージ前・夜間 |
| **Lv.3 オフライン評価ゲート** | 実モデル＋二値 Judge | Holdout データセット合格率、状態一致(`S_final == S_gold`)、無偏 `pass^k` | プロンプト・モデル変更時 |
| **Lv.4 複数ターン敵対テスト** | 模擬ユーザー / シナリオ | 少額分割回避、ルール揺さぶり、並行セッション非混線 | リリース前・重要変更時 |

## 2. 評価データセットと二値ルーブリックの必須原則

1. **Dev / Holdout の完全分離**:
   - プロンプト調整に使う `dev-dataset.json` と、リリース合否を判定する `holdout-test-dataset.json` を分離し、`eval_case_id` の重複ゼロを単体テストで検証する。
   - Holdout 側には必ず「根拠のない推測や監視対象外サービスへの断定を拒否できるか」を検証する **ネガティブケース(`prohibited_speculation`)** を含める。
2. **1〜5 点採点をやめ、観点別二値(`yes` / `no` / `unknown`)へ統一する**:
   - 5 段階採点は中央値(3〜4 点)に偏り合否境界が曖昧になる。
   - 観点ごとに `Literal["yes", "no", "unknown"]` で構造化判定し、全観点 `yes` のみ `1.0`、1 つでも `no` または `unknown` あるいは構造化出力の解析失敗があれば `0.0`(Fail-Closed)とする。
   - 評価ワーカーでモジュールを動的ロード(`importlib.util.spec_from_file_location`)する構成では、Pydantic v2 モデルに `Literal[...]` を直接記述して `Model.model_rebuild()` を呼ぶ(モジュールレベル型エイリアス＋`from __future__ import annotations` は `sys.modules` 未登録時に失敗する)。
3. **状態一致評価と無偏 `pass^k` (`PROD-05`)**:
   - 副作用を持つエージェントは口頭応答を信用せず、ツール実行後の DB・モック状態が `S_final == S_gold` であるかをコードで照合する。
   - 1 回でも成功すればよい `Pass@k` ではなく、`k` 回連続成功する確率 `pass^k` で本番の安定性を評価する。

## 3. CI 品質ゲートと健全性検証

評価 CLI は採点スコアが 0 点でも終了コード `0` を返す場合があるため、同梱の [scripts/ci_eval_gate.py](./scripts/ci_eval_gate.py) のような決定論ゲートで `exit 0` / `exit 1` を制御します。

- **全体平均とカテゴリ下限の二重検査**: 全体平均(既定 `custom_response_quality >= 0.85`)だけでなく、`category_metrics` の各カテゴリ下限(既定 `>= 0.70`)を検査し、全体平均の上昇に隠れた特定カテゴリの崩壊を確実にブロックする。
- **ゲート健全性テスト (テスト自体が落ちることの証明)**: CI ワークフロー内で「正常スコアで `exit 0`」と「意図的に 1 カテゴリだけ 0.40 に劣化させた入力で `exit 1`」の両方を毎回検証する。

```bash
python scripts/ci_eval_gate.py --result-file path/to/results.json --min-category-score 0.70
```

## 4. ADK テスト実装の落とし穴

- **ループ系での `is_final_response()` 欠落**: `Workflow` の反復サイクルでは最終イベントで `is_final_response()` が `True` にならない場合がある。全イベントからテキストと `event.author` トラジェクトリを収集するヘルパーを使う。
- **複数パターンの `sys.modules` 衝突**: 同一名モジュール(`agent.py`)を複数読み込むテストは `importlib.util.spec_from_file_location` で一意なモジュール名を付けて独立ロードする。
- **並行セッション非混線テスト**: 同一の `SessionService` 上で複数テナント・複数ユーザーのセッションを `asyncio.gather` で同時実行し、レスポンスとセッション状態が交差しないことを必ず単体テストで検証する。

`ScriptedLlm`・`BinaryRubricVerdict`・無偏 `pass^k`・並行セッション隔離テストの実装テンプレートは [references/eval-recipes.md](./references/eval-recipes.md) を参照してください。
