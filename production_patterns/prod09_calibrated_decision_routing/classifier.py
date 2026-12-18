"""PROD-09: 校正済み多軸判定と信頼度ゲート分岐 — ADK `BaseClassifier` 境界・監査 Decorator・隔離ツールゲート。

設計の核心:
    1. `ClassifierNode` は `LlmAgent` ではなく `BaseNode` のため、`BasePlugin` の
       `before_model_callback` / `after_model_callback` を経由しない。また Preview 環境では
       `response.model_version` が `None` で返り、組み込みリトライも持たない。
       そのため任意の `BaseClassifier` を包む `AuditedRetryingClassifier` (Decorator) で
       本文非記録の監査ログと一時障害のみの指数バックオフ再試行を強制する。
    2. `GeminiDecisionsClassifier` は `vertexai` を省略し API キー環境変数が存在すると
       Gemini Developer API へ暗黙フォールバックするため、ファクトリで `vertexai=True` と
       許可ロケーション(`global` / `us` / `eu`)を明示検証する。
    3. ツール実行前ゲートは未信頼の会話履歴・過去ツール出力を一切混ぜず、パース済みの
       `tool_call` のみを分類器へ渡す(間接プロンプトインジェクションの注入面を最小化)。
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

import httpx
from google.adk.labs.classifiers import (
    BaseClassifier,
    Binary,
    BinaryAnswer,
    ClassifierInput,
    ClassifierResponse,
    GeminiDecisionsClassifier,
    Question,
    RefusalAnswer,
)
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext
from pydantic import ConfigDict, Field, SerializeAsAny

from production_patterns.prod09_calibrated_decision_routing.policy import (
    evaluate_advisory_tool_gate,
    validate_question_keys,
)
from shared.config import Settings, get_settings

logger = logging.getLogger(__name__)

VALID_DECISION_LOCATIONS = frozenset({"global", "us", "eu"})
_TRANSIENT_HTTP_RE = re.compile(r"failed with (429|500|502|503|504)\b")
SleepFn = Callable[[float], Awaitable[None]]
AuditOutcome = Literal["ok", "refusal", "error"]
ToolGateCallback = Callable[[BaseTool, dict[str, Any], ToolContext], Awaitable[dict[str, Any] | None]]


@dataclass(frozen=True)
class ClassifierAuditRecord:
    """本文や個人情報を一切含まない分類器呼び出し監査レコード。"""

    timestamp_utc: str
    configured_model: str
    reported_model_version: str | None
    endpoint_location: str
    question_keys: tuple[str, ...]
    latency_ms: float
    attempts: int
    outcome: AuditOutcome
    error_type: str | None = None


def _is_transient_classifier_error(exc: Exception) -> bool:
    """再試行すべき一時障害(ネットワーク/タイムアウト/HTTP 429・5xx)かを判定する。"""
    if isinstance(exc, (httpx.TransportError, TimeoutError)):
        return True
    if isinstance(exc, RuntimeError) and _TRANSIENT_HTTP_RE.search(str(exc)):
        return True
    return False


class AuditedRetryingClassifier(BaseClassifier):
    """任意の `BaseClassifier` に本文非記録の監査ログと一時障害リトライを付与する Decorator。"""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    model: str = "gemini-decision-2"
    inner: SerializeAsAny[BaseClassifier]
    endpoint_location: str = "global"
    max_attempts: int = Field(default=3, ge=1, le=10)
    initial_delay_seconds: float = Field(default=0.2, ge=0.0)
    backoff_factor: float = Field(default=2.0, ge=1.0)
    audit_log: list[ClassifierAuditRecord] = Field(default_factory=list, exclude=True)
    sleep_fn: SleepFn = Field(default=asyncio.sleep, exclude=True)

    async def classify(
        self,
        *,
        input: ClassifierInput,
        questions: Mapping[str, Question],
    ) -> ClassifierResponse:
        # 送信前に質問キー規約と上限(1〜1,000)を検証し、不正リクエストを即失敗させる
        validated_keys = tuple(validate_question_keys(questions.keys()))
        started = time.perf_counter()
        delay = self.initial_delay_seconds
        last_error: Exception | None = None

        for attempt in range(1, self.max_attempts + 1):
            try:
                response = await self.inner.classify(input=input, questions=questions)
            except (httpx.HTTPError, TimeoutError, RuntimeError, ValueError) as exc:
                last_error = exc
                if attempt < self.max_attempts and _is_transient_classifier_error(exc):
                    if delay > 0.0:
                        await self.sleep_fn(delay)
                    delay *= self.backoff_factor
                    continue
                elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
                self.audit_log.append(
                    ClassifierAuditRecord(
                        timestamp_utc=datetime.now(UTC).isoformat(),
                        configured_model=self.model,
                        reported_model_version=None,
                        endpoint_location=self.endpoint_location,
                        question_keys=validated_keys,
                        latency_ms=elapsed_ms,
                        attempts=attempt,
                        outcome="error",
                        error_type=type(exc).__name__,
                    )
                )
                raise

            elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
            has_refusal = any(isinstance(ans, RefusalAnswer) for ans in response.answers.values())
            outcome: AuditOutcome = "refusal" if has_refusal else "ok"
            self.audit_log.append(
                ClassifierAuditRecord(
                    timestamp_utc=datetime.now(UTC).isoformat(),
                    configured_model=self.model,
                    reported_model_version=response.model_version,
                    endpoint_location=self.endpoint_location,
                    question_keys=validated_keys,
                    latency_ms=elapsed_ms,
                    attempts=attempt,
                    outcome=outcome,
                )
            )
            return response

        assert last_error is not None  # pragma: no cover - max_attempts >= 1 のため到達しない
        raise last_error


def build_default_classifier(
    settings: Settings | None = None,
    *,
    location: str | None = None,
    model: str | None = None,
    timeout_seconds: float = 15.0,
    max_attempts: int = 3,
    audit_log: list[ClassifierAuditRecord] | None = None,
) -> AuditedRetryingClassifier:
    """設定から `GeminiDecisionsClassifier` を安全に構築し、監査・リトライ Decorator で包む。

    ポイント:
        - `google_genai_use_enterprise=True` の場合、`GEMINI_API_KEY` が環境変数に残っていても
          Developer API へ暗黙フォールバックしないよう `vertexai=True` を必ず明示する。
        - 単一リージョン(`asia-northeast1` 等)は Decisions API 非対応のため、構築時に拒否する。
        - ネットワーク接続と ADC 読み込みは初回の `classify()` 呼び出しまで遅延される。
    """
    cfg = settings or get_settings()
    resolved_model = (model or cfg.decision_model).strip()
    resolved_location = (location or cfg.decision_location).strip().lower()

    if cfg.google_genai_use_enterprise:
        if resolved_location not in VALID_DECISION_LOCATIONS:
            raise ValueError(
                f"Gemini platform の Decisions API は {sorted(VALID_DECISION_LOCATIONS)} のみ"
                f"対応しています: {resolved_location!r}"
            )
        inner = GeminiDecisionsClassifier(
            model=resolved_model,
            vertexai=True,
            project=cfg.google_cloud_project,
            location=resolved_location,
            timeout=timeout_seconds,
        )
    else:
        inner = GeminiDecisionsClassifier(
            model=resolved_model,
            vertexai=False,
            api_key=cfg.gemini_api_key,
            timeout=timeout_seconds,
        )
        resolved_location = "developer-api"

    return AuditedRetryingClassifier(
        model=resolved_model,
        inner=inner,
        endpoint_location=resolved_location,
        max_attempts=max_attempts,
        audit_log=audit_log if audit_log is not None else [],
    )


def build_isolated_tool_gate_callback(
    *,
    classifier: BaseClassifier,
    instructions: str = (
        "このツール呼び出しは外部状態の変更、金銭移動、権限変更、またはデータ削除など"
        "高リスクな操作を含みますか？"
    ),
    criteria: str = "返金実行、DB 削除、外部メール・Webhook 送信、権限付与/剥奪など不可逆または外部副作用あり",
    threshold: float = 0.20,
    denied_tools: frozenset[str] = frozenset(),
    always_confirm_tools: frozenset[str] = frozenset(),
    read_only_allowlist: frozenset[str] = frozenset(),
    on_high_risk: Literal["require_approval", "deny"] = "require_approval",
) -> ToolGateCallback:
    """会話履歴から隔離した `tool_call` のみを評価する `before_tool_callback` を返す。

    評価順:
        1. 決定論拒否リスト(`denied_tools`) — 人間承認済みでも絶対に実行させない。
        2. ユーザー承認応答の再利用(`tool_context.tool_confirmation`) — 承認済み呼び出しの再分類を防ぐ。
        3. 決定論強制確認(`always_confirm_tools`)・読取専用許可(`read_only_allowlist`)。
        4. `{"tool_call": {"name", "description", "args"}}` のみを分類器へ送信し、保守的閾値で判定。
           拒否応答・通信エラー時は Fail-Closed で承認要求または拒否へ倒す。
    """
    question = Binary(instructions=instructions, criteria=criteria)

    async def tool_gate(
        tool: BaseTool,
        args: dict[str, Any],
        tool_context: ToolContext,
    ) -> dict[str, Any] | None:
        if tool.name in denied_tools:
            return {
                "error": f"ツール '{tool.name}' は決定論ポリシーにより実行禁止です。",
                "reason": "deterministic_deny_list",
            }

        confirmation = tool_context.tool_confirmation
        if confirmation is not None:
            if confirmation.confirmed:
                return None
            return {
                "error": f"ツール '{tool.name}' の実行はユーザーにより却下されました。",
                "reason": "user_rejected",
            }

        if tool.name in always_confirm_tools:
            decision = evaluate_advisory_tool_gate(
                tool_name=tool.name,
                risk_probability=None,
                always_confirm_tools=always_confirm_tools,
                on_high_risk=on_high_risk,
            )
        elif tool.name in read_only_allowlist:
            return None
        else:
            # 未信頼の会話履歴や過去ツール出力を一切含めない隔離ペイロード
            isolated_payload: dict[str, Any] = {
                "tool_call": {
                    "name": tool.name,
                    "description": tool.description,
                    "args": dict(args),
                }
            }
            risk_prob: float | None = None
            is_refusal_or_error = False
            try:
                response = await classifier.classify(
                    input=isolated_payload,
                    questions={"requires_approval": question},
                )
                answer = response.answers.get("requires_approval")
                if isinstance(answer, BinaryAnswer):
                    risk_prob = answer.probability
                else:
                    is_refusal_or_error = True
            except (httpx.HTTPError, TimeoutError, RuntimeError, ValueError, KeyError) as exc:
                logger.warning(
                    "ツールゲート分類に失敗したため Fail-Closed とします: tool=%s error=%s",
                    tool.name,
                    type(exc).__name__,
                )
                is_refusal_or_error = True

            decision = evaluate_advisory_tool_gate(
                tool_name=tool.name,
                risk_probability=risk_prob,
                is_refusal_or_error=is_refusal_or_error,
                threshold=threshold,
                on_high_risk=on_high_risk,
            )

        if decision.action == "allow":
            return None

        if decision.action == "require_approval":
            prob_pct = (
                f"{decision.risk_probability:.0%}"
                if decision.risk_probability is not None
                else "決定論ルール"
            )
            tool_context.request_confirmation(
                hint=f"ツール '{tool.name}' の実行には承認が必要です(判定: {decision.reason}, リスク: {prob_pct})。",
            )
            tool_context.actions.skip_summarization = True
            return {
                "error": "このツール呼び出しには人間の承認が必要です。承認または却下してください。",
                "reason": decision.reason,
                "risk_probability": decision.risk_probability,
            }

        return {
            "error": f"ツール '{tool.name}' は高リスク判定により遮断されました。",
            "reason": decision.reason,
            "risk_probability": decision.risk_probability,
        }

    return tool_gate
