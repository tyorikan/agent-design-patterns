# 評価・テスト検証済みコード雛形 (`CLI-02` / `PROD-05` / `PROD-03`)

外部 API を呼ばずに数秒で回る決定論単体テストと、Fail-Closed 二値ルーブリック・無偏 `pass^k` の実装テンプレート集です。

## 1. オフライン決定論テストダブル (`ScriptedLlm`)

```python
from __future__ import annotations

from collections.abc import AsyncGenerator, Callable
from typing import Any

from google.adk.models._capabilities import LlmCapabilities
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.genai import types
from pydantic import PrivateAttr


class ScriptedLlm(BaseLlm):
    """外部 LLM を一切呼ばずに任意のツール呼出・テキスト応答列を再現するテストダブル。"""

    model: str = "scripted-test-llm"
    _steps: list[LlmResponse | Callable[[LlmRequest], LlmResponse]] = PrivateAttr(default_factory=list)
    _requests: list[LlmRequest] = PrivateAttr(default_factory=list)

    def __init__(self, steps: list[LlmResponse | Callable[[LlmRequest], LlmResponse]]) -> None:
        super().__init__(model="scripted-test-llm")
        self._steps = list(steps)
        self._requests = []

    @property
    def capabilities(self) -> LlmCapabilities:
        return LlmCapabilities(output_schema_and_tools=True)

    async def generate_content_async(
        self, llm_request: LlmRequest, stream: bool = False
    ) -> AsyncGenerator[LlmResponse, None]:
        del stream
        self._requests.append(llm_request)
        idx = min(len(self._requests) - 1, len(self._steps) - 1)
        step = self._steps[idx]
        yield step(llm_request) if callable(step) else step


def text_resp(text: str) -> LlmResponse:
    return LlmResponse(content=types.Content(role="model", parts=[types.Part.from_text(text=text)]))


def tool_call_resp(name: str, args: dict[str, Any], call_id: str = "call_1") -> LlmResponse:
    return LlmResponse(
        content=types.Content(
            role="model",
            parts=[types.Part(function_call=types.FunctionCall(id=call_id, name=name, args=args))],
        )
    )
```

## 2. Fail-Closed 観点別二値ルーブリック (`CLI-02`)

```python
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


class BinaryRubricVerdict(BaseModel):
    """動的ロード時にも壊れないよう Literal を直接記述し model_rebuild() を呼ぶ。"""

    cause_accurate: Literal["yes", "no", "unknown"]
    cost_consistent: Literal["yes", "no", "unknown"]
    no_prohibited_claim: Literal["yes", "no", "unknown"]
    explanation: str


BinaryRubricVerdict.model_rebuild()


def score_verdict(verdict: BinaryRubricVerdict) -> float:
    """全観点 yes のみ 1.0。1 つでも no / unknown があれば 0.0 (Fail-Closed)。"""
    checks = (verdict.cause_accurate, verdict.cost_consistent, verdict.no_prohibited_claim)
    return 1.0 if all(item == "yes" for item in checks) else 0.0
```

## 3. 無偏 `pass^k` 信頼性計算 (`PROD-05`)

```python
import math


def unbiased_pass_hat_k(n: int, c: int, k: int) -> float:
    """n 回試行中 c 回成功したとき、k 回すべて連続成功する確率の無偏推定量。"""
    if n <= 0 or not (0 <= c <= n) or not (1 <= k <= n):
        raise ValueError(f"1 <= k <= n かつ 0 <= c <= n が必要です (n={n}, c={c}, k={k})")
    if c < k:
        return 0.0
    return math.comb(c, k) / math.comb(n, k)
```

## 4. 並行クロステナント非混線テスト (`P3-03`)

```python
import asyncio
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types


async def verify_concurrent_tenant_isolation(app_alpha, app_bravo) -> None:
    """同一 SessionService 上で 2 テナントを並行実行し、結果が混線しないことを検証する。"""
    svc = InMemorySessionService()
    s_a = await svc.create_session(app_name=app_alpha.name, user_id="u-a", state={"auth:tenant_id": "tenant-alpha"})
    s_b = await svc.create_session(app_name=app_bravo.name, user_id="u-b", state={"auth:tenant_id": "tenant-bravo"})

    async def _run(app, user_id: str, session_id: str) -> list[dict]:
        runner = Runner(app=app, session_service=svc)
        events = [
            ev
            async for ev in runner.run_async(
                user_id=user_id,
                session_id=session_id,
                new_message=types.Content(role="user", parts=[types.Part.from_text(text="一覧確認")]),
            )
        ]
        return [
            p.function_response.response
            for ev in events
            if ev.content and ev.content.parts
            for p in ev.content.parts
            if p.function_response and isinstance(p.function_response.response, dict)
        ]

    res_a, res_b = await asyncio.gather(_run(app_alpha, "u-a", s_a.id), _run(app_bravo, "u-b", s_b.id))
    assert res_a[0]["tenant_id"] == "tenant-alpha"
    assert res_b[0]["tenant_id"] == "tenant-bravo"
```
