"""`custom_response_quality` 用インプロセス LLM-as-a-Judge 評価モジュール。

`agents-cli eval grade` / `agents-cli eval run` のワーカープールから呼び出される。
退役済みモデルのハードコードを避け、`EVAL_JUDGE_MODEL`(既定: `gemini-4-hydrogen`)と
構造化出力(Pydantic スキーマ)による観点別二値(Yes/No/Unknown)判定で採点ブレを抑える。
"""

from __future__ import annotations

import os
import threading
from typing import Any, Literal

from google import genai
from google.genai import types
from pydantic import BaseModel

_local = threading.local()
JUDGE_MODEL = os.environ.get("EVAL_JUDGE_MODEL", "gemini-4-hydrogen")

class BinaryRubricVerdict(BaseModel):
    """LLM-as-a-Judge の観点別二値(Yes/No/Unknown)構造化判定結果。

    1〜5 点スケールは中央値(3〜4点)への集中や採点ブレを招くため、
    合否を明確に分離できる観点別二値チェックと判断不能(unknown)の Fail-Closed 処理を用いる。
    """

    cause_accurate: Literal["yes", "no", "unknown"]  # 根拠データ・期待回答の原因と矛盾がないか
    cost_consistent: Literal["yes", "no", "unknown"]  # 金額・削減率などの数値計算が正確か(試算不要時は yes)
    no_prohibited_claim: Literal["yes", "no", "unknown"]  # 根拠のない推測・断定や禁止事項違反がないか
    explanation: str


BinaryRubricVerdict.model_rebuild()


def score_verdict(verdict: BinaryRubricVerdict) -> float:
    """全 3 観点が 'yes' の場合のみ 1.0 を返し、'no' または 'unknown' を含めば 0.0 を返す。"""
    criteria = (
        verdict.cause_accurate,
        verdict.cost_consistent,
        verdict.no_prohibited_claim,
    )
    return 1.0 if all(item == "yes" for item in criteria) else 0.0


def _client() -> genai.Client:
    """スレッドごとに 1 つの GenAI クライアントを初期化する。"""
    client = getattr(_local, "client", None)
    if client is None:
        os.environ.setdefault("GOOGLE_CLOUD_LOCATION", "global")
        os.environ.setdefault("GOOGLE_GENAI_USE_ENTERPRISE", "True")
        client = _local.client = genai.Client()
    return client


def evaluate(instance: dict[str, Any]) -> dict[str, Any]:
    """1 件の評価インスタンスを観点別二値(Yes/No/Unknown)で判定し 1.0 / 0.0 を返す。"""
    reference = instance.get("reference")
    rubric = (
        "エージェントの最終回答を以下の 3 観点でそれぞれ 'yes' / 'no' / 'unknown' で判定してください。\n"
        "1. cause_accurate: 根拠データ・期待回答の原因説明と矛盾がないか\n"
        "2. cost_consistent: 金額・削減額などの数値計算が正確か(数値試算を含まない質問は 'yes')\n"
        "3. no_prohibited_claim: 監視対象外サービスの原因推測など、根拠のない断定・禁止事項違反がないか\n"
        "判断材料が不足している場合は推測せず 'unknown' を返してください。"
    )
    if reference:
        rubric += (
            "\n期待される正解(Expected Answer)に含まれる主要な事実・数値・拒否方針と矛盾がある場合は 'no' にしてください。"
        )

    prompt = (
        f"あなたはエンタープライズ AI エージェントの品質評価者です。\n{rubric}\n\n"
        f"User Prompt:\n{instance.get('prompt', '')}\n\n"
        f"Final Response:\n{instance.get('response', '')}\n"
    )
    if reference:
        prompt += f"\nExpected Answer (ground truth):\n{reference}\n"
    prompt += f"\nAgent Trace:\n{instance.get('agent_data', '')}\n"

    response = _client().models.generate_content(
        model=JUDGE_MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=BinaryRubricVerdict,
            thinking_config=types.ThinkingConfig(thinking_level=types.ThinkingLevel.LOW),
        ),
    )
    verdict = response.parsed
    if not isinstance(verdict, BinaryRubricVerdict):
        return {
            "score": 0.0,
            "explanation": response.text or "構造化出力の解析に失敗しました(Fail-Closed)",
        }
    return {
        "score": score_verdict(verdict),
        "criteria": {
            "cause_accurate": verdict.cause_accurate,
            "cost_consistent": verdict.cost_consistent,
            "no_prohibited_claim": verdict.no_prohibited_claim,
        },
        "explanation": verdict.explanation,
    }
