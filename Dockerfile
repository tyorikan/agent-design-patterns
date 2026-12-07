FROM python:3.12-slim

# uv をインストール
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app

# 依存関係ファイルをコピー
COPY pyproject.toml ./
COPY uv.lock* ./

# 依存関係をインストール（キャッシュ活用）
RUN uv sync --frozen --no-dev 2>/dev/null || uv sync --no-dev

# ソースコードをコピー
COPY . .

# 環境変数（デフォルト値）
ENV GOOGLE_GENAI_USE_ENTERPRISE=True
ENV GOOGLE_CLOUD_LOCATION=global
ENV DEFAULT_MODEL=gemini-4-hydrogen
ENV ADK_MAX_LLM_CALLS=500
# トレース本文・PII のデフォルト秘匿（本番安全側設定）
ENV ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS=false
ENV OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=NO_CONTENT
ENV PYTHONUNBUFFERED=1
ENV PYTHONPATH=/app

EXPOSE 8080

CMD ["uv", "run", "adk", "web", "--host", "0.0.0.0", "--port", "8080"]
