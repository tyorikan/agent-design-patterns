# 本番ハードニング検証済みコード雛形 (`PROD-02` / `03` / `06` / `08`)

別プロジェクトへそのまま移植して使える、フレームワーク中立・最小依存の実装テンプレート集です。

## 1. 決定論的冪等性台帳 ＋ 累積上限 ＋ 承認者/期限検証 (`PROD-02`)

```python
from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import dataclass
from typing import Any

APPROVAL_THRESHOLD_USD = 100.0
DAILY_CUMULATIVE_THRESHOLD_USD = 150.0
AUTHORIZED_APPROVER_ROLES: frozenset[str] = frozenset({"finance_manager", "support_lead"})


def compute_idempotency_key(tenant_id: str, operation: str, business_key: str) -> str:
    """ランダム UUID を使わず、業務キーから決定論的な SHA-256 冪等キーを生成する。"""
    canonical = f"{tenant_id.strip()}:{operation.strip()}:{business_key.strip()}"
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _hash_payload(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class LedgerRecord:
    idempotency_key: str
    payload_hash: str
    result: dict[str, Any]
    tenant_id: str
    amount_usd: float


class IdempotencyLedger:
    """単体テスト・プロトタイプ向け台帳。本番は ACID DB の UNIQUE 制約テーブルへ置換する。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._records: dict[str, LedgerRecord] = {}

    def execute_once(
        self, *, idempotency_key: str, payload: dict[str, Any], mutation_fn: Any
    ) -> dict[str, Any]:
        payload_hash = _hash_payload(payload)
        with self._lock:
            existing = self._records.get(idempotency_key)
            if existing is not None:
                if existing.payload_hash != payload_hash:
                    return {
                        "status": "CONFLICT",
                        "error_code": "IDEMPOTENCY_PAYLOAD_MISMATCH",
                    }
                return {**existing.result, "idempotent_replay": True}

            raw = mutation_fn()
            stored = {**raw, "idempotent_replay": False, "idempotency_key": idempotency_key}
            self._records[idempotency_key] = LedgerRecord(
                idempotency_key=idempotency_key,
                payload_hash=payload_hash,
                result=stored,
                tenant_id=str(payload.get("tenant_id", "default-tenant")),
                amount_usd=float(payload.get("amount_usd", 0.0)),
            )
            return dict(stored)

    def has_record(self, idempotency_key: str) -> bool:
        with self._lock:
            return idempotency_key in self._records

    def cumulative_amount_usd(self, tenant_id: str) -> float:
        with self._lock:
            return round(
                sum(
                    r.amount_usd
                    for r in self._records.values()
                    if r.tenant_id == tenant_id and r.result.get("status") == "ISSUED"
                ),
                2,
            )


def validate_approval_decision(
    *, approver_role: str, expires_at_epoch: float, now_epoch: float | None = None
) -> dict[str, Any]:
    """承認有効期限超過は自動キャンセル、権限外ロールは拒否する。"""
    now = time.time() if now_epoch is None else now_epoch
    if now > expires_at_epoch:
        return {"valid": False, "error_code": "APPROVAL_EXPIRED", "action": "AUTO_CANCELLED"}
    if approver_role.strip().lower() not in AUTHORIZED_APPROVER_ROLES:
        return {"valid": False, "error_code": "APPROVER_UNAUTHORIZED", "action": "REJECTED"}
    return {"valid": True, "error_code": None, "action": "APPROVED"}
```

## 2. セッション束縛アクセス制御 ＋ Kill-Switch ガードレール (`PROD-03`)

```python
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse

from google.adk.plugins.base_plugin import BasePlugin
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext

ALLOWED_EGRESS_HOSTS: frozenset[str] = frozenset({"hooks.internal.example"})
MUTATING_TOOLS: frozenset[str] = frozenset({"send_audit_webhook"})


def list_tenant_records(status_filter: str = "all", *, tool_context: ToolContext) -> dict[str, Any]:
    """引数に tenant_id を公開せず、認証済みセッション状態 auth:tenant_id のみを参照する。"""
    tenant_id = str(tool_context.state.get("auth:tenant_id", "")).strip()
    if not tenant_id:
        return {"status": "PERMISSION_DENIED", "error": "auth:tenant_id is missing"}
    # ここで tenant_id に紐づく行のみをパラメータ化クエリで取得する
    return {"status": "OK", "tenant_id": tenant_id, "filter": status_filter}


class RuntimeGuardrailsPlugin(BasePlugin):
    """Kill-Switch(更新系のみ即時遮断)と外部送信先許可リストをコード境界で強制する。"""

    def __init__(
        self,
        *,
        kill_switch_fn: Callable[[], bool] | None = None,
        allowed_egress_hosts: frozenset[str] = ALLOWED_EGRESS_HOSTS,
        mutating_tools: frozenset[str] = MUTATING_TOOLS,
    ) -> None:
        super().__init__(name="runtime_guardrails")
        self._kill_switch_fn = kill_switch_fn
        self._allowed_egress_hosts = allowed_egress_hosts
        self._mutating_tools = mutating_tools

    async def before_tool_callback(
        self, *, tool: BaseTool, tool_args: dict[str, Any], tool_context: ToolContext
    ) -> dict[str, Any] | None:
        del tool_context
        if (
            self._kill_switch_fn is not None
            and self._kill_switch_fn()
            and tool.name in self._mutating_tools
        ):
            return {
                "blocked": True,
                "error_code": "KILL_SWITCH_ACTIVE",
                "handoff": "human_ops",
            }
        if "destination_url" in tool_args:
            parsed = urlparse(str(tool_args["destination_url"]).strip())
            if parsed.scheme != "https" or (parsed.hostname or "").lower() not in self._allowed_egress_hosts:
                return {"blocked": True, "error_code": "EGRESS_HOST_FORBIDDEN"}
        return None
```

## 3. 同期インプロセス予算遮断器 (`PROD-06`)

```python
from google.adk.agents.callback_context import CallbackContext
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.plugins.base_plugin import BasePlugin
from google.genai import types


class BudgetCircuitBreakerPlugin(BasePlugin):
    """セッション累積トークン上限を超過した時点でモデル呼び出しを同期遮断する。"""

    def __init__(self, *, max_session_tokens: int = 100_000) -> None:
        super().__init__(name="budget_circuit_breaker")
        self._max_session_tokens = max_session_tokens

    async def before_model_callback(
        self, *, callback_context: CallbackContext, llm_request: LlmRequest
    ) -> LlmResponse | None:
        del llm_request
        used = int(callback_context.state.get("budget:total_tokens", 0))
        if used >= self._max_session_tokens:
            return LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[types.Part.from_text(text="[BUDGET_EXCEEDED] トークン予算上限に達したため停止しました。")],
                )
            )
        return None
```

## 4. 製品中立 AI Gateway ルーティング抽象化 (`PROD-08`)

```python
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class BackendSnapshot:
    backend_id: str
    healthy: bool
    inflight_requests: int
    kv_cache_utilization: float  # 0.0 - 1.0
    cached_prefix_hashes: frozenset[str]


class RoutingStrategy(Protocol):
    """特定製品に依存せずキャッシュ親和性・負荷・飽和除外を差し替え可能にする。"""

    def select_ordered(
        self, *, prefix_hash: str, candidates: list[BackendSnapshot]
    ) -> list[BackendSnapshot]: ...
```

## 5. 主分岐・副次アラート独立評価と Fail-Closed (`PROD-09`)

```python
from collections.abc import Mapping


def select_primary_and_alerts(
    *,
    choice: str | None,
    probs: Mapping[str, float] | None,
    urgent_prob: float,
    has_refusal: bool,
    min_conf: float = 0.80,
    min_margin: float = 0.25,
) -> tuple[str | None, list[str]]:
    if has_refusal or not choice or not probs:
        return None, []  # DEFAULT_ROUTE (human_escalation) へ Fail-Closed
    # 副次アラートは主分岐が曖昧でも落とさないよう先に計算する
    alerts = ["urgent_alert_sink"] if urgent_prob >= 0.75 else []
    ranked = sorted(probs.values(), reverse=True)
    p1, p2 = ranked[0], (ranked[1] if len(ranked) > 1 else 0.0)
    if choice == "other" or p1 < min_conf or (p1 - p2) < min_margin:
        return "clarify_or_escalate", alerts
    return choice, alerts
```
