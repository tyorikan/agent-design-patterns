# ADK 2.x 認証・エンドポイント分離・環境設定リファレンス

## 1. ADC 認証と基本環境変数 (API Key 不要)

```bash
gcloud auth application-default login
gcloud config set project your-project-id
```

```bash
GOOGLE_CLOUD_PROJECT=your-project-id
GOOGLE_CLOUD_LOCATION=global
GOOGLE_GENAI_USE_ENTERPRISE=True

# モデル階層 (環境変数で外部化)
DEFAULT_MODEL=gemini-4-hydrogen
FAST_MODEL=gemini-3.5-flash-lite
ESCALATION_MODEL=gemini-4-carbon
THINKING_LEVEL=MEDIUM

# 実行回数上限とトレース本文のデフォルト秘匿(本番安全側)
ADK_MAX_LLM_CALLS=500
ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS=false
OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=NO_CONTENT
```

## 2. `global` 推論とリージョナルセッションの分離

`gemini-4-hydrogen` / `gemini-4-carbon` は `global` エンドポイントを利用しますが、`VertexAiSessionService` や Agent Runtime は `us-central1`・`asia-northeast1` などの具体リージョンを要求します。

- `GOOGLE_CLOUD_LOCATION=global` をそのままセッション基盤へ流用すると `global-aiplatform.googleapis.com` という無効ホスト名で起動エラーになります。
- セッション・ランタイム用は独立した環境変数(`GOOGLE_CLOUD_AGENT_ENGINE_LOCATION=us-central1` 等)で解決してください。

## 3. パッケージ依存分離の注意点

`google-agents-cli` (`1.12.x`) と `google-antigravity` 等で `protobuf` バージョン制約が競合する場合は、アプリ本体の `.venv` と CLI を分離インストールします。

```bash
# アプリ仮想環境
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

# CLI は独立ツール環境へ導入
uv tool install "google-agents-cli>=1.12.0"
```

## 4. Decisions API のエンドポイントと暗黙フォールバック防止 (`2.17+`)

- `GeminiDecisionsClassifier` で `vertexai` を省略し、`GEMINI_API_KEY` または `GOOGLE_API_KEY` が環境変数に存在すると、`GOOGLE_GENAI_USE_ENTERPRISE=true` でも Gemini Developer API へ暗黙フォールバックします。Google Cloud ADC を使う場合は必ず `vertexai=True` を明示してください。
- `GOOGLE_CLOUD_LOCATION` は意図的に読み取られません。`location` には `global` / `us` / `eu` のみを指定してください(`asia-northeast1` 等は `HTTP 404`)。
- `https://*.googleapis.com` 以外のカスタム `base_url`(プロキシや AI Gateway)を指定する場合、ADC の自動送信は `ValueError` で拒否されるため、明示的な `credentials` または `http_client` を渡します。
