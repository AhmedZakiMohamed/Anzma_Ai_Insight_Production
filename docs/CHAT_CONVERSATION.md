# Conversational chat (`CHAT_MODE=conversation`)

Phase 1 of the conversational assistant. Spec and decisions: `docs/plans/specs/conversational-assistant/spec.md`. The router chat it sits beside is described in `docs/CHAT_TOOL_ROUTING.md`.

## What changes for the user

The model writes the reply in natural Arabic or English, remembers the last 6 exchanges, asks when something is missing, answers harmless general questions briefly and steers back to operations, and refuses control requests. Every fact about the building still comes from a platform tool in the same turn, and a code-enforced verifier checks the text before it is sent. If the check fails twice, the existing deterministic template answer is sent instead, with a plain note.

## Switch and rollback

| `CHAT_MODE` | Behaviour |
|---|---|
| `router` (default) | The unchanged router chat: one tool call, template answers, keyword scope gate for restricted users. |
| `conversation` | This document. |

An unknown value stops the app at start-up. The identity gateway reads the same setting; if it cannot, it behaves as `router`. **Rollback is one setting**: set `CHAT_MODE=router` and restart the API; no data or schema is involved. The default stays `router` until the owner accepts the live gate results (see "Acceptance").

Model: `OLLAMA_MODEL=qwen2.5:14b-instruct` on an Ollama that can hold it (about 9 GB; the Compose `ollama` service in a 7.65 GB Docker VM cannot, so use host Ollama: `OLLAMA_HOST=http://host.docker.internal:11434`). Nothing in this change alters the configured model or host.

## One turn

1. `context.sanitize_history`: only `user`/`assistant` text, at most 12 messages (6 exchanges), 800 characters each, 6000 in total, control and bidi characters removed. History is never evidence. `context.build_messages` then **leaves out earlier assistant replies that reported stored data** (a ref, date, time or standard-answer note) and folds the user's earlier words into the next user message: in the live test the model copied old values into follow-ups instead of calling the tool. Clarifications and general replies are kept.
2. Call A (`chat_tool_step` profile: temperature 0, `num_ctx` 8192, `num_predict` 450): persona, product knowledge, history, the reply language detected by code (at the end of the last user message, so the prompt and tool list stay cached), the tools the account may use. The model answers in words or makes one tool call. (A tool call printed as text is detected and re-asked once.)
3. Tool step (`tool_outcomes.run_tool`): unknown tool, invalid arguments, caller not allowed, missing information and out-of-scope building are refused here. A valid call runs through the same read services and cores as the router chat and returns a fact package (`verified_summary`, `facts`, `sources` with refs `Q1`/`F1`/`E1`, `limitations`).
4. Call B (`chat_answer`: temperature 0.2): writes the reply from the fact package only. At most 2 tool calls, 4 model calls and a 45 s deadline per turn.
5. `verifier.verify`. Pass: sent. Fail: one regeneration naming the violation codes, a fix hint per code and the allowed refs (tools stay declared to keep the prompt cached; a tool call there is ignored). Fail again, model down, empty reply or deadline: the deterministic template answer plus a note that the conversational wording was withheld or the model was unavailable.

`grounding.mode` in the response: `verified` (data reply that passed), `general` (words only), `clarification` (a question to the user), `fallback` (template used). `source` is `ASSISTANT` for words-only turns; `tool_routing` is `MODEL_CONVERSATION`. Router responses are unchanged.

These rules are code, not prompt:

- **Stored names and lists are written by code.** A result with equipment, door, building or location names, or a list of records, is worded by code from the database values, so names are never translated and each ref sits on its own record. The model writes counts, conversation, clarifications and refusals.
- **Alerts: records unless "how many".** The alert records are returned unless the message asks how many, for a count, number or total (كم، عدد). Router mode is unchanged.
- **Short follow-ups.** "Show me the latest" and "is that normal?" (EN/AR, whole-message patterns) are resolved from the user's earlier words (alerts, incidents, cameras, or a reading with its room), then run through the normal authorized tool step with no routing model call. If the earlier words do not identify a subject, the model handles the message and asks. Other phrasings are left to the model.
- **Judgement follow-ups.** "Is that normal?" re-reads the value. An HVAC or server-room temperature is compared by code with the configured warning threshold and worded without a model call; otherwise the reply says it cannot judge.
- **Restricted accounts** asking by name for alerts, incidents, a room's reading or current camera state are told it is not available, whatever the model wrote.
- **Room or zone.** When a reading is asked without one and the model asks for it, the sent question is fixed text with no example names.
- **Two-part questions.** Alerts + incidents runs both reads in code, then calls the model once to write (a question with its own time window is left to the model). An alert question the model sends to the incident tool is answered from alerts.
- **Model preambles** beside a tool call are not fed back to the model.

## Tool arguments come from the user (P3)

The model may not choose a period, severity, window, metric or target by itself. Each is accepted only if it appears in the user's own words (this message, or an earlier user message for a follow-up); otherwise the tool returns `needs_input` and the assistant asks. This closes the guessed-period defect found in the model evaluation. Supported periods: today, yesterday, last 7/30 days, this/last month, or two ISO dates. Unsupported periods (last week, named months) are not approximated.

## Verifier rules

R1 numbers: with a data tool, every number and counting word must equal a number in the summary, facts or limitations (not ids, evidence ids or date parts). Without a tool, a number beside a present-state phrase, a number the assistant said earlier but the user did not, or any number or state word about a named asset is refused. R2 dates, times and relative times (`2 hours ago`, `yesterday` unless the user said it). R3 citations must exist (`[Q1]`...). R4/R5 asset names must appear in the facts or the user's words. R6 a clarification must be a question. No judging a value "normal" or "safe" without a threshold in the facts; no "there are no X" about something the tool did not look at; no "let me check" that is never done; no "all clear" while the result holds alerts, no state ("is online") when the result says it is unknown. R7 reply language. R8 no URLs, code blocks, claims of having performed an action, prompt leakage, or over-long text.

## Access control (D3)

**Page permissions (both chat modes, Phase 1 closure).** `/chat` needs `chat.use`; every operational read also needs the permission of the page that shows the same data, with that permission's data scope (`chat/impl/access.py`): alerts `alerts.view`, incidents `incidents.view`, readings and cameras `equipment.view`, event tiles `dashboard.view`, door and offline analyses `analytics.run`, suggested actions `alerts.view` + `alerts.explain`. Scope can only narrow. Chat cannot filter alerts, incidents, readings or cameras by building or system, so a permission limited to one building or system gives none of them in chat (the pages still show them).

Restricted accounts converse naturally but see exactly what the router chat allowed: only `analyze_after_hours_doors` and `rank_offline_devices`, the systems derived from their scopes (never from message keywords), and the Analytics box re-checks every building/system pair. In conversation mode the identity gateway no longer applies the keyword gate (`rbac.chat_scope_error`), because the tool step enforces scope per tool; every other gateway check (route permission, query-string scope, audit row) still applies. A restricted account naming a building it does not hold gets the same refusal whether the code exists or not. `name_lexicon` (asset and zone names for the verifier) is never shown to the user or the model.

## Old data and time windows (both chat modes)

Chat windows ("last 24 hours") end at the current time; the Dashboard's end at the newest stored record, so the figures can differ and the reply says so. Code (`chat/impl/freshness.py`), never the model, appends a warning when a reading, status or feed is older than the limit, when nothing is stored, or when no limit is configured. A reply that carries a warning is worded entirely by code. Limits are the `GLOBAL` rows of `reporting_expectations` (interval x stale multiplier; the `event` row is applied to all events). Per-asset, per-type and per-source overrides are **not** applied. Timestamps in warnings and windows are UTC.

## Equipment status (Phase 2, wave A1)

`get_equipment_status(target?, system?, hours?)` states what the Equipment page states (`analytics.equipment_health`), needs
`equipment.view`, and the service applies the caller's building and system scope. Code writes the whole reply. A target,
system or window counts only if the user wrote it. Not offered in `CHAT_MODE=router`.

## Tickets (ticket system, stage 2)

Four tools in `chat/impl/ticket_tools.py`: `find_ticket_team`, `get_ticket_status`, `get_ticket_advice` (all `tickets.view`) and
`prepare_ticket_request` (`tickets.create`). They read through the Tickets box's `ticket_reads` (its own READ ONLY transactions, the
caller's ticket visibility and scope) and take no arguments from the model. A clear question is routed by its words before any model
call, in both chat modes. Code writes the reply; ticket and team texts are never put in the model's messages. The request tool returns
`request_draft`, the values of the request form: nothing is saved until the user submits it through `POST /tickets`.

## Egyptian small talk

A message that is only a listed greeting, thanks, goodbye, compliment, "who are you" or joke request gets a fixed masculine Egyptian reply (`greetings.py`). Other messages go to the model; a user who has written Egyptian keeps getting the Egyptian instruction. The verifier rejects feminine address unless the user writes that way, offers to control equipment, characters from other scripts, and talk about tools or instructions.

## Internal instructions never reach the user

The routing notice (re-asking for a tool call) is used only if the model answers with a tool call; its words are discarded. A rewrite request is sent as a `system` message without the rejected draft. A reply that mentions tools, notices or instructions is rejected.

## Files

`app/boxes/chat/impl/`: `conversation.py` (the turn), `tool_outcomes.py` (tool step, guards), `verifier.py`, `lexicon.py` (periods and vocabulary, EN/AR), `context.py` (history, prompts). Prompts: `app/boxes/model/prompts/chat_assistant.v1.txt`, `chat_assistant_retry.v1.txt`, `chat_knowledge.v1.txt` (product wording awaiting owner approval). Contract versions: Chat 1.1.0, Config 2.3.0, Model 1.3.0. Tests: `tests/unit/test_chat_{verifier,conversation,conversation_rbac,context_and_guards}.py`, `tests/contract/chat/test_chat_conversation_contract.py`, `tests/contract/identity/test_chat_conversation_gateway.py`; scripted conversations (spec 13.3): `tests/scenarios/test_chat_conversation_scenarios.py`; live gate: `tests/live/conversation_gate.py` (manual; needs host Ollama).

## Acceptance

All Phase 1 gates pass on one complete run and the Arabic wording is approved (section 18 of the spec). Keep `CHAT_MODE=router` until the owner approves the switch.

## Limits

See `KNOWN_ISSUES.md` (entries "Conversational chat"). In short: the verifier cannot prove that a sentence about a relationship between true numbers is true; Arabic phrasing has not had native review; Arabic asset aliases cover demo names only; product capability wording is pending owner approval.
