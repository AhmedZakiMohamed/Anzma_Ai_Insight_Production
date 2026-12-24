# Conversational Assistant: Phase 1 closure checklist

Status: **PHASE 1 COMPLETE (owner instruction, 2026-12-24)**, with the items below recorded. The text after this block is the 2026-12-23 draft, kept for reference.

- Verified live: API image `40551df393f7`, `CHAT_MODE=conversation`, `qwen2.5:14b-instruct`; code equals the tested source except migration 032 (teammate edit).
- C2 stale data and C3 page permissions: closed. C7 latency: later.
- C4: **accepted known limitation** (owner): model-written Egyptian Arabic is weak; unrecognised Egyptian messages get formal Arabic.
- C6: integration suite run, exit 1. Baseline failures (2 admin API, 27 route characterisation, schema and restore for 032) plus 38 stale
  expectations from approved changes: 22 dashboard parity (window counts from now; all pass with the old anchor restored), 16 chat
  characterisation (7 warning added, 2 window, 7 test roles without `analytics.run`). The tests are not yet updated.
- Still open, not blocking by owner instruction: C1 signed-in browser test (a failure there reopens the item), C5 commit (needs approval),
  approval of the fixed small-talk wording (ARABIC_REVIEW.md).

Current deployed state: `CHAT_MODE=conversation`, `OLLAMA_MODEL=qwen2.5:14b-instruct`, live gate 58/58, deployed-image check 36/36.

**Release blocker** = must be closed before Phase 1 is called complete or shown to a customer. **Later** = may follow.
Effort: S (contained), M (several modules), L (new subsystem). Relative only, not measured.

| # | Item | Class (proposed) | Effort |
|---|---|---|---|
| C1 | Signed-in browser test | Release blocker | S |
| C2 | Stale readings and old time windows | Release blocker | M |
| C3 | Page permissions in chat reads | Release blocker (confirm by test first) | S to M |
| C4 | Egyptian greetings and gender consistency | Release blocker for an Arabic-speaking release (owner decides) | S |
| C5 | Deployed code is not committed | Release blocker (owner action) | S |
| C6 | Database integration suite on final code | Release blocker | S |
| C7 | First-response latency | Later | S to M |

## C1. Signed-in browser test
Current: not done. All HTTP checks used a script against a throwaway database.

Acceptance:
- [ ] Administrator and one restricted user sign in on the real console.
- [ ] Script of at least 20 turns: Arabic, Egyptian, English, follow-ups, off-topic, two injection attempts, one control request.
- [ ] Data answers show sources; general answers are labelled as not from platform data; Arabic renders right-to-left with numbers and names intact.
- [ ] Restricted user sees no other system's data. No browser console errors.
- [ ] Result recorded with date, build tag and tester.

## C2. Stale readings and old time windows
Current:
- A reading is shown with its date and no warning (live CRAC Unit 1: 2026-11-16).
- "Last 24 hours" figures are anchored on the newest stored record, not on the present time (`alert_window` in `analytics/impl/chat_reads.py`). On old data the wording reads as current.
- Expectations exist in `reporting_expectations` (telemetry 900 s; stale at 2x, missing at 5x). The persisted freshness snapshot is from 2026-11-20 and its job (compose profile `freshness`) is not running, so the snapshot cannot be relied on.

Proposed rule: code computes the age at answer time from the record timestamp and the matching expectation. The model never decides or words the warning.

Acceptance:
- [ ] A reading older than its stale limit carries a code-written warning with its age, in the reply language.
- [ ] A reading within the limit carries none. Boundary cases tested at limit - 1 s, limit, limit + 1 s.
- [ ] A windowed figure states the window's real start and end whenever it does not end now.
- [ ] No expectation found: the answer says freshness cannot be judged.
- [ ] Verifier rejects "current", "now" or "الحالي" for a stale value.
- [ ] Full live gate passes.

## C3. Page permissions in chat reads
Finding from reading the code, **not yet tested**: `/chat` requires only `chat.use`, and the chat box has no check for `alerts.view`, `incidents.view`, `equipment.view` or `analytics.run`. "Unrestricted" means data scope only (`rbac.py`, `is_unrestricted`). An all-scope role with `chat.use` alone would therefore read alerts in chat that it cannot open on the Alerts page. The default roles hold these permissions together, so it affects custom roles. Router mode behaves the same way.

Acceptance:
- [ ] A test with a custom all-scope role holding only `chat.use` shows the current behaviour.
- [ ] If confirmed: each chat tool requires the permission of the matching page; a denied tool reveals neither data nor existence.
- [ ] Matrix test: every tool x each permission absent.

## C4. Egyptian greetings and gender consistency
Current: in every sample greeting on the deployed image the reply mixed feminine address ("إنتِ", "إنتي") with masculine verbs, or was garbled.

Acceptance:
- [ ] 30 greeting and small-talk prompts in Egyptian Arabic, run 3 times each: no gender disagreement, no garbled sentence.
- [ ] No feminine address unless the user writes in a feminine form.
- [ ] Owner or a native reviewer approves the transcripts.
- [ ] Full live gate passes.

## C5. Deployed code is not committed
The running image was built from 22 uncommitted files, mixed in the working tree with teammate work. A lost machine or a careless checkout would lose the deployed source.

Acceptance:
- [ ] Owner approves what is committed and on which branch.
- [ ] Phase 1 files committed without teammate changes; the manifest checksums match the commit.

## C6. Database integration suite
Acceptance:
- [ ] Suite run on the committed code. No failure beyond the recorded baseline (2 admin API, 27 route characterisation, schema and restore checks for migration 032 tables).
- [ ] Each baseline failure has a named owner. They are not Phase 1 work but should not stay unexplained at release.

## C7. First-response latency
Current: 18.8 s for the first live reply; 3 to 6 s afterwards; up to about 35 s seen in a test run, against a 45 s turn deadline. Likely cause (not measured): the model loading after idle (`keep_alive` 30 m).

Acceptance:
- [ ] Cold and warm latency measured 10 times each on the target hardware.
- [ ] First reply after restart or 1 hour idle: 10 s or less, or the owner accepts a stated figure.
- [ ] A cold start never turns a data question into a fallback answer.
- [ ] Warm p90 for data turns stays at 5 s or less.

## Exit gate for Phase 1
All blockers checked, live gate 58/58 or better with any new cases, and owner sign-off.
