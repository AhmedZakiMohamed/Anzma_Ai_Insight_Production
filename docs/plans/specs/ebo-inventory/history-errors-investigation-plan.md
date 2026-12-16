# Investigation plan: the 24 INVALID_REFERENCE History errors (EBO inventory)

Status: PLAN ONLY. Nothing here has been run. No live EBO request, probe or discovery is authorised by this document;
each step that contacts a server needs its own approval. Completeness behaviour is unchanged: the 24 stay blocking and
separately identifiable (`error_code:INVALID_REFERENCE`, never merged with the 68 `subordinate_server_unavailable`).

## What is known (from earlier local diagnostics; verify before relying on it)
- 24 INVALID_REFERENCE ErrorResults, spread over five deeper container listings, one per request, with a shared ancestor.
- They are separate from the 68 TIMEOUTs (different code, different listings). No link between the two has been shown.
- Observed on the restored-backup lab server only (`evidence_origin = lab_restored_backup`). Nothing is known for a live site.

## Questions (each answered from evidence, in this order)
1. Offline, from the existing local diagnostic and request-ledger files: which requests carried the 24, and are the ids
   history-type items, container references or something else? (Aggregates only; ids stay in the local files.)
2. Are the 24 ids present as nodes in the inventory snapshot, listed under the shared ancestor, or absent?
3. Does WorkStation (manual look-up by the operator, on the lab server) show those items, and what is their state
   (for example a history extension whose source object is missing in the restored backup)?
4. Is the behaviour documented by EBO for INVALID_REFERENCE on history items? (Documentation only; do not contact EBO.)
5. Would a retry or a different request shape change the result? Needs approval for any new live request.

## Decision the results feed (not decided here)
Whether the 24 affect local-server coverage. Until the owner decides, Core treats any blocking issue other than
`subordinate_server_unavailable` as forcing `coverage.local = incomplete` and blocks local promotion.

## Reporting
Lab findings and any later live-site findings are written up separately, each stating its `evidence_origin`, EBO version
and date. A lab result is never reported as a customer-site fact.
