"""Versioned, vendor-neutral contracts for independently run Anzma connectors."""

from .inventory import BlockingIssue, InventorySnapshot, InventoryValidationError
from .inventory_v11 import InventorySnapshotV11, parse_inventory_snapshot, upgrade_to_1_1
from .inventory_v12 import ExternalNode, InventorySnapshotV12, parse_snapshot
from .inventory_v13 import InventorySnapshotV13, LabelledNode
from .contracts import (
    AssetDiscoveryConnector,
    CanonicalEvent,
    ConnectorHealth,
    ConnectorLifecycle,
    ConnectorManifest,
    ConnectionTest,
    CurrentStateConnector,
    EventHistoryConnector,
    EventSubscriptionConnector,
    ExternalAsset,
    ExternalPoint,
    Page,
    StateObservation,
    TelemetryHistoryConnector,
    TelemetryReading,
    load_manifest,
)
from .capabilities import (CAPABILITIES, CurrentTelemetryConnector, UnknownCapability, canonical_capability,
                           declared_names, manifest_capabilities)
from .descriptor import AdapterDescriptor, DescriptorError, load_descriptor
from .errors import (ConnectorFailure, ErrorCategory, UnsupportedCapability, classify_exception, classify_http_status,
                     redact_details, redact_text)
from .quality import CORE_QUALITIES, QualityNotSendable, quality_for_core, require_core_quality

__all__ = [
    "BlockingIssue", "InventorySnapshot", "InventorySnapshotV11", "InventoryValidationError",
    "parse_inventory_snapshot", "upgrade_to_1_1", "ExternalNode", "InventorySnapshotV12", "parse_snapshot",
    "InventorySnapshotV13", "LabelledNode",
    "AssetDiscoveryConnector", "CanonicalEvent", "ConnectorHealth", "ConnectorLifecycle",
    "ConnectorManifest", "ConnectionTest", "CurrentStateConnector", "EventHistoryConnector",
    "EventSubscriptionConnector", "ExternalAsset", "ExternalPoint", "Page", "StateObservation",
    "TelemetryHistoryConnector", "TelemetryReading", "load_manifest",
    "CAPABILITIES", "CurrentTelemetryConnector", "UnknownCapability", "canonical_capability", "declared_names",
    "manifest_capabilities", "AdapterDescriptor", "DescriptorError", "load_descriptor",
    "ConnectorFailure", "ErrorCategory", "UnsupportedCapability", "classify_exception", "classify_http_status",
    "redact_details", "redact_text", "CORE_QUALITIES", "QualityNotSendable", "quality_for_core", "require_core_quality",
]
