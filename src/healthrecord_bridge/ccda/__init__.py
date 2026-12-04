"""C-CDA R2.1 to FHIR R4 conversion.

Typical use::

    from healthrecord_bridge.ccda import convert
    bundle, report = convert("DOC0001.XML")

``convert`` accepts a bare C-CDA XML file or a zip archive (an IHE XDM export
from Epic MyChart, or any zip with C-CDA XML inside). It returns a FHIR R4
``Bundle`` of type ``collection`` as a plain dict plus a :class:`ConversionReport`.
"""

from __future__ import annotations

import os
from collections.abc import Iterator, Sequence
from collections.abc import Set as AbstractSet
from pathlib import Path

from ..fhir.bundle import make_bundle
from . import xdm
from .anonymize import AnonymizeReport, anonymize, anonymize_file
from .context import Context, mood
from .datetime_utils import normalize_offset
from .document import CdaDocument, Section
from .errors import CcdaError, NoDocumentsFoundError, NotClinicalDocumentError, UnsafeXmlError
from .header import map_custodian, map_document_reference, map_patient, map_provenance
from .ids import NAMESPACE_HRB, CdaId
from .mappers._shared import entries
from .mappers.encounters import map_encounters
from .report import ConversionReport, DocumentReport, SectionReport, UnknownSection
from .sections import KNOWN_UNMAPPED, find_spec
from .synthesize import SynthesizeReport, synthesize, synthesize_file
from .xml import local_name

__all__ = [
    "NAMESPACE_HRB",
    "AnonymizeReport",
    "CcdaError",
    "ConversionReport",
    "DocumentReport",
    "NoDocumentsFoundError",
    "NotClinicalDocumentError",
    "SynthesizeReport",
    "UnsafeXmlError",
    "anonymize",
    "anonymize_file",
    "convert",
    "convert_bytes",
    "convert_document",
    "convert_many",
    "synthesize",
    "synthesize_file",
]


def convert_document(
    doc: CdaDocument, *, assume_timezone: str | None = None
) -> tuple[list[dict], DocumentReport]:
    """Convert one parsed document to a list of FHIR resources plus its report.

    ``assume_timezone`` (for example ``"-05:00"`` or ``"Z"``) is applied to
    timestamps that carry a time of day but no UTC offset. Without it those
    timestamps are truncated to a date, because FHIR forbids a time without an
    offset, and the report notes how many were truncated.

    A planned copy is an Encounter built from an encounter in a planned mood, from Plan of
    Treatment or from an Encounters section. Within one document an Encounter from an event-mood
    Encounters entry always wins over a planned copy with the same id, and between two planned
    copies the one whose status ranks higher (planned, cancelled, finished, entered-in-error) is
    kept. Merging
    several documents' outputs with plain ``merge_bundles`` keeps later-wins; ``convert`` and
    ``convert_many`` apply the rule across documents.
    """
    resources, report, _planned_keys = _convert_document(doc, assume_timezone=assume_timezone)
    return resources, report


def _convert_document(
    doc: CdaDocument, *, assume_timezone: str | None = None
) -> tuple[list[dict], DocumentReport, set[tuple[str, str]]]:
    """``convert_document`` plus the ``(resourceType, id)`` keys whose kept copy is planned.

    The keys are what ``convert_many`` needs to apply the planned-copy rule across documents;
    they stay out of the resources and the report.
    """
    report = DocumentReport(source=doc.source_name, document_id=str(doc.id))
    ctx = Context(doc=doc, report=report, assume_tz=normalize_offset(assume_timezone))

    patient = map_patient(ctx)
    ctx.patient_ref = ctx.reference(patient)
    resources: list[dict] = [patient]
    custodian = map_custodian(ctx)
    if custodian:
        resources.append(custodian)

    sections = doc.sections()
    # ctx.planned_copies holds id() of every planned copy the mappers produced. This relies on
    # assign_ids changing those dicts in place: a step that replaced them with new dicts would
    # lose the marks, and every planned copy would silently be treated as a real visit. The dicts
    # stay alive in ``resources`` until the marks are read, so no id() is reused.
    ctx.encounter_ids = _encounter_ids(ctx, sections)
    for section in sections:
        spec = find_spec(section)
        if spec is None:
            title = section.title or KNOWN_UNMAPPED.get(section.code or "")
            report.unknown_sections.append(
                UnknownSection(section.code, title, len(section.entries))
            )
            continue
        sr = SectionReport(spec.name, section.code or spec.loinc, null_flavor=section.null_flavor)
        sr.entries_seen = len(section.entries)
        produced = spec.mapper(ctx, section, sr)
        sr.resources_produced = len(produced)
        report.sections.append(sr)
        resources.extend(produced)

    ctx.assign_ids()
    resources = _dedupe_by_source(resources, [id(r) in ctx.planned_copies for r in resources])
    planned_keys = {(r["resourceType"], r["id"]) for r in resources if id(r) in ctx.planned_copies}
    resources.append(map_document_reference(ctx, custodian))
    provenance = map_provenance(ctx, resources)
    if provenance is not None:
        resources.append(provenance)
    else:
        report.notes.append(
            "the document has no usable effectiveTime or author time, so no Provenance was made "
            "(Provenance.recorded is required)"
        )

    report.unmapped_code_systems = sorted(ctx.unmapped)
    counts: dict[str, int] = {}
    for r in resources:
        counts[r["resourceType"]] = counts.get(r["resourceType"], 0) + 1
    report.resource_counts = dict(sorted(counts.items()))
    if ctx.truncated_timestamps:
        report.notes.append(
            f"{ctx.truncated_timestamps} timestamps had a time of day but no UTC offset and "
            "were truncated to a date; pass assume_timezone to keep the time"
        )
    if ctx.invalid_timestamps:
        report.notes.append(
            f"{ctx.invalid_timestamps} timestamps had an impossible day or UTC offset and were "
            "kept only at the precision before it (the month, or the date)"
        )
    return resources, report, planned_keys


def _encounter_ids(ctx: Context, sections: list[Section]) -> frozenset[CdaId]:
    """Every CDA id of each event-mood encounter in the Encounters sections (a real visit).

    Encounters entries in a planned mood are left out: they are planned copies like a Plan of
    Treatment entry, and the merge ranks them by status instead.
    """
    found: set[CdaId] = set()
    for section in sections:
        spec = find_spec(section)
        if spec is None or spec.mapper is not map_encounters:
            continue
        for _ordinal, _entry, stmt in entries(section.element):
            if stmt is not None and local_name(stmt) == "encounter" and mood(stmt) == "EVN":
                found.update(ctx.ids_of(stmt))
    return frozenset(found)


def convert_bytes(
    data: bytes, source_name: str = "<bytes>", *, assume_timezone: str | None = None
) -> tuple[dict, ConversionReport]:
    """Convert a single C-CDA document held in memory."""
    doc = CdaDocument.from_bytes(data, source_name)
    resources, report = convert_document(doc, assume_timezone=assume_timezone)
    return make_bundle(resources), ConversionReport([report])


def convert(
    path: str | os.PathLike[str], *, assume_timezone: str | None = None
) -> tuple[dict, ConversionReport]:
    """Convert a C-CDA XML file or a zip archive of them into one FHIR Bundle."""
    return convert_many([path], assume_timezone=assume_timezone)


def convert_many(
    paths: list[str | os.PathLike[str]], *, assume_timezone: str | None = None
) -> tuple[dict, ConversionReport]:
    """Convert several inputs (XML files and/or zips) into one merged Bundle.

    Resources are deduplicated by ``resourceType`` and ``id``; when two documents produce the
    same resource the later input wins (input order; filename order inside a zip), which may be
    the older document. Two exceptions, both for an ``Encounter``: a planned copy (from Plan of
    Treatment, or an Encounters entry in a planned mood) never replaces one from an event-mood
    Encounters entry, and between two planned copies the one whose
    status ranks higher (planned, cancelled, finished, entered-in-error) is kept, the later input
    breaking a tie. Both hold whatever the order of the inputs.
    """
    bundles: list[dict] = []
    planned_keys: list[set[tuple[str, str]]] = []
    reports: list[DocumentReport] = []
    for path in paths:
        for name, data in _iter_inputs(path):
            doc = CdaDocument.from_bytes(data, name)
            resources, report, keys = _convert_document(doc, assume_timezone=assume_timezone)
            bundles.append(make_bundle(resources))
            planned_keys.append(keys)
            reports.append(report)
    if not bundles:
        raise NoDocumentsFoundError("no C-CDA documents found in the given inputs")
    return _merge_documents(bundles, planned_keys), ConversionReport(reports)


def _merge_documents(
    bundles: Sequence[dict], planned_keys: Sequence[AbstractSet[tuple[str, str]]]
) -> dict:
    """Merge the documents' Bundles by ``(resourceType, id)``, ranking planned copies.

    ``planned_keys[i]`` holds the keys of bundle ``i`` whose resource is a planned copy.
    Both sequences must be the same length; ``ValueError`` otherwise.
    """
    resources: list[dict] = []
    flags: list[bool] = []
    for bundle, keys in zip(bundles, planned_keys, strict=True):
        for entry in bundle.get("entry", []):
            r = entry["resource"]
            resources.append(r)
            flags.append((r["resourceType"], r["id"]) in keys)
    return make_bundle(_dedupe_by_source(resources, flags))


def _dedupe_by_source(resources: Sequence[dict], flags: Sequence[bool]) -> list[dict]:
    """One resource per (resourceType, id), in first-seen position; ``flags`` marks planned ones.

    ``flags[i]`` is True when ``resources[i]`` is a planned copy (from an encounter in a planned
    mood); ``ValueError`` if the lengths differ. For an ``Encounter``, a planned copy never
    replaces a kept copy of a real (event-mood) visit, and between two planned copies the one
    whose status ranks higher (planned, cancelled, finished, entered-in-error) is kept.
    Everything else is later-wins. The source of the kept copy is tracked, so it follows each
    replacement.
    """
    if len(resources) != len(flags):
        raise ValueError(f"one flag per resource: {len(resources)} resources, {len(flags)} flags")
    kept: dict[tuple[str, str], tuple[dict, bool]] = {}
    for r, planned in zip(resources, flags, strict=True):
        key = (r["resourceType"], r["id"])
        if key in kept and _stays(*kept[key], r, planned):
            continue
        kept[key] = (r, planned)
    return [r for r, _ in kept.values()]


def _stays(kept: dict, kept_planned: bool, new: dict, new_planned: bool) -> bool:
    """True when the kept copy is not replaced by the new one (same key)."""
    if kept["resourceType"] != "Encounter" or not new_planned:
        return False
    if not kept_planned:
        return True
    kept_rank = _PLANNED_STATUS_RANK.get(kept.get("status"))
    new_rank = _PLANNED_STATUS_RANK.get(new.get("status"))
    return kept_rank is not None and new_rank is not None and new_rank < kept_rank


# Between two planned copies of one Encounter, the copy whose status ranks higher is
# kept and the later input breaks a tie. Input order says nothing about which document is newer,
# so this is by status alone: a planned copy never undoes a cancellation, even from a newer
# document that rebooked under the same id (Epic normally gives a rebooking a new id). A total
# order makes the outcome independent of the order of the copies. A status missing from the
# table (never produced for a planned copy) falls back to later-wins.
_PLANNED_STATUS_RANK: dict[str | None, int] = {
    "planned": 0,
    "cancelled": 1,
    "finished": 2,
    "entered-in-error": 3,
}


def _iter_inputs(path: str | os.PathLike[str]) -> Iterator[tuple[str, bytes]]:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(str(p))
    if xdm.is_zip(p):
        found = False
        for name, data in xdm.iter_documents(p):
            found = True
            yield name, data
        if not found:
            raise NoDocumentsFoundError(f"{p.name}: zip contains no XML documents")
    else:
        yield p.name, xdm.read_xml_file(p)
