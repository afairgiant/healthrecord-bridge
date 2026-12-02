"""Plan of Treatment section (LOINC 18776-5): Planned Encounters to ``Encounter``.

The status is ``planned`` unless the plan was called off or already happened. Other entries are
listed in ``not_converted`` with a reason and position; the reasons never repeat input text.
"""

from __future__ import annotations

from lxml import etree

from ..context import Context, mood, status_code
from ..document import Section
from ..report import SectionReport, SkippedEntry
from ..xml import local_name
from ._shared import entries
from .encounters import _encounter

_PLAN_CODE = "18776-5"
# C-CDA R2.1 Planned Encounter V2 (2.16.840.1.113883.10.20.22.4.40); Planned moodCode value set
# 2.16.840.1.113883.11.20.9.23.
_PLANNED_MOODS = frozenset({"INT", "ARQ", "PRMS", "PRP", "RQO", "APT"})
# Moods a not-converted reason may name (the ones a Plan section realistically carries); any
# other value is reported without being echoed.
_REPORTABLE_MOODS = frozenset(
    {"EVN", "GOL", "DEF", "RSK", "EXPEC", "EVN.CRT", "INT", "ARQ", "PRMS", "PRP", "RQO", "APT"}
)


def map_plan_of_treatment(ctx: Context, section: Section, sr: SectionReport) -> list[dict]:
    """Convert the encounters of a Plan of Treatment; other entries are listed as not converted."""
    out: list[dict] = []
    for ordinal, _entry, stmt in entries(section.element):
        if stmt is None:
            sr.skipped.append(SkippedEntry("entry has no clinical statement", ordinal))
            continue
        if local_name(stmt) != "encounter":
            # Always one of CLINICAL_STATEMENTS (statement_of returns nothing else).
            sr.not_converted.append(SkippedEntry(f"{local_name(stmt)} entry", ordinal))
            continue
        m = mood(stmt)
        if m not in _PLANNED_MOODS:
            reason = (
                f"encounter in mood {m}"
                if m in _REPORTABLE_MOODS
                else "encounter in an unrecognised mood"
            )
            sr.not_converted.append(SkippedEntry(reason, ordinal))
            continue
        ids = ctx.ids_of(stmt)
        if any(i in ctx.encounter_ids for i in ids):
            sr.skipped.append(SkippedEntry("also in Encounters section", ordinal))
            continue
        # A code-less section gets the same key the report uses, never the "" of an Encounters one.
        out.append(_encounter(ctx, stmt, section.code or _PLAN_CODE, status=_plan_status(stmt)))
    return out


def _plan_status(enc: etree._Element) -> str:
    """FHIR status: ``planned`` unless the plan was called off or already happened."""
    code = status_code(enc)
    if code in {"cancelled", "aborted"}:
        return "cancelled"
    if code == "nullified":
        return "entered-in-error"
    if code == "completed":
        return "finished"
    return "planned"
