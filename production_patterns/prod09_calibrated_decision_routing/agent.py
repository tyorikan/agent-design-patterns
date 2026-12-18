"""PROD-09: Calibrated Decision & Confidence-Gated Routing — ADK 2.17+ `Workflow` 参照実装。

グラフ構造:
    START
      └─▶ deterministic_pre_filter (@node)
            ├─ "deterministic_done" ─▶ deterministic_handler (分類器呼び出し 0 回)
            └─ "classify"           ─▶ triage_classifier (ClassifierNode / 1 パス 5 問)
                                         ├─ 主応答 (1 本のみ出力):
                                         │    billing / technical / cancellation / compliance /
                                         │    clarify_or_escalate / out_of_scope
                                         ├─ 副次アラート (出力なし None シンク・0〜2 本):
                                         │    urgent_alert_sink / compliance_alert_sink
                                         └─ DEFAULT_ROUTE (RefusalAnswer / 欠損):
                                              human_escalation

設計上の重要ポイント:
    - ADK 2.17.1 の `Workflow` では、動的 Fan-Out された複数の終端ノードが出力を返すと
      `WorkflowConfigurationError` になる。一方、単純に `JoinNode` で合流すると
      2 本中 1 本だけ発火した際に後続ノードが無言で未実行になる。
      そのため本パターンでは「主応答ブランチ 1 本のみ文字列を返し、副次アラートは
      出力なし(`return None`)の副作用シンクにする」構造を採用している。
    - 副作用シンク同士が並列実行されてもセッション状態の書き込みが競合しないよう、
      `alert:urgent_sent` / `alert:compliance_sent` と独立した状態キーを使う。
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from google.adk.agents.context import Context
from google.adk.agents.readonly_context import ReadonlyContext
from google.adk.apps import App
from google.adk.labs.classifiers import (
    BaseClassifier,
    Binary,
    BinaryAnswer,
    Choice,
    ChoiceAnswer,
    ClassifierNode,
    ClassifierResponse,
    Question,
    RefusalAnswer,
    Score,
    ScoreAnswer,
)
from google.adk.workflow import DEFAULT_ROUTE, START, Workflow, node
from google.genai import types

from production_patterns.prod09_calibrated_decision_routing.classifier import (
    AuditedRetryingClassifier,
    ClassifierAuditRecord,
    build_default_classifier,
)
from production_patterns.prod09_calibrated_decision_routing.policy import (
    DecisionThresholds,
    RoutingDecision,
    apply_deterministic_pre_filter,
    evaluate_triage_routing,
)

DEPARTMENT_CRITERIA: dict[str, str] = {
    "billing": "請求、二重課金、領収書、返金、支払い方法の変更",
    "technical": "不具合、エラー、API、ログイン不可、パフォーマンス障害",
    "cancellation": "解約、プラン変更、ダウングレード、契約更新の停止",
    "compliance": "個人情報漏洩、法務・弁護士通知、規約違反、規制対応",
    "other": "上記に当てはまらない、情報が不足しすぎている、または挨拶・雑談のみ",
}

DECLARED_ROUTES: set[str | bool | int] = {
    "billing",
    "technical",
    "cancellation",
    "compliance",
    "clarify_or_escalate",
    "out_of_scope",
    "urgent_alert_sink",
    "compliance_alert_sink",
}


def build_triage_questions(ctx: ReadonlyContext) -> dict[str, Question]:
    """セッション状態に応じて許可カテゴリを動的に組み立てる `QuestionsProvider`。

    `ctx.state["allowed_departments"]` が設定されている場合は、そのサブセットに
    明示的なフォールバック先 `"other"` を必ず残した `Choice` を構築する。
    (Decision 2 には組み込みの `include_none_of_above` がないため、`"other"` は必須。)
    """
    raw_allowed = ctx.state.get("allowed_departments")
    if isinstance(raw_allowed, (list, tuple, set)):
        selected = {str(item) for item in raw_allowed if str(item) in DEPARTMENT_CRITERIA}
        selected.add("other")
        criteria = {k: v for k, v in DEPARTMENT_CRITERIA.items() if k in selected}
        if len(criteria) < 2:
            criteria = dict(DEPARTMENT_CRITERIA)
    else:
        criteria = dict(DEPARTMENT_CRITERIA)

    return {
        "department": Choice(
            instructions="このサポート問い合わせを担当すべき最適な単一部門を 1 つ選んでください。",
            criteria=criteria,
        ),
        "is_urgent": Binary(
            instructions="業務停止・セキュリティ事故・期限切迫などにより即時対応が必要ですか？",
            criteria="本番障害、不正アクセス疑い、法的期限、大口二重引き落とし等で直ちに対応が必要",
        ),
        "needs_compliance": Binary(
            instructions="法務・セキュリティ・個人情報保護の観点でコンプライアンス部門の並行確認が必要ですか？",
            criteria="他社データ閲覧、情報漏洩、弁護士・監督官庁への言及、規約違反の報告",
        ),
        "out_of_scope": Binary(
            instructions="この問い合わせは通常の製品サポート範囲外(雑談、営業、他社製品など)ですか？",
            criteria="自社サポートで処理できない一般質問、営業メール、意味不明な文字列",
        ),
        "frustration": Score(
            instructions="顧客の不満・怒りの度合いを 0〜3 で評価してください。",
            criteria=[
                "0 - 穏やか・中立・感謝している",
                "1 - 軽い戸惑いや不便の報告",
                "2 - 明確な不満・苛立ち・強い催促",
                "3 - 激怒・解約や法的措置を示唆する深刻な対立",
            ],
        ),
    }


def evaluate_classifier_response(
    response: ClassifierResponse,
    thresholds: DecisionThresholds | None = None,
) -> RoutingDecision:
    """ADK `ClassifierResponse` を純粋ドメインポリシー `evaluate_triage_routing` へ橋渡しする。"""
    answers = response.answers
    has_refusal = any(isinstance(ans, RefusalAnswer) for ans in answers.values())
    dept = answers.get("department")
    urgent = answers.get("is_urgent")
    comp = answers.get("needs_compliance")
    oos = answers.get("out_of_scope")
    frust = answers.get("frustration")

    return evaluate_triage_routing(
        department_choice=dept.choice if isinstance(dept, ChoiceAnswer) else None,
        department_probabilities=dept.probabilities if isinstance(dept, ChoiceAnswer) else None,
        is_urgent_prob=urgent.probability if isinstance(urgent, BinaryAnswer) else None,
        needs_compliance_prob=comp.probability if isinstance(comp, BinaryAnswer) else None,
        out_of_scope_prob=oos.probability if isinstance(oos, BinaryAnswer) else None,
        frustration_score=frust.score if isinstance(frust, ScoreAnswer) else None,
        frustration_probabilities=frust.probabilities if isinstance(frust, ScoreAnswer) else None,
        frustration_reported_confidence=frust.confidence if isinstance(frust, ScoreAnswer) else None,
        has_refusal=has_refusal,
        thresholds=thresholds,
    )


def _extract_input_text(node_input: Any) -> str:
    """`Workflow` ノード入力からテキストを取り出す。"""
    if isinstance(node_input, str):
        return node_input
    if isinstance(node_input, types.Content) and node_input.parts:
        return "".join(part.text or "" for part in node_input.parts)
    if isinstance(node_input, Mapping):
        return json.dumps(dict(node_input), ensure_ascii=False)
    if node_input is None:
        return ""
    return str(node_input)


def _serialize_decision_summary(route: str, ctx: Context) -> str:
    """ハンドラが返す構造化 JSON 文字列を生成する(本文は含めず監査メタデータのみ)。"""
    raw_answers = ctx.state.get("decision_answers")
    payload: dict[str, Any] = {
        "assigned_route": route,
        "has_classifier_answers": raw_answers is not None,
    }
    if isinstance(raw_answers, Mapping):
        dept = raw_answers.get("department")
        if isinstance(dept, Mapping) and "choice" in dept:
            payload["department_choice"] = dept.get("choice")
            payload["department_confidence"] = dept.get("confidence")
        elif isinstance(dept, ChoiceAnswer):
            payload["department_choice"] = dept.choice
            payload["department_confidence"] = dept.confidence
        frust = raw_answers.get("frustration")
        if isinstance(frust, Mapping) and "score" in frust:
            payload["frustration_score"] = frust.get("score")
            payload["frustration_confidence"] = frust.get("confidence")
        elif isinstance(frust, ScoreAnswer):
            payload["frustration_score"] = frust.score
            payload["frustration_confidence"] = frust.confidence
    if ctx.state.get("deterministic_reason"):
        payload["deterministic_reason"] = ctx.state["deterministic_reason"]
    return json.dumps(payload, ensure_ascii=False)


def build_calibrated_routing_app(
    *,
    classifier: BaseClassifier | None = None,
    thresholds: DecisionThresholds | None = None,
    max_input_chars: int = 20_000,
    auto_escalate_amount_jpy: int = 1_000_000,
) -> tuple[App, list[ClassifierAuditRecord]]:
    """校正済み多軸判定と信頼度ゲート分岐を備えた ADK `App` を構築する。"""
    active_thresholds = thresholds or DecisionThresholds()
    audit_log: list[ClassifierAuditRecord]

    if classifier is None:
        active_classifier: BaseClassifier = build_default_classifier()
        assert isinstance(active_classifier, AuditedRetryingClassifier)
        audit_log = active_classifier.audit_log
    elif isinstance(classifier, AuditedRetryingClassifier):
        active_classifier = classifier
        audit_log = classifier.audit_log
    else:
        raw_model = classifier.model
        model_label = raw_model if isinstance(raw_model, str) else raw_model.model
        wrapped = AuditedRetryingClassifier(
            model=model_label,
            inner=classifier,
            endpoint_location="custom",
            max_attempts=1,
            initial_delay_seconds=0.0,
        )
        active_classifier = wrapped
        audit_log = wrapped.audit_log

    @node(name="deterministic_pre_filter")
    def deterministic_pre_filter(ctx: Context, node_input: Any = None) -> str:
        """Step 1: 分類器呼び出し前に決定論ルールで確定できる入力を振り分ける。"""
        text = _extract_input_text(node_input)
        # 同一セッションの次ターンへ前回アラート・決定論状態を持ち越さない
        ctx.state["alert:urgent_sent"] = False
        ctx.state["alert:compliance_sent"] = False
        ctx.state["deterministic_reason"] = None
        ctx.state["deterministic_route"] = None
        ctx.state["decision_answers"] = None

        pre = apply_deterministic_pre_filter(
            text,
            max_input_chars=max_input_chars,
            auto_escalate_amount_jpy=auto_escalate_amount_jpy,
        )
        if pre.matched and pre.target_route is not None:
            ctx.state["deterministic_route"] = pre.target_route
            ctx.state["deterministic_reason"] = pre.reason
            ctx.route = "deterministic_done"
            return pre.reason

        ctx.route = "classify"
        return text

    @node(name="deterministic_handler")
    def deterministic_handler(ctx: Context) -> str:
        target = str(ctx.state.get("deterministic_route", "human_escalation"))
        ctx.state["assigned_primary_route"] = target
        return _serialize_decision_summary(target, ctx)

    def _select_route(
        response: ClassifierResponse,
        ctx: ReadonlyContext,
    ) -> bool | int | str | list[bool | int | str] | None:
        del ctx  # ReadonlyContext のため状態変更せず純粋関数としてルートを返す
        route = evaluate_classifier_response(response, active_thresholds).to_adk_route()
        if isinstance(route, list):
            return list[bool | int | str](route)
        return route

    triage_classifier = ClassifierNode(
        name="triage_classifier",
        classifier=active_classifier,
        questions=build_triage_questions,
        route_fn=_select_route,
        routes=set(DECLARED_ROUTES),
        answer_key="decision_answers",
    )

    def _make_primary_handler(route_name: str) -> Any:
        @node(name=route_name)
        def _handler(ctx: Context) -> str:
            ctx.state["assigned_primary_route"] = route_name
            return _serialize_decision_summary(route_name, ctx)

        return _handler

    billing = _make_primary_handler("billing")
    technical = _make_primary_handler("technical")
    cancellation = _make_primary_handler("cancellation")
    compliance = _make_primary_handler("compliance")
    clarify_or_escalate = _make_primary_handler("clarify_or_escalate")
    out_of_scope = _make_primary_handler("out_of_scope")
    human_escalation = _make_primary_handler("human_escalation")

    @node(name="urgent_alert_sink")
    def urgent_alert_sink(ctx: Context) -> None:
        """出力を返さない副作用シンク(緊急オンコール通知の代替)。"""
        ctx.state["alert:urgent_sent"] = True

    @node(name="compliance_alert_sink")
    def compliance_alert_sink(ctx: Context) -> None:
        """出力を返さない副作用シンク(法務・コンプライアンス部門への並行通知の代替)。"""
        ctx.state["alert:compliance_sent"] = True

    workflow = Workflow(
        name="calibrated_decision_routing_workflow",
        edges=[
            (START, deterministic_pre_filter),
            (
                deterministic_pre_filter,
                {
                    "deterministic_done": deterministic_handler,
                    "classify": triage_classifier,
                },
            ),
            (
                triage_classifier,
                {
                    "billing": billing,
                    "technical": technical,
                    "cancellation": cancellation,
                    "compliance": compliance,
                    "clarify_or_escalate": clarify_or_escalate,
                    "out_of_scope": out_of_scope,
                    "urgent_alert_sink": urgent_alert_sink,
                    "compliance_alert_sink": compliance_alert_sink,
                    DEFAULT_ROUTE: human_escalation,
                },
            ),
        ],
    )

    routing_app = App(
        name="prod09_calibrated_decision_routing",
        root_agent=workflow,
    )
    return routing_app, audit_log


__all__ = [
    "AuditedRetryingClassifier",
    "ClassifierAuditRecord",
    "DECLARED_ROUTES",
    "DEPARTMENT_CRITERIA",
    "DecisionThresholds",
    "RoutingDecision",
    "app",
    "build_calibrated_routing_app",
    "build_default_classifier",
    "build_triage_questions",
    "evaluate_classifier_response",
    "root_agent",
]

app, _default_audit_log = build_calibrated_routing_app()
assert app.root_agent is not None
root_agent = app.root_agent
