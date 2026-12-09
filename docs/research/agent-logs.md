
  I checked each agent against source code for the agent or for a parser. Where possible I pinned to a commit: tokscale `292f84c4` (cited as TS, path crates/tokscale-core/src/sessions/…), ccusage `95141388` (cited as CU, path rust/adapters/…), gemini-cli `47337ee1`, qwen-code `833e2a4b`, anomalyco/opencode `0e0d3886`, crush `63b18f94`, kimi-cli `9ab1286b`, goose `c8a5a0be`, cline `6e5075d5`, pi-mono `adaa8a0e`, CodebuffAI/freebuff `479f28df`. Amp, Droid, Copilot CLI and Cursor are closed source, so for those four the parsers are the only evidence. Unless I say otherwise, tokscale and ccusage agree on field names. The env vars listed are the agents' own; CU also adds its own `*_DATA_DIR` overrides.
  
  **Gemini CLI**
  - **Path:** `$GEMINI_CLI_HOME/.gemini/tmp/<shortId>/chats/session-<YYYY-MM-DDTHH-MM>-<id8>.jsonl`. `GEMINI_CLI_HOME` replaces HOME; it is not the `.gemini` folder itself, so TS gets this wrong. Subagent files sit at `chats/<parentId>/<id>.jsonl`. Older builds wrote whole-file `.json`.
  - **cwd:** `~/.gemini/projects.json` = `{"projects":{"/abs/path":"shortId"}}`, plus a `.project_root` file in each folder.
  - **Format:** JSONL. Line 1 is metadata `{sessionId,projectHash,startTime,…}`, followed by full MessageRecords, `{$set}`, `{$patch}` and `{$rewindTo}` lines.
  - **Fields:** `timestamp`, `model`, `tokens.{input,output,cached,thoughts,tool,total}`, from Gemini's `usageMetadata`.
    - `input` = promptTokenCount, which already includes `cached`. Net input = `input − cached`.
    - Cache writes: none. Cost: not logged.
  - **Per-request**, but the same message `id` is appended again every time it changes. Keep the last copy per `(sessionId, id)`.
  - **Double counting:** resuming a legacy `X.json` creates `X.jsonl` and leaves the `.json` behind, so dedup across both files.
  - **Example:** `{"id":"m1","timestamp":"2026-12-01T10:00:00Z","type":"gemini","model":"gemini-2.5-pro","tokens":{"input":1200,"output":80,"cached":900,"thoughts":40,"tool":0,"total":1320}}`
  - **Source:** packages/core/src/services/chatRecordingTypes.ts L19-26, L70-165; chatRecordingService.ts L736-760, L795-840, L959-990, L1068-1085, L1171-1190; config/storage.ts L195-234; utils/paths.ts L22-28; config/projectRegistry.ts L16-24.
  
  **Qwen Code**
  - **Path:** `~/.qwen/projects/<sanitizedCwd>-<hash>/chats/<sessionId>.jsonl`. Env: `QWEN_HOME`, and `QWEN_RUNTIME_DIR` (which wins).
  - **Format:** JSONL. Use records with `type:"assistant"` that have `usageMetadata`.
  - **Fields:** `timestamp`, `model`, `cwd`, `sessionId`, `uuid`; `usageMetadata.{promptTokenCount, candidatesTokenCount, cachedContentTokenCount, thoughtsTokenCount, totalTokenCount}`.
    - promptTokenCount includes cached tokens.
    - TS treats thoughts as part of candidates only when total = prompt + candidates.
    - Cost: not logged.
  - **Per-request**, append-only.
  - **Double counting:** `/branch` copies records verbatim, same `uuid`, tagged `forkedFrom`. Dedup by `uuid`.
  - **Example:** `{"uuid":"u1","sessionId":"s1","timestamp":"…","type":"assistant","cwd":"/p","model":"qwen3-coder-plus","usageMetadata":{"promptTokenCount":5000,"candidatesTokenCount":200,"cachedContentTokenCount":4000,"totalTokenCount":5200}}`
  - **Source:** packages/core/src/services/chatRecordingService.ts L483-640, L698-713, L4284-4320; config/storage.ts L172-202, L619-623.
  
  **OpenCode**
  - **Path:** SQLite at `$XDG_DATA_HOME/opencode/opencode.db`. Overrides: `OPENCODE_DB`; non-release channels write `opencode-<channel>.db`.
  - **Legacy JSON:** `~/.local/share/opencode/storage/message/<sessionID>/<msgID>.json`.
  - **Tables:**
    - v2: `session_message(id, session_id, type, seq, time_created, time_updated, data JSON)` joined to `session_v2(id, directory, title…)`. Filter `type='assistant'`.
    - v1 (1.2.x): `message(id, session_id, data)` + `session(directory)`. Filter `json_extract(data,'$.role')='assistant'`.
  - **v2 JSON:** `model.{id,providerID}`, `time.{created,completed}` (ms), `cost` (USD), `tokens.{input,output,reasoning,cache.{read,write}}`.
  - **v1 / legacy JSON:** `modelID`, `providerID`, `path.{cwd,root}`, same `tokens`, and `cost`.
  - The buckets are separate (`total()` adds all five). `compaction` rows also carry tokens/cost.
  - **Per-request.** Rows and files are rewritten in place while streaming, so key by message `id`.
  - **Double counting:** JSON files survive the migration to the DB, and v1 and v2 tables can hold the same messages. Union them and dedup by `id`.
  - **Example (v2):** `{"time":{"created":1764583200000},"model":{"id":"claude-sonnet-4","providerID":"anthropic"},"cost":0.012,"tokens":{"input":500,"output":120,"reasoning":0,"cache":{"read":9000,"write":300}}}`
  - **Source:** packages/cli/src/database-path.ts L4-13; packages/core/src/session/sql.ts L28-100; packages/schema/src/session-message.ts L224-255; token-usage.ts L5-18; v1/session.ts L453-485; TS opencode_schema.rs L351-425.
  
  **Crush**
  - **Path:** `<project>/.crush/crush.db` (config `data_directory`). The project list is at `~/.local/share/crush/projects.json` = `{"projects":[{path,data_dir,last_accessed}]}`. Env: `CRUSH_GLOBAL_DATA`, `XDG_DATA_HOME`.
  - **Table:** `sessions(id, parent_session_id, prompt_tokens, completion_tokens, cost, created_at, updated_at)`. `messages` has `model`/`provider` but no token columns.
  - **No per-request tokens.** `cost` accumulates (`+=`), but `prompt_tokens`/`completion_tokens` are overwritten with the last step's context size. Only cost is summable; TS reports Crush as cost-only.
  - **Source:** internal/db/models.go L37-76; internal/agent/agent.go L2356-2405; internal/projects/projects.go L17-43; internal/config/load.go L1670-1680.
  
  **Amp**
  - Current Amp keeps threads server-side: "no local thread files to scan" (TS tokscale-cli/src/amp.rs L1-7). Its data has to come from `amp threads export`.
  - **Legacy files:** `~/.local/share/amp/threads/T-*.json`, one JSON object rewritten per thread.
    - Ledger: `usageLedger.events[]{timestamp, model, credits, tokens.{input,output}, toMessageId}`.
    - Messages: `messages[]{role:"assistant", messageId, usage.{model, inputTokens, outputTokens, cacheReadInputTokens, cacheCreationInputTokens, credits, timestamp}}`.
    - Ledger events and message usage describe the same calls. Use one of them, matching `toMessageId` to `messageId`.
  - **Source:** TS sessions/amp.rs L1-77, L129-240; CU amp/src/parser.rs L19-97, L206.
  
  **Factory Droid**
  - **Path:** `~/.factory/sessions/**/<id>.settings.json`, with a token-free `<id>.jsonl` transcript next to it.
  - **Fields:** `tokenUsage.{inputTokens, outputTokens, cacheCreationTokens, cacheReadTokens, thinkingTokens}`, `model`, `providerLockTimestamp`, `effectiveFactoryRouterModel.modelId`.
  - **Cumulative per session**, rewritten in place. Take a snapshot and diff against the last value you stored. Use the file mtime as the timestamp. cwd: UNVERIFIED.
  - **Example:** `{"model":"claude-opus-4-5","tokenUsage":{"inputTokens":1200,"outputTokens":800,"cacheReadTokens":50000,"cacheCreationTokens":3000,"thinkingTokens":200}}`
  - **Source:** TS sessions/droid.rs L8-40, L257-335; CU droid/src/paths.rs L9-11.
  
  **Kimi CLI**
  - **Path:** `$KIMI_SHARE_DIR` (default `~/.kimi`) `/sessions/<md5(workdir)>/<sessionId>/wire.jsonl`. Subagents are under `…/subagents/`.
  - **cwd:** `~/.kimi/kimi.json` maps the md5 folder name back to the work_dir path.
  - **Format:** JSONL. Line 1 is `{"type":"metadata",…}`; then `{"timestamp":<epoch float>,"message":{"type":"StatusUpdate","payload":{"token_usage":{input_other,output,input_cache_read,input_cache_creation},"message_id":…}}}`.
    - `input_other` excludes cache tokens.
    - No reasoning field, no cost.
    - Model is not in the record; it comes from `default_model` in `config.toml`. TS reads a legacy `config.json` instead.
  - **Per-step.**
  - **Double counting:** fork copies the wire lines into a new session. Dedup by `message_id`.
  - **Source:** src/kimi_cli/share.py L7-14; metadata.py L30-40; session.py L146-175; wire/file.py L19-37; wire/types.py L176-196; packages/kosong/src/kosong/chat_provider/__init__.py L99-119; soul/kimisoul.py L1262-1264; session_fork.py L215-260.
  
  **GitHub Copilot CLI**
  - **Path:** `$COPILOT_HOME` (default `~/.copilot`) `/session-state/<sessionId>/events.jsonl`. There is also `session-store.db` with table `assistant_usage_events(session_id, model, input_tokens, output_tokens, cache_read_tokens, cache_write_tokens, reasoning_tokens, total_nano_aiu, created_at)` and `sessions.cwd`. The `otel/*.jsonl` export is optional.
  - **Fields:** use `type:"session.usage_record"` events: `id`, `timestamp`, `data.usage.{model, inputTokens, outputTokens, cacheReadTokens, cacheWriteTokens, reasoningTokens, apiCallId, serviceRequestId, copilotUsage.totalNanoAiu, accounting.{sourceSessionId,sequence}}`.
    - `inputTokens` includes both cache buckets.
    - `cost` is a request multiplier, not USD.
    - cwd is in `session.start` at `data.context.cwd`.
  - **Avoid summing** `session.shutdown`/`usage_checkpoint` `modelMetrics`: they are cumulative and restored on resume. Dedup by `apiCallId` / `(sourceSessionId, sequence)`, and prefer event files over DB rows.
  - **Source:** TS copilot_session_state.rs L1-6, L100-128, L204-290; copilot_session_store.rs L17-30, L180-200; CU copilot/src/parser/session_state.rs L11-170.
  
  **Goose**
  - **Path:** `~/.local/share/goose/sessions/sessions.db`, or `$GOOSE_PATH_ROOT/data/sessions/sessions.db`.
  - **Use `usage_ledger`:** `(id, session_id, created_timestamp [epoch s], model, input_tokens, output_tokens, total_tokens, cache_read_tokens, cache_write_tokens, cost, cost_source, is_compaction)`. It is append-only and per-request.
    - Pre-ledger totals arrive as one `cost_source='carried_forward'` row with model NULL.
    - `sessions.accumulated_*` equals the ledger sum, so never add both.
    - cwd = `sessions.working_dir`; model fallback is `sessions.model_config_json`.
  - **Source:** crates/goose/src/session/session_manager.rs L39-40, L1050-1085, L1176-1255, L2680-2760; config/paths.rs L1-52.
  
  **Cline / Roo Code / Kilo Code (VS Code)**
  - **Path:** `~/.config/{Code,Cursor,VSCodium,…}/User/globalStorage/<ext>/tasks/<taskId>/ui_messages.json`. `<ext>` is `saoudrizwan.claude-dev`, `rooveterinaryinc.roo-cline` or `kilocode.kilo-code`.
  - **Format:** one JSON array, rewritten whole. Use entries with `say:"api_req_started"`; their `text` is a JSON string `{tokensIn, tokensOut, cacheWrites, cacheReads, cost}`. `ts` (ms) is the identity, so key by `(taskId, ts)`.
  - **Model:** newer Cline puts `modelInfo.id` on each entry; older tasks have a `<model>` tag in `api_conversation_history.json`.
  - **Cache gotcha:** Roo/Kilo `tokensIn` includes the cache buckets from 2025-11-01 onward (TS boundary); Cline's never does.
  - **Other stores:** Kilo CLI uses `~/.local/share/kilo/kilo.db` in the OpenCode schema. Cline CLI uses `~/.cline/data/sessions/<id>/<id>.messages.json`.
  - **Source:** cline apps/vscode/src/shared/ExtensionMessage.ts L195-215, L387-396; TS roocode.rs L1-60, L140-160, L312-335; TS cline.rs L134-170.
  
  **Codebuff**
  - **Path:** `~/.config/manicode{,-dev,-staging}/projects/<project>/chats/<ISO-chatId>/chat-messages.json`.
  - **Format:** a JSON array, rewritten atomically on every save. Use messages with `variant` or `role` in `ai|agent|assistant`, with `id` and `timestamp`/`createdAt`.
  - **Fields:** `metadata.usage` or `metadata.codebuff.usage` with `{inputTokens, outputTokens, cacheReadInputTokens, cacheCreationInputTokens}`, plus `credits` and `metadata.model`. No reasoning field.
  - **Dedup** by message `id`. cwd: UNVERIFIED (only the project folder name).
  - **Source:** TS codebuff.rs L1-14, L210-232, L278-413; freebuff cli/src/utils/run-state-storage.ts L340-395.
  
  **Pi coding agent**
  - **Path:** `$PI_CODING_AGENT_DIR` (default `~/.pi/agent`) `/sessions/--<cwd with / replaced by ->--/*.jsonl`.
  - **Format:** JSONL. Header `{type:"session",id,timestamp,cwd,parentSession}`, then entries `{type:"message",id,parentId,timestamp,message}`.
  - **Use `message.role=="assistant"`:**
    - Message fields: `provider`, `model`, `responseId`, `timestamp` (ms), `stopReason`.
    - Usage fields: `usage.{input, output, cacheRead, cacheWrite, reasoning, totalTokens, cost.{input,output,cacheRead,cacheWrite,total}}`.
    - `reasoning` is a subset of `output`.
  - **Per-request.**
  - **Double counting:** `/fork` and `/clone` copy entries into a new file. Dedup by `responseId`, or the entry `id` + `timestamp`.
  - **Example:** `{"type":"message","id":"e5","timestamp":"…","message":{"role":"assistant","provider":"anthropic","model":"claude-sonnet-4-5","timestamp":1764583200000,"usage":{"input":40,"output":300,"cacheRead":8000,"cacheWrite":500,"totalTokens":8840,"cost":{"total":0.021}}}}`
  - **Source:** packages/ai/src/types.ts L481-515, L613-640; packages/coding-agent/src/config.ts L606-651; core/session-manager.ts L43-66, L589-597, L1852-1880.
  
  **Cursor**
  - I found no local per-request token store in either parser. tokscale reads `~/.config/Cursor/User/globalStorage/state.vscdb` (`ItemTable`, key `cursorAuth/accessToken`) only to get a token. It then pulls usage from `https://cursor.com/api/dashboard/get-filtered-usage-events`.
  - Whether `cursorDiskKV` bubble records hold usable token counts is UNVERIFIED. Treat Cursor as API-only.
  - **Source:** TS sessions/cursor.rs L1-16; tokscale-cli/src/cursor.rs L188-189, L706-777.
  
  The fetched sources are in /tmp/claude-1000/s/999131847319/scratchpad/ (subfolders tokscale/, ccusage/, gemini/, qwen/, opencode/, crush/, kimi/, goose/, a7f_pi/, a7f_codebuff/).
