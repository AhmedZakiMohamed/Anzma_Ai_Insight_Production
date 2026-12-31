# Device problems: a live list of disconnected and unstable devices

Status: **APPROVED by Amr, 2026-12-31: "Approve and build".**

## Intent

Before a visit, Anzma knows which devices are down, which keep dropping and what kind of engineer to send. The client sees
exactly which devices and systems are affected, not only counts.

## Decisions (Amr, 2026-12-31)

| Topic | Decision |
|---|---|
| Data | Only explicit connect/disconnect events (`offline_start/end`, `camera_offline/online`, `link_down/up`). Schneider (EBO) is a later step |
| Silent devices | Separate "Not reporting" group, never called disconnected, with a line saying its state is unknown |
| Devices | All systems and devices; filter by system and building |
| On the list | Every device that disconnected, even once; stays until solved or removed, even after reconnecting ("Back online") |
| Long outage | Disconnected 7 days or more: "Long outage: check for replacement" |
| Unstable | 3 or more disconnections within 7 days: "Unstable: needs repair" |
| Date filter | Default: everything since monitoring started. A filter narrows it; a device still disconnected always shows |
| Solved | Refused while the device is still disconnected |
| Remove | Needs a reason; history kept; records who; the device returns if it disconnects again |
| Who | Client users see their own buildings and systems. Solve/remove: client admin and Anzma. A ticket resolved for a back-online device marks it solved |
| Visit help | Engineer type from the system; earlier fixes from that device's tickets; create a ticket from a row; no spare-parts stock |
| Live and history | Refresh about every 30 seconds; click a device for its whole history |
| Count (Amr, 2026-12-31, replaces the 7-day column and 90-day history) | Every disconnection since monitoring started, until solved or removed. "Needs repair" (3 within 7 days) stays until then too |

## Approaches

| Approach | For | Against | Result |
|---|---|---|---|
| Work it out from stored events on each read; store only "solved/removed" | No background job, cannot drift from the events | Slower with very many events | **Recommended** |
| A table of outages kept up to date as data arrives | Fast | A second copy of the truth, more code and repair work | Not chosen |
| Add to the existing Reports screen | Smallest | Not live, no list to work from | Not chosen |

## Design

- Server: `GET /devices/problems` (filters), `GET /devices/{id}/history`, `POST /devices/{id}/review` (solved or removed,
  reason). Migration 051: `device_reviews` (asset, action, reason, ticket, who, when). A device is listed when it has a
  disconnection after its last review. Scope and permissions enforced on the server.
- Reuse the outage rules of `analytics/impl/tools/devices_offline_frequency.py` (repeated alarm = same outage; an end with
  no start is not an outage).
- Screen: **Device problems**, under Assets. Columns: device, building, system, state, down since, drops in 7 days,
  advice, engineer type, ticket. A second tab: Not reporting.
- Tickets hold no device today: the review table links the ticket to the device.

## My calls (change if wrong)

- "Not reporting" means no data for 24 hours from a device that sent data before.
- Solve/remove uses the `tickets.manage` permission (Administrator, so also Anzma).
- English only.

## Limits

- Schneider devices do not appear until disconnect events are defined for it and tried on a real system.
- A network device with several ports reports one state: one port coming back counts as the device coming back.
- History starts when monitoring started; earlier outages are unknown.

## Build order

1. Server list, history and review, with tests.
2. Screen.
3. Ticket button and earlier fixes.
4. Security review, all tests, try on screen with demo events. Commit only on Amr's word.
