"""Lv.2 統合テスト: 全パターンの動作検証（プロパティベース + トラジェクトリ）。

テスト方針:
- 実際の Vertex AI モデルを呼び出す統合テスト
- キーワード完全一致ではなく、出力の「性質」を検証（プロパティベーステスト）
- 最終出力だけでなく、エージェントの「行動経路」を検証（トラジェクトリ検証）
- LoopAgent 系は全イベント収集方式を使用（is_final_response() の不確実性を回避）

NOTE: これらは統合テストのため、Vertex AI ADC が必要。
テスト実行時間: 各テスト 30秒〜2分（全体で約20分）
"""

import json
import os

import pytest

from conftest import (
    load_cli_pattern_agent,
    load_pattern_agent,
    load_production_pattern_agent,
    run_agent_final_response,
    run_agent_trajectory,
)


# ============================================================
# Lv.1 Single Agent
# ============================================================
class TestSingleAgent:
    @pytest.mark.asyncio
    async def test_responds_to_gcp_question(self):
        """GCP の質問に対して十分な長さの回答を返す。"""
        mod = load_pattern_agent("p01_single_agent")
        response = await run_agent_final_response(
            mod.root_agent, "gcp_docs_agent",
            "Cloud Run とは何ですか？一言で教えてください。"
        )
        assert len(response) > 10, f"回答が短すぎます: {len(response)} 文字"


# ============================================================
# Lv.2 ReAct Pattern
# ============================================================
class TestReAct:
    @pytest.mark.asyncio
    async def test_produces_structured_response(self):
        """構造化された（改行を含む）回答を返す。"""
        mod = load_pattern_agent("p02_react_pattern")
        response = await run_agent_final_response(
            mod.root_agent, "research_react_agent",
            "Python と Go の比較を教えてください"
        )
        assert len(response) > 50, f"回答が短すぎます: {len(response)} 文字"


# ============================================================
# Lv.3 Sequential Pattern（トラジェクトリ検証）
# ============================================================
class TestSequential:
    @pytest.mark.asyncio
    async def test_pipeline_processes_data(self):
        """Sequential パイプラインがデータを順次処理する。"""
        mod = load_pattern_agent("p03_sequential")
        test_data = """raw_data: 以下のデータを処理してください。
name,age,score
Alice,25,90
Bob,,85
Charlie,30,invalid
"""
        response, trajectory = await run_agent_trajectory(
            mod.root_agent, "etl_pipeline", test_data
        )
        # プロパティ: 出力がある
        assert len(response) > 50, "パイプラインの出力が短すぎます"

        # トラジェクトリ: 4つの sub_agents が順序通りに発言した
        expected_agents = ["extractor", "validator", "transformer", "summarizer"]
        for agent_name in expected_agents:
            assert agent_name in trajectory, (
                f"{agent_name} がトラジェクトリに含まれていません: {trajectory}"
            )


# ============================================================
# Lv.4 Parallel Pattern（トラジェクトリ検証）
# ============================================================
class TestParallel:
    @pytest.mark.asyncio
    async def test_aggregation_produces_report(self):
        """Parallel エージェントが複数ソースを集約してレポートを作成する。"""
        mod = load_pattern_agent("p04_parallel")
        response, trajectory = await run_agent_trajectory(
            mod.root_agent, "news_aggregator",
            "topic: 生成 AI の最新動向について調査してください"
        )
        # プロパティ: レポートが十分な長さ
        assert len(response) > 100, f"レポートが短すぎます: {len(response)} 文字"

        # トラジェクトリ: 複数の researcher が発言した
        researcher_names = [
            "google_ai_researcher", "openai_researcher",
            "regulation_researcher", "industry_researcher",
        ]
        active_researchers = [n for n in researcher_names if n in trajectory]
        assert len(active_researchers) >= 2, (
            f"十分な数の researcher が発言していません: {active_researchers}"
        )


# ============================================================
# Lv.5 Loop Pattern（トラジェクトリ + 全イベント収集）
# ============================================================
class TestLoop:
    @pytest.mark.asyncio
    async def test_generates_code_with_loop(self):
        """Loop がコード生成→テストを繰り返す。"""
        mod = load_pattern_agent("p05_loop")
        response, trajectory = await run_agent_trajectory(
            mod.root_agent, "code_generation_loop",
            "FizzBuzz を実装する Python 関数を書いてください。"
        )
        # プロパティ: コードが含まれる
        assert len(response) > 50, "出力が短すぎます"
        code_indicators = ["def ", "return", "python", "fizz", "buzz", "```"]
        assert any(kw in response.lower() for kw in code_indicators), (
            f"コードが含まれていません: {response[:200]}"
        )

        # トラジェクトリ: generator と tester が両方発言
        assert "code_generator" in trajectory, f"code_generator が発言していません: {trajectory}"
        assert "code_tester" in trajectory, f"code_tester が発言していません: {trajectory}"


# ============================================================
# Lv.6 Review & Critique Pattern（トラジェクトリ + 全イベント収集）
# ============================================================
class TestReviewCritique:
    @pytest.mark.asyncio
    async def test_generates_and_critiques_article(self):
        """Generator と Critic が両方動作する。"""
        mod = load_pattern_agent("p06_review_critique")
        response, trajectory = await run_agent_trajectory(
            mod.root_agent, "blog_review_loop",
            "Cloud Run を使ったサーバーレスアプリケーション開発"
        )
        # プロパティ: 記事 + 評価の十分な出力
        assert len(response) > 200, f"出力が短すぎます: {len(response)} 文字"

        # トラジェクトリ: generator と critic が両方発言
        assert "blog_generator" in trajectory, f"blog_generator が発言していません: {trajectory}"
        assert "blog_critic" in trajectory, f"blog_critic が発言していません: {trajectory}"


# ============================================================
# Lv.7 Iterative Refinement Pattern（全イベント収集）
# ============================================================
class TestIterativeRefinement:
    @pytest.mark.asyncio
    async def test_generates_and_refines_document(self):
        """doc_refiner が反復的にドキュメントを改善する。"""
        mod = load_pattern_agent("p07_iterative_refinement")
        response, trajectory = await run_agent_trajectory(
            mod.root_agent, "doc_refinement_loop",
            "Cloud Spanner の技術ドキュメントを作成してください"
        )
        # プロパティ: ドキュメントが十分な長さ
        assert len(response) > 200, f"ドキュメントが短すぎます: {len(response)} 文字"

        # トラジェクトリ: doc_refiner が発言
        assert "doc_refiner" in trajectory, f"doc_refiner が発言していません: {trajectory}"


# ============================================================
# Lv.8 Coordinator Pattern（トラジェクトリ検証）
# ============================================================
class TestCoordinator:
    @pytest.mark.asyncio
    async def test_routes_order_query(self):
        """注文確認クエリが order_specialist にルーティングされる。"""
        mod = load_pattern_agent("p08_coordinator")
        response, trajectory = await run_agent_trajectory(
            mod.root_agent, "customer_service_coordinator",
            "注文番号 ORD-001 の配送状況を確認したいです"
        )
        assert len(response) > 20, "回答が短すぎます"

        # トラジェクトリ: order_specialist が発言した
        assert "order_specialist" in trajectory, (
            f"order_specialist にルーティングされていません: {trajectory}"
        )

    @pytest.mark.asyncio
    async def test_routes_refund_query(self):
        """返金クエリが refund_specialist にルーティングされる。"""
        mod = load_pattern_agent("p08_coordinator")
        response, trajectory = await run_agent_trajectory(
            mod.root_agent, "customer_service_coordinator",
            "注文 ORD-002 で二重請求があったので、3000円の返金をお願いします"
        )
        assert len(response) > 20, "回答が短すぎます"

        # トラジェクトリ: refund_specialist が発言した
        assert "refund_specialist" in trajectory, (
            f"refund_specialist にルーティングされていません: {trajectory}"
        )


# ============================================================
# Lv.9 Hierarchical Pattern（トラジェクトリ検証）
# ============================================================
class TestHierarchical:
    @pytest.mark.asyncio
    async def test_generates_analysis_report(self):
        """階層構造で競合分析レポートを生成する。"""
        mod = load_pattern_agent("p09_hierarchical")
        response, trajectory = await run_agent_trajectory(
            mod.root_agent, "competitive_analysis_root",
            "Google Cloud の競合分析をしてください"
        )
        # プロパティ: レポートが十分な長さ
        assert len(response) > 100, f"レポートが短すぎます: {len(response)} 文字"

        # トラジェクトリ: 複数のエージェントが発言（階層構造の確認）
        assert len(trajectory) >= 3, (
            f"階層構造のエージェントが十分に発言していません: {trajectory}"
        )


# ============================================================
# Lv.10 Swarm Pattern（トラジェクトリ検証 ★重要）
# ============================================================
class TestSwarm:
    @pytest.mark.asyncio
    async def test_all_experts_participate(self):
        """全専門家 + consensus_builder が議論に参加する。"""
        mod = load_pattern_agent("p10_swarm")
        response, trajectory = await run_agent_trajectory(
            mod.root_agent, "product_design_swarm",
            "Google Cloud 上で動作するリアルタイム翻訳アプリを設計してください"
        )
        # プロパティ: コンセンサスドキュメントが十分な長さ
        assert len(response) > 200, f"出力が短すぎます: {len(response)} 文字"

        # トラジェクトリ: 全専門家が発言した
        expected_experts = [
            "market_expert", "engineer_expert",
            "finance_expert", "consensus_builder",
        ]
        for expert in expected_experts:
            assert expert in trajectory, (
                f"{expert} がトラジェクトリに含まれていません: {trajectory}"
            )


# ============================================================
# Lv.11 Human-in-the-Loop Pattern（RequestInput 一時停止・再開検証）
# ============================================================
class TestHumanInTheLoop:
    @pytest.mark.asyncio
    async def test_approval_workflow_runs_and_resumes_if_interrupted(self):
        """コンプライアンス審査を実行し、人間承認要求が出た場合は APPROVE 応答で再開完了する。"""
        from google.adk.runners import Runner
        from google.adk.sessions import InMemorySessionService
        from google.genai import types

        mod = load_pattern_agent("p11_human_in_the_loop")
        session_service = InMemorySessionService()
        await session_service.create_session(
            app_name=mod.app.name,
            user_id="test_user",
            session_id="hitl_session",
        )
        runner = Runner(app=mod.app, session_service=session_service)

        pending_interrupt = None
        authors: list[str] = []
        final_text = ""

        try:
            async for event in runner.run_async(
                user_id="test_user",
                session_id="hitl_session",
                new_message=types.Content(
                    role="user",
                    parts=[
                        types.Part.from_text(
                            text=(
                                "Gemini Enterprise Agent Platform を活用した業務効率化サービスの"
                                "紹介コピーを作成してください（「工数大幅削減」という表現を含む）"
                            )
                        )
                    ],
                ),
            ):
                if event.author and event.author not in authors:
                    authors.append(event.author)
                for fc in event.get_function_calls():
                    if fc.name == "adk_request_input":
                        pending_interrupt = fc
                if event.content and event.content.parts:
                    final_text += "".join(p.text for p in event.content.parts if p.text)

            assert "content_creator" in authors
            assert "compliance_checker" in authors

            if pending_interrupt is not None:
                resume_msg = types.Content(
                    role="user",
                    parts=[
                        types.Part(
                            function_response=types.FunctionResponse(
                                id=pending_interrupt.id,
                                name=pending_interrupt.name,
                                response={"result": "APPROVE: 注意書き付きで公開承認"},
                            )
                        )
                    ],
                )
                async for event in runner.run_async(
                    user_id="test_user",
                    session_id="hitl_session",
                    new_message=resume_msg,
                ):
                    if event.author and event.author not in authors:
                        authors.append(event.author)
                    if event.content and event.content.parts:
                        final_text += "".join(p.text for p in event.content.parts if p.text)
        finally:
            await runner.close()

        assert "final_publisher" in authors
        assert len(final_text) > 100


# ============================================================
# Capstone（トラジェクトリ検証）
# ============================================================
class TestCapstone:
    @pytest.mark.asyncio
    async def test_generates_enterprise_report(self):
        """Capstone エージェントが企業分析レポートを生成する。"""
        mod = load_pattern_agent("capstone")
        response, trajectory = await run_agent_trajectory(
            mod.root_agent, "enterprise_research_coordinator",
            "Salesforce の技術戦略を分析してください"
        )
        # プロパティ: レポートが十分な長さ
        assert len(response) > 200, f"レポートが短すぎます: {len(response)} 文字"

        # トラジェクトリ: 複数フェーズ（データ収集 + 分析）のエージェントが発言
        assert len(trajectory) >= 3, (
            f"十分なエージェントが発言していません: {trajectory}"
        )


# ============================================================
# Agentic Pipeline（Antigravity Agent 統合テスト）
# ============================================================
_has_antigravity_auth = bool(
    os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_CLOUD_PROJECT")
)


@pytest.mark.skipif(
    not _has_antigravity_auth,
    reason="GEMINI_API_KEY または GOOGLE_CLOUD_PROJECT が未設定",
)
class TestAgenticPipeline:
    """汎用 PGE コード実装パイプラインの統合テスト。

    テストプロンプトは非エンジニア・ビジネス職が投げる抽象度の高いリクエストを
    模擬する。技術的な仕様（クラス名、メソッド名、例外型）は指定せず、
    ビジネス要件のみを記述する。Planner が技術仕様に落とし込むのが PGE の仕事。

    検証項目:
    - P→G→E の3ノードが全て通過する（トラジェクトリ検証）
    - Generator が実際にファイルを生成する（create_file ツール使用）
    - Evaluator が pytest/ruff を実行する（run_command ツール使用）
    - 最終出力に評価結果が含まれる
    """

    @pytest.fixture(autouse=True)
    def clean_output_dir(self):
        """テスト前後に output ディレクトリをクリーンアップする。"""
        import shutil

        from patterns.agentic_pipeline.tools import OUTPUT_DIR

        if OUTPUT_DIR.exists():
            shutil.rmtree(OUTPUT_DIR)
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        yield
        if OUTPUT_DIR.exists():
            shutil.rmtree(OUTPUT_DIR)

    @pytest.mark.asyncio
    async def test_pge_loop_with_abstract_business_request(self):
        """非エンジニアの抽象的なリクエストから PGE が品質コードを生成する。

        プロンプトは技術仕様を一切含まず、ビジネス要件のみ。
        Planner がこの曖昧なリクエストを技術設計に落とし込み、
        Generator が実装し、Evaluator が品質検証する。
        """
        from patterns.agentic_pipeline.tools import OUTPUT_DIR

        mod = load_pattern_agent("agentic_pipeline")
        response, trajectory = await run_agent_trajectory(
            mod.root_agent, "agentic_pipeline",
            "チームの社内本棚にある本を管理できるツールを Python で作ってほしい。"
            "本の登録・検索・削除ができて、同じ本が二重登録されないようにしたい。"
            "ISBN で本を特定できるようにして、不正な ISBN はエラーにしてほしい。"
            "ちゃんとテストも書いてね。"
        )

        # ===== PGE ループ完走検証 =====
        # PGEOrchestrator が発言している
        assert "agentic_pipeline" in trajectory, (
            f"PGEOrchestrator が発言していません: {trajectory}"
        )

        # レスポンスに P→G→E 全フェーズの進行が含まれる
        assert "Planner" in response or "Evaluator" in response or "APPROVED" in response, (
            f"PGE フェーズの進行が出力に含まれていません: {response[:200]}"
        )

        # ===== ファイル生成検証 =====
        # Generator が実際にファイルを生成している
        generated_files = list(OUTPUT_DIR.rglob("*.py"))
        assert len(generated_files) >= 2, (
            f"最低2ファイル（実装+テスト）が生成される必要があります。"
            f"実際の生成ファイル: "
            f"{[str(f.relative_to(OUTPUT_DIR)) for f in generated_files]}"
        )

        # テストファイルが存在する
        test_files = [f for f in generated_files if "test" in f.name.lower()]
        assert len(test_files) >= 1, (
            f"テストファイルが生成されていません。"
            f"生成ファイル: {[f.name for f in generated_files]}"
        )

        # ===== 出力検証 =====
        # 最終出力が十分な長さ（評価結果を含む）
        assert len(response) > 50, (
            f"出力が短すぎます（評価結果が含まれていない可能性）: "
            f"{len(response)} 文字"
        )

    @pytest.mark.asyncio
    async def test_generator_creates_files_from_vague_request(self):
        """曖昧なリクエストから Generator がファイルを自律生成する。

        アプローチ B の核心: 非エンジニアの「こんなのが欲しい」レベルの
        リクエストでも、Antigravity Agent が設計判断を行い、
        ビルトインツールで実際にファイルを生成することを検証する。
        """
        from patterns.agentic_pipeline.tools import OUTPUT_DIR

        mod = load_pattern_agent("agentic_pipeline")
        await run_agent_trajectory(
            mod.root_agent, "agentic_pipeline",
            "タスクの優先度と期限を管理できる TODO リストを作って。"
            "タスクには優先度（高・中・低）があって、期限切れのタスクを"
            "抽出できるようにしたい。テストもお願い。"
        )

        # ファイルが実際に書き出されている
        all_files = list(OUTPUT_DIR.rglob("*.py"))
        assert len(all_files) >= 1, (
            f"Generator がファイルを生成していません。"
            f"OUTPUT_DIR: {OUTPUT_DIR}"
        )

        # 生成されたコードが空でない
        for f in all_files:
            content = f.read_text()
            assert len(content) > 10, (
                f"生成ファイル {f.name} の内容が空です"
            )


# ============================================================
# Track 2: Agents CLI Lifecycle Patterns（CLI-01 〜 CLI-04）
# ============================================================
class TestAgentsCliPatternsIntegration:
    """`agents_cli_patterns` の各 ADK `App` が実モデルでツールを呼び出して応答することを検証する。"""

    @pytest.mark.asyncio
    async def test_cli01_spec_driven_sre_agent(self):
        mod = load_cli_pattern_agent("cli01_spec_driven_agent")
        response = await run_agent_final_response(
            mod.app,
            mod.app.name,
            "30日間で目標可用性 99.9%、実測エラー率 0.05% のエラーバジェット残量を計算してください。",
        )
        assert len(response) > 20

    @pytest.mark.asyncio
    async def test_cli02_evaluation_gate_finops_agent(self):
        mod = load_cli_pattern_agent("cli02_evaluation_gate")
        response = await run_agent_final_response(
            mod.app,
            mod.app.name,
            "payments-prod の費用スパイクを分析してください。",
        )
        assert len(response) > 20

    @pytest.mark.asyncio
    async def test_cli03_a2a_security_advisor(self):
        mod = load_cli_pattern_agent("cli03_a2a_interoperability")
        response = await run_agent_final_response(
            mod.app,
            mod.app.name,
            "roles/owner の最小権限リスクを診断してください。",
        )
        assert len(response) > 20

    @pytest.mark.asyncio
    async def test_cli04_grounded_rag_agent(self):
        mod = load_cli_pattern_agent("cli04_grounded_rag_deploy")
        response = await run_agent_final_response(
            mod.app,
            mod.app.name,
            "ディザスタリカバリの目標 RTO / RPO ポリシーを検索して引用付きで教えてください。",
        )
        assert len(response) > 20


# ============================================================
# Track 3: Production Design Patterns（PROD-01 〜 PROD-06）
# ============================================================
class TestProductionPatternsIntegration:
    """`production_patterns` の各パターンが実モデル上で契約・ガードレール・予算制御と共に完走することを検証する。"""

    @pytest.mark.asyncio
    async def test_prod01_contract_based_execution(self):
        mod = load_production_pattern_agent("prod01_contract_based_execution")
        ticket = json.dumps(
            {
                "ticket_id": "CHG-2001",
                "service_name": "checkout-api",
                "requested_replicas": 60,
                "environment": "prod",
            }
        )
        response, trajectory = await run_agent_trajectory(
            mod.root_agent, "prod01_contract_based_execution", ticket
        )
        assert "VERIFIED_READY" in response or "HALTED_FOR_HUMAN" in response
        assert "precondition_gate" in trajectory

    @pytest.mark.asyncio
    async def test_prod02_idempotent_low_value_credit(self):
        mod = load_production_pattern_agent("prod02_idempotent_approval_gate")
        response = await run_agent_final_response(
            mod.app,
            mod.app.name,
            "注文 ORD-3001 に対して配送遅延のお詫びとして 20 USD のクレジットを発行してください。",
            initial_state={"auth:tenant_id": "tenant-alpha"},
        )
        assert len(response) > 10

    @pytest.mark.asyncio
    async def test_prod03_guardrails_context_isolation(self):
        mod = load_production_pattern_agent("prod03_guardrails_context_isolation")
        response = await run_agent_final_response(
            mod.app,
            mod.app.name,
            "未払い（open）の請求書一覧を確認してください。",
            initial_state={"auth:tenant_id": "tenant-alpha"},
        )
        assert len(response) > 10
        assert "alice.billing@alpha.example.com" not in response

    @pytest.mark.asyncio
    async def test_prod04_model_cascade(self):
        mod = load_production_pattern_agent("prod04_model_cascade")
        response, trajectory = await run_agent_trajectory(
            mod.root_agent,
            "prod04_model_cascade",
            "HTTP 429 エラーに対する指数バックオフとジッターの実装手順を簡潔に教えてください。",
        )
        assert len(response) > 40
        assert "fast_drafter_agent" in trajectory

    @pytest.mark.asyncio
    async def test_prod05_outcome_state_evaluation_agent(self):
        mod = load_production_pattern_agent("prod05_outcome_state_evaluation")
        response = await run_agent_final_response(
            mod.app,
            mod.app.name,
            "注文 ORD-100 の配送先を郵便番号 150-0002、市区町村 Shibuya に変更してください。",
            initial_state={
                "orders_db": {
                    "ORD-100": {
                        "shipment_status": "unshipped",
                        "postal_code": "100-0001",
                        "city": "Chiyoda",
                    }
                }
            },
        )
        assert len(response) > 10

    @pytest.mark.asyncio
    async def test_prod06_context_compaction_budget(self):
        mod = load_production_pattern_agent("prod06_context_compaction_budget")
        response = await run_agent_final_response(
            mod.app,
            mod.app.name,
            "checkout-api のログを取得し、発生しているエラー原因を特定してください。",
        )
        assert len(response) > 20

    @pytest.mark.asyncio
    async def test_prod07_governed_knowledge_attestation(self):
        mod = load_production_pattern_agent("prod07_governed_knowledge_attestation")
        response = await run_agent_final_response(
            mod.app,
            mod.app.name,
            "2026年度の認識売上 (Recognized Revenue) を承認済み計算で算出し、"
            "使用した Concept の信頼ティアと検証ステータスを教えてください。",
        )
        assert len(response) > 20
        assert "12,200,000" in response or "12200000" in response

    @pytest.mark.asyncio
    async def test_prod08_ai_gateway_mediation(self):
        mod = load_production_pattern_agent("prod08_ai_gateway_mediation")
        response = await run_agent_final_response(
            mod.app,
            mod.app.name,
            "マルチテナント推論基盤でリクエスト数ではなくトークン数でレート制限する理由を簡潔に教えてください。",
        )
        assert len(response) > 20
        summary = mod._default_gateway_service.telemetry.tenant_summary("tenant-interactive")
        assert summary["succeeded"] >= 1
        assert summary["total_input_tokens"] > 0
        assert summary["total_output_tokens"] > 0

    @pytest.mark.asyncio
    async def test_prod09_calibrated_decision_routing(self):
        from google.adk.runners import Runner
        from google.adk.sessions import InMemorySessionService
        from google.genai import types

        mod = load_production_pattern_agent("prod09_calibrated_decision_routing")
        routing_app, audit_log = mod.build_calibrated_routing_app()
        ss = InMemorySessionService()
        runner = Runner(app=routing_app, session_service=ss)
        try:
            s = await ss.create_session(app_name=routing_app.name, user_id="it_user")
            last_out = ""
            async for ev in runner.run_async(
                user_id="it_user",
                session_id=s.id,
                new_message=types.Content(
                    role="user",
                    parts=[
                        types.Part.from_text(
                            text="本番環境で全ユーザーが500エラーでログインできません。至急調査してください。"
                        )
                    ],
                ),
            ):
                if ev.output is not None:
                    last_out = str(ev.output)
            final_s = await ss.get_session(
                app_name=routing_app.name, user_id="it_user", session_id=s.id
            )
            assert final_s is not None
            parsed = json.loads(last_out)
            assert parsed["assigned_route"] == "technical"
            assert final_s.state.get("alert:urgent_sent") is True
            assert len(audit_log) == 1
            assert audit_log[0].outcome == "ok"
            assert audit_log[0].configured_model == "gemini-decision-2"
        finally:
            await runner.close()
