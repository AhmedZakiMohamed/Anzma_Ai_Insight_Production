"""Common connector engine: the protocol-independent half of every connector.

An adapter (EBO EWS, Reference REST, BACnet/IP, ...) owns its transport, authentication, wire parsing and discovery. The
engine owns everything that must be identical for all of them so Core sees one behaviour:

  mapping     the approved Site Mapping, its content digest, origin binding and the PointMapper interface (ONE approval mechanism)
  units       the canonical metric units and the closed unit-conversion table
  records     UTC timestamp formatting and the ingest 1.0 event record
  batch       the ingest 1.0 batch envelope and the chunked, approval-gated batch builder
  telemetry   source reading + approved mapping -> ingest 1.0 telemetry record, with drop-and-count (moved from EBO in Phase 5)
  acceptance  what full Core acceptance of a batch means, and delivery through a Core sink (moved from Reference REST in Phase 5)
  retry       the protocol-independent backoff arithmetic (the caller owns the transport and the sleeping)
  errors      the one ConnectorError type (optionally carrying an SDK ErrorCategory)

Deliberately NOT here, because only one adapter has the behaviour today: the EBO evidence/approval gate for operational reads
(retrieval evidence, history binding) and the Reference REST durable checkpoint and outbox.

The engine depends only on ``connectors.sdk`` and the standard library, and never on an adapter. It adds nothing to the Core ingestion
1.0 contract and creates or approves no mapping.
"""
