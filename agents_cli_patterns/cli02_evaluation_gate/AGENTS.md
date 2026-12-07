# AGENTS.md — 継続的評価ゲート(Evaluation Gate)規約 (`cli02-evaluation-gate`)

1. プロンプト調整時は `tests/eval/datasets/dev-dataset.json` を使用し、最終判定はチューニングに使わない `tests/eval/datasets/holdout-test-dataset.json` で `agents-cli eval run` / `eval grade` を実行し、`scripts/ci_eval_gate.py` が終了コード `0` を返すことを確認すること。
2. 新しい障害・誤回答パターンを発見した場合は、修正前に `dev-dataset.json` または `holdout-test-dataset.json` へ重複しない ID で再現ケースを追加すること。
3. LLM-as-a-Judge(`tests/eval/response_quality.py`)は 1〜5 点ではなく観点別二値(Yes/No/Unknown -> 1.0/0.0)で採点し、モデル名は現行 GA モデル(`gemini-4-hydrogen`)または環境変数 `EVAL_JUDGE_MODEL` を使用すること。
