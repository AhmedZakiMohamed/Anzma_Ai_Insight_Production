"""Technical retrieval evidence for one operational read run.

It states facts about what was fetched (operation, window, pages, counts by code and drop reason). It deliberately carries no
attestation, no completeness or coverage claim: a fully successful retrieval is not proof that every asset or point was
discovered or read. Coverage stays an operator-attested statement made elsewhere; nothing here creates or submits one.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .diagnostics import write_private_json

FORMAT = "ebo-ews-retrieval-evidence/1"
NOTE = "Technical retrieval evidence only. It is not an attestation and says nothing about site coverage."


@dataclass
class RetrievalEvidence:
    operation: str
    origin: str
    source_code: str
    retrieved_at: str
    window_start: str | None = None
    window_end: str | None = None
    pages_retrieved: int = 0
    more_data_reference_left: bool = False
    all_pages_retrieved: bool = False   # a statement about paging only
    id_errors_by_code: Counter = field(default_factory=Counter)
    records_read: int = 0
    records_mapped: int = 0
    dropped_by_reason: Counter = field(default_factory=Counter)
    batches_sent: int = 0
    response_range_start: str | None = None   # GetHistory: the reply's own TimeFrom/TimeTo; NOT the requested window
    response_range_end: str | None = None
    pagination_contradiction: bool = False    # MoreDataAvailable=false while a MoreDataRef is present
    reply_unit_reported: bool | None = None   # GetHistory: False when the reply's Unit is absent or 'none' (no unit is inferred)
    history_binding: dict[str, str] | None = None

    def to_mapping(self) -> dict[str, Any]:
        return {"format": FORMAT, "note": NOTE, "operation": self.operation, "evidence_origin": self.origin,
                "source_code": self.source_code, "retrieved_at": self.retrieved_at,
                "window": {"start": self.window_start, "end": self.window_end},
                "response_range": {"start": self.response_range_start, "end": self.response_range_end},
                "pagination_contradiction": self.pagination_contradiction, "reply_unit_reported": self.reply_unit_reported,
                "history_binding": self.history_binding, "pages_retrieved": self.pages_retrieved,
                "more_data_reference_left": self.more_data_reference_left, "all_pages_retrieved": self.all_pages_retrieved,
                "id_errors_by_code": dict(self.id_errors_by_code), "records_read": self.records_read,
                "records_mapped": self.records_mapped, "dropped_by_reason": dict(self.dropped_by_reason),
                "batches_sent": self.batches_sent}

    def write(self, out: Path) -> None:
        write_private_json(self.to_mapping(), out)
