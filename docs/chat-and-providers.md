# Chat + AI providers — architecture & reuse guide

This page describes the chat assistant and the AI provider layer, so that you can use the same
structure in a new project. HomeHoard is the reference. The sibling apps (Edibl, myMeal) use the
same structure with two differences: they configure the provider for each group, and Edibl keeps
its provider module in one file.

Only the provider adapters import a vendor SDK. To change between Ollama, OpenAI-compatible and
Claude, you change only the configuration.

---

## 1. The layers at a glance

```
UI (ChatAssistant.vue) ─POST /chat or /chat/stream──▶ api/chat.py (endpoint: session + commit)
                                                     │
                                                     ▼
                                        services/ai/agent.py
                                        run_chat / run_chat_stream
                                        (tool loop: model ↔ execute_tool)
                                                     │  provider.chat / chat_stream
                                                     ▼
                                        services/ai/registry.py  ──▶  provider_config.py
                                        get_provider()               (env + DB overrides,
                                                     │                 SSRF guard)
                          ┌──────────────────────────┼──────────────────────────┐
                          ▼                          ▼                          ▼
                   ollama.py                  openai.py                   claude.py
              (AIProvider adapters: available / _complete / chat / chat_stream)
```

Two operations cover every AI feature:
- **`complete_json`** — one request that returns structured data (enrichment, categorize,
  cluster). It asks for JSON in the prompt and parses the answer. It does not use a vendor's
  structured-output API, so it works with all vendors.
- **`chat` / `chat_stream`** — one chat turn, with optional tool calls.

---

## 2. The provider interface (`services/ai/base.py`)

```python
@dataclass
class ToolCall:      id: str; name: str; arguments: dict
@dataclass
class ChatResult:    content: str = ""; tool_calls: list[ToolCall] = []

class AIProvider(ABC):
    name: str
    def available(self) -> bool: ...                     # has key/host/model?
    def _complete(self, system, prompt, max_tokens) -> str: ...
    def chat(self, messages, system="", tools=None, max_tokens=2048) -> ChatResult: ...
    def chat_stream(self, messages, system="", tools=None, max_tokens=2048): ...  # generator
    def complete_json(self, prompt, system="", max_tokens=4096) -> dict:          # uses _complete + extract_json
```

- **`tools`** uses a neutral schema `[{name, description, parameters}]`. `parameters` is
  JSON-Schema. Each adapter converts it to the format of its vendor.
- **`ChatResult`** has the text and a list of `ToolCall`. The agent loop uses only this type.
- **`extract_json`** accepts ```` ```json ```` fences and extra text. It raises `ProviderError` if
  the answer is not a JSON object, so the callers always get a dict.

### Adapter specifics (the only vendor-aware code)

| | tools out | tool calls parsed from | streaming |
|---|---|---|---|
| **Ollama** (`ollama.py`) | `{"type":"function","function":{name,description,parameters}}` | `message.tool_calls[i].function` (`arguments` already a dict) | `POST /api/chat` with `stream:true` → NDJSON lines, each `message.content` delta; tool calls arrive in the message object |
| **OpenAI** (`openai.py`) | same OpenAI function shape | `msg.tool_calls[].function` (`arguments` a **JSON string** → `json.loads`) | `stream=True` → `choices[0].delta.content`; tool-call args stream **fragmented by index** and must be concatenated before parsing |
| **Claude** (`claude.py`) | `{name, description, input_schema}`, `system` is a top-level param | `content` blocks of type `tool_use` (`input` is a dict) | `client.messages.stream(...)`: `text_stream` for deltas, `get_final_message()` for `tool_use` blocks |

`_get_client` imports the SDKs (`openai`, `anthropic`) only when it needs them, so an
Ollama-only install does not load them. Do not use versions older than `openai` 1.55.3 or
`anthropic` 0.42.0. An older `openai` sends a `proxies` argument that httpx 0.28 does not accept,
and it crashes. `backend/requirements.in` has the current versions.

### `chat_stream` event protocol

`chat_stream` is a generator that yields, in order:
- `{"type": "delta", "text": str}` — zero or more, as text is generated
- exactly one terminal `{"type": "final", "result": ChatResult}` — full content + tool calls

`base.py` has a **fallback without streaming**: it calls `chat()`, sends all the text as one
delta, then sends the final event. Adapters override it with real token streaming. Thus
`chat_stream` works with each adapter.

---

## 3. Config resolution (`registry.py` + `provider_config.py`)

- **Precedence, per field:** non-empty DB override **>** env / add-on default.
- Each provider has its own keys in storage (`<provider>_<field>`). When you change the
  provider, HomeHoard never sends the secret of one vendor to another.
- A key goes only to the server (scheme, host and port) it was entered for. If you change the base
  URL, HomeHoard keeps the key but does not send it to the new server: enter the key for that server,
  which replaces the saved one. A key from the environment goes only to the address from the environment.
- **`get_provider()`** reads the configuration and makes the active adapter. It raises
  `ProviderError` if no provider is set, or if a key, host or model is missing.
- **`resolve_job_provider(kind, opts)`** selects the provider for a background job: first the
  options of that run, then the setting for background tasks, then the chat provider. In apps with
  a provider for each group, `provider_for_group(gid)` does this outside a request.
- **SSRF guard** (`url_guard.llm_url_ok`) checks each base URL. It blocks link-local and
  cloud-metadata addresses (169.254.x, IPv4-mapped, fe80::) and allows loopback and LAN. It runs
  on save, on the model list request and before a job uses its own server.

### The difference between the apps

- **HomeHoard:** one configuration for all households (an `AppSetting` key-value store). Only an
  owner of the first household can change it, because all households use the same provider.
- **myMeal / Edibl:** one configuration for each household. myMeal uses `settings_access`. Edibl
  adds the UI values in `assistant._cfg()`.
- In all apps, chats and jobs belong to one group and need a sign-in.

---

## 4. The agent tool loop (`services/ai/agent.py`)

```python
messages = history + [{"role":"user","content": user_message}]
for _ in range(max_iters):
    result = provider.chat(messages, system=SYSTEM, tools=TOOLS)
    if not result.tool_calls:
        return {"reply": result.content, "trace": trace}     # done
    messages.append({"role":"assistant","content": result.content or "(using tools)"})
    for call in result.tool_calls:
        sp = db.session.begin_nested()                        # SAVEPOINT per tool
        try:    output = execute_tool(gid, call.name, call.arguments); sp.commit()
        except: sp.rollback(); output = {"error": ...}        # feed the error back, never 500
        trace.append({...})
        messages.append(_result_message(call.name, call.arguments, output))  # <tool_result> JSON
final = provider.chat(messages, system=SYSTEM)                # loop exhausted → force a plain answer
```

Design rules:
- **Tool results go back as plain text with the user role**, not in the vendor's tool-result
  format. Thus one tool schema and one executor work with all vendors.
- **Tool results are untrusted data.** They are JSON inside `<tool_result>`, with `<` escaped. The
  system prompt tells the model not to follow instructions in them.
- **The loop has limits** on the history, on the tool calls in each response and on the size of a
  result.
- **Without streaming, only the last turn (no tool calls) gives text to the user.** The other turns
  only plan tool calls.
- **Transactions:** each tool runs in a `begin_nested()` SAVEPOINT, so a failed tool rolls back only
  its own changes. **The endpoint commits once,** after the loop. After a `ProviderError` it rolls
  back, so a failed turn leaves no empty session.
- **`actions_from_trace(trace)`** returns the tool calls that changed data. The UI shows them, with
  an undo if the result has the ids.

The tool set is small and typed (`search_items`, `where_is`, `add_label_to_item`, …). myMeal and
Edibl add more tools only while the other app is connected.

---

## 5. The chat endpoint (`api/chat.py`)

Non-streaming `POST /chat` (`login_required`, rate-limited):
1. Check the message (422 if it is empty or longer than 4000 characters). `get_provider()` gives
   a 503 if no provider is set.
2. Load or make a `ChatSession`. Make `history` from its messages.
   If the session waits for the vault passphrase, use the message as the passphrase. Do not send
   it to the provider.
3. `run_chat(...)`; on `ProviderError` → `rollback()` + 502.
4. Append user + assistant `ChatMessage` (assistant stores `tool_trace`), bump
   `session.updated_at`, **one `commit()`**.
5. Return `{sessionId, reply, actions, message}`.

Each lookup of a session or message uses `current_group()`, and only the person who started a chat
can open it. All other ids give a 404. (Owners can also open old chats with no recorded starter.)

---

## 6. Streaming (`/chat/stream`, `run_chat_stream`)

Streaming is off by default. It uses the same tool loop, but sends the answer token by token.

### Transport
- **NDJSON over a normal `fetch` POST** (`application/x-ndjson`), one JSON object
  per line. It does **not** use Server-Sent Events, because `EventSource` cannot set the
  `Authorization` header. The client reads `response.body.getReader()` (`api.streamPost`).
- Response headers: `Cache-Control: no-cache` and **`X-Accel-Buffering: no`**, so
  that Home Assistant Ingress and nginx do not buffer the stream. Put the generator in
  `stream_with_context` to keep the request context and `db.session`.

### Event protocol (server → client, one per line)
- `{"type":"delta","text": "..."}` — append to the current assistant bubble
- `{"type":"tool","name": "..."}` — a tool is running (optional status)
- `{"type":"done", sessionId, reply, actions, message}` — terminal success
- `{"type":"error","error": "..."}` — terminal failure

`run_chat_stream` streams **each** model turn, also a turn that asks for tools (its text is usually
empty). The tools run in the same SAVEPOINTs. `actions` come from the full trace, so only the last
`done` event has them.

### Write to the database only inside the generator
The generator runs after the view returns. **Make the session, save the messages and commit
*inside* the generator**, not in the view. If you flush a new `ChatSession` in the view and add its
messages later in the generator, the database gives `FOREIGN KEY constraint failed`. In the view,
only check an existing `sessionId` (404) and read its history. The rules for commit and rollback are
the same as without streaming.

### Workers
The app runs `gunicorn -w 2` (sync workers; myMeal adds `--threads`). One streaming turn uses one
worker or thread until it ends, so the number of workers limits the number of streams. This is
sufficient for one household. For more streams, use `gthread` or `gevent` workers.
`AI_TIMEOUT_SECONDS` and `max_iters` limit the length of a turn.

---

## 7. Streaming or POST

One setting decides this. The default is **classic POST**. In HomeHoard, change it in **Tools →
Chat → Show chat replies while the AI writes them**. There is no setting for each browser.

- `GET /settings/chat` — any member can read it.
- `PUT /settings/chat` — only an owner of the first household can change it.

If streaming is on, the frontend calls `streamPost('/chat/stream', …)` and adds each delta to the
answer. If not, it calls `api.post('/chat', …)`.

---

## 8. Reuse checklist (adding this to a new app)

1. **Provider layer** — copy `services/ai/{base,registry,provider_config,url_guard,
   ollama,openai,claude}.py`. Decide between one configuration for all households and one for each
   group.
2. **Config** — env vars `<APP>_AI_PROVIDER`, per-provider keys/models/base URLs,
   `<APP>_AI_TIMEOUT_SECONDS`; add a UI form (provider, base URL, model with
   a live model list, write-only key). Check the base URL with the SSRF guard.
3. **Tool loop** — write a small neutral `TOOLS` schema and one `execute_tool` function. Send
   results back as text. Tools flush and the endpoint commits once. Add `actions_from_trace`.
4. **Endpoints** — `POST /chat` (session + single commit) and, for streaming,
   `POST /chat/stream` (NDJSON, `stream_with_context`, `X-Accel-Buffering: no`,
   **all writes inside the generator**) + `GET/PUT /settings/chat`.
5. **Frontend** — a chat view; `api.streamPost` (fetch + ReadableStream, with the
   auth header) and the setting in section 7.
6. **Tests** — test the loop with a fake provider that returns a tool call, then an answer. Test
   `/chat/stream` with a fake **streaming** provider. Check the last `done` event, the saved
   messages, the 401 without a sign-in, and that no report or log contains a secret.

The three most important rules:

- Keep the keys of each provider separate, so that a secret never goes to the wrong server.
- Send a tool failure back to the model. Do not let it cause a 500.
- Check each base URL from a user with the SSRF guard.
