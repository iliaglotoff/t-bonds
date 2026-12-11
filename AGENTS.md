# T-Bonds repository instructions

## Mobile/backend boundary

Before changing backend HTTP routes, requests, response DTOs, native decoders, or SSE:

1. Read `api/README.md`; preserve the released `/v1` paths, methods, field types, nullability, authentication, error statuses, confirmation requirements, revision semantics, and stream framing.
2. Keep wire DTOs in `backend/bond_agent/api_v1.py` separate from changing domain/provider/storage models. Use a v1 adapter when internals change. Do not replace typed responses with arbitrary dictionaries.
3. Additive changes require exporting `api/openapi-v1.json`, extending shared fixtures, syncing the Swift resource, and passing backend + native contract tests. Never regenerate the schema to hide an incompatible change; keep v1 and add v2 when necessary.
4. Run `python tools/check_api_contract.py` and `pytest tests` from `backend`. If the API/native boundary changed, also run the `BondAgentKit` package tests on an iOS simulator. CI compares the previous Git contract, not just the current exported file.
5. Opaque `/v1/state` snapshots must round-trip unknown nested fields. Never replay trading POSTs after a transient failure; preserve human confirmation and existing request identity checks.

## Repository and entry points

T-Bonds is a Russian-language bond portfolio assistant. The native app covers investor onboarding, the portfolio, chat, order review, issuer news and monitoring. Start with [the product overview](README.md). This repository is the public portfolio edition. Use the root README for local setup.

| Area | Start here | Responsibility |
| --- | --- | --- |
| iPhone | [iOS guide](ios/README.md), [BondAgentKit](ios/BondAgentKit), [DemoApp](ios/DemoApp) | Swift package with product UI, state, native client and host integration. DemoApp hosts the package. UI changes require a new app build. |
| HTTP and chat | [mobile_api.py](backend/mobile_api.py), [agent.py](backend/bond_agent/agent.py), [trade_intent.py](backend/bond_agent/trade_intent.py) | FastAPI, authenticated account context, streaming chat, intent classification and dispatch. |
| Investment rules | [portfolio_builder.py](backend/bond_agent/portfolio_builder.py), [rebalance_policy.py](backend/bond_agent/rebalance_policy.py), [rebalancing guide](docs/rebalancing.md) | Deterministic allocations, lots, pricing and eligibility. The declaration supplies investor constraints. |
| Accounts and orders | [sandbox_provisioning.py](backend/bond_agent/sandbox_provisioning.py), [trading.py](backend/bond_agent/trading.py), [orders.py](backend/bond_agent/orders.py) | Personal sandbox accounts, access checks, drafts, confirmation and order history. |
| Knowledge and tools | [mcp_gateway.py](backend/bond_agent/mcp_gateway.py), [rag.py](backend/bond_agent/rag.py), [prompts.py](backend/bond_agent/prompts.py) | Allowed broker reads, Qdrant search with local embeddings, and the model's instructions. |
| Background work | [alert_worker.py](backend/bond_agent/alert_worker.py), [alerts.py](backend/bond_agent/alerts.py), [apns.py](backend/bond_agent/apns.py) | Sandbox monitoring and APNs delivery, account-scoped events, deduplication, quiet hours and APNs outbox delivery. |
| News and risk | [bond_news.py](backend/bond_agent/bond_news.py), [news_radar.py](backend/bond_agent/news_radar.py), [radar guide](backend/radar/README.md) | Public collection, links to the user's holdings, measured spreads and prospective forecast evaluation. |

## Decisions to preserve

- **Accounts and money.** Registration schedules creation of a sandbox account for the individual user. Honour account ownership, active mode and request identity throughout a workflow. Verify funds, positions, available lots and execution conditions using the selected account. A real account uses a separate server token, owner binding, configured permissions and manual confirmation of every order. It accepts the same order types as the sandbox (market, limit, best price) and has no per-order amount cap. Use the sandbox for end-to-end trading tests.
- **Trade flow.** A chat message can prepare a buy, sale or rebalance basket. Read the confirmed profile first. The controller submits an order after explicit human confirmation. On uncertain execution, reconcile the original request with broker state. Keep limit, best-price and market orders distinct, including their price guarantees. Use decimal calculations and distinguish lots, units, price points, rubles and accrued interest.
- **Language models.** OpenRouter handles chat and research. Inspect the effective configuration before attributing a response or a charge to a model. The example configuration selects `openai/gpt-4o-mini`; fallbacks and paid-model permission are configurable. `TRADE_INTENT_MODE` supports `off`, `shadow` and `active`. [llm/](llm/README.md) is a separate T-Pro/vLLM setup for slot extraction. Local news classifiers have their own lifecycle.
- **Storage and caching.** The Compose stack uses PostgreSQL and a one-shot migration service. Some local caches and legacy/test paths still use SQLite. Qdrant stores the knowledge index. Shared caches and the RAG ingestion queue hold public material. Keep authenticated data scoped by user, environment and account. Invalidate affected portfolio or order views after mutations. See [loading and cache behaviour](docs/loading-performance.md) and [migration and monitoring](docs/monitoring-settings.md).
- **Secrets.** Configuration names and defaults are in [.env.example](.env.example) and [config.py](backend/bond_agent/config.py). Use the host's existing secret files and restricted mounts. Keep passwords, tokens, APNs keys, brokerage data and unredacted environment dumps out of Git, chat, fixtures and logs.

## Issuer news and notifications

The optional `news-radar` Compose profile reads public sources every 30 minutes. The worker writes an atomic `latest.json` to a named volume. The API and alert worker mount that volume read-only. The API joins public news to portfolio holdings when serving the request. The monitoring worker creates an `issuer_news` event for an eligible sandbox account with monitoring enabled. Check issuer matching, publication time, source URL, snapshot freshness and the date of the market observation when investigating a missing annotation. APNs acceptance and confirmed receipt on an iPhone are separate checks.

[manifest.json](backend/radar/manifest.json) defines the covered issues, OFZ comparison universe, features and thresholds. Marian translates Russian headlines, BondBERT scores sentiment, and CatBoost estimates a spread increase of at least 50 basis points within five trading sessions. Compare with the market-only model. User-facing alerts report observed publications. Forecasts are recorded in a separate shadow ledger. The issue window is before 07:00 Moscow on the calendar day after the session. Outcomes need five later sessions of quotes. An empty ledger immediately after deployment is possible. Use `python -m radar.run --report` inside the radar container.

The Monitoring tab also shows an archive of the publications the radar has already processed. `GET /v1/agent/news-archive` serves the issuer-matched entries of the snapshot for 30 days, newest first, from public data only. The app matches them to holdings by ISIN. The archive is read-only: it is not a signal, it has no decision, and it stays out of the tab's summary. The API image carries `radar/manifest.json` for issuer names.

The existing [credit radar](backend/bond_agent/credit_radar.py) is a separate rule. It compares four-week changes in issuer spreads against a corporate-market benchmark. The news model uses a duration-matched OFZ benchmark and a five-session horizon. Keep event types, benchmarks and metrics distinct in explanations and tests.

## Trade-proposal pushes for the production owner

The API background pass queues one push for each new trade proposal on the production owner's selected account. See [the rules](docs/monitoring-settings.md) and [proposal_push.py](backend/bond_agent/proposal_push.py). The `trade_proposal` row in `alert_events` only carries the push. Keep it out of the feed. A tap returns the proposal itself to the owner, in production mode, for the originating account. The push text names no instruments or amounts. Preserve manual confirmation: the push never submits or confirms an order.

## Where to investigate user reports

- Wrong chat action or repeated generic error: trace the selected account and mode, intent classification, available read tools, the broker response and the resulting draft. Preserve source instrument identifiers when resolving follow-ups such as “sell this” or “sell everything”. Verify what actually ran before attributing an error to the broker.
- Incorrect valuation or rebalance: follow the inputs from authenticated holdings and market data through the policy and the order controller. Check effective rating threshold, free cash, blocked lots, active orders, quote freshness and recently prepared legs. Use [order editor QA](docs/order-editor-qa.md) for confirmation edge cases.
- Slow tabs or missing charts: trace Swift state and task cancellation, cache keys, repeated HTTP calls and provider latency separately. Public quote history can be reused across users. Account balances and order state require their own freshness rules.
- Unexpected model or charge: first inspect the model named by the relevant request, fallback sequence and task (chat, classification, research or embeddings). The default model in a health response does not identify every generation.
- A news item missing from a chat answer or an alert (the app has no separate news tab; the chat and Monitoring are the entry points): check [news methodology](docs/bond-news.md), direct issuer matching, date and available trading sessions. A published article, an observed price change and a later forecast outcome have different timestamps.

## Development checks

Run the backend checks from `backend/` using the project's Python environment:

```sh
python tools/check_api_contract.py
python -m pytest tests
```

[CI](.github/workflows/api-contract.yml) also compares the contract with the base revision, verifies the shared JSON fixture and runs the Swift package tests with an available iPhone simulator. For customer-reported issues, reproduce the same entry point, user scope, trading mode, API revision and iOS build. For alerts, distinguish an event written to the feed, APNs accepting it, and the device actually displaying it.

## Weekly issuer-risk feed

The `weekly-signals` Compose service reads closed Friday MOEX boards and projects issuer observations onto personally owned sandbox accounts and the configured production owner's linked accounts. See [the signal algorithm, iOS integration and acceptance procedure](docs/weekly-issuer-signals.md). The implementation lives in [bond_agent/weekly](backend/bond_agent/weekly). Keep the weekly downgrade target, the legacy four-week credit radar and the five-session news radar distinct.

Match held ISINs against the issuer directory. Keep one informational card per account, issuer and Friday. Preserve the user-wide 28-day push clock across devices, accounts, both brokerage modes and process restarts. Queue only for active subscriptions and respect quiet hours. For a push tap, authorize the originating account before returning the event. Preserve manual confirmation for all trading. Never import replay signals as current observations. Validate replay parity, portfolio isolation, duplicate suppression, APNs acceptance and device receipt separately.
