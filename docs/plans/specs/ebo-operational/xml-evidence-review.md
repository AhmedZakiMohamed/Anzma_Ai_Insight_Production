# EBO XML ObjectSet evidence review (offline)

Written 2026-12-14. Offline review only. No live EBO request, no Core request, no mapping change or approval, no source or key provisioning, no database access. Raw XML stays outside the repository (`~/Desktop/ebo-xml-evidence/`). Site identifiers are redacted here (counts, shapes and labels only).

Status of this evidence: **supporting, not authoritative.** It never approves a mapping and never replaces the WSDL.

## 1. Files inspected and hashes
Folder: `~/Desktop/ebo-xml-evidence/` (3 files, recursive).

| Label | Size (bytes) | SHA-256 (first 16) | Notes |
|---|---|---|---|
| F1 `Export … 104923 2.xml` | 2,474,948 | `b39f8d8c0adaa29b` | Same bytes as the single file inside the earlier `…104923.zip` (checked). |
| F2 `Export … 132318.xml` | 687 | `c3c68516a824ee0d` | One point object. |
| F3 `Export … 132452.xml` | 660 | `2593408f5e94ccdc` | One point object. |

An empty (0-byte) `Export … 104923.xml` was seen earlier on the Desktop; it is not in this folder.

Header, identical in all three (explicit in XML): root `ObjectSet`, `Version=6.0.4.90`, `ExportMode=Standard`, `Note=TypesFirst`, root `SemanticsFilter=Standard` but `MetaInformation/SemanticsFilter=None` (the file contradicts itself; the effective setting is unverified), `RuntimeVersion=SourceVersion=6.0.4.90`, `ServerFullPath=/P5000`. The file does not say whether P5000 is the Lab restored backup; that link comes from our own notes.

## 2. Object inventory summary
| File | ObjectTypes defined | Exported objects (`OI`) | Object TYPEs |
|---|---|---|---|
| F1 | 1 (custom `udt.…`, base `tgml.TGML`, a graphic) | 1 (no children) | the udt graphic type |
| F2 | 0 | 1 | `server.point.AV` |
| F3 | 0 | 1 | `server.point.AV` |

Total exported objects: **3**. F1's embedded 2.45 MB gzip/base64 payload is a TGML graphic (1600x850, 57 relative `Bind` names, no absolute paths or ids); it is display content, not inventory.

## 3. Actual point objects found
**2** (F2 and F3), both `server.point.AV` (an analog value point). Neither is a sensor input point itself; each is an AV object.
F1 contributes **0** point objects (a graphic type and one empty instance of it).

## 4. Reference relationships (explicit)
- Each AV has one property `Value` holding one `Reference` element: `Object=<absolute EBO path>`, `Property=<property name>`, `DeltaFilter=0`, `Locked=1`, `Retransmit=0`, `TransferRate=10`.
  - F2: the reference target path has 3 segments below the root and targets a named property (not `Value`), i.e. a reference into a *different object's* property.
  - F3: the target has 4 segments under a device/IO-bus style path, property `Value`.
- Each AV therefore **mirrors another object's value**. The export holds the binding, not the value.
- Neither target object is exported, so both references are **unresolved within the evidence** (2 of 2).
- F1: 18 property references (type `system.pt.Simple`, relative names), 4 object references (`system.Object`), 1 `FILE` parameter. All relative; none resolvable. Not points.

## 5. Available metadata and units
Explicit in the XML:
- Object display name and TYPE (`server.point.AV`) for F2 and F3.
- The reference path and property name described above.
- F1: 19 `Unit` elements, all `Value="0x10001"`, attached to the graphic type's property references, not to points.

Not present in any file: data type of a point value, unit of a point, point description, engineering range/limits, alarm settings, EWS object id (the `00/…` style our connector uses), GUIDs, timestamps, quality/state vocabulary.
Unit strings seen in F1 (kW, °C, Pa, CFM, inWC) are display text inside the graphic. They are not bound to any point and must not be used as units.

## 6. Comparison with the existing inventory
Inventory snapshot (`local_out/discovery.json`, local and gitignored): 26 assets, 805 points. Point record fields: `asset_external_id`, `data_type`, `external_id`, `name`, `unit`, `metadata`.
Our mapping keys (`mapping.py`): exact `point_external_id`, `asset_external_id`, `metric_code`, `source_unit`, quality rules.

| Question | Answer from the evidence |
|---|---|
| Does any XML field carry an EWS external id? | **No.** XML paths and display names are not EWS ids. |
| Can any XML object be safely matched to an inventory record? | **No reliable match.** |
| Name coincidence? | F2's display name appears inside exactly **1** inventory point's `external_id` and `name` (a float point, no unit, 3-segment id not starting with `00/`). That is a display-name coincidence. Per the rules it is **not a match** and is not used. F2's reference target and F3's path/name have **0** hits in the inventory. |
| Units / data types explicit for any point? | **No.** The inventory shows float for the coincident point with no unit; the XML adds nothing. |
| Support for point-to-metric mapping? | **None.** Display names such as "Avg Temp" suggest a quantity, but names must never infer a metric. |
| Inconsistencies WorkStation vs inventory? | Cannot be established. Only 2 objects, neither resolvable. One observation (fact): the inventory holds 26 assets, so the folder this evidence points to (referenced paths) mostly does not appear in the snapshot; the snapshot is also known to be incomplete (68 TIMEOUT, 24 INVALID_REFERENCE). Incompleteness of the snapshot, not an inconsistency, is the likely reason, but that is an assumption. |

## 7. Mapping candidates (all UNAPPROVED)
There are **zero** mapping candidates supported by this evidence. The one coincident inventory point is recorded only as a lead for Ahmed to examine: **UNAPPROVED, not a candidate**, because the match is by display name alone, with no unit and no metric evidence.
No `metric_code` or `source_unit` can be proposed from these files. `mappings.example.json` and the current mapping are unchanged.

## 8. Evidence gaps and unresolved references
- 2 of 2 AV references point to objects not exported (unresolved).
- No EWS id for any exported object; no path-to-EWS-id rule (and none may be inferred).
- No units, data types, descriptions or limits for any point.
- No evidence of how the EBO `Value` of an AV maps to `GetValues` sample time or quality.
- No alarm, history or enabled-trend configuration exported.
- Effective `SemanticsFilter` unclear (root says Standard, metadata says None).
- Whether P5000 equals the Lab restored backup is not stated in the files.
- Still missing from before: the WSDL, the Lab source and key, and an Ahmed-approved mapping.

## 9. Exact impact on the six remaining T3 tasks
| # | Task | Impact of this evidence |
|---|---|---|
| 1 | SOAP request builders/parsers for GetValues, GetHistory, GetAlarmEvents (blocked on WSDL) | **None.** The XML is not a WSDL; no shapes inferred. Still blocked. |
| 2 | Lab source and API key provisioning (Ahmed) | **None.** |
| 3 | Site mapping prepared and approved by Ahmed | **None, at most a lead.** Two unresolved AV objects; no ids, units or metrics. Nothing to add to the mapping, nothing approvable. |
| 4 | Bounded live probe (separate approval) | **Minor.** The two AV points show a candidate kind of object to sample later, but selection still uses inventory ids chosen by Ahmed. No change to the plan. |
| 5 | Core-bound lab ingest | **None.** |
| 6 | Unmapped-inventory listing and coverage evidence | **None.** Cannot reconcile 2 objects against 805 inventory points. |

Does the XML evidence change the T3 plan? **No.** It slightly improves understanding that AV objects can be bindings to other points (a derived or mirrored value would be a second source for the same quantity; mapping must avoid double-counting one natural key, which Core allows only once per asset and metric), and confirms ObjectSet exports of selected objects carry no ids or units. Both are recorded here, not acted on.

## 10. Recommended next steps
1. Ahmed saves the WSDL and runs the offline `wsdl-shape --wsdl-file` (the only route to unblocking task 1).
2. If object-level evidence is wanted, export the *target* objects of the two AV references (and their parent folders) with the semantics/units settings Ahmed chooses; confirm which one the `SemanticsFilter` really is. Even then it corroborates names/units only; EWS ids must still come from the connector's own discovery snapshot.
3. Ahmed decides whether an AV that mirrors another point is in or out of any mapping (double-counting risk), when preparing the mapping himself.
4. Provision the Lab source and key (Ahmed), and keep Lab and Live separate.
5. No live probe or Core-bound run without his separate approval.
