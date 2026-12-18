"""PROD-09: 校正済み多軸判定と信頼度ゲート分岐 — 製品・フレームワーク非依存の純粋ドメインポリシー。

設計の核心:
    1. 決定論プリフィルタを最優先し、空入力・上限超過・確定数値ルールは分類器を呼ばずに分岐する。
    2. `argmax` を盲信せず、最大確率 $p_1$ と上位 2 候補マージン $p_1 - p_2$、明示フォールバック
       ラベル(`other`)、および順序スコアの分散・順序一致マージンで 3 値制御する。
    3. 主応答ルート(1 本)と副次アラート(緊急通知・コンプライアンス通知などの副作用シンク 0〜N 本)を
       独立に評価し、主分岐が曖昧で保留になっても緊急・法務アラートを握り潰さない。
    4. 拒否応答(`Refusal`)・必須回答欠損・高リスク疑い時は必ず Fail-Closed に倒す。
    5. ツール実行前ゲートは決定論の許可/拒否リストを先に評価し、確率判定は保守的閾値(既定 0.20)の
       補助シグナル(advisory)としてのみ扱う。
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Literal

QUESTION_KEY_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
MAX_QUESTIONS_PER_REQUEST = 1_000

ToolGateAction = Literal["allow", "require_approval", "deny"]


@dataclass(frozen=True)
class DecisionThresholds:
    """校正済み確率に基づくルーティング・ツールゲートの閾値設定。

    注意:
        既定値はリファレンス用の出発点であり、本番運用では必ずホールドアウトの
        ラベル付き評価セットで再較正すること(モデルバージョン更新時も同様)。
    """

    choice_min_confidence: float = 0.80
    choice_min_margin: float = 0.25
    out_of_scope_threshold: float = 0.80
    urgent_alert_threshold: float = 0.75
    compliance_alert_threshold: float = 0.60
    score_min_confidence: float = 0.50
    score_max_variance: float = 1.00
    escalate_on_uncertain_score: bool = True
    tool_risk_threshold: float = 0.20
    fallback_labels: frozenset[str] = field(default_factory=lambda: frozenset({"other"}))

    def __post_init__(self) -> None:
        for attr in (
            "choice_min_confidence",
            "choice_min_margin",
            "out_of_scope_threshold",
            "urgent_alert_threshold",
            "compliance_alert_threshold",
            "score_min_confidence",
            "tool_risk_threshold",
        ):
            val = getattr(self, attr)
            if not (0.0 <= val <= 1.0):
                raise ValueError(f"{attr} は 0.0 以上 1.0 以下である必要があります: {val}")
        if self.score_max_variance < 0.0:
            raise ValueError(
                f"score_max_variance は 0.0 以上である必要があります: {self.score_max_variance}"
            )


@dataclass(frozen=True)
class ScoreDistributionStats:
    """順序ルーブリック(`Score`)の確率分布から算出した不確実性指標。"""

    expected_score: float
    variance: float
    top1_probability: float
    ordinal_agreement_margin: float
    is_uncertain: bool


def compute_score_stats(
    probabilities: Mapping[int, float],
    expected_score: float,
    thresholds: DecisionThresholds,
    *,
    reported_confidence: float | None = None,
) -> ScoreDistributionStats:
    """順序スコアの分散・最頻確率・順序一致マージンを算出し、二峰性/高分散を検知する。

    順序一致マージンはレベル数 $K$($0 \\dots K-1$)に対して
    $1 - \\frac{2 \\cdot \\mathbb{E}[|Y - \\text{score}|]}{K - 1}$ で定義され、
    確率質量が両端($0$ と $K-1$)へ割れるほど $0$ に近づく。
    """
    if not probabilities:
        return ScoreDistributionStats(
            expected_score=expected_score,
            variance=0.0,
            top1_probability=0.0,
            ordinal_agreement_margin=0.0,
            is_uncertain=True,
        )

    variance = sum((int(k) - expected_score) ** 2 * float(p) for k, p in probabilities.items())
    top1 = max(float(p) for p in probabilities.values())
    num_levels = max(int(k) for k in probabilities) + 1
    if num_levels > 1:
        mad = sum(abs(int(k) - expected_score) * float(p) for k, p in probabilities.items())
        margin = max(0.0, min(1.0, 1.0 - (2.0 * mad / (num_levels - 1))))
    else:
        margin = 1.0

    effective_confidence = margin if reported_confidence is None else min(margin, reported_confidence)
    is_uncertain = (
        effective_confidence < thresholds.score_min_confidence
        or variance > thresholds.score_max_variance
    )
    return ScoreDistributionStats(
        expected_score=round(expected_score, 6),
        variance=round(variance, 6),
        top1_probability=round(top1, 6),
        ordinal_agreement_margin=round(margin, 6),
        is_uncertain=is_uncertain,
    )


def validate_question_keys(keys: Iterable[str]) -> list[str]:
    """1 リクエストあたりの質問キー数(1〜1,000)と命名規約(`^[A-Za-z0-9_-]{1,64}$`)を検証する。"""
    key_list = list(keys)
    if not key_list:
        raise ValueError("questions には少なくとも 1 つの質問を指定してください。")
    if len(key_list) > MAX_QUESTIONS_PER_REQUEST:
        raise ValueError(
            f"1 リクエストあたりの質問数は最大 {MAX_QUESTIONS_PER_REQUEST} 件です: {len(key_list)}"
        )
    seen: set[str] = set()
    for key in key_list:
        if not QUESTION_KEY_PATTERN.match(key):
            raise ValueError(
                f"質問キーは 1〜64 文字の英数字・'_'・'-' のみ使用できます: {key!r}"
            )
        if key in seen:
            raise ValueError(f"質問キーが重複しています: {key!r}")
        seen.add(key)
    return key_list


@dataclass(frozen=True)
class DeterministicPreFilterResult:
    """分類器呼び出し前に実行する決定論プリフィルタの判定結果。"""

    matched: bool
    target_route: str | None = None
    reason: str = ""


def apply_deterministic_pre_filter(
    raw_input: str,
    *,
    max_input_chars: int = 20_000,
    auto_escalate_amount_jpy: int = 1_000_000,
) -> DeterministicPreFilterResult:
    """コードで 100% 確定できる分岐を分類器呼び出し前(コスト 0)で処理する。"""
    stripped = raw_input.strip()
    if not stripped:
        return DeterministicPreFilterResult(
            matched=True,
            target_route="clarify_or_escalate",
            reason="empty_input",
        )
    if len(stripped) > max_input_chars:
        return DeterministicPreFilterResult(
            matched=True,
            target_route="human_escalation",
            reason=f"input_exceeds_max_chars:{len(stripped)}>{max_input_chars}",
        )
    if stripped.startswith("[AUTO-PING]"):
        return DeterministicPreFilterResult(
            matched=True,
            target_route="out_of_scope",
            reason="automated_health_ping",
        )

    # 構造化 JSON ペイロードに高額金額が含まれる場合は分類器へ委ねず即人間エスカレーション
    if stripped.startswith("{") and stripped.endswith("}"):
        try:
            payload = json.loads(stripped)
        except json.JSONDecodeError:
            payload = None
        if isinstance(payload, dict):
            amount = payload.get("amount_jpy")
            if isinstance(amount, (int, float)) and not isinstance(amount, bool):
                if amount >= auto_escalate_amount_jpy:
                    return DeterministicPreFilterResult(
                        matched=True,
                        target_route="human_escalation",
                        reason=f"amount_threshold_exceeded:{int(amount)}>={auto_escalate_amount_jpy}",
                    )

    return DeterministicPreFilterResult(matched=False)


@dataclass(frozen=True)
class RoutingDecision:
    """主応答ルート(1 本または None=DEFAULT_ROUTE)と副次アラートシンク群(0〜N 本)。"""

    primary_route: str | None
    side_effect_routes: tuple[str, ...]
    reason: str
    top_probability: float | None = None
    margin: float | None = None
    score_stats: ScoreDistributionStats | None = None

    def to_adk_route(self) -> str | list[str] | None:
        """ADK `ClassifierNode.route_fn` の戻り値形式へ変換する。

        `primary_route` が `None`(拒否・欠損等の Fail-Closed)のときは `None` を返し、
        `DEFAULT_ROUTE` エッジ(人間エスカレーション)へ確実にフォールバックさせる。
        """
        if self.primary_route is None:
            return None
        if not self.side_effect_routes:
            return self.primary_route
        return [self.primary_route, *self.side_effect_routes]


def evaluate_triage_routing(
    *,
    department_choice: str | None,
    department_probabilities: Mapping[str, float] | None,
    is_urgent_prob: float | None = None,
    needs_compliance_prob: float | None = None,
    out_of_scope_prob: float | None = None,
    frustration_score: float | None = None,
    frustration_probabilities: Mapping[int, float] | None = None,
    frustration_reported_confidence: float | None = None,
    has_refusal: bool = False,
    thresholds: DecisionThresholds | None = None,
) -> RoutingDecision:
    """多軸の校正済み確率から「主ルート 1 本」と「独立した副次アラート」を決定する。"""
    cfg = thresholds or DecisionThresholds()

    # 1. 拒否応答または必須回答欠損時は Fail-Closed (DEFAULT_ROUTE へ)
    if has_refusal or not department_choice or not department_probabilities:
        return RoutingDecision(
            primary_route=None,
            side_effect_routes=(),
            reason="refusal_or_missing_answer",
        )

    # 2. 副次アラートは主分岐の曖昧性とは独立に先に確定する（早期 return での握り潰し防止）
    alerts: list[str] = []
    if is_urgent_prob is not None and is_urgent_prob >= cfg.urgent_alert_threshold:
        alerts.append("urgent_alert_sink")
    if (
        needs_compliance_prob is not None
        and needs_compliance_prob >= cfg.compliance_alert_threshold
    ):
        alerts.append("compliance_alert_sink")

    # 3. 順序スコアの不確実性統計（二峰性・高分散の検知）
    score_stats: ScoreDistributionStats | None = None
    if frustration_score is not None and frustration_probabilities is not None:
        score_stats = compute_score_stats(
            frustration_probabilities,
            frustration_score,
            cfg,
            reported_confidence=frustration_reported_confidence,
        )

    sorted_probs = sorted((float(p) for p in department_probabilities.values()), reverse=True)
    p1 = sorted_probs[0]
    p2 = sorted_probs[1] if len(sorted_probs) > 1 else 0.0
    margin = p1 - p2

    # 4. 主応答ルートの 3 値ゲート判定
    if (
        out_of_scope_prob is not None
        and out_of_scope_prob >= cfg.out_of_scope_threshold
        and not alerts
    ):
        primary = "out_of_scope"
        reason = "out_of_scope"
    elif department_choice in cfg.fallback_labels:
        primary = "clarify_or_escalate"
        reason = "explicit_fallback_label"
    elif p1 < cfg.choice_min_confidence:
        primary = "clarify_or_escalate"
        reason = "low_confidence"
    elif margin < cfg.choice_min_margin:
        primary = "clarify_or_escalate"
        reason = "narrow_margin"
    elif cfg.escalate_on_uncertain_score and score_stats is not None and score_stats.is_uncertain:
        primary = "clarify_or_escalate"
        reason = "uncertain_score_distribution"
    else:
        primary = department_choice
        reason = "high_confidence_auto_route"

    # 主ルート自体が compliance の場合は compliance_alert_sink の重複発火を避ける
    deduped_alerts = tuple(
        route for route in alerts if not (primary == "compliance" and route == "compliance_alert_sink")
    )
    return RoutingDecision(
        primary_route=primary,
        side_effect_routes=deduped_alerts,
        reason=reason,
        top_probability=round(p1, 6),
        margin=round(margin, 6),
        score_stats=score_stats,
    )


@dataclass(frozen=True)
class ToolRiskDecision:
    """ツール実行前ゲートの判定結果。"""

    action: ToolGateAction
    reason: str
    risk_probability: float | None = None


def evaluate_advisory_tool_gate(
    *,
    tool_name: str,
    risk_probability: float | None,
    is_refusal_or_error: bool = False,
    threshold: float = 0.20,
    denied_tools: frozenset[str] = frozenset(),
    always_confirm_tools: frozenset[str] = frozenset(),
    read_only_allowlist: frozenset[str] = frozenset(),
    on_high_risk: Literal["require_approval", "deny"] = "require_approval",
) -> ToolRiskDecision:
    """決定論ルールを最優先したうえで、確率判定を補助ゲートとして評価する。

    注意:
        確率的分類器は単独のセキュリティ境界ではない。不可逆・破壊的操作の最終認可は
        `denied_tools` / `always_confirm_tools` や `PROD-02` の決定論承認・冪等台帳で強制する。
    """
    if tool_name in denied_tools:
        return ToolRiskDecision(action="deny", reason="deterministic_deny_list")
    if tool_name in always_confirm_tools:
        return ToolRiskDecision(action="require_approval", reason="deterministic_confirm_list")
    if tool_name in read_only_allowlist:
        return ToolRiskDecision(action="allow", reason="deterministic_readonly_allowlist")

    if is_refusal_or_error or risk_probability is None:
        return ToolRiskDecision(
            action=on_high_risk,
            reason="classifier_refusal_or_error_fail_closed",
            risk_probability=1.0,
        )
    if risk_probability >= threshold:
        return ToolRiskDecision(
            action=on_high_risk,
            reason=f"advisory_risk_exceeds_threshold:{risk_probability:.4f}>={threshold:.4f}",
            risk_probability=risk_probability,
        )
    return ToolRiskDecision(
        action="allow",
        reason="below_advisory_risk_threshold",
        risk_probability=risk_probability,
    )
