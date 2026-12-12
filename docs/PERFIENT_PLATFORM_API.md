# PerfientOS App Platform API

Available runtime APIs for apps running on PerfientOS.

## Model APIs

### Browser JS SDK
- `window.Perfient.ai.models()` -> `{ data: [{ id, object, owned_by }], ai_bridge_mode }`
- `window.Perfient.ai.chat(messages, { model?, temperature?, max_tokens? })` -> OpenAI chat completion JSON

### REST Endpoints
- `GET /api/apps-ai/v1/models`
- `POST /api/apps-ai/v1/chat/completions` — OpenAI format `{ model, messages, temperature?, max_tokens? }`
- `POST /api/apps-ai/v1beta/models/{model}:generateContent` — Gemini format `{ contents, systemInstruction?, generationConfig? }`
- `POST /api/apps-ai/v1/messages` — Anthropic format `{ model, system?, messages, temperature?, max_tokens? }`

Browser apps authenticate automatically via same-origin session + `X-Perfient-App-Id` (standard Gemini/OpenAI/Anthropic SDK URLs are auto-routed here too). Containers receive `OPENAI_BASE_URL` / `OPENAI_API_KEY`, `GOOGLE_GEMINI_BASE_URL` / `GEMINI_API_KEY`, and `ANTHROPIC_BASE_URL` / `ANTHROPIC_API_KEY`.

## File System APIs

### Browser JS SDK
- `window.Perfient.storage.list(path?, scope?)` -> `{ entries: [{ name, path, is_dir, size, modified_at? }] }`
- `window.Perfient.storage.read(path, scope?)` -> `{ path, scope, encoding, size, content }`
- `window.Perfient.storage.write(path, content, { scope?, encoding? })` -> `{ ok, path, bytes }`
- `window.Perfient.storage.remove(path, scope?)` -> `{ ok, path }`

### REST Endpoints
- `GET /api/apps/{appId}/files?path=&scope=private|shared`
- `GET /api/apps/{appId}/files/read?path=&scope=private|shared&encoding=utf-8|base64`
- `PUT /api/apps/{appId}/files/write` — JSON `{ "path": "...", "content": "...", "scope": "private|shared", "encoding": "utf-8|base64" }`
- `DELETE /api/apps/{appId}/files?path=&scope=private|shared`

`scope` defaults to `"private"` (`app-data/{appId}`); `"shared"` requires folder grant in Security Policy. Containers receive `DATA_DIR=/app-data` (private RW) and granted shared folders at `PERFIENT_STORAGE_DIR=/perfient-storage/shared/<folder>` (`ro`/`rw`).
