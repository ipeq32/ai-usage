
  I took these from shallow clones of each repo's default branch, current at 2026-12-09. Citations are `path:Lnn` at the commit shown in each header, so the URL is `github.com/<repo>/blob/<sha>/<path>#Lnn`. OpenRouter, Vercel, Helicone and Portkey cloud are closed source, so those entries come from their docs. I did not inspect OmniRoute itself.
  
  **1. 9router** (decolua/9router @1f3117c), OmniRoute's ancestor
  - Port 20128 (Dockerfile:L67, README); base path `/api`.
  - **Auth:** Bearer API keys do not work on `/api/usage*`. They are only accepted on `/v1…` (src/dashboardGuard.js:L38,L161-165). You need one of:
    - the `auth_token` cookie (a JWT from POST `/api/auth/login`);
    - the `x-9r-cli-token` header;
    - `requireLogin=false`, which is not the default (default `true`, src/lib/db/repos/settingsRepo.js:L26).
    - Guard logic: dashboardGuard.js:L7,L54-72,L188-193,L234-238.
    - The CLI token is `sha256(machineId+"9r-cli-auth"+cliSecret).hex[:16]`, built from `~/.9router/machine-id` and `~/.9router/auth/cli-secret` (src/shared/utils/machineId.js:L49-54). This only works on the same machine.
  - **GET `/api/usage/stats?period=today|24h|7d|30d|60d|all`** (default 7d; src/app/api/usage/stats/route.js:L4-18).
    - Totals: `totalRequests` (sum over the period, usageRepo.js:L671), `totalPromptTokens`, `totalCompletionTokens`, `totalCachedTokens`, `totalCost`.
    - Breakdowns are keyed objects, not arrays: `byProvider`, `byModel` (key `"model (prov)"`), `byAccount` (key `"model (prov - account)"`, with `connectionId`, `accountName`), `byApiKey`, `byEndpoint`.
    - Each bucket has `{requests, promptTokens, completionTokens, cachedTokens, cost, lastUsed}`. Also returned: `last10Minutes`, `recentRequests`, `activeRequests`.
    - Source: src/lib/db/repos/usageRepo.js:L348-541.
  - **GET `/api/usage/chart?period=`** returns `[{label:"Dec 9", tokens, cost, requests}]`, per day or per hour for today/24h. There is no ISO date field (usageRepo.js:L675-775).
  - **GET `/api/usage/request-details`**, params `page`, `pageSize` (≤100), `provider`, `model`, `connectionId`, `status`, `startDate`, `endDate`. Returns `{details[] (bodies redacted), pagination{page,pageSize,totalItems,totalPages}}` (route.js:L8-66; requestDetailsRepo.js:L162-191).
  - **GET `/api/usage/logs`** returns the last 200 rows as pipe-delimited strings (usageRepo.js:L785-815).
  - **GET `/api/providers`** returns `{connections[]}` (src/app/api/providers/route.js:L51-81).
  - **Quota:** the only route is GET `/api/usage/{connectionId}[?force=1]`. It calls upstream live, may refresh the OAuth token and writes to the DB, so it is **not side-effect-free** (src/app/api/usage/[connectionId]/route.js:L134-206). I found no cached quota read.
  - **OmniRoute mapping:** `analytics?range=` ≈ `stats?period=` + `chart?period=`; `call-logs` ≈ `request-details`; `provider-limits` has no equivalent.
  
  **2. CLIProxyAPI** (@4b6f627)
  - Port 8317 (config.example.yaml:L35); base path `/v0/management` (internal/api/server_management.go:L28-29).
  - **Auth:** `Authorization: Bearer <key>` or `X-Management-Key` (internal/api/handlers/management/handler.go:L361-373).
    - There is one admin key: `remote-management.secret-key`, or the `MANAGEMENT_PASSWORD` env var. No read-only key exists.
    - Localhost still needs the key. Remote callers are refused unless `allow-remote` is set (L444-499).
    - 5 wrong keys ban the IP for 30 minutes (L419-460).
  - **`/v0/management/usage` no longer exists.** Built-in usage statistics were removed in v6.10.0 (README.md:L174-180).
  - **GET `/usage-queue?count=N` is destructive:** each read pops the records it returns (management/usage.go:L23-43). The queue only fills if `usage-statistics-enabled` is on, and it is off by default (config.example.yaml:L1457).
    - Record fields: `timestamp`, `latency_ms`, `ttft_ms`, `provider`, `model`, `auth_index`, `api_key`, `tokens`, `failed`, `cost_details` (internal/redisqueue/plugin.go:L220-280).
    - Only use it if your app is the only consumer.
  - **GET `/api-key-usage`** returns `{provider:{"base_url|api_key":{success, failed, recent_requests[]}}}`, held in memory (api_key_usage.go:L56-117).
  - **GET `/auth-files`** is the safe cached quota read. Per account it returns `auth_index`, `provider`, `email`, `status`, `status_message`, `disabled`, `unavailable`, `success`, `failed`, `recent_requests`, `quota{observed_at, signals}`, `model_quotas`, `next_retry_after`, `last_refresh` (auth_files.go:L696-767,L936-971).
    - The quota signals are passive, taken from upstream response headers (sdk/cliproxy/auth/types.go:L359-376).
  - **GET `/plugins/{id}/quota?auth_index=`** is a live upstream fetch. It returns `{subscription, summary[], groups[{displayName, buckets[{window, remainingFraction, resetTime}]}]}` (plugin_quota.go:L238-300; sdk/pluginapi/types.go:L2234-2307).
  
  **3. LiteLLM proxy** (@85ddfb0)
  - Port 4000 (litellm/proxy/proxy_cli.py:L1139). Auth is `Authorization: Bearer sk-…`, with either the master key or a virtual key.
  - **GET `/user/daily/activity`** (management_endpoints/internal_user_endpoints.py:L3330-3434).
    - Params: `start_date` and `end_date` (YYYY-MM-DD, required), `model`, `api_key`, `user_id`, `page`, `page_size` (≤1000), `timezone`.
    - A non-admin key works (it is in `self_managed_routes`, _types.py:L928-980; route_checks.py:L470), but results are scoped to the key's own user. A key with no `user_id` gets 403 (L3304-3313).
    - Response: `{results[{date, metrics, breakdown{models, providers, api_keys, model_groups, endpoints}}], metadata{total_spend, total_tokens, total_successful_requests, total_failed_requests, page, total_pages, has_more}}`.
    - `metrics` fields: `spend`, `prompt_tokens`, `completion_tokens`, `cache_read_input_tokens`, `total_tokens`, `successful_requests`, `failed_requests`, `api_requests`, `total_response_time_ms` (types/proxy/management_endpoints/common_daily_activity.py:L21-51,L117-194).
  - **GET `/spend/logs/v2`**, params `start_date`, `end_date`, `page`, `page_size`, `model`, `status_filter`, `api_key`, `user_id` (spend_management_endpoints.py:L2557-2640).
    - Row fields: `request_id`, `startTime`, `endTime`, `request_duration_ms`, `model`, `custom_llm_provider`, `api_key` (hashed), `spend`, `prompt_tokens`, `completion_tokens`, `status`, `cache_hit` (schema.prisma:L956-1000).
    - A non-admin key sees only its own rows (_types.py:L926; route_checks.py:L195).
  - **GET `/key/info?key=`**: any key can read itself, including `spend`, `max_budget`, `budget_reset_at`, `tpm_limit`, `rpm_limit` (key_management_endpoints.py:L5748).
  - **GET `/global/spend/report`**, params `start_date`, `end_date`, `group_by=team|customer|api_key`. It needs an admin key and the paid enterprise ("premium") tier (spend_management_endpoints.py:L1524-1613).
  - No upstream account quota. All of these are read-only GETs.
  
  **4. New API** (@6e40d9a)
  - Port 3000 (common/init.go:L19); base path `/api`.
  - **Auth:** `Authorization: Bearer <token>`.
    - A scoped personal access token (prefix `nap_`, model/user_access_token.go:L17) needs scope `usage:read` for the self routes and `log:read` for the admin routes (middleware/access_token_routes.go:L66,L242-256).
    - A legacy access token or the session cookie also works (middleware/auth.go:L194-278,L345-357).
    - There is no `New-Api-User` header check at this commit. Older releases required it (UNVERIFIED for your version).
  - **User routes, non-admin OK** (router/api-router.go):
    - GET `/api/user/self` (L100) returns `quota`, `used_quota`, `request_count` (model/user.go:L97-99).
    - GET `/api/data/self?start_timestamp&end_timestamp` (unix seconds, L365) returns `[{model_name, created_at (hour bucket), token_used, count, quota, token_id}]` (controller/usedata.go:L63-83; model/usedata.go:L13-25). Sum to days on your side.
    - GET `/api/log/self` (L338), params `p`, `page_size`, `type=2` (consume), `start_timestamp`, `end_timestamp`, `model_name`, `token_name`. Items carry `quota`, `prompt_tokens`, `completion_tokens`, `use_time`, `is_stream`, `channel` (model/log.go:L59-79; controller/log.go:L18-95).
    - GET `/api/log/self/stat` (L335) returns `{quota, rpm, tpm}` (log.go:L230-262).
    - Non-admin date ranges are capped at `max_range_days`, default 365 (setting/operation_setting/log_setting.go:L24,L35).
  - **Relay key (`sk-…`) routes:**
    - GET `/api/usage/token/` (L311-315) returns `total_granted`, `total_used`, `total_available`, `unlimited_quota`, `expires_at` (controller/token.go:L231-272).
    - GET `/api/log/token` (L371).
    - `/v1/dashboard/billing/{subscription,usage}` (router/dashboard.go:L18-21).
  - **Units:** USD = quota / 500000 by default; the admin can change this (common/constants.go:L22).
  - **Admin-only:** `/api/log/`, `/api/log/stat`, `/api/data/`, and `/api/channel/` (which returns `balance`, `used_quota`, `response_time`).
  - `GET /api/channel/update_balance` calls upstream and writes to the DB (router/channel-router.go:L69-70).
  
  **5. One API** (@8df4a26)
  - Port 3000 (common/init.go:L14).
  - **Auth:** session cookie or `Authorization: <user access token>`; a leading `Bearer ` is stripped (middleware/auth.go:L14-40; model/user.go:L337-345). A failed auth returns HTTP 200 with `success:false`.
  - **GET `/api/user/dashboard`** (router/api.go:L43) covers the last 7 days, per day and model, fixed range.
    - The JSON keys have no tags, so they are Go field names: `Day`, `ModelName`, `RequestCount`, `Quota`, `PromptTokens`, `CompletionTokens` (controller/user.go:L262-280; model/log.go:L216-223).
  - **GET `/api/user/self`** (L44) returns `quota`, `used_quota`, `request_count`.
  - **GET `/api/log/self`** (L113), params `p`, `type`, `start_timestamp`, `end_timestamp`, `model_name`, `token_name`.
  - **GET `/api/log/self/stat`** returns `{quota}` (controller/log.go:L40-50,L125-140).
  - `/api/channel/update_balance` is a GET with side effects (L80-81).
  
  **6. claude-code-router** (@6b6ca0c)
  - The gateway on port 3456 (packages/core/src/config/default-config.ts:L33) has no usage endpoint; I found none.
  - Usage is only reachable through the web manager, which runs only after `ccr web` or `ccr serve` (packages/cli/src/cli.ts:L101-113,L495).
    - Default address 127.0.0.1:3458. It has a single route, `POST /api/ccr/rpc`, so it is **not GET-only**.
    - Header `x-ccr-web-auth`, set to `CCR_WEB_AUTH_TOKEN`; without that env var the token is random on each start (packages/core/src/web/management-server.ts:L124-139,L204,L223-265).
  - Body `{"method":"getUsageStats","args":["30d",{"provider":…,"model":…,"credential":…}]}`; range is today, 24h, 7d or 30d.
    - Returns `value.totals{requestCount, inputTokens, outputTokens, cacheTokens, totalTokens, costUsd, errorCount, successRate, avgDurationMs}`, plus `series[]`, `models[]`, `providerModels[]`, `recentRequests[]` (contracts/app.ts:L2318-2366).
  - Other methods:
    - `getRequestLogs`.
    - `getProviderAccountSnapshots` returns `meters[{label, used, limit, remaining, resetAt, window}]` (L356,L365; app.ts:L397-428). Passing `forceRefresh` hits upstream.
    - The same RPC also exposes write methods, such as `resetOverviewStatistics`.
  
  **7. Bifrost** (@bfc0287)
  - Port 8080 (transports/bifrost-http/server/server.go:L68); base path `/api`. Admin-only; virtual keys are not accepted on `/api`.
  - **Auth** (handlers/middlewares.go):
    - With dashboard auth on: `Authorization: Basic admin:pass` or `Bearer <session token>` (L2410-2422,L2712-2740).
    - With dashboard auth off, the open-source build still locks `/api`. You need `X-Bifrost-Setup-Token` (the `setup_token` config value or `BIFROST_SETUP_TOKEN`), otherwise 403 (L2512-2560).
  - **Query params:** `start_time` and `end_time` (RFC3339), `period`, `timezone`, `bucket_size`, `providers`, `models`, `virtual_key_ids`, `status` (handlers/logging.go:L1199-1255).
  - **GET `/api/logs/stats`** returns `total_requests`, `success_rate`, `average_latency`, `prompt_tokens`, `completion_tokens`, `total_tokens`, `total_cost` (framework/logstore/tables.go:L329-342).
  - **Histograms:**
    - `/api/logs/histogram`: `{buckets[timestamp, count, success, error]}`.
    - `/histogram/tokens`.
    - `/histogram/cost`: `{total_cost, by_model}`.
    - `/histogram/models`: `{by_model{total, success, error}}`.
    - `/histogram/latency` and `/histogram/cost/by-provider`.
    - Sources: logging.go:L552-582; tables.go:L2730-2815.
  - Also `/api/logs/dashboard` (tables.go:L3323) and `/api/logs`, which is paginated.
  - **Quota:** only Bifrost's own virtual-key budgets, via `/api/governance/virtual-keys` (governance.go:L2012) and `/api/governance/users/me/limits` (userlimits.go:L36). Nothing for upstream accounts.
  
  **8. OpenRouter** (cloud; docs, not source)
  - **GET `https://openrouter.ai/api/v1/key`** works with any API key. Returns `data.{usage, usage_daily, usage_weekly, usage_monthly, limit, limit_remaining, limit_reset, byok_usage*, free_model_daily_requests{used,limit,remaining}}`.
  - **GET `/api/v1/credits`** needs a management key. Returns `data.{total_credits, total_usage}`.
  - **GET `/api/v1/activity?date=YYYY-MM-DD&api_key_hash=…`** needs a management key and covers the last 30 complete UTC days.
    - Returns `data[{date, model, provider_name, usage (USD), requests, prompt_tokens, completion_tokens, reasoning_tokens, cached_tokens, byok_usage_inference}]`.
  
  **9. Vercel AI Gateway** (cloud; docs)
  - Base `https://ai-gateway.vercel.sh/v1`, header `Authorization: Bearer <AI Gateway API key>` (an OIDC token also works).
  - **GET `/credits`** returns `{balance, total_used, token_pass{remaining, resets_at}}`, as USD strings.
  - **GET `/report`**, params `start_date`, `end_date`, `group_by=day|model|provider|user|tag|api_key_name`, `date_part=day|hour`, `api_key_id=self`.
    - Returns `results[{day|model|…, total_cost, market_cost, input_tokens, output_tokens, cached_input_tokens, reasoning_tokens, request_count}]`.
    - Pro/Enterprise only, and each query is billed ($5 per 1,000), so don't poll it.
  
  **10. Portkey, Helicone, free-claude-code**
  - **Portkey:**
    - The open-source gateway (Portkey-AI/gateway @669825c, port 8787, src/start-server.ts:L19) has no usage API, only a live SSE stream at `GET /log/stream` (L89).
    - The cloud or self-hosted control plane has **GET `https://api.portkey.ai/v1/analytics/graphs/{cost,tokens,requests}`** with header `x-portkey-api-key`. `time_of_generation_min` and `time_of_generation_max` are required. Returns `{summary{total,avg}, data_points[{timestamp,total,avg}]}`, cost in cents (docs).
  - **Helicone:** the query API is POST-only (`/v1/request/query-clickhouse`; self-hosted Jawn on :8585, docs), so there is no simple GET read.
  - **free-claude-code** (@c75de5a): **confirmed, it has no usage API.**
    - Port 8082 (src/free_claude_code/config/settings.py:L365).
    - Routes: POST `/v1/messages`, `/v1/chat/completions`, `/v1/responses`, `/v1/messages/count_tokens`; GET `/` and `/health` (api/routes.py:L69-401). Plus loopback-only `/admin/api/*` for config, status and integrations (api/admin_routes.py:L106-496).
    - `/admin/api/status` returns only config and state, no usage (runtime/application.py:L387-403).
