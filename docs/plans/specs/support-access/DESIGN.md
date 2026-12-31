# Support access for Anzma engineers: first stage

Status: **BUILT 2026-12-31, not committed.** Protection checked on a running test app; unit and contract tests pass apart
from the known Windows-only ones. Not checked: real email delivery, the install image, the database integration tests.

## Intent

Under a service contract, Anzma engineers do preventive and emergency visits. They look at alerts and their state on the
client's dashboard and fix what can be fixed remotely; a site visit follows only if needed.

## Approaches

| Approach | For | Against | Result |
|---|---|---|---|
| Client's VPN or screen share, named time-limited accounts | Uses what exists | Client's admin can reset the password; depends on the client's IT | **Chosen (Amr, 2026-12-31)** |
| Own outbound link to Anzma and a key sign-in | Controlled by us, matches the support document | Large build | Later, when a contract justifies it |
| Both now | | Builds before the need is shown | Not chosen |

## Decisions (Amr, 2026-12-31, second round; these replace the earlier setup)

1. **The Anzma Support role is built into the product.** The client's admin does not create it, and cannot edit it, give it
   to anyone or take it away.
2. **The client cannot disable an Anzma account**, and so cannot reset its password, edit it or delete it either.
3. **Anzma's accounts are in the database from the start** of every installation, so Anzma's people can open the dashboard
   remotely (through the client's VPN) at any time while it is running at the client. They never expire. Proposed: an
   install script creates them and takes a different password for each client, which is never stored in the code.
   Amr's teammate handles the SaaS side; what that covers is not agreed yet.
4. **"Ask Anzma":** the client can ask anything or request a visit from inside the system, and it reaches Anzma by email.
   Engineers also get incident tickets. Ticket or mail for the request: to be designed.

## Our part (APPROVED by Amr, 2026-12-31: "full super admin")

The Anzma accounts are **full super admins**: everything the client's Administrator can do, including building data, chat,
settings and users. The client's admin cannot touch them. This replaces the limited role above (decision 1). Amr accepted
that this goes beyond the support document ("support does not imply unrestricted access to building data"); the service
contract must say Anzma has full access.

Built as the smallest change: an Anzma account is an `Administrator` marked `users.is_vendor` (migration 040).

1. Only an Anzma account may change, disable, delete or reset an Anzma account.
2. The accounts stay visible in the users list and every action is audited. Nothing is hidden.
3. `scripts/create_anzma_accounts.py` creates them at install; passwords are given there, one set per client.
4. Creating the client's first admin still works when Anzma accounts exist.
5. Anzma accounts do not receive the client's tickets automatically; add them to a team for that.

"Ask Anzma" (built 2026-12-31): any signed-in user sends a question or visit request from the console; it is emailed to
`ANZMA_SUPPORT_EMAIL` and audited. Email only, no ticket.

## Security review, 2026-12-31

Fixed: no reset link for an Anzma account is ever emailed (another Anzma account gets it on screen; or rerun the script);
only the Administrator role is locked; a race on the last client admin; the disable button is off for Anzma accounts.

**Open:** anyone who can reach the sign-in page can lock an Anzma account for 15 minutes with five wrong passwords.
Anyone with the server or database can create or remove Anzma accounts; code cannot stop that.

## To fix before use

- Fixed 2026-12-31: invitation links broke when `FRONTEND_URL` ended with `/console`; the console now also serves
  `/accept-invitation`. No setting to change. Open one real invitation link to confirm.
- Try the steps above once on screen with an **Anzma Support** account.

## Limits

- The account stays open after a contract ends, and Anzma needs its own way to remove access for an engineer who
  leaves. Not designed yet.
- The client cannot switch an Anzma account off in the product; only their VPN can. The support document promises the
  client can revoke access, so the service contract should say this.
- Emergencies reach Anzma only if real email works (not tested) or the client calls.
- No schedule for repeating preventive visits exists in this design.

## Conflict with the support document

`docs/SUPPORT_OPERATIONS_AND_REMOTE_MANAGEMENT.md` says outbound connections only, no VPN, and that a support engineer is
not a permanent customer account. This first stage is a temporary exception: the client's own remote access and
contract-long accounts.
