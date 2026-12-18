"""PROD-09: Calibrated Decision & Confidence-Gated Routing パターン デモスクリプト。

パート 1 (オフライン決定論):
    フェイク `BaseClassifier` を注入し、外部 API 通信なしで以下を検証する:
      1. 決定論プリフィルタによる高額 JSON 入力の即時エスカレーション(分類器呼び出し 0 回)
      2. 高信頼＋緊急フラグによる動的マルチブランチ Fan-Out(主応答 1 本 + `return None` シンク)
      3. 主分岐の低マージン保留(`clarify_or_escalate`)と、独立した緊急アラートの並行発火
      4. `Score` 分布の二峰性/高分散(低 `confidence` / 高 `variance`)による保留エスカレーション
      5. `RefusalAnswer` 時の `DEFAULT_ROUTE`(`human_escalation`) Fail-Closed 退避
      6. 本文非記録の監査ログ出力

パート 2 (実モデル結合):
    `GOOGLE_CLOUD_PROJECT` が設定されている場合、`gemini-decision-2` (`vertexai=True`, `global`)
    で日本語問い合わせ 3 件を 1 パス 5 問分類する。
"""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Mapping
from pathlib import Path

from google.adk.labs.classifiers import (
    BaseClassifier,
    BinaryAnswer,
    ChoiceAnswer,
    ClassifierInput,
    ClassifierResponse,
    Question,
    RefusalAnswer,
    ScoreAnswer,
)
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from production_patterns.prod09_calibrated_decision_routing.agent import (
    build_calibrated_routing_app,
)
from production_patterns.prod09_calibrated_decision_routing.policy import DecisionThresholds


class _ScriptedClassifier(BaseClassifier):
    model: str = "scripted-offline-classifier"
    responses: list[ClassifierResponse]

    async def classify(
        self,
        *,
        input: ClassifierInput,
        questions: Mapping[str, Question],
    ) -> ClassifierResponse:
        del input, questions
        return self.responses.pop(0)


async def _run_single_turn(
    runner: Runner,
    session_service: InMemorySessionService,
    app_name: str,
    text: str,
) -> tuple[str, dict[str, object]]:
    session = await session_service.create_session(app_name=app_name, user_id="demo_user")
    last_output = ""
    async for event in runner.run_async(
        user_id="demo_user",
        session_id=session.id,
        new_message=types.Content(role="user", parts=[types.Part.from_text(text=text)]),
    ):
        if event.output is not None:
            last_output = str(event.output)
    final_session = await session_service.get_session(
        app_name=app_name, user_id="demo_user", session_id=session.id
    )
    state = dict(final_session.state) if final_session else {}
    return last_output, state


async def _run_offline_showcase() -> None:
    scripted = _ScriptedClassifier(
        responses=[
            # 1) 高信頼 technical + 緊急
            ClassifierResponse(
                answers={
                    "department": ChoiceAnswer(
                        choice="technical",
                        probabilities={"technical": 0.96, "billing": 0.02, "other": 0.02},
                        confidence=0.96,
                    ),
                    "is_urgent": BinaryAnswer(probability=0.98, confidence=0.98),
                    "needs_compliance": BinaryAnswer(probability=0.05, confidence=0.95),
                    "out_of_scope": BinaryAnswer(probability=0.01, confidence=0.99),
                    "frustration": ScoreAnswer(
                        score=2.0,
                        probabilities={0: 0.0, 1: 0.1, 2: 0.8, 3: 0.1},
                        confidence=0.87,
                    ),
                }
            ),
            # 2) 低マージン (0.54 vs 0.39) だが緊急 0.94 -> 保留しつつ緊急アラートは発火
            ClassifierResponse(
                answers={
                    "department": ChoiceAnswer(
                        choice="technical",
                        probabilities={"technical": 0.54, "cancellation": 0.39, "other": 0.07},
                        confidence=0.54,
                    ),
                    "is_urgent": BinaryAnswer(probability=0.94, confidence=0.94),
                    "needs_compliance": BinaryAnswer(probability=0.03, confidence=0.97),
                    "out_of_scope": BinaryAnswer(probability=0.02, confidence=0.98),
                    "frustration": ScoreAnswer(
                        score=2.5,
                        probabilities={0: 0.0, 1: 0.0, 2: 0.5, 3: 0.5},
                        confidence=0.67,
                    ),
                }
            ),
            # 3) Score 二峰性 (0 と 3 に割れる) -> 保留エスカレーション
            ClassifierResponse(
                answers={
                    "department": ChoiceAnswer(
                        choice="billing",
                        probabilities={"billing": 0.90, "other": 0.10},
                        confidence=0.90,
                    ),
                    "is_urgent": BinaryAnswer(probability=0.20, confidence=0.80),
                    "needs_compliance": BinaryAnswer(probability=0.10, confidence=0.90),
                    "out_of_scope": BinaryAnswer(probability=0.05, confidence=0.95),
                    "frustration": ScoreAnswer(
                        score=1.5,
                        probabilities={0: 0.5, 1: 0.0, 2: 0.0, 3: 0.5},
                        confidence=0.0,
                    ),
                }
            ),
            # 4) RefusalAnswer -> DEFAULT_ROUTE (human_escalation)
            ClassifierResponse(
                answers={
                    "department": RefusalAnswer(),
                    "is_urgent": RefusalAnswer(),
                    "needs_compliance": RefusalAnswer(),
                    "out_of_scope": RefusalAnswer(),
                    "frustration": RefusalAnswer(),
                }
            ),
        ]
    )
    offline_app, audit_log = build_calibrated_routing_app(
        classifier=scripted,
        thresholds=DecisionThresholds(),
    )
    session_service = InMemorySessionService()
    runner = Runner(app=offline_app, session_service=session_service)
    try:
        scenarios = [
            ("決定論プリフィルタ(高額)", '{"amount_jpy": 2500000, "note": "返金希望"}'),
            ("高信頼+緊急Fan-Out", "本番APIが500エラーで完全停止しています"),
            ("曖昧+緊急独立通知", "担当者は親切だがバグで停止中、解約も検討"),
            ("Score二峰性検知", "請求書について確認したい"),
            ("Refusal Fail-Closed", "blocked input"),
        ]
        for label, text in scenarios:
            out, state = await _run_single_turn(runner, session_service, offline_app.name, text)
            print(
                f"- [{label}] primary={state.get('assigned_primary_route')} "
                f"urgent_sink={state.get('alert:urgent_sent')} "
                f"compliance_sink={state.get('alert:compliance_sent')} | {out}"
            )
        print(f"監査ログ件数(プリフィルタ除外で 4 件): {len(audit_log)}")
        for rec in audit_log:
            print(
                f"  model={rec.configured_model} outcome={rec.outcome} "
                f"attempts={rec.attempts} keys={len(rec.question_keys)}"
            )
    finally:
        await runner.close()


async def _run_live_showcase() -> None:
    if not os.environ.get("GOOGLE_CLOUD_PROJECT") and not (
        Path(__file__).resolve().parents[2] / ".env"
    ).is_file():
        print("GOOGLE_CLOUD_PROJECT 未設定のため Part 2(実モデル)をスキップします。")
        return

    live_app, audit_log = build_calibrated_routing_app()
    session_service = InMemorySessionService()
    runner = Runner(app=live_app, session_service=session_service)
    try:
        queries = [
            "先月分の領収書PDFを再発行してください。",
            "本番環境で全ユーザーが500エラーでログインできません。至急調査してください。",
            "サポート担当の佐藤さんは親切で感謝していますが、この障害で3日止まっており解約したいです。",
        ]
        for q in queries:
            out, state = await _run_single_turn(runner, session_service, live_app.name, q)
            print(
                f"- primary={state.get('assigned_primary_route')} "
                f"urgent_sink={state.get('alert:urgent_sent')} "
                f"compliance_sink={state.get('alert:compliance_sent')} | {out}"
            )
        for rec in audit_log:
            print(
                f"  [audit] model={rec.configured_model} reported={rec.reported_model_version} "
                f"loc={rec.endpoint_location} outcome={rec.outcome} latency_ms={rec.latency_ms}"
            )
    finally:
        await runner.close()


def main() -> None:
    print("=== Part 1: オフライン決定論デモ ===")
    asyncio.run(_run_offline_showcase())
    print("\n=== Part 2: 実モデル (Gemini Decisions API) 結合デモ ===")
    asyncio.run(_run_live_showcase())


if __name__ == "__main__":
    main()
