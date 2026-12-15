# Incident runbook: GenAI capability

## 1. Triage (first 15 minutes)

| Symptom | Check first | Where |
| --- | --- | --- |
| Many 401 errors | Key rotated or wrong; Key Vault secret out of date | Traces: `status=AuthenticationError`; portal: Keys and Endpoint |
| Many 429 errors | Tokens-per-minute quota hit; a load spike or a runaway agent loop | Portal: Metrics > Requests by StatusCode; Foundry > Deployments > quota |
| Latency p95 high | Long prompts (context size), large `max_tokens`, region busy | Traces: tokens per call; portal: Time to Response |
| Fallback rate high | Primary region degraded | Traces: `endpoint=secondary`; Azure Status page |
| Cost spike | One feature or user calling in a loop; cache off; long contexts | Dashboard: cost by feature and user |
| Answers wrong, no errors | Index stale or changed; prompt changed; model version changed | Run `m5_eval/demo1_rag_eval.py` and the release gate |
| content_filter events | Legitimate text tripping the filter, or attack attempts | Traces: `status=content_filter`; Foundry content filter settings |

## 2. Contain

- Switch routing in `common/gateway_config.json` (e.g. put `secondary` first).
- Turn on the exact cache (`LLM_CACHE=on`) for repeated queries.
- Lower `max_tokens` or `k` (retrieved chunks) for the affected task.
- Disable the misbehaving feature (feature flag) rather than the whole service.

## 3. Recover and verify

- Re-run the golden set evaluation and the release gate before re-enabling.
- Confirm in the portal that error and 429 counts have returned to normal.

## 4. Review (within 3 working days)

- Timeline, impact (users, answers affected, cost), root cause, what detected it, what would have detected it sooner.
- Add a test case to the golden set or an SLO if this failure was not covered.
