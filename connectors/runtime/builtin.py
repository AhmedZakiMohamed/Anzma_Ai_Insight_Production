"""The adapters shipped with this repository, registered explicitly. This is the ONLY place that names them; the runtime does not.

Adding a protocol = write the adapter (manifest, descriptor, connector, registration) and add one line here.
"""
from __future__ import annotations

from .registry import ConnectorRegistry


def default_registry() -> ConnectorRegistry:
    from connectors.bacnet_ip.registration import registration as bacnet_ip
    from connectors.ebo_ews.registration import registration as ebo
    from connectors.mqtt.registration import registration as mqtt
    from connectors.postgres.registration import registration as postgres
    from connectors.reference_rest.registration import registration as reference_rest
    registry = ConnectorRegistry()
    for make in (reference_rest, ebo, bacnet_ip, mqtt, postgres):
        registry.register(make())
    return registry
