# Domain Docs

How the engineering skills should use this repo's domain documentation when exploring the codebase.

## Before exploring, read these

- **`GLOSSARY.md`** at the repo root.
- **`docs/adr/`**: read the ADRs that touch the area you're about to work in.
- **Older architecture decisions (before `docs/adr/` existed):**
  - `docs/ARCHITECTURE_DECISION_REGISTER.md`
  - `docs/ADR-0001-analytics-semantics.md`
  - `docs/ADR_GOLDEN_FIXTURES_RESOLUTION.md`

  Treat them as ADRs.
- **Project rules and product sources:** `CLAUDE.md` → `docs/AGENTS.md` → `docs/product_reference/`.
- **Current phase-1 scope decisions:** `docs/plans/PHASE1_SCOPE_CEO_CLARIFICATIONS_2026-12-08.md`.

If any of these files don't exist, **proceed silently**. Don't flag their absence, and don't suggest creating them upfront. The `/domain-modeling` skill (reached via `/grill-with-docs` and `/improve-codebase-architecture`) creates them when terms or decisions actually get settled.

## File structure

This repo has a single context:

```
/
├── GLOSSARY.md
├── docs/adr/
│   └── 0001-<decision>.md
└── app/ connectors/ db/ …
```

## Use the glossary's vocabulary

When your output names a domain concept (in a ticket title, a refactor proposal, a hypothesis, a test name), use the term as defined in `GLOSSARY.md`. Don't drift to synonyms the glossary explicitly avoids.

If the concept you need isn't in the glossary yet, that's a signal. Either you're inventing language the project doesn't use (reconsider), or there's a real gap (note it for `/domain-modeling`).

## Flag ADR conflicts

If your output contradicts an existing ADR or a recorded decision, surface it explicitly rather than silently overriding it:

> _Contradicts ADR-0007 (event-sourced orders), but worth reopening because…_
