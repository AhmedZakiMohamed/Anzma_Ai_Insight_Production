# Conversational Assistant: roadmap, dependencies and owner decisions

Status: **DRAFT.** Date: 2026-12-23.

- Closure: `phase1-closure.md`
- Phase 2: `../conversational-assistant-phase2/spec.md`
- Phase 3: `../conversational-assistant-phase3/spec.md`

## Dependency map

```mermaid
flowchart TD
  C[Phase 1 closure: C3 permissions, C2 freshness, C1 browser, C4 Arabic, C5 commit, C6 suite] --> A[P3-1 audit record]
  C --> WA[P2 wave A: freshness, equipment state, KPIs]
  J[Freshness job running, D5] --> WA
  A --> WB[P2 wave B: alert and incident explanations]
  WA --> WB
  P[Scoring policy decision, D10] --> WC
  WA --> WC[P2 wave C: maintenance, energy latest values]
  R[Retention decisions, D6 and D7] --> H[P3-2 persistent history]
  A --> H
  E[Real energy data and approval, D11] --> WD[P2 wave D: energy consumption]
  WC --> WD
  H --> S[P3-3 streaming, only if justified]
```

## Recommended order
| Step | Work | Relative effort |
|---|---|---|
| 1 | Phase 1 closure | M |
| 2 | P3-1 audit record (recommended before adding tools, so new reads are recorded from day one; needs your approval to split Phase 3) | M |
| 3 | Phase 2 wave A | L |
| 4 | Phase 2 wave B | M |
| 5 | Phase 2 wave C | M |
| 6 | P3-2 persistent history | M to L |
| 7 | Energy consumption; streaming | L; M (only if justified) |

C7 (latency) can run alongside any step.

## Owner decisions required

Before closing Phase 1:
- **D1** Is Egyptian greeting quality a release blocker? (Recommended: yes.)
- **D2** May Phase 1 be committed, which files and which branch?
- **D3** If the C3 finding is confirmed, approve requiring page permissions in chat. This can remove access some custom role has today.
- **D4** Accept a first-reply latency figure, or require warm-up.

Before Phase 2:
- **D5** Run the freshness job in deployments?
- **D10** Approve a maintenance scoring policy, or show factors only? (Recommended: factors only.)
- **D11** Is energy consumption wanted, and is there real meter data?
- **D12** Which P2-7 questions to include.

Before Phase 3:
- **D6** Retention periods.
- **D7** May a user delete conversations, and what remains in audit?
- **D8** May anyone other than the owner read conversation content?
- **D9** If the audit write fails: refuse the answer, or answer and raise an alarm? (Recommended: refuse, for data answers.)
- **D13** Approve doing P3-1 before Phase 2.

Release scope:
- **D14** The v0.2 architecture includes generating a report from an analysis and saving dashboards from chat-approved widgets. Dashboard creation by chat was excluded on 2026-12-16. Confirm the exclusion applies to v0.2 release acceptance, and whether report generation stays. Neither is in these specifications.
