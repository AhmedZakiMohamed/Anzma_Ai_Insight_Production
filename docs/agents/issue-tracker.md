# Issue tracker: Local Markdown

Specs and tickets for this repo live as markdown files in `docs/plans/specs/`. They are committed with the code so the whole team (Amr, Ahmed) sees them.

GitHub Issues are not used yet. The repo is under Ahmed's account; switching is a team decision.

## Conventions

- **One feature per directory:** `docs/plans/specs/<feature-slug>/`.
- **Spec:** `docs/plans/specs/<feature-slug>/spec.md`.
- **Implementation tickets:** one file per ticket at `docs/plans/specs/<feature-slug>/issues/<NN>-<slug>.md`, numbered from `01`. Never one combined tickets file.
- **Triage state:** a `Status:` line near the top of each ticket file.
- **Comments and history:** appended at the bottom of the file under a `## Comments` heading.
- **Agent work orders:** produced by the `orchestrate` skill. They stay in `docs/plans/work-orders/` and may link to these specs and tickets.

## When a skill says "publish to the issue tracker"

Create a new file under `docs/plans/specs/<feature-slug>/`, creating the directory if needed.

## When a skill says "fetch the relevant ticket"

Read the file at the referenced path. The user will normally pass the path or the ticket number directly.

## Wayfinding operations

Used by `/wayfinder`. The **map** is a file with one **child** file per ticket.

- **Map:** `docs/plans/specs/<effort>/map.md` (the Notes / Decisions-so-far / Fog body).
- **Child ticket:** `docs/plans/specs/<effort>/issues/NN-<slug>.md`, numbered from `01`, with the question in the body.
  - A `Type:` line records the ticket type (`research`/`prototype`/`grilling`/`task`).
  - A `Status:` line records `claimed`/`resolved`.
- **Blocking:** a `Blocked by: NN, NN` line near the top. A ticket is unblocked when every file it lists is `resolved`.
- **Frontier:** scan `docs/plans/specs/<effort>/issues/` for files that are open, unblocked and unclaimed; the first by number wins.
- **Claim:** set `Status: claimed` and save before any work.
- **Resolve:**
  1. Append the answer under an `## Answer` heading.
  2. Set `Status: resolved`.
  3. Append a context pointer (gist + link) to the map's Decisions-so-far in `map.md`.
