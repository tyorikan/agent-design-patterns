---
name: agent-interop-and-deploy
description: >-
  Guides A2A (Agent-to-Agent) protocol interoperability, Protocol-based RAG
  retriever abstraction, non-root containerization with /healthz and trace
  redaction defaults, and deployment to Agent Runtime or Cloud Run via
  agents-cli. A2A 連携・RAG 検索抽象化・Dockerfile コンテナ化・Agent Runtime や
  Cloud Run へのデプロイに使う。Use when exposing an agent via A2A, decoupling
  search backends, writing production Dockerfiles, or deploying agents. Don't
  use for internal orchestration graphs (use adk-implementation) or safety
  guardrails (use agent-production-hardening).
---

# A2A Interoperability & Production Deployment ガイド

エージェントを他チーム・異フレームワークと疎結合に連携させ、オフラインテスト可能性と本番運用性を保ったままデプロイするスキルです。

## 1. A2A (Agent-to-Agent) 相互運用 (`CLI-03`)

異なるフレームワークや組織のエージェントを繋ぐ際は、標準の A2A プロトコルで境界を切ります。

- **Agent Card の公開**: `/.well-known/agent.json`(または `/.well-known/agent-card.json`)に `name`・`description`・`skills`・`capabilities`・認証要件を宣言し、`AgentCardBuilder` + `A2aAgentExecutor` で FastAPI へマウントする。
- **境界防御**: 外部エージェントからの応答は信頼できない入力として扱い、呼び出し元でも `after_tool_callback` による検疫・PII マスクを適用する。

## 2. 検索バックエンドの依存性逆転 (`CLI-04`)

RAG ツールがクラウド検索 API へ直接結合すると、データストア未構築の CI 環境で単体テストができなくなります。

```python
from typing import Protocol


class KnowledgeRetriever(Protocol):
    def search(self, query: str, *, top_k: int = 3) -> list[dict[str, str]]: ...
```

- **環境切替**: `AGENT_SEARCH_DATA_STORE_ID` 未設定時はインメモリ検索(`LocalCorpusRetriever`)、本番設定時はクラウド検索アダプタへ切替え、テスト時は注入関数でモックを差し替える。
- **0 件時の推測禁止**: `match_count == 0` ならモデル知識で補完せず「該当規定なし」を返し、ヒット時は必ず文書 ID を引用させる。
- **文書 ACL 注意**: 検索インターフェース単体では閲覧権限が自動継承されないため、認証済みユーザー/テナント識別子でのフィルタを必須化する。

## 3. 本番コンテナとランタイムデプロイ規約

### 非 root コンテナ + トレース秘匿デフォルト (`Dockerfile`)

```dockerfile
FROM python:3.12-slim
RUN useradd --create-home --uid 10001 agentuser
WORKDIR /app
# ... 依存インストールとソースコピー ...
ENV GOOGLE_GENAI_USE_ENTERPRISE=True
ENV GOOGLE_CLOUD_LOCATION=global
ENV GOOGLE_CLOUD_AGENT_ENGINE_LOCATION=us-central1
ENV ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS=false
ENV OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=NO_CONTENT
ENV PORT=8080
ENV PYTHONUNBUFFERED=1
USER agentuser
EXPOSE 8080
CMD ["sh", "-c", "uvicorn app.fast_api_app:app --host 0.0.0.0 --port ${PORT:-8080}"]
```

- FastAPI アプリには必ず軽量な `/healthz` プローブを用意する。
- 本番デプロイ前に `agents-cli deploy --dry-run` でマニフェスト・コンテナ・ターゲット整合性を確認する。
- 長時間ビルドのタイムアウト対策には `agents-cli deploy --no-wait` と `agents-cli deploy --status` を併用する。
- Agent Runtime の HTTP パススルー経路は `https://{location}-aiplatform.googleapis.com/reasoningEngines/v1/{resource}/api/run_sse` を使用し、呼び出し元から最小権限サービスアカウントの Bearer トークンで認証する。
