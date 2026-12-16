# OPC UA dependency assessment (nothing installed)

Facts below come from one web lookup on 2026-12-14 (search snippets, not the live registry pages) plus prior knowledge where marked. Re-verify on PyPI/GitHub before any decision.

## Candidate 1: asyncua (FreeOpcUa "opcua-asyncio")
- Pure-Python asyncio OPC UA client and server; successor of the older `python-opcua`. Current GitHub repo targets Python >= 3.10.
- Latest release: sources disagree (1.1.8 likely; older snapshots show 1.1.5/1.1.6). Confirm on PyPI.
- License: LGPL-3.0 per Snyk/Guix (Cloudsmith also lists GPL-3.0+; metadata may vary by release). LGPL is usable as an unmodified, dynamically imported library but needs
  legal review for how Anzma ships images and any modifications; weaker than MIT/Apache.
- Security: CVE-2023-26150 (improper authentication, access without encryption/authentication) affected versions before 0.9.96; none known for the current release per Snyk. A
  security-policy/endpoint-selection setting must be enforced by us (SignAndEncrypt, certificate trust list), not left at defaults.
- Fit: client with subscriptions, read of Value/SourceTimestamp/StatusCode (maps cleanly to our timestamp and quality rules); needs `cryptography` (native wheel) and other transitive packages (prior knowledge, verify).
- Compatibility: Python 3.11 in the project's venv is within range; async code needs a thin sync wrapper in the adapter.
- Maintenance: active project (recent releases per Cloudsmith); bus factor and release cadence to be checked on GitHub.

## Candidate 2: open62541 (C library, MPL-2.0 per prior knowledge, unverified) with a Python binding
- Mature C implementation; the C core has had several CVEs (an integer-overflow/OOB-write CVSS 8.8 fixed in 1.3.19/1.4.18/1.5.6; discovery-service memory exhaustion), so the version and patching matter.
- Python bindings are less standard/less maintained (not assessed); native build and image complexity; licence of the binding not confirmed.

## Alternatives
- Legacy `python-opcua`: superseded; not recommended.
- Node `node-opcua` (MIT, prior knowledge): wrong runtime for this Python stack.
- Own minimal OPC UA binary client: large protocol and security surface (secure channel, certificates); not recommended.
- No OPC UA: reach OPC UA servers through a vendor gateway that publishes MQTT (uses the already-built adapter).

## Recommendation
If OPC UA is wanted, asyncua is the only practical candidate. Before approving: confirm the latest version and licence text, a legal review of LGPL-3.0 for our distribution, pin
the version and hashes in requirements, add dependency scanning, require signed/encrypted endpoints and a certificate trust list, and build it behind the same adapter boundary
with a simulator (asyncua's own server can serve as the test server, test-only). Needs owner approval of the dependency and licence. Until then: no install.

Sources: https://pypi.org/project/asyncua/ , https://snyk.io/advisor/python/asyncua , https://cloudsmith.com/navigator/pypi/asyncua , https://github.com/FreeOpcUa/opcua-asyncio , https://advisories.gitlab.com/pkg/pypi/asyncua , https://security.snyk.io/package/conan/open62541
