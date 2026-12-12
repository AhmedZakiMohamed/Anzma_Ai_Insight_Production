# Anzma AI Insight — Claude Code entry point

The project rules live in `docs/AGENTS.md` and are imported here so every session and subagent loads them:

@docs/AGENTS.md

## Quick orientation (read this before exploring the tree)

- CEO sources: `docs/product_reference/` (start with its `README.md`). The v0.2 engineering architecture `.md` is the primary engineering source.
- Backend: FastAPI + Socket.IO in `app/` — routes in `app/api/`, each black box (Config, DB, Model, Ingestion, Analytics, Alerts, Chat, Dashboards, Identity) in `app/boxes/<box>/` (public `api.py`, private `impl/`; typed analytics tools in `app/boxes/analytics/impl/tools/`; identity/RBAC in `app/boxes/identity/`; all SQL in `app/boxes/db/impl/`); `app/main.py` is wiring only and `app/shell/` builds the app and the Container; the connector runner is a separate process in `connectors/runner` (current state and module map: `docs/BLACK_BOX_ARCHITECTURE.md`).
- Connectors: `connectors/sdk` (contract), `connectors/reference_rest` (reference vendor server + connector), `connectors/reference_simulator`.
- Database: PostgreSQL 16, ordered migrations in `db/migrations/`.
- UI today: static pages in `app/dashboard/static/`. The React + TypeScript console from the v0.2 plan does not exist yet.
- Tests: `tests/unit`, `tests/integration`, `tests/scenarios`, `tests/fixtures`.
- Deployment: `deploy/compose/docker-compose.yml`, `deploy/examples/.env.example`.
- Known limits: `KNOWN_ISSUES.md` (some entries may be stale — verify against code).

## graphify

This project has a knowledge graph at graphify-out/ with god nodes, community structure, and cross-file relationships.

Rules:
- When graphify-out/graph.json exists, use the graph before your first grep, search or source-file read for a codebase question, and put this rule in every subagent prompt that explores code. For a precise structural lookup, run a terse `file:line` command — `graphify def NAME`, `graphify callers NAME` / `graphify callees NAME` (add `--depth 3` for callers of callers), `graphify chain FROM TO`, `graphify importers FILE`, `graphify tests NAME`, or `graphify outline FILE`; `callers` already cross-checks with rg, so do not grep again to confirm. Use `graphify query "<question>"` for a broad question about how a feature spans files. Read raw files only for the lines these commands point to. Use `graphify path "<A>" "<B>"` for relationships and `graphify explain "<concept>"` for focused concepts. When the answer is under a Markdown heading, `graphify section "<heading>"` prints that section's text, so the .md need not be opened. These return a scoped subgraph, usually much smaller than GRAPH_REPORT.md or raw grep output.
- If graphify-out/wiki/index.md exists, use it for broad navigation instead of raw source browsing.
- Read graphify-out/GRAPH_REPORT.md only for broad architecture review or when query/path/explain do not surface enough context.
- After modifying code, run `graphify update .` to keep the graph current (AST-only, no API cost).
- A committed graphify-out/graph.json is rewritten whole on every build, so a large diff to it in a pull request is expected. Do not flag it as churn or suggest skipping the graph rebuild or its hooks.

## Agent skills

### Issue tracker

Specs and tickets are local markdown files under `docs/plans/specs/<feature>/`. See `docs/agents/issue-tracker.md`.

### Domain docs

Single-context:
- `GLOSSARY.md` at the repo root, created when terms are first settled.
- New ADRs in `docs/adr/`.
- Older decisions in `docs/ARCHITECTURE_DECISION_REGISTER.md` and `docs/ADR-0001-analytics-semantics.md`.

See `docs/agents/domain.md`.
