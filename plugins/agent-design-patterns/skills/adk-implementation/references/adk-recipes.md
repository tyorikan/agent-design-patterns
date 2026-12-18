# Google ADK Python 2.x 実装コード雛形

ADK 2.17+ でつまずきやすい `Workflow` の並列同期・条件サイクル・横断プラグイン・`ClassifierNode` 動的 Fan-Out の検証済みテンプレート集です。

## 1. 並列 Fan-out (`JoinNode`) ＋ 条件付きサイクル (`@node` ルーター)

```python
from google.adk.agents import LlmAgent
from google.adk.agents.context import Context
from google.adk.events import Event
from google.adk.workflow import JoinNode, Workflow, node
from google.genai import types

MAX_ITERATIONS = 3

draft_agent = LlmAgent(
    name="drafter",
    model="gemini-4-hydrogen",
    instruction="要件に基づいて初稿を作成してください。",
    output_key="draft",
    generate_content_config=types.GenerateContentConfig(
        thinking_config=types.ThinkingConfig(thinking_level=types.ThinkingLevel.LOW),
    ),
)

critic_agent = LlmAgent(
    name="critic",
    model="gemini-4-hydrogen",
    instruction="以下の初稿を検証し、合格なら APPROVED、修正要なら REVISE を含めてください:\n{draft}",
    output_key="critique",
)


@node(name="check_quality_gate")
async def check_quality_gate(ctx: Context) -> Event:
    """LlmAgent は route を返さないため、必ず @node ルーターで反復上限と終了分岐を強制する。"""
    iteration = int(ctx.state.get("loop_iteration", 0)) + 1
    ctx.state["loop_iteration"] = iteration
    critique = str(ctx.state.get("critique", ""))
    route = "done" if ("APPROVED" in critique or iteration >= MAX_ITERATIONS) else "retry"
    return Event(author="check_quality_gate", route=route)


review_workflow = Workflow(
    name="review_and_critique_workflow",
    edges=[
        ("START", draft_agent, critic_agent, check_quality_gate),
        (check_quality_gate, {"retry": draft_agent, "done": "END"}),
    ],
)

# 並列ブランチの直後には必ず JoinNode を配置して重複発火を防ぐ
# parallel_workflow = Workflow(
#     name="parallel_research",
#     edges=[("START", (agent_a, agent_b), JoinNode(name="join_results"), synthesizer)],
# )
```

## 2. `App(plugins=[...])` ＋ `ResumabilityConfig` の登録

```python
from google.adk.apps import App, ResumabilityConfig
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService

app = App(
    name="hardened_agent_app",
    root_agent=review_workflow,
    plugins=[guardrails_plugin, budget_plugin],  # Runner(plugins=...) ではなく App へ登録する
    resumability_config=ResumabilityConfig(is_resumable=True),
)
runner = Runner(app=app, session_service=InMemorySessionService())
```

## 3. ループ系でも欠落しないイベント・トラジェクトリ収集ヘルパー

```python
async def collect_text_and_trajectory(runner: Runner, *, user_id: str, session_id: str, prompt: str) -> tuple[str, list[str]]:
    """Workflow サイクルでは is_final_response() が True にならない場合があるため全イベントを収集する。"""
    chunks: list[str] = []
    trajectory: list[str] = []
    async for event in runner.run_async(
        user_id=user_id,
        session_id=session_id,
        new_message=types.Content(role="user", parts=[types.Part.from_text(text=prompt)]),
    ):
        if event.author:
            trajectory.append(event.author)
        if event.content and event.content.parts:
            for part in event.content.parts:
                if part.text:
                    chunks.append(part.text)
    return "\n".join(chunks), trajectory
```

## 4. `ClassifierNode` の動的 Fan-Out と Fail-Closed (`2.17+`)

```python
from google.adk.labs.classifiers import ClassifierNode, GeminiDecisionsClassifier
from google.adk.workflow import DEFAULT_ROUTE, START, Workflow

# API キー環境変数混入時の Developer API 暗黙フォールバックを防ぐため vertexai=True を明示
classifier = GeminiDecisionsClassifier(
    model="gemini-decision-2",
    vertexai=True,
    project="your-project-id",
    location="global",  # global / us / eu のみ (GOOGLE_CLOUD_LOCATION は無視される)
)

router = ClassifierNode(
    name="triage_router",
    classifier=classifier,
    questions=questions_provider,
    route_fn=route_fn,  # RefusalAnswer 時は None を返し DEFAULT_ROUTE へ
    routes={"billing", "clarify", "urgent_alert_sink"},
    answer_key="decision_answers",
)

# 主応答 (billing / clarify) のみ文字列を返し、urgent_alert_sink は return None にする
workflow = Workflow(
    name="triage_wf",
    edges=[
        (START, router),
        (router, {"billing": billing, "clarify": clarify, "urgent_alert_sink": urgent_sink, DEFAULT_ROUTE: human}),
    ],
)
```
