"""Plan of Treatment section (LOINC 18776-5): Planned Encounters to ``Encounter``.

The status is ``planned`` unless the plan was called off or already happened. Other entries are
listed in ``not_converted`` with a reason and position; the reasons never repeat input text.
"""

from __future__ import annotations

from ..context import Context, mood
from ..document import Section
from ..report import SectionReport, SkippedEntry
from ..xml import local_name
from ._shared import PLANNED_MOODS, entries, mood_reason
from .encounters import planned_encounter

_PLAN_CODE = "18776-5"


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
        if m not in PLANNED_MOODS:
            sr.not_converted.append(SkippedEntry(mood_reason("encounter", m), ordinal))
            continue
        ids = ctx.ids_of(stmt)
        if any(i in ctx.encounter_ids for i in ids):
            # An event-mood (real) visit; a planned-mood Encounters copy is ranked at the merge.
            sr.skipped.append(SkippedEntry("also in Encounters section", ordinal))
            continue
        # A code-less section gets the same key the report uses, never the "" of an Encounters one.
        out.append(planned_encounter(ctx, stmt, section.code or _PLAN_CODE))
    return out
