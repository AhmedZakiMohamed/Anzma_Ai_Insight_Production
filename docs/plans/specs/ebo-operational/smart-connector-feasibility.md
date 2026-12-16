# Smart Connector feasibility assessment

Written 2026-12-14. Investigation and documentation only. No code, test, migration, frontend or configuration change; Smart Connector not downloaded or installed; no request to EBO or Core; no source or key created; no probe.

**Evidence method and its limits.** Only public web pages and search results were read (the lookups carried no project or site data). Of the four references you listed, only reference 1 could be read. References 2, 3 and 4 (community.se.com) returned HTTP 403 to the fetch tool, so their content is **UNKNOWN to this review**, not assumed. Further statements below come from web-search result snippets of other community.se.com pages that could not be opened in full; they are labelled *snippet (community, unofficial)* and are weaker than the official FAQ. Nothing was taken from memory.

## 1. Executive recommendation: MORE EVIDENCE REQUIRED
Do not adopt, and do not start a PoC yet. Reasons:
- No official compatibility statement for EBO 6.0.4.90 or EWS 1.2 was found (UNKNOWN).
- The one official page found (FAQ, last modified 2026-06-20) still names **Runtime 2.4**; a Runtime 2.5.x exists (snippet), so the current supported version is UNKNOWN.
- Nothing verifies that the REST gateway preserves timestamps, State, units, paging and error detail for GetValues / GetHistory / alarm events.
- Smart Connector sits **on top of EWS** (official FAQ), so it cannot fix the EBO semantics that block T3/T4 (sample-time meaning, State vocabulary, alarm vocabulary). It adds a Windows runtime, a licence and a vendor dependency on the path.
- Evidence suggests the framework uses EWS **subscriptions** (snippet). Our connector's rule is read-only with no subscribe/notification operations (`Subscribe`, `GetNotification` are on the forbidden list). That conflict needs a Schneider answer before any PoC.

Recommended: keep **A** (direct EWS) as the T4 path, send the questions in section 6, and decide on a PoC (section 7) only if the answers are satisfactory.

## 2. Evidence-backed answers

### 2.1 EBO compatibility
| Question | Answer | Status |
|---|---|---|
| Compatible with EBO 6.0.4.90? | No statement found. | **UNKNOWN** |
| Required Runtime version? | Official FAQ names "Runtime 2.4 (Commercial)" and "Runtime 2.4 (Developer)". A community post says Smartconnector 2.5 (2.5.4 release notes) is available from smartconnectorserver.com. No statement ties either to an EBO version. | 2.4 = FACT (FAQ, may be stale); 2.5.x = snippet; the right one for 6.0.4.90 = **UNKNOWN** |
| Official compatibility matrix? | None found. Search pointed to the Smart Connector download centre and the 2.5 documentation, which were not reachable here. | **UNKNOWN** |
| EWS 1.1 / 1.2 dependency? | None stated in any readable source. Our own saved lab WSDL uses `version="1.2"` and marks the alarm filter types as "EWS V1.1" in schema comments (fact from our WSDL, not from Schneider's Smart Connector material). | **UNKNOWN** for Smart Connector |

### 2.2 Data access (GetValues, GetHistory, alarm events)
Supporting EWS does not prove the three operations (per your instruction); none is verified.
| Data | Native / custom | Timestamp, unit, state, paging, errors preserved? | Notes |
|---|---|---|---|
| Current values | The RESTful EWS Gateway is a *specific implementation of the REST Extension Framework* (snippet). Which gateway endpoint maps to EWS `GetValues`: not verified. | **UNKNOWN** | A forum reply says GetValues/GetItems hit the field bus on every call (snippet), consistent with our own load caution. |
| History | A "Trends" capability with caching is mentioned (snippet). Mapping to EWS `GetHistory`, paging and `MoreDataRef` handling: not verified. | **UNKNOWN** | Cached responses could differ in freshness from direct EWS. |
| Alarm events | The gateway PDF's table of contents has an AlarmEvents section (5.3.1) (snippet); the Swagger State enum is reported as `Normal, Active, Acknowledged, Reset, Disabled` and a forum post says the documentation for it is wrong (snippet). | **UNKNOWN** | Documented-wrong State semantics would be a normalization risk. Useful only as an unverified lead for our own open State question. |
Deterministic normalization in Anzma needs: per-value sample timestamp with zone, State vocabulary, unit, stable ids and error detail. None is confirmed through the REST layer. Direct EWS already gives us the verified WSDL shapes (`TimeStamp` dateTime, integer `State`, `ErrorResult{Id,Message}`), though their *semantics* are also still open.

### 2.3 Secure REST API for Anzma
| Question | Answer | Status |
|---|---|---|
| REST for Core to consume? | Yes in principle: a RESTful EWS Gateway exists (documentation is a PDF; community threads refer to versions 2.3, 2.4 and 2.5) and it is described as a REST Extension Framework implementation served via OWIN (snippet). Whether it is out of the box or needs a custom extension: not established. | gateway exists = snippet; packaging **UNKNOWN** |
| Authentication | OAuth Bearer is reported as native; a 2018 reply says Basic authentication alongside OAuth "is not on the roadmap", while another user reports Basic worked (snippet). | **UNKNOWN / conflicting** |
| Authorization model, TLS, rate limits, request limits, per-client access | The PDF has a "Security Considerations" section (section 7) but its content was not readable. | **UNKNOWN** |
| Two independent processes on one instance | Reference 3 exists for exactly this question; unreadable (403). | **UNKNOWN** |
| Preserves EBO semantics | See 2.2. | **UNKNOWN** |

### 2.4 Deployment
| Question | Answer | Status |
|---|---|---|
| Separate Windows machine from EBO? | Official FAQ: "The Smart Connector itself runs outside the EBO server and consume or server data to EBO server vie the EcoStruxure web services 'EWS'." So it is designed to run outside EBO. | **FACT** (FAQ) |
| Windows / runtime requirements | Only unofficial: a 2021 reply says Windows Server 2019 with SQL Server 2019 or Express 2019 is supported; a 2018 reply says the only official specification is the operating system. No current official requirement read. | snippet; **UNKNOWN** officially |
| Continuous connectivity to EBO? | Not stated. | **UNKNOWN** |
| Behaviour on EBO disconnect or restart | Not stated. | **UNKNOWN** |
| Buffering / retry | Not stated. Until proven otherwise Anzma must own retry, back-off and gap handling. | **UNKNOWN** |

### 2.5 Licensing and commercial feasibility
| Claim | Source and status |
|---|---|
| Developer Runtime is free for extension developers, valid up to **90 days on their development machine**; when it expires download a new licence. | Official FAQ FA378203, last modified 2026-06-20. **FACT as of that page date.** It is a developer-licence term, not described as a time-limited offer. The page names Runtime 2.4. |
| Is the "90-day offer" still valid today? | The FAQ text above is current as of 2026-06-20; whether it covers Runtime 2.5.x is **UNKNOWN**. Community posts report developer licences showing expired on install (2.5) or invalidated after a reboot because the machine thumbprint changed (snippet, unofficial). |
| Development vs production | Developer licence = development machine, up to 90 days (FAQ). A PoC at a customer or against a live site is outside the quoted terms; whether lab testing on a shared VM is allowed is **UNKNOWN**. Community describes three tiers: 30-day evaluation, 90-day developer, permanent commercial (snippet). |
| Production deployment licence | FAQ: order part number **SXWSWSCDL100001**, then download "Runtime 2.4 (Commercial)"; "The cost of Smart Connector itself as defined by the developer" (FACT). A forum answer calls SXWSWSCDL100001 the only licence fee and says EWS licensing is covered (snippet, 2017-era). |
| Public price | None found. The Schneider eShop (Saudi region) page showed SAR 0.00 with sign-in required, which is a placeholder, not a price. **UNKNOWN: obtain a quote.** |

## 3. Official sources
Official Schneider:
1. FAQ FA378203, "What is the difference between EBO SmartDriver and Smart Connector?" (read in full, 2026-12-14): https://www.se.com/ae/en/faqs/FA378203/
2. Smart Connector deployment licence, Schneider eShop listing (search result only; price not usable): https://eshop.se.com/sa/smartconnector-deployment-license-ecostruxure-building-operation-windows-service-middleware-framework-sxwswscdl100001.html

Schneider community pages (Schneider-hosted but user/staff forum content; **references 2 to 4 returned 403 and are unread**):
3. Ref 2: https://community.se.com/t5/Building-Automation-Knowledge/EBO-SmartDriver-and-Smart-Connector/ta-p/191230 (UNREAD)
4. Ref 3: https://community.se.com/t5/SmartConnector-Forum/Can-two-separate-processes-access-one-SmartConnetcor-SOAP-REST/td-p/155933 (UNREAD)
5. Ref 4: https://community.se.com/t5/Building-Automation-Knowledge/Support-route-for-Smart-Connector-Framework-issues/ta-p/585 (UNREAD)
Snippet-only (search results; not opened):
6. RESTful EWS Gateway configuration article: https://community.se.com/t5/Building-Automation-Knowledge/Configure-SmartConnector-RESTful-EWS-Gateway-to-serve-EBO-data/ta-p/416646
7. Gateway documentation for v2.5 thread: https://community.se.com/t5/SmartConnector-Forum/EWS-RESTful-Gateway-documentation-for-SmartConnector-v2-5/td-p/434966
8. Basic authentication thread: https://community.se.com/t5/SmartConnector-Forum/RESTful-EWS-Gateway-support-for-Basic-Authentication/td-p/156797
9. 2.5.4 release notes thread: https://community.se.com/t5/SmartConnector-Forum/Smartconnector-2-5-4-release-notes/td-p/385076
10. Ordering and obtaining a Smart Connector: https://community.se.com/t5/Building-Automation-Knowledge/Ordering-and-obtaining-a-Smart-Connector/ta-p/188850
11. Commercial licence cost thread: https://community.se.com/t5/SmartConnector-Forum/Commercial-license-cost/td-p/97416
12. Supported Windows and SQL version thread: https://community.se.com/t5/SmartConnector-Forum/SmartConnector-supported-windows-and-SQL-version/td-p/313240
13. Developer licence invalidated after reboot: https://community.se.com/t5/SmartConnector-Forum/Developer-license-invalidated-after-reboot/td-p/464204
Not reached (needed): the Smart Connector download centre (smartconnectorserver.com) and the official "SmartConnector RESTful EWS Gateway" PDF and Developers Guide.

## 4. Facts, assumptions, unknowns
- **Facts (official, read):** Smart Connector is a development framework that runs outside the EBO server and exchanges data with it via EWS; developer Runtime is free, up to 90 days on a development machine; production needs SXWSWSCDL100001 plus the commercial runtime; the extension's own cost is set by its developer; no public price.
- **Facts about our side:** our connector is direct EWS, read-only, digest auth, verified WSDL shapes for GetValues/GetHistory/GetAlarmEvents, offline pipeline complete, Lab provisioning and mapping approval (Ahmed Zaki) still open.
- **Unofficial / snippet (weak):** Runtime 2.5.x exists; OAuth Bearer native, Basic uncertain; AlarmEvents State enum and its documentation error; GetValues/GetItems hit the field bus per call; Windows Server/SQL Server 2019; EWS subscription cleanup in 2.5.4 implying subscription use.
- **Assumptions (mine, to verify):** the REST gateway adds a translation layer that may drop or reshape EWS fields; a Windows host plus SQL Server adds an operational component per site; vendor-dependent upgrades would follow Schneider's release cadence.
- **UNKNOWN:** everything marked UNKNOWN in section 2, including compatibility with 6.0.4.90, supported runtime version, semantic preservation, TLS and limits, two-client safety, buffering and retry, production price, and whether lab testing fits the developer licence.

## 5. Architectures compared
| Criterion | A. Direct EWS (current) | B. EWS -> Smart Connector (gateway) -> REST -> Anzma | C. Custom Smart Connector extension -> REST -> Anzma |
|---|---|---|---|
| Complexity | Lowest: one hop, already built and unit-tested | Adds a Windows runtime, its database and licence, plus a REST client | Highest: B plus writing and maintaining a .NET extension |
| Reliability | Anzma owns retry and gap handling; we control it | Extra moving part; behaviour on EBO or runtime restart UNKNOWN | Same as B; custom code risk |
| Security | Digest over TLS to EBO, read-only allowlist enforced in our code | New exposed REST surface; auth/TLS/limits UNKNOWN; possible subscription use conflicts with our read-only rule | Same unknowns, more attack surface we write |
| Licensing | None beyond the EBO EWS licence we already use | Production part SXWSWSCDL100001 plus runtime; price unknown; developer licence not valid for production | B plus developer/extension cost |
| Data coverage | Exactly the verified WSDL fields (timestamp, State, unit, ids, errors, paging) | Only what the gateway exposes: UNKNOWN | Could cover more, at custom effort |
| Maintenance | Our code against a stable WSDL | Runtime and gateway version upgrades, doc drift (reported documentation errors) | Highest: ours plus vendor framework |
| Vendor dependency | EBO only | EBO plus Smart Connector release and licensing | Same, deeper |
| Open EBO semantics (T3/T4 blockers) | Unchanged | **Unchanged**: still EWS underneath | Unchanged |
| Anzma rules (Core system of record, existing ingest contract, approved mapping by Ahmed Zaki, evidence not attestation, lab/live separation, no writes) | Satisfied by our pipeline | Satisfiable only if a thin connector still does all normalization and mapping; otherwise violated | Same, and the extension must not map or write |

## 6. Questions to send (to Schneider or Amr; Ahmed Zaki decides who asks)
1. Which Smart Connector Runtime version is supported with EBO 6.0.4.90, and is there an official compatibility matrix? Which EWS versions (1.1, 1.2) does it use?
2. Does the RESTful EWS Gateway expose, one-to-one, EWS GetValues, GetHistory and GetAlarmEvents? Please give endpoint names and request/response schemas.
3. Does each value keep its EWS TimeStamp (with zone), State, Unit, item Id and per-id error text? Are responses cached, and for how long (values, trends, alarms)?
4. Is paging (`MoreDataRef`) exposed for history and alarms? How are timeouts and partial failures reported?
5. Does the gateway or framework create EWS subscriptions or notifications on EBO? Can it run strictly read-only with no subscribe/notify and no write operations?
6. Authentication and authorization options (OAuth Bearer, Basic), TLS configuration, per-client credentials, rate and request limits.
7. Can two independent processes use one runtime instance safely (reference 3 thread)?
8. Supported Windows and SQL Server versions; is a separate host from EBO supported; what happens on EBO disconnect, runtime restart or network loss; any built-in buffering or retry?
9. Current developer-licence terms for Runtime 2.5.x: is the 90-day developer licence valid, can it be used for lab validation of a third-party client, and what is not allowed? Why was no 2.5 evaluation licence listed in 2022?
10. Production licence: scope of SXWSWSCDL100001 (per runtime, per EBO server, per site), the current price, and what "cost defined by the developer" means for the standard gateway.
11. Independently of Smart Connector (this also unblocks T4): what is the meaning of the EWS `TimeStamp` (sample time or update time, and its zone), the integer `State` vocabulary, alarm `State`/`Type`/`Priority` vocabularies, and what does an empty `GetAlarmEventsFilter` return?

## 7. Minimal bounded PoC proposal (NOT executed, not approved)
Only after the answers to questions 1, 2, 3, 5, 8 and 9 are in writing and Ahmed Zaki approves in writing:
- **Scope:** lab only (the restored P5000 backup, never a live customer site), one Developer Runtime on a separate Windows lab machine, RESTful EWS Gateway only, no custom extension.
- **Reads:** at most the same bounded set as our probe plan (5 value ids, 1 history id, one explicitly filtered alarm query), nothing else; no subscriptions, no writes.
- **Success criteria:** each field the pipeline needs (timestamp with zone, State, unit, id, error text, paging) is present and identical to the direct-EWS result for the same ids in the same minute; two independent clients work; behaviour on a restart is recorded.
- **Output:** raw responses kept local, gitignored, 0600; nothing sent to Core; a comparison note only.
- **Stop conditions:** any subscription or write observed, any field missing or altered, licence conflict, more than a one-day setup.
- **Cost bound:** about one engineer-day plus the lab VM, no purchase.

## 8. Effect on the T4 plan
**No change to the T4 critical path.** Smart Connector does not resolve the blockers T4 targets (EBO timestamp/State/alarm semantics, Lab source and key, approved mapping), because it sits above EWS.
Parts that stay as proposed: semantics resolution, read-only runner and CLI, Lab provisioning (Ahmed Zaki), mapping approval (Ahmed Zaki), first lab ingest, manifest update.
Only additions:
1. Include question 11 in the EBO semantics step (useful whichever architecture wins).
2. Add a decision point after the Schneider answers: continue with A, or approve the section 7 PoC. The pipeline (`wire`, `normalize`, `mapping`, `batch`, `evidence`) is unaffected: if B were ever adopted, only the transport behind `read_raw` would change, and it would still have to produce the same internal readings.

## 9. Files inspected
Repository: `connectors/ebo_ews/DESIGN.md`, `connectors/ebo_ews/client.py`, `connectors/ebo_ews/wire.py`, `connectors/ebo_ews/pipeline.py`, `connectors/ebo_ews/manifest.json`, `docs/plans/specs/ebo-operational/t3-progress.md`, `docs/plans/specs/ebo-operational/spec.md`, `docs/plans/specs/ebo-operational/live-probe-plan.md`, local `local_out/ebo_p5000.wsdl` (comments only). External: the sources in section 3.
Only this report file was created.
