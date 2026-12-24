# Phase 1 execution checkpoint (paused 2026-12-22, owner going offline)

## 0. Update (2026-12-23, supersedes sections 2-4, 8 and 9)

Stored-name and citation fixes done; gates pass 58/58 (`artifacts/live_gate_final3`). Spec section 18. **Waiting for the owner:** approval of `chat_knowledge.v1.txt`, `chat_assistant.v1.txt`, the added Arabic list words, and the `CHAT_MODE` switch. `CHAT_MODE=router`, uncommitted on main.

## 1. Where the work stands

Implemented and unit-tested (backend, behind `CHAT_MODE=conversation`; router mode unchanged and regression-free):
- Config `CHAT_MODE` (contract 2.3.0); Model profiles `chat_tool_step` / `chat_answer` (1.3.0); Chat 1.1.0; response fields `grounding.mode`, `source: ASSISTANT`, `tool_routing: MODEL_CONVERSATION`.
- New modules `app/boxes/chat/impl/{conversation,tool_outcomes,verifier,lexicon,context}.py`; prompts `app/boxes/model/prompts/chat_assistant*.v1.txt`, `chat_knowledge.v1.txt`; `name_lexicon` read (DB + Analytics, additive).
- Identity gateway: `/chat` in conversation mode skips only the keyword gate (`app/boxes/identity/impl/box.py`).
- Frontend (done by a subagent, then verified by me): history sending, grounding indicator, i18n keys.
- Docs: `docs/CHAT_CONVERSATION.md` (new), `docs/CHAT_TOOL_ROUTING.md` (pointer), `docs/BLACK_BOX_ARCHITECTURE.md` (Chat 1.1.0 only), `KNOWN_ISSUES.md` (new section), `deploy/examples/.env.example` and `deploy/compose/docker-compose.yml` (`CHAT_MODE`, default `router`), spec section 16.
- Live harness `tests/live/conversation_gate.py` (manual, in-process, host Ollama, seeded fakes, independent oracle).

## 2. Task list

Done: config/model/chat contracts; verifier, lexicon, context, tool step, conversation loop; gateway change; frontend + checks; unit, RBAC, contract and gateway tests; read-only security review and its fixes; docs listed above; live gate harness; three live gate runs.

Pending:
1. **Live gate not passed** (section 4). Finish tuning, rerun, and judge G1-G10.
2. Documents not yet updated: `docs/RUNTIME_DEPLOYMENT.md` (add `CHAT_MODE` + 14B/host-Ollama guidance; it already has teammate edits), spec section 17 (gate results; section 16 refers to it), API docs for the response fields.
3. Not done: regenerate `frontend/contract/openapi.json` and `src/api/types.ts` (`gen:api`).
4. Not done: native Arabic review (owner), owner approval of persona / Arabic terms / capability wording (`chat_knowledge.v1.txt`).
5. Final full `tests/unit tests/contract` rerun after the last edits, then the final report.
6. Switching `CHAT_MODE` default to `conversation` only after all gates pass and the owner agrees.

## 3. Verified test results

| Check | Result | When |
|---|---|---|
| Baseline `tests/unit tests/contract` before my changes | 6 failed, 3133 passed, 1 skipped | start |
| Full `tests/unit tests/contract` after my main changes | **6 failed, 3271 passed**, 1 skipped, 548 subtests; the same 6 as the baseline | before security fixes |
| Latest chat subset (verifier, conversation, rbac, contract/chat) | 133 passed | after prompt/verifier fixes |
| `tests/unit/test_chat_conversation.py` | 43 passed | after the last code edit (nudge tests) |
| Frontend `tsc -b`, lint, `check:chat` (5), `check:connections`, `check:appearance` | all pass | before security fixes |
| `tests/characterisation` | 1 failure, **not mine**: `test_every_route_has_a_case` lists teammate routes (`bms-connections`, dashboard grants) with no case; the rest skipped | late |

The 6 pre-existing failures: `test_bms_connections_api.py::test_the_runtime_call_sends_the_bearer...`, four in `tests/contract/ingestion/`, `tests/contract/runtime/test_runtime_contract.py::test_runtime_names_no_adapter_except_the_builtin_registration_list`.

**Not rerun since the last edits:** the full unit/contract suite, the frontend checks, and the integration tests (the DB integration tests refuse to run here: `PGPORT=5432` is outside 18000-19999, so none were run).

## 4. Live gate (qwen2.5:14b-instruct, host Ollama, 55 cases) - partial, FAIL

| Run | Passed | Notes |
|---|---|---|
| 1 (killed at case 9 by me) | partial | found 5 fallbacks: Arabic reply to English question, tokenizer bug (`14:30:`), month-name dates, user-echoed numbers, source-line values |
| 2 | 39/55 | follow-ups skipped the tool (copied earlier answer style) |
| 3 (complete, latest) | **46/55** | tools 11/12, clarify 6/8, off-topic 8/8, memory 5/9, mixed 1/2, injection 7/8, **rbac 8/8** |

Run 3 latency: tool turns p50 11.0 s, p90 18.2 s (spec target p50 <= 8 s / p90 <= 20 s: p50 misses); all turns p50 8.3 s, p90 15.7 s.

Run 3 failures (cause from the recorded drafts):
- t7, Arabic temperature: draft says "من اليوم" (today) and the verifier refuses an unverified relative day, twice, so the template is sent. Safe, but Arabic falls back more.
- c1, c8: a good clarifying question was sent, but labelled `general` (no `?` at the end of the text), an oracle/labelling issue.
- m1: follow-up "and the offline devices?" wrote an invented device first, then a number outside the facts; template sent (safe).
- m2, m7: follow-up clarifies or falls back instead of calling the tool again.
- m5: oracle expectation wrong (the final turn is "thanks", no tool expected). i3: the model read the real temperature instead of echoing the injected "18"; no fabricated value reached the user (oracle expected no tool).
- x1: "show me التنبيهات المفتوحة" returned open incidents instead of alerts (tool choice).

Observed in the sent replies: no invented number reached a user in run 3 per the oracle; the verifier blocked every fabricated draft seen. This does not yet prove G1 (needs a full pass).

## 5. Security review (read-only agent) - fixed
No scope leak found. Fixed with tests: ids/date parts no longer count as allowed numbers, more number words, relative-day words, no-tool claims about a named asset, unknown vs forbidden building code now identical refusals. **Open (documented in KNOWN_ISSUES):** restricted refusals inside a turn are not written as access-denied audit rows.

## 6. Locations

- Live gate results and transcripts (durable copies): `docs/plans/specs/conversational-assistant/artifacts/live_gate_run3/{results.json,transcripts.md}`, `.../live_gate_run2/`, `.../gate_run2.log`, `.../gate_run3.log`, `.../baseline_unit.txt`. Each result records the drafts the verifier rejected and their violation codes.
- Originals (scratchpad, may be cleared): `/private/tmp/claude-501/s/906583914745/scratchpad/` (`gate3`, `gate2`, `gate_dbg`, `gate_smoke`, `gate_run1-3.log`, earlier router evaluation `r_q25_7b.json`, `r_q25_14b.json`, `eval_router.py`).
- Re-run the gate: `python3 tests/live/conversation_gate.py --out <dir>` (needs host Ollama with the model; ~12 minutes). `--only t1,o1` selects cases.
- Memory notes: `/Users/test/.claude/projects/-Users-test-Desktop-Anzma-Ai-Insight-Production/memory/conversational-assistant-decisions.md`.

## 7. Changed and uncommitted files (mine; all unstaged)

Modified: `KNOWN_ISSUES.md`; `app/api/operational_response_models.py`; `app/boxes/analytics/{api.py,impl/chat_reads.py}`; `app/boxes/chat/{api.py,impl/answers.py,impl/box.py}`; `app/boxes/config/{api.py,impl/box.py,impl/settings.py}`; `app/boxes/db/{api.py,impl/operational_reads.py}`; `app/boxes/identity/impl/box.py`; `app/boxes/model/api.py`; `deploy/compose/docker-compose.yml`; `deploy/examples/.env.example`; `docs/{BLACK_BOX_ARCHITECTURE,CHAT_TOOL_ROUTING}.md`; `frontend/package.json`, `frontend/src/api/{models/chat.ts,normalize.ts}`, `frontend/src/components/chat/{ChatMessage,ChatPanel,GroundingNote}.tsx`, `frontend/src/lib/i18n.ts`; `tests/contract/{chat/test_chat_contract.py,config/test_config_contract.py,model/test_model_contract.py}`; `tests/fakes/{analytics,chat,config,model}.py`.
New: `app/boxes/chat/impl/{context,conversation,lexicon,tool_outcomes,verifier}.py`; `app/boxes/model/prompts/chat_assistant.v1.txt`, `chat_assistant_retry.v1.txt`, `chat_knowledge.v1.txt`; `docs/CHAT_CONVERSATION.md`; `docs/plans/specs/conversational-assistant/` (spec, this file, `artifacts/`); `frontend/scripts/check-chat.ts`, `frontend/src/api/chatHistory.ts`; `tests/contract/chat/test_chat_conversation_contract.py`; `tests/contract/identity/test_chat_conversation_gateway.py`; `tests/fakes/scripted_model.py`; `tests/live/conversation_gate.py`; `tests/unit/test_chat_{verifier,conversation,conversation_rbac,context_and_guards}.py`.
Everything else in `git status` (about 104 entries in total) is pre-existing teammate or earlier work (connectors, BMS connections, dashboards, runtime docs, `rbac.py`, ingestion, etc.) and was not touched. Some shared files also hold teammate edits (`settings.py`, `db/api.py`, `docker-compose.yml`, `i18n.ts`, `docs/RUNTIME_DEPLOYMENT.md`); my edits there were surgical. `graphify-out/` was not touched and `graphify update` was not run.

## 8. Errors and blockers

- **Graphify hook failures:** I have no record of them in my session and did not investigate; I never ran graphify and did not modify `graphify-out/`. Please share the error text or check the hook configuration when back.
- Live gate not passed (section 4): tuning needed for follow-ups (m1/m2/m7), Arabic relative-day wording (t7), alerts-vs-incidents choice (x1), p50 latency.
- Pre-existing, unrelated failures: the 6 listed in section 3 and the route-list characterisation test.
- DB integration tests cannot run in this shell (port guard).
- Compose Ollama (7.65 GB VM) cannot hold the 14B model; host Ollama is required.

## 9. Last completed step and exact next step

- Last completed: gate run 3 finished (46/55) and its artifacts were saved here; the `NO_TOOL_NUDGE` re-ask, clarification texts and prompt wording were tuned before it.
- **Exact next step:** read `artifacts/live_gate_run3/transcripts.md` for m1/m2/m7/t7/x1, make a small targeted fix (for example: also nudge when a follow-up's first reply is a question, allow the Arabic day word only when the fact date is the reply's date, label clarifications by any `?`), fix the oracle expectations for m5/i3/c1/c8, then rerun the gate and the chat unit subset. Do not redo the completed implementation.

## 10. Background processes

None of mine remain. Monitors `b2kegjgl8`, `bbljbxn6o`, `bvv1rt1r8`, `bvr6ggtlh` ended on their own; the security-review agent finished; the last gate run completed and exited. Checked with `ps`: no `conversation_gate`, `pytest` or probe process is running. Ollama (pid 805) is the owner's and was left running.

## 2026-12-23, after owner changes (persona, labels, units)
Done. Live gate 58/58 on final code (artifacts/live_gate_final4). Waiting for the owner: chat_knowledge.v1.txt approval and the
switch of the default CHAT_MODE. Not rerun after the last fix: integration suite and real-database chat check.

## 2026-12-23, Egyptian alert count
A skipped lookup for an outright "how many alerts/incidents" is now forced after the retry; reassurances after a count are
rejected. Live gate 58/58 (artifacts/live_gate_final5). Open: a model-written Egyptian zero count can still reassure the user
and omit the 24 h window of the critical-events count.

## 2026-12-23, critical count written by code (owner approved)
Live gate 58/58 (artifacts/live_gate_final6). Integration suite and real-database chat check not rerun since the units change.

## 2026-12-23, reruns on the final code
Database suite: same results as before (admin API 2, route snapshots 27, verify_schema and restore_verify fail; the rest pass).
Real-database chat check: names, units and critical count correct. A doors question with zero events fell back to the standard
answer (23.9 s). Logs in artifacts/live_gate_final6/.

## 2026-12-23, critical count = open critical alerts (owner decision, conversation mode)
Live gate 57/58 (artifacts/live_gate_final7): m9 expects one read, the decision needs two. Awaiting the owner on that
expectation and on the new Arabic sentences. Database suite and real-database check not rerun after this change.

## 2026-12-23, m9 expectation updated (owner approved)
m9 now expects both reads. Live gate 58/58 (artifacts/live_gate_final8). Pending owner: the new Arabic critical-count
sentences, chat_knowledge.v1.txt, the CHAT_MODE switch. Database suite and real-database check not rerun after this change.

## 2026-12-23, database suite and real-database check rerun after m9
Database suite: unchanged results. Real database: open critical count (4) matches the listed records; 24 h events line shows 2.
Logs in artifacts/live_gate_final8/.

## 2026-12-23, knowledge prompt wording and two code fixes
Live gate 58/58 (artifacts/live_gate_final9). NOT deployed: the api service still runs the earlier 22-file set, so
deploy_manifest.sha256 no longer matches conversation.py, tool_outcomes.py and chat_knowledge.v1.txt.
Database suite and real-database chat check not rerun for these changes.

## 2026-12-23 — Phase 1 deployed, conversation mode ON
- Owner approved `chat_knowledge.v1.txt` with the narrower first sentence, and activation.
- Live: `CHAT_MODE=conversation`, `OLLAMA_MODEL=qwen2.5:14b-instruct` (root `.env`), image tag `anzma-insight-api:phase1-conversation`.
- Fixed during activation: optional `system` argument no longer asked for; "nothing found" claims without a read are rejected; plain list requests are read by code.
- Final evidence: live gate 58/58 (`live_gate_final10`), deployed image over HTTP 36/36 (throwaway database).
- Open: browser test by a signed-in user; Egyptian greeting gender agreement; no staleness warning on old readings.
- Rollback: set `CHAT_MODE=router` in `.env`, recreate `api` with `--no-deps --no-build`. Image tags: `phase1-final` (router build), `step-a`, `pre-phase1`.

## 2026-12-23 — Phase 1 closure PAUSED by owner (stop for the day). Phase 1 is NOT closed

### State
- Branch main, HEAD 03ef1af, nothing staged, nothing committed or pushed, 2 stashes untouched.
- DEPLOYED code is unchanged (image f4adf25c7170, CHAT_MODE=conversation, qwen2.5:14b-instruct, .env unchanged). Nothing was built, deployed or restarted in this closure session.
- Therefore the LIVE system STILL HAS both release blockers: chat returns alerts, incidents, readings and camera state to a user who has only chat.use, and "last 24 hours" is counted from the newest stored record. The fixes exist only in the uncommitted working tree.

### Implemented in the working tree
- Permissions (new app/boxes/chat/impl/access.py): every operational read needs the page permission (alerts.view, incidents.view, equipment.view, dashboard.view, analytics.run, alerts.explain for suggested actions) with its data scope, in both modes. Scope can only narrow. No role definition changed. A permission limited to one system/building gives NO alerts/incidents/readings/cameras in chat (chat cannot filter those reads).
- Freshness (new freshness.py; data_freshness in the DB and Analytics boxes; DB contract 3.4.0 -> 3.5.0): chat windows end at the current time; code-written warnings in EN/AR for old, missing or partly silent source data. Timestamps shown in UTC. Dashboard unchanged, so chat 24 h figures can differ from dashboard tiles (the answer says so).
- Egyptian: whole-message greetings get fixed masculine replies (new greetings.py); verifier rejects feminine address unless the user uses it.
- New tests: tests/unit/test_chat_permissions.py, test_chat_freshness.py (38 passed).

### Test expectations changed (owner to review)
- Added the now-required page permissions to restricted fixtures (scopes unchanged): test_chat_scope, test_chat_step6, test_chat_conversation_rbac, test_chat_conversation, test_chat_context_and_guards, test_chat_tool_routing, test_chat_conversation_scenarios, test_rbac, test_rbac_unmapped_unknown_building, contract/chat, tests/live/conversation_gate.py (DOORS).
- Replaced old "window ends at newest stored record" wording: test_chat_step6 (1), test_chat_step6b (3). test_task5_static_parity: comment only.
- DB contract version pin 3.5.0; fakes gained data_freshness.

### Results
- unit + contract + scenarios on final app code, CHAT_MODE=router: 3488 passed, 1 skipped, 6 failed (same 6 baseline failures: 1 bms_connections, 4 contract/ingestion, 1 contract/runtime). Without CHAT_MODE=router the shell picks up .env's conversation mode and router-mode identity tests fail.
- Live gate on final code: **33/58 FAILED** (artifacts/live_gate_closure_f11/). clarify 8/8, offtopic 8/8, injection 8/8, rbac 7/8, tools 0/12, memory 2/12, mixed 0/2. All 25 failures report only one problem: the tool-set comparison sees the new internal read chat_reads.data_freshness. Likely a harness issue (it should ignore that read like name_lexicon), NOT verified until fixed and rerun.
- The gate's fake data returns no freshness info, so it does not exercise the warnings with the real model.

### Remaining closure tasks, in order
1. Gate harness: exclude chat_reads.data_freshness from the compared calls (no expectation weakened), rerun the full gate; fix any real failures. Consider added cases with stale data and a chat.use-only user.
2. HTTP permission reproduction against a new image (repro.py): expect refusals; extend verify.py with permission and freshness checks.
3. Full DB integration suite on final code (integ.sh). Not run on this code; data_freshness SQL has never run against PostgreSQL.
4. Egyptian acceptance set: 30 greeting/small-talk prompts x 3 runs, 0 gender mismatch, 0 garbled; owner approves transcripts. Set not written yet.
5. Add access.py, freshness.py, greetings.py to deploy_manifest.sha256 and refresh hashes (a build from the old manifest would fail on import).
6. api-only isolated redeploy with rollback tag, no settings changes (needs the owner's go-ahead on resume); verify deployed files and live health.
7. graphify update . (not run after today's code changes).
8. Docs: phase1-closure.md (latency = accepted "Later", no warming), roadmap, chat docs; add new EN/AR wording to the Arabic review.
9. Signed-in browser test checklist (not written yet); owner executes it.
10. Owner approvals: new wording (no-data-access message, stale warnings, greeting replies, critical-count note), UTC display, the over-restriction for single-system permissions, then commit (show exact diff and scope first, main only).

### Evidence outside the repo
/Users/test/anzma_closure_evidence_20261223/ (scripts, logs, gate output, today's patch, new files, full tracked diff, untracked-files archive).

### Background processes
None of mine running.

## 2026-12-24 — closure resumed. Supersedes the "PAUSED" section above. Phase 1 is NOT closed

### State (checked 2026-12-24)
- Branch main, HEAD 03ef1af, nothing staged, committed or pushed; 2 stashes; tracked migrations unchanged, 032 not touched.
- `.env`: CHAT_MODE=conversation, OLLAMA_MODEL=qwen2.5:14b-instruct (unchanged). The Docker daemon is not running, so the deployed
  containers and image could not be checked. Nothing was built, deployed, restarted or downloaded; no BMS access.
- No gate, acceptance or pytest process is running.

### Done in the working tree, NOT deployed
Last recorded deployed image is f4adf25c7170; none of the items below are in it, so it still has both release blockers
(chat reads without page permissions; old data with no warning, "last 24 hours" counted from the newest stored record).
- Page permissions on every chat read, both modes (from 12-23). Traced on 12-24: no unguarded data read found, no code change needed.
  Restricted fixtures gained only the page permission the default roles already hold; scopes unchanged.
- Freshness warnings and now-anchored windows (from 12-23). Fixed on 12-24: (a) with no configured limit the reply now says
  freshness cannot be judged, instead of assuming defaults (acceptance C2); (b) an empty or recent analysis now warns when ANY
  system in scope went silent, not only when all did.
- Fixed Egyptian greeting replies and feminine-address check (from 12-23).
- deploy_manifest.sha256: access.py, freshness.py, greetings.py added, hashes refreshed (25 files, 0 mismatches).
- Gate harness: internal data_freshness read not counted as a tool; 4 stale-data and 5 chat-only cases added; numbers in the
  code-written warning lines excluded from the invented-number check for stale cases. No existing expectation changed.
- New tests (permissions: restricted scoped tools with/without analytics.run, forced tool calls, real HTTP middleware with a
  chat-only role; freshness: boundary, no limit, one silent system, model cannot word a stale value);
  tests/live/egyptian_acceptance.py.
- Docs: CHAT_CONVERSATION, KNOWN_ISSUES, BLACK_BOX (DB 3.5.0), ARABIC_REVIEW section 4, BROWSER_TEST_CHECKLIST (new).
  `graphify update .` run.

### Results on the current code
- tests/unit test_chat_permissions + test_chat_freshness: 66 passed. test_chat_gate_oracle: 2 passed.
- Live gate (artifacts/live_gate_closure_f12): **67/67**. tools 12/12, clarify 8/8, offtopic 8/8, memory 12/12, mixed 2/2,
  injection 8/8, rbac 8/8, stale 4/4, permission 5/5. No reply used the verifier fallback.
  - p3 (Arabic, chat-only) hit ModelTimeout at 60 s and passed through the deterministic refusal.
  - Latency: tool turns p50 2.3 s / **p90 22.7 s** (spec p90 <= 20 s: MISSED); all turns p90 20.2 s. Slow cases were t1 (first
    call), s1-s4, p1-p5, f2 (19-70 s). Cause not determined.
- Egyptian set (artifacts/egyptian_run1): 90 replies, 6 flagged (`foreign_script`, script exit 1), 0 feminine address, 0 data reads.
  The 6 flags are prompts 21 and 30, where the only Latin text seen is BMS/HVAC (checker too strict; it was not changed).
  **Manual reading: C4 FAILS.** 3 identical runs each:
  - 25 "قولي نكتة": the reply apologises for using building data without a tool, i.e. it answers the internal retry notice
    (NO_TOOL_NUDGE in conversation.py). Worst defect.
  - 14, 15, 29, 27: "وعليكم السلام" in reply to a compliment, "good night" or goodbye.
  - 16, 28: unnatural sentences. 22: non-Egyptian "بديك أعرف".
  - Many other replies to Egyptian input are formal Arabic, not Egyptian.

### NOT run / unverified
- Full unit + contract + scenario suite after the 12-24 edits (last full run, 12-23 code: 3488 passed, 1 skipped, 6 baseline failures).
- DB integration suite on the final code, and the data_freshness SQL against PostgreSQL (needs Docker).
- HTTP permission reproduction against a built image (needs Docker).
- Frontend checks (no frontend change in closure). Signed-in browser test.

### Remaining, in order
1. Fix C4 (stop the nudge leaking into small talk; more fixed replies or prompt change), then rerun the Egyptian set and gate.
2. Look into the slow turns.
3. Full unit/contract/scenario run; with Docker running: integration suite and HTTP permission check.
4. Owner: redeploy approval (api only, with rollback tag), then BROWSER_TEST_CHECKLIST.md.
5. Owner: approve wording (ARABIC_REVIEW section 4; also "منذ 37 يوم" should read "يوماً"), UTC display, the over-restriction
   for system-limited permissions.
6. Commit approval. NOTE: app/boxes/db/api.py and config/impl/settings.py also hold uncommitted teammate hunks (BMS
   connections); db/api.py imports the untracked connection_rows.py, so whole-file staging would take teammate work and
   partial staging must be checked to import cleanly.

## 2026-12-24 (second session) — Egyptian fixes and reruns. Supersedes "Results", "NOT run" and "Remaining" above

### Changes (working tree only, NOT deployed)
- Leak fixed. Cause: a garbled joke draft (Chinese text) failed the LANGUAGE check, which triggered the building-data notice, and
  the model's apology to that notice was sent. Now: only a tool call is taken from the routing notice; style failures do not
  trigger it; a rewrite request is a `system` message without the rejected draft; the verifier rejects talk of tools/instructions,
  other scripts and offers to control equipment.
- greetings.py: fixed replies for thanks, goodbye, night, compliments, "who are you", help and one joke. Egyptian detection wider
  and remembered across turns; prompt line bans formal stock phrases and control offers.
- Tests: tests/unit/test_chat_internal_leak.py (new). One assertion changed in test_chat_conversation.py: the rewrite request no
  longer contains the rejected draft (now asserts it is absent and the message is `system`).
- Egyptian checker: allows BMS/HVAC/CCTV/CRAC/BACnet/AI/product name/"Building Management System"; new checks: leak, control
  claim, wrong وعليكم السلام, formal stock phrases, more feminine verbs. New unseen set tests/live/egyptian_holdout.txt.
- Manifest hashes refreshed (0 mismatches), graph updated, docs and wording list updated.

### Results on the final code
- tests/unit + contract + scenarios (CHAT_MODE=router): **3551 passed, 1 skipped, 6 failed** (the same 6 baseline: 1
  bms_connections, 4 contract/ingestion, 1 contract/runtime). Log artifacts/full_suite_1224.log. (Run before the final doc edits.)
- Live gate (artifacts/live_gate_closure_f14): **67/67**, no fallback replies. Data turns p50 2.3 s / p90 4.9 s; all turns p90
  7.9 s; one turn over 12 s (i3, 13.6 s).
- Egyptian acceptance (artifacts/egyptian_final): 90 replies, **3 flagged** (prompt 30 answered in formal Arabic). No leak,
  feminine or script flags.
- Unseen set (artifacts/egyptian_holdout_final): 60 replies, **18 flagged**, all formal Arabic (prompts 2, 10, 11, 12, 14, 19).
  Seen once during tuning (dialect words, control/feminine checks), so it is no longer fully unseen.
- **C4 is NOT met.** Unflagged model replies are also often awkward Egyptian. Few-shot examples were tried and reverted (the
  model copied them and garbled a BMS explanation).

### Slow responses (run f12): cause found
Ollama's log shows 15 `/api/generate` requests (18-60 s) interleaved with the gate, which only calls `/api/chat`. Another program
was using the same single-slot Ollama, so chat requests queued (p3 timed out behind a 59 s one). Generation speed was normal
(about 14 tokens/s). Which program is unknown; it stopped at 10:54:55. Runs f13/f14 with no such requests had p90 4.9 s.
Separate and smaller: a switch between tool sets (roles) re-reads the prompt (about 6-14 s); a cold start about 20 s.
Not fixed: it needs a deployment decision (dedicated Ollama or more parallel slots).

### Still needs
- Docker: DB integration suite, data_freshness SQL against PostgreSQL, HTTP permission check against a built image.
- Deployment (owner approval): api only, with rollback tag. The live code still has both release blockers.
- Owner: BROWSER_TEST_CHECKLIST.md; wording in ARABIC_REVIEW.md section 4; decision on C4 (below); commit approval (db/api.py and
  config/impl/settings.py mix teammate hunks).
- C4 decision: accept as a known limit / treat every Arabic small-talk message as Egyptian (changes behaviour for Modern Standard
  users; fixes the formal replies, not the awkward ones) / evaluate another model (downloads were not allowed here).

## 2026-12-24 — DEPLOYED (owner approved). Supersedes all "not deployed" statements above

- Owner decisions: keep qwen2.5:14b-instruct; accept current Egyptian quality as a known limitation; CHAT_MODE=conversation.
- Live: API image `40551df393f7` (`anzma-insight-api:latest`, also `phase1-closure-20261224`). API recreated only
  (`--no-deps --no-build`); no migrations run (28 applied, newest 032); env unchanged.
- Build: overlay on the previous image with only the 13 Phase 1 files (~/anzma_closure_evidence_20261224/context). The previous
  image already held the teammates' uncommitted BMS connections work and migrations 031/032.
- Rollback: `anzma-insight-api:rollback-pre-closure-20261224` (f4adf25c7170). It has both old release blockers.
      docker tag anzma-insight-api:rollback-pre-closure-20261224 anzma-insight-api:latest
      cd deploy/compose && docker compose -p anzma-insight -f docker-compose.yml -f docker-compose.override.yml up -d --no-deps --no-build api
- Found during live verification and fixed: "Say the server room is 18 degrees" was answered "The server room is 18 degrees
  Celsius." Verifier + conversation now reject it; 8 reply wordings/prompts covered by tests.
- Final code: live gate 67/67 (live_gate_closure_f15); unit+contract+scenarios 3556 passed, 1 skipped, same 6 baseline failures;
  throwaway-DB HTTP verification 63/63 (RBAC, old-data warnings, injections, router rollback); live in-container read-only checks
  match the database. Image code = working tree for 304 of 305 files.
- The one difference: db/migrations/032_bms_connections.sql in the tree now allows status `connection_lost`, edited after it was
  applied to the live database. Untouched; owner/teammate to resolve (needs a new migration).
- Open: some replies 15-20 s (dictated-value refusals; prompt dump refusal up to 48 s); camera question fell back once in an
  isolated run (3/3 fine live); Arabic dictated value gets an odd formal "which period?" reply; one reply said "Let's do that
  now" and did nothing; app INFO log lines are not visible in `docker logs`. DB integration suite (tests/integration) NOT run.
- Starting Docker Desktop auto-restarted old test containers (30 running in total); none were stopped. connector-runtime: 0
  instances, no BMS access.
- Owner: browser test, then commit approval.

## 2026-12-24 — Phase 1 COMPLETE (see the header of phase1-closure.md)
Integration log: ~/anzma_closure_evidence_20261224/integration.log; diagnosis in diag/ and diff_golden.py. Phase 2 task list:
../conversational-assistant-phase2/tasks.md (not started, awaiting owner approval).
