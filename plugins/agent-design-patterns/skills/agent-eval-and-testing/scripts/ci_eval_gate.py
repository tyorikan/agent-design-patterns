#!/usr/bin/env python3
"""依存ゼロ(Python 3.12 標準ライブラリのみ)の CI 品質ゲートスクリプト。

評価結果 JSON の `summary_metrics` と任意の `category_metrics` を閾値照合し、
全体平均または特定カテゴリの品質劣化を検出した場合は終了コード 1 でリリースをブロックする。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

DEFAULT_THRESHOLDS: dict[str, float] = {
    "custom_response_quality": 0.85,
    "non_empty_structured_answer": 1.0,
    "agent_turn_count": 1.0,
}
DEFAULT_MIN_CATEGORY_SCORE: float = 0.70


def extract_mean_scores(grade_payload: dict[str, Any]) -> dict[str, float]:
    """評価結果 JSON からメトリクス別平均スコアを抽出する。"""
    scores: dict[str, float] = {}
    summary = grade_payload.get("summary_metrics")
    if isinstance(summary, list):
        for item in summary:
            if not isinstance(item, dict):
                continue
            name = item.get("metric_name") or item.get("name")
            mean = item.get("mean_score")
            if isinstance(name, str) and isinstance(mean, int | float):
                scores[name] = float(mean)
    elif isinstance(summary, dict):
        for name, val in summary.items():
            if isinstance(val, int | float):
                scores[name] = float(val)
            elif isinstance(val, dict) and isinstance(val.get("mean_score"), int | float):
                scores[name] = float(val["mean_score"])
    return scores


def extract_category_scores(grade_payload: dict[str, Any]) -> dict[str, float]:
    """全体平均に隠れたカテゴリ別崩壊を検知するため、`category_metrics` を抽出する。"""
    raw = grade_payload.get("category_metrics")
    if not isinstance(raw, dict):
        return {}
    result: dict[str, float] = {}
    for category, val in raw.items():
        if not isinstance(category, str):
            continue
        if isinstance(val, int | float):
            result[category] = float(val)
        elif isinstance(val, dict) and isinstance(val.get("mean_score"), int | float):
            result[category] = float(val["mean_score"])
    return result


def evaluate_gate(
    scores: dict[str, float],
    thresholds: dict[str, float] | None = None,
    *,
    category_scores: dict[str, float] | None = None,
    min_category_score: float = DEFAULT_MIN_CATEGORY_SCORE,
) -> tuple[bool, list[str]]:
    """メトリクス平均とカテゴリ別スコアを照合し、(合否, レポート行一覧)を返す。"""
    active = thresholds if thresholds is not None else DEFAULT_THRESHOLDS
    messages: list[str] = []
    passed = True

    for metric, min_score in active.items():
        if metric not in scores:
            passed = False
            messages.append(f"[FAIL] {metric}: 結果に存在しません (required >= {min_score:.2f})")
            continue
        actual = scores[metric]
        if actual < min_score:
            passed = False
            messages.append(f"[FAIL] {metric}: {actual:.2f} < 閾値 {min_score:.2f}")
        else:
            messages.append(f"[PASS] {metric}: {actual:.2f} >= 閾値 {min_score:.2f}")

    if category_scores:
        for category, actual in sorted(category_scores.items()):
            if actual < min_category_score:
                passed = False
                messages.append(
                    f"[FAIL] category:{category}: {actual:.2f} < カテゴリ下限 {min_category_score:.2f}"
                )
            else:
                messages.append(
                    f"[PASS] category:{category}: {actual:.2f} >= カテゴリ下限 {min_category_score:.2f}"
                )

    return passed, messages


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AI エージェント評価結果の CI 品質ゲート")
    parser.add_argument("--result-file", type=Path, required=True, help="評価結果 JSON ファイルパス")
    parser.add_argument(
        "--min-category-score",
        type=float,
        default=DEFAULT_MIN_CATEGORY_SCORE,
        help="category_metrics 記載時のカテゴリ別下限(既定: 0.70)",
    )
    args = parser.parse_args(argv)

    payload = json.loads(args.result_file.read_text(encoding="utf-8"))
    scores = extract_mean_scores(payload)
    category_scores = extract_category_scores(payload)
    passed, lines = evaluate_gate(
        scores,
        category_scores=category_scores or None,
        min_category_score=args.min_category_score,
    )

    print(f"=== CI Quality Gate ({args.result_file}) ===")
    for line in lines:
        print(f"  {line}")
    if not passed:
        print("Result: BLOCKED", file=sys.stderr)
        return 1
    print("Result: PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
