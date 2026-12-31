# Anzma Connected Support and Remote Management

**Status:** User-approved product direction, 30 November 2026. This is a project requirement from the work discussion, not a statement from the CEO source documents. The central Anzma Support Control Plane is to be built as part of this project; it is not implemented yet.

**Interim exception (Amr, 2026-12-31):** until the control plane exists, engineers may use the client's own VPN or screen share with named, time-limited accounts. See `docs/plans/specs/support-access/DESIGN.md`.

## Product outcome

Customers can receive timely support for operational problems, software defects, and upgrades without routinely arranging an on-site visit. This capability applies to the deployment and all supported connector categories.

## Roles and trust boundaries

- **Integration Administrator** is a customer-side role for connector setup, mappings, credentials, and sync.
- **Anzma Support Engineer** is a vendor-side identity in the Anzma support control plane, not a permanent customer-Core account.
- The customer deployment makes outbound authenticated connections only. Do not expose an inbound shell, VPN, or general-purpose remote command channel.
- A support session requires customer authorization, a case and reason, narrow scope, expiry, revocation, and an audit record. Support does not imply unrestricted access to building data.

## Automatic support event reporting

After enrollment, report allow-listed operational events from supported components, including startup/shutdown, health degradation/recovery, dependency failures, software exceptions, connector connection/sync failures, incomplete sync, and update/check/rollback outcomes. Use bounded queues, retry/backoff, rate limits, and local buffering so loss of support connectivity cannot block customer operations.

Each automatic event is limited to installation identifier, product/component version, component, stable event/error code, severity, timestamp, correlation identifier, and approved numeric health/resource measurements. Normalize exception fingerprints. Do not attach request/response bodies, prompts, chat answers, raw stack locals, credentials, tokens, personal data, or building operational records. Generate diagnostic bundles locally and send only after customer review and approval.

Connected support reporting uses a separate outbound channel to Anzma and only sends health or error details that the customer has approved.

## Updates and upgrades

- Publish versioned, signed update metadata and artifacts. Verify signatures and compatibility before installation.
- The customer configures update approval or maintenance-window policy. Do not permit arbitrary remote code execution or unapproved updates.
- Capture pre-upgrade health, take/verify the required backup, apply the signed update, run readiness checks, and roll back on failure where supported.
- Report update availability and outcome without customer data. Keep reviewed support-bundle and manual-package paths for deployments without outbound connectivity.

## Customer experience

The customer-facing support window is named **Help from Anzma**. It supports problem/bug reports, help requests, update/upgrade requests, and meeting requests. It displays a case number, status, owner, messages, and history. Anzma engineers receive email notifications containing a case reference and authenticated link; the Control Plane is the case system of record, not the email thread.

An internal form designer lets Anzma engineers assemble and reorder reusable request templates with instruction text, single/multiple choice, short/long open answers, and approved attachments. Customers review any diagnostic data before sending. Meeting requests include requested dates/times, timezone, duration, and topic; an engineer confirms the booking. Do not promise response times or calendar availability until support hours and calendar integration are defined.

The customer can see enrollment and connection status, choose the permitted reporting policy, review and approve a support session or diagnostic bundle, see support access/actions, revoke access, and control update policy. Automatic operational events can create or update a deduplicated support case when actionable; repeated health checks must not flood engineers. Anzma receives actionable health/error events without building records or chat content.

## G1 MVP and later qualification

The G1 Help from Anzma MVP includes case intake/history, reusable engineer-authored forms, email notifications, meeting requests, and allow-listed operational event reporting. The Anzma Support Engineer identity, case-scoped remote sessions, customer-reviewed diagnostic transfer, and signed update/rollback pipeline require later qualification before customer enablement.

## Dependencies before end-to-end qualification

1. An Anzma-operated support endpoint/control plane, enrollment flow, and per-deployment credentials.
2. Customer-side event outbox/sender and policy/consent surface.
3. Case intake, configurable form templates, email notification adapter, authenticated case thread, and meeting request/confirmation.
4. Vendor support identity lifecycle, case-scoped grants, expiry/revocation, and audit review.
5. Artifact signing, key rotation, update compatibility policy, backup/rollback procedure, and release channel.
6. Privacy review, retention policy, network/security documentation, and customer acceptance evidence.

Until the endpoint and control plane exist, local diagnostics and contract implementation do not count as successful delivery to Anzma.
