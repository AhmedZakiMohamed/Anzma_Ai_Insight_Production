"""Core's manifest validator and the connector SDK agree, and the new box methods are part of the Ingestion contract (1.3.0)."""
import inspect
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from app.boxes.ingestion import api  # noqa: E402
from app.boxes.ingestion.impl import manifests as core  # noqa: E402
from fakes.ingestion import FakeIngest  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
PACKAGED = sorted((ROOT / "connectors").glob("*/manifest.json"))


def test_there_are_packaged_manifests_to_compare():
    assert len(PACKAGED) >= 4


@pytest.mark.parametrize("path", PACKAGED, ids=lambda p: p.parent.name)
def test_core_accepts_every_packaged_manifest_the_sdk_accepts(path):
    from connectors.sdk import load_manifest
    load_manifest(path)                                   # the SDK's own rule
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert core.validate_manifest(doc) == doc             # Core's copy of the rule keeps the document unchanged


def test_core_refuses_what_the_sdk_refuses():
    from connectors.sdk.contracts import ConnectorManifest
    good = json.loads((ROOT / "connectors" / "reference_rest" / "manifest.json").read_text(encoding="utf-8"))
    for key, value in (("id", "Bad Id"), ("version", "1.0"), ("pagination_style", "magic"),
                       ("capabilities", ["a.b", "a.b"]), ("extra", 1)):
        bad = {**good, key: value}
        with pytest.raises(ValueError):
            ConnectorManifest.from_mapping(bad)
        with pytest.raises(api.IngestionError) as err:
            core.validate_manifest(bad)
        assert err.value.status == 422 and err.value.code == "MANIFEST_INVALID"


def test_core_is_stricter_than_the_sdk_on_the_contract_name_only():
    good = json.loads((ROOT / "connectors" / "reference_rest" / "manifest.json").read_text(encoding="utf-8"))
    with pytest.raises(api.IngestionError) as err:
        core.validate_manifest({**good, "api_contract": "connector-manifest/2.0"})   # the table CHECK accepts 1.0 only
    assert err.value.code == "MANIFEST_INVALID"


def test_the_new_methods_are_part_of_the_contract_and_the_fake_has_them_too():
    assert api.CONTRACT_VERSION == "1.6.0"
    shape = {n: list(inspect.signature(getattr(api.IngestAPI, n)).parameters)
             for n in ("register_manifest", "list_manifests", "get_manifest", "source_status", "mapping_review")}
    assert shape == {"register_manifest": ["self", "authorization", "body"], "list_manifests": ["self"],
                     "get_manifest": ["self", "adapter_id", "version"],
                     "source_status": ["self", "building_ids", "source_code"],
                     "mapping_review": ["self", "source_code", "building_ids", "evidence_origin", "status", "limit", "offset"]}
    assert {"manifest", "replay"} == set(api.ManifestOutcome.__dataclass_fields__)
    assert list(inspect.signature(api.register_manifest_on).parameters) == ["cursor", "body"]
    for name in shape:
        assert list(inspect.signature(getattr(FakeIngest, name)).parameters) == list(shape[name])
