Source: CodexBar @ fb5adb1a. Citations are relative to BASE = https://github.com/steipete/CodexBar/blob/fb5adb1a53ef4e30bb6e76405c470d92de2103ac/
- P/ = Sources/CodexBarCore/Providers/
- JS/ = Sources/CodexBarCore/Resources/Plugins/
- A bare filename in a citation is in the same folder as the cite before it.
- JS plugins declared with `auth:{type:"bearer"}` send `Authorization: Bearer <key>`.
- CodexBar's browser-cookie import, Keychain, cookie caches and session refresh are `#if os(macOS)` only; on Linux it uses env vars, pasted cookies, local files or CLIs.
- Line ranges come from grep -n/sed -n; about 15 re-checked, all matched.
- API-key providers: CodexBar has no refresh or expiry handling and writes nothing to official credential files. Key lifetime is UNVERIFIED for Copilot, Warp, Amp, Ollama and Codebuff.
- Coverage: CodexBar, plus gemini-cli, kimi-code, freebuff and CopilotChat.nvim source; no other monitors. Gaps: auggie and Amp CLI token stores.

VERDICTS
- API key: Copilot (a GitHub token), Kimi, Warp, xAI, z.ai, Moonshot, MiniMax (sk-cp key only), DeepSeek, OpenRouter, Factory, Amp, Ollama, Codebuff.
- Stored token, readable until it expires: Cursor, Gemini CLI, Kimi CLI, Kiro, Grok CLI.
- Local only: JetBrains (an XML file), Antigravity (the running language server).
- Pasted cookie only: Perplexity, Mistral, Augment. CodexBar's Augment provider is macOS-only.
- NO read-only quota path: Vertex AI (needs a refresh every time), Groq (exposes no quota).

CURSOR — stored token, expires
- Cred: either of these:
  - `${XDG_CONFIG_HOME:-~/.config}/Cursor/User/globalStorage/state.vscdb`, table `ItemTable`, key `cursorAuth/accessToken`. Open with SQLITE_OPEN_READONLY, falling back to `?immutable=1`.
  - `~/.config/cursor/auth.json` → `accessToken` (written by cursor-agent).
  - Values prefixed `cursor-safe-storage:v1:` are decrypted only on macOS. Whether Linux Cursor stores a plain JWT is UNVERIFIED.
- Req: `GET https://cursor.com/api/usage-summary`
  - Header: `Cookie: WorkosCursorSessionToken=<JWT sub after "|">%3A%3A<jwt>`
  - Also: `/api/auth/me`. Unified plans: `/api/dashboard/v2/usage-status?scope=user`.
- Fields:
  - Plan: `membershipType`. Monthly reset: `billingCycleEnd`.
  - `individualUsage.plan.{used,limit,remaining}` (cents) and `plan.totalPercentUsed`.
  - Unified plans: `monthlyUsage.{usedCents,limitCents,resetsAt}`.
- Expiry: used only while JWT `exp` is more than 60 s away. Never refreshed; nothing written on Linux. JWT lifetime UNVERIFIED.
- Src: P/Cursor/CursorAppAuth.swift#L130-L142,#L249-L329,#L375-L404; CursorStatusProbe.swift#L1204-L1340; CursorUnifiedUsageStatus.swift#L5-L25

GEMINI CLI — stored token, expires; nothing to read once it has
- Note: CodexBar says Google ended Gemini CLI OAuth for individual, AI Pro and Ultra accounts in June 2026. Workspace and Code Assist Standard/Enterprise still work (P/Gemini/GeminiConsumerTierMigration.swift#L3-L8).
- Cred: `~/.gemini/oauth_creds.json` → `access_token`, `expiry_date` (ms), `id_token` (claims `email`, `hd`).
  - Skip if `~/.gemini/settings.json` `security.auth.selectedType` is `gemini-api-key` or `vertex-ai`.
  - gemini-cli also supports `GEMINI_CLI_HOME` and encrypted storage; CodexBar handles neither.
- Req: `POST https://cloudcode-pa.googleapis.com/v1internal:loadCodeAssist` with Bearer.
  - Body: `{"metadata":{"ideType":"GEMINI_CLI","pluginType":"GEMINI"}}`
  - Returns `cloudaicompanionProject`, `currentTier.id`, `paidTier.name`.
  - Then `POST …/v1internal:retrieveUserQuota` with `{"project":"<id>"}`.
- Fields:
  - `buckets[].{modelId, remainingFraction, resetTime (ISO), tokenType}`. Remaining only, per model. CodexBar hardcodes a 24h window.
  - Plan: `paidTier.name`, otherwise mapped from the tier id.
- Expiry: lifetime about 1h (UNVERIFIED). CodexBar DOES refresh (`grant_type=refresh_token`, client id scraped from gemini-cli's oauth2.js) and REWRITES oauth_creds.json — do not copy that.
  - gemini-cli rewrites the file on its `tokens` event: google-gemini/gemini-cli@47337ee1 packages/core/src/code_assist/oauth2.ts#L143-L151,#L828-L891.
  - That a refresh fires that event is google-auth-library behaviour: UNVERIFIED.
- Src: P/Gemini/GeminiStatusProbe.swift#L189-L194,#L288-L311,#L339-L356,#L454-L470,#L803-L884,#L886-L998

ANTIGRAVITY — local process only, needs the app or IDE running
- Discovery:
  - Process: `ps -ax -o pid=,command=`, looking for `language_server*` with an antigravity marker in `--app_data_dir`.
  - CSRF: the `--csrf_token` argument. The env-var fallback `ANTIGRAVITY_SERVER_CSRF_TOKEN` is macOS-only; reading `/proc/<pid>/environ` on Linux is UNVERIFIED.
  - Port: `lsof`, or `/proc/<pid>/fd` matched against `/proc/<pid>/net/tcp{,6}`. The TLS cert is self-signed; CodexBar tries https, then http.
- Req: `POST https://127.0.0.1:<port>/exa.language_server_pb.LanguageServerService/RetrieveUserQuotaSummary`
  - Headers: `Connect-Protocol-Version: 1`, `X-Codeium-Csrf-Token`, JSON content type.
  - Body: `{"forceRefresh":true}`. `GetUserStatus` returns email and plan.
- Fields:
  - `groups[].buckets[].{bucketId, remainingFraction, resetTime, window}`, where window is 5h/session or weekly.
  - `userStatus.email`, `userStatus.userTier.name`.
- Avoid: CodexBar's `agy` CLI spawn, and its OAuth fallback, which refreshes and writes `~/.codexbar/antigravity/oauth_creds.json` (P/Antigravity/AntigravityOAuthCredentialsStore.swift#L437-L443). Whether Antigravity runs on Linux, and its binary names there, are UNVERIFIED.
- Src: P/Antigravity/AntigravityStatusProbe.swift#L1108-L1132,#L1225-L1297,#L1575-L1598,#L1708-L1738; AntigravityQuotaSummaryParser.swift#L104-L172; AntigravityStatusProbe+PortDetection.swift#L53-L171

VERTEX AI — NO read-only path
- Why: ADC user files hold only a `refresh_token`. CodexBar always calls `POST oauth2.googleapis.com/token` (`grant_type=refresh_token`), keeps the result in memory and writes nothing.
- Cred: `$GOOGLE_APPLICATION_CREDENTIALS` or `~/.config/gcloud/application_default_credentials.json`. Project from `configurations/config_default` or `GOOGLE_CLOUD_PROJECT`.
- Req: `GET https://monitoring.googleapis.com/v3/projects/{p}/timeSeries`
  - Metrics: `serviceruntime.googleapis.com/quota/allocation/usage` and `quota/limit`.
  - Filter: `resource.type=consumer_quota`, `service=aiplatform.googleapis.com`.
- Fields: no reset time and no plan. CodexBar discards the computed %.
- Src: P/VertexAI/VertexAIOAuth/VertexAIOAuthCredentials.swift#L30-L34,#L67-L109; VertexAITokenRefresher.swift#L41-L99; VertexAIUsageFetcher.swift#L69-L78,#L216-L253

GITHUB COPILOT — GitHub token the user enters (`COPILOT_API_TOKEN`), or the token Copilot plugins store
- Cred:
  - CodexBar's device flow (client `Iv1.b507a08c87ecfe98`) mints a new token, so it is not read-only (P/Copilot/CopilotDeviceFlow.swift#L9-L10).
  - Stored token: `${XDG_CONFIG_HOME:-~/.config}/github-copilot/{hosts,apps}.json`, an entry whose key contains `github.com`, field `oauth_token`. This is read by the third-party CopilotChat.nvim@2b7da97d lua/CopilotChat/config/providers.lua#L115-L126,#L146-L161, not by CodexBar.
  - Whether current official clients still write those files is UNVERIFIED; copilot.lua's changelog says its language server no longer uses apps.json.
- Req: `GET https://api.github.com/copilot_internal/user`
  - `Authorization: token <t>`
  - `Editor-Version: vscode/1.96.2`
  - `Editor-Plugin-Version: copilot-chat/0.26.7`
  - `User-Agent: GitHubCopilotChat/0.26.7`
  - `X-Github-Api-Version: 2025-04-01`
- Fields:
  - Plan: `copilot_plan`. Monthly reset: `quota_reset_date`.
  - `quota_snapshots.{premium_interactions,chat}.{entitlement, remaining, percent_remaining, unlimited}`.
  - Free tier: `monthly_quotas` / `limited_user_quotas`.
- Expiry: no expiry handling in CodexBar.
- Src: P/Copilot/CopilotUsageFetcher.swift#L60-L149; Sources/CodexBarCore/CopilotUsageModels.swift#L315-L363

JETBRAINS AI — local file only, no network
- File: `~/.config/JetBrains/<IDE><ver>/options/AIAssistantQuotaManager2.xml`, options `quotaInfo` and `nextRefill` (HTML-escaped JSON).
  - Fresher data: `~/.cache/JetBrains/<IDE><ver>/log/idea.log` lines `QuotaManager2Impl - New quota state is:`.
- Fields:
  - `quotaInfo.{type, current (used), maximum, until}`, `tariffQuota.{current,maximum,available}`.
  - `topUpQuota`: 100000 units = 1 credit.
  - `nextRefill.next`: the monthly reset.
- Src: P/JetBrains/JetBrainsIDEDetector.swift#L80-L125; JetBrainsQuotaLogReader.swift#L11-L93; JetBrainsStatusProbe.swift#L254-L337

WARP — API key (`WARP_API_KEY`, `wk-…`)
- Req: `POST https://app.warp.dev/graphql/v2?op=GetRequestLimitInfo`
  - Headers: Bearer, `x-warp-client-id: warp-app`, `x-warp-os-*` (hardcoded "macOS").
  - `User-Agent: Warp/1.0` is required; without it the server returns 429.
- Fields:
  - Monthly: `data.user.user.requestLimitInfo.{isUnlimited, requestLimit, requestsUsedSinceLastRefresh, nextRefreshTime}`.
  - `bonusGrants[].{requestCreditsRemaining, expiration}`.
  - No plan name.
- Src: P/Warp/WarpUsageFetcher.swift#L132-L205,#L259-L310

PERPLEXITY — pasted cookie only
- Cookie: `__Secure-authjs.session-token` (or a next-auth variant; chunked `.0`/`.1`).
- Req: `GET https://www.perplexity.ai/rest/billing/credits?version=2.18&source=default`, with Origin, Referer `…/account/usage` and a browser UA.
- Fields (cents): `balance_cents`, `total_usage_cents`, `renewal_date_ts` (monthly), `credit_grants[].{type, amount_cents, expires_at_ts}`.
- Src: JS/perplexity.js#L12-L17,#L56-L63,#L99-L186

XAI — Management API key plus `XAI_TEAM_ID`. Balance and spend only, no quota window.
- Req: `GET https://management-api.x.ai/v1/billing/teams/{team}/prepaid/balance` → `total.val` (string cents, sign inverted).
  - `…/postpaid/invoice/preview` → `coreInvoice.amountAfterVat`.
- Src: JS/xai.js#L4-L102
- Grok consumer (SuperGrok): reads `~/.grok/auth.json` → `key` and `expires_at`.
  - Req: `GET https://cli-chat-proxy.grok.com/v1/billing?format=credits` with Bearer and `x-xai-token-auth: xai-grok-cli`.
  - Fields: `config.creditUsagePercent`, `config.currentPeriod.{start,end}`.
  - Expiry: about 7 days per docs only, UNVERIFIED. CodexBar parses `refresh_token` but never uses it and skips expired tokens.
  - Src: P/Grok/GrokAuth.swift#L116-L210; GrokCreditsProxyFetcher.swift#L7-L184

Z.AI — API key (`Z_AI_API_KEY`; China BigModel: `BIGMODEL_API_KEY`/`ZHIPU_API_KEY`)
- Req: `GET https://api.z.ai/api/monitor/usage/quota/limit` (China: `open.bigmodel.cn`) with Bearer.
- Fields: `data.limits[]`:
  - `type`: TOKENS_LIMIT or TIME_LIMIT.
  - Window = `number` × `unit` (1 day, 3 hour, 5 minute, 6 week). The shortest token window is 5h; the longest is weekly. TIME_LIMIT is the monthly MCP quota.
  - `percentage` (int, used), `usage` (= limit), `currentValue` (used), `remaining`, `nextResetTime` (epoch ms).
  - Plan: `data.planName` / `packageName`.
- Src: JS/zai.js#L33-L124,#L180-L199

KIMI CODE — API key preferred (`KIMI_CODE_API_KEY`)
- CLI token: readable, but short-lived.
  - File: `~/.kimi-code/credentials/kimi-code.json` (or `$KIMI_CODE_HOME`) → `access_token`, `expires_at` (seconds).
  - Lifetime UNVERIFIED; docs only say about 15 min.
  - The official kimi-code refreshes it and rotates `refresh_token`; never refresh it.
  - CodexBar uses this token only against `api.kimi.com`. It sends `X-Msh-Platform/Version/Device-Id/...` headers; whether they are required is UNVERIFIED.
  - CodexBar creates `~/.kimi-code/device_id` if missing; do not.
- Req: `GET https://api.kimi.com/coding/v1/usages` (international: `api.kimi.ai`) with Bearer.
- Fields:
  - `usages.{limit_5h, limit_7d, limit_month_total, limit_month_code}.{used_ratio (0-1), reset_time (ISO)}`.
  - Legacy weekly: `usage.{limit,used,remaining,resetTime}`.
  - Plan: `user.membership.level`.
- Src: P/Kimi/KimiSettingsReader.swift#L62-L131,#L163-L190; KimiUsageFetcher.swift#L214-L238; KimiModels.swift#L7-L133; official MoonshotAI/kimi-code (HEAD 06b2ad6f, fetched 2026-12-09) packages/oauth/src/storage.ts#L41-L84, oauth-manager.ts#L30-L38

MOONSHOT — API key (`MOONSHOT_API_KEY`)
- Req: `GET https://api.moonshot.ai/v1/users/me/balance` (China: `.cn`).
- Fields: `data.{available_balance, cash_balance, voucher_balance}`, in USD or CNY by host.
- Src: JS/moonshot.js#L4-L60

MINIMAX — API key, Coding/Token Plan key (`sk-cp-…`) only
- Req: `GET https://api.minimax.io/v1/token_plan/remains`, falling back to `/v1/api/openplatform/coding_plan/remains`. China: `api.minimaxi.com`. Bearer.
- Fields: `data.model_remains[]`:
  - `current_interval_total_count` (limit).
  - `current_interval_usage_count` = REMAINING, not used.
  - `start_time` / `end_time` (ms or s): a 5h window.
  - Weekly: `current_weekly_total_count`, `current_weekly_usage_count`, `weekly_end_time`.
  - Plan: `current_subscribe_title`. Auth error: `base_resp.status_code` 1004.
- Src: P/MiniMax/MiniMaxAPIRegion.swift#L7-L72; MiniMaxModelRemains.swift#L22-L101; MiniMaxUsageFetcher.swift#L101-L198

DEEPSEEK — API key
- Req: `GET https://api.deepseek.com/user/balance`
- Fields: `is_available`, `balance_infos[].{currency, total_balance, granted_balance, topped_up_balance}` (decimal strings).
- Src: P/DeepSeek/DeepSeekUsageFetcher.swift#L8-L30,#L938-L990

OPENROUTER — API key
- Req: `GET https://openrouter.ai/api/v1/credits` → `data.total_credits`, `total_usage` (USD).
- Req: `GET /api/v1/key` → `data.limit`, `limit_remaining`, `limit_reset` (daily/weekly/monthly), `usage_daily`/`weekly`/`monthly`. No reset timestamp.
- Src: JS/openrouter.js#L58-L142

FACTORY (DROID) — API key (`FACTORY_API_KEY`, or that line in `~/.factory/.env`)
- Req: `GET https://api.factory.ai/api/billing/limits`
  - Headers: Bearer, `Origin: https://app.factory.ai`, `x-factory-client: web-app`.
- Fields:
  - `limits.standard.{fiveHour,weekly,monthly}.{usedPercent, windowEnd}`, `extraUsageBalanceCents`.
  - Legacy: `/api/organization/subscription/usage` → `usage.standard.{userTokens, totalAllowance, usedRatio}`.
  - Plan: `/api/app/auth/me` → `organization.subscription.orbSubscription.plan.name`.
- WorkOS refresh and session writes are macOS-only; skip them.
- Src: P/Factory/FactoryStatusProbe.swift#L154-L283,#L1059-L1182; FactorySettingsReader.swift#L4-L47

AMP — API key (`AMP_API_KEY`) or the `amp usage` CLI
- Req: `POST https://ampcode.com/api/internal?userDisplayBalanceInfo` with Bearer.
  - Body: `{"method":"userDisplayBalanceInfo","params":{}}`
- Fields: `result.displayText` is free text, parsed with regex, e.g. `Amp Free: $X / $Y remaining (replenishes +$Z/hour)` or `Individual credits: $X remaining`.
- The CLI's own token location is UNVERIFIED.
- Src: P/Amp/AmpUsageFetcher.swift#L246-L257,#L413-L426; AmpUsageParser.swift#L20-L165

OLLAMA — API key (`OLLAMA_API_KEY`)
- Req: `GET https://ollama.com/api/balance` with Bearer.
- Fields:
  - 5h: `included.session.{remaining_percent, resets_at}`.
  - Weekly: `included.weekly.{…}`.
  - Otherwise monthly: `included.{allowance_usd, balance_usd, period.until}`.
  - Credits: `purchased.balance_usd`.
  - docs/providers.md says the key "verifies access" only. The source does parse these windows, so the source wins.
- Src: JS/ollama-api.ts#L4-L75

CODEBUFF — API key (`CODEBUFF_API_KEY`) or a CLI-stored token
- Token file: `~/.config/manicode/credentials.json` → `default.authToken`. The official CLI has no refresh flow.
- Caveat: newer Freebuff builds may keep the token in Secret Service (service `freebuff-cli`), leaving `tokenStore:"keychain"` in the file (CodebuffAI/freebuff@479f28df cli/src/utils/auth-token-store.ts#L1-L22,#L100-L111).
- Req: `POST https://www.codebuff.com/api/v1/usage` with Bearer → `usage`, `quota`, `remainingBalance`, `next_quota_reset` (credits).
- Req: `GET /api/user/subscription` → `subscription.displayName`, `rateLimit.{weeklyUsed, weeklyLimit, weeklyResetsAt}`.
- Src: P/Codebuff/CodebuffSettingsReader.swift#L7-L53; CodebuffUsageFetcher.swift#L158-L283

AUGMENT — pasted cookie only; CodexBar's provider is macOS-only (its Linux stub throws)
- Req: `GET https://app.augmentcode.com/api/credits` → `usageUnitsRemaining`, `usageUnitsConsumedThisBillingCycle`, `usageUnitsAvailable`.
- Req: `/api/subscription` → `planName`, `billingPeriodEnd`.
- Cookies: `session`, `_session`, `web_rpc_proxy_session`.
- auggie's local token location is UNVERIFIED.
- Src: P/Augment/AugmentStatusProbe.swift#L4,#L17-L22,#L121-L168,#L455-L497

KIRO — stored token, expires; kiro-cli refreshes it
- Cred: `${XDG_DATA_HOME:-~/.local/share}/kiro-cli/data.sqlite3`, opened read-only.
  - `auth_kv` key `kirocli:odic:token` ("odic" is sic, verbatim in the source; fallback `kirocli:social:token`) → `access_token`.
  - `state` key `api.codewhisperer.profile` → `arn`.
- Req: `POST https://codewhisperer.us-east-1.amazonaws.com/` (EU: `q.eu-central-1`)
  - Headers: `X-Amz-Target: AmazonCodeWhispererService.GetUsageLimits`, `Content-Type: application/x-amz-json-1.0`, Bearer.
  - Body: `{"profileArn":…}`
- Fields: from `usageBreakdownList[resourceType=CREDIT]`:
  - `usageLimitWithPrecision`, `currentUsageWithPrecision`, `nextDateReset` (epoch s), `bonuses[]`. Monthly.
- Expiry: lifetime and the expiry field name are UNVERIFIED. CodexBar never refreshes. Skip its `kiro-cli` subprocess fallback (whoami, chat /usage), which may make the CLI refresh and rewrite its own database (comment at P/Kiro/KiroStatusProbe.swift#L437).
- Src: P/Kiro/KiroUsageLimitsAPI.swift#L97-L170,#L220-L289,#L387-L416

GROQ — NO read-only quota path
- The API key only reaches enterprise Prometheus rate metrics (`api.groq.com/v1/metrics/prometheus/...`); standard keys get 404, and there is no limit.
- Console spend needs a Stytch session refresh, and returns spend history, not quota.
- Src: P/Groq/GroqUsageFetcher.swift#L130-L197; GroqConsoleStytch.swift#L15-L93

MISTRAL — pasted cookie only (`ory_session_*` and `csrftoken`, plus header `X-CSRFTOKEN`); no API-key path in the source
- Req: `GET https://admin.mistral.ai/subscription` (HTML) → `budget.{api_budget,vibe_budget}.{usage_percentage, initial_budget, reset_at}` (monthly).
- Req: `console.mistral.ai/api-ui/trpc/billing.vibeUsage?batch=1` → `usage_percentage`, `reset_at`.
- Src: P/Mistral/MistralUsageFetcher.swift#L16-L129; MistralSubscriptionBudgetParser.swift#L24-L137
