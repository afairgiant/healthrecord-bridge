"""Report rendering: the ``not_converted`` entries (a reason and position each)."""

from __future__ import annotations

from healthrecord_bridge.ccda.report import (
    ConversionReport,
    DocumentReport,
    SectionReport,
    SkippedEntry,
)


def report_of(*sections: SectionReport) -> ConversionReport:
    return ConversionReport(documents=[DocumentReport("a.xml", "1", sections=list(sections))])


PROBLEMS = SectionReport("Problems", None, entries_seen=2, resources_produced=2)
PLAN = SectionReport("Plan of Treatment", None, entries_seen=8, resources_produced=2)


def nc(*reasons: str) -> list[SkippedEntry]:
    """Not-converted entries with the given reasons at ordinals 0, 1, ..."""
    return [SkippedEntry(r, i) for i, r in enumerate(reasons)]


PLAN_NC = nc(*["observation entry"] * 4, "procedure entry", "procedure entry")


def test_section_report_not_converted_defaults_to_empty_list():
    assert SectionReport("X", None).not_converted == []


def test_not_converted_default_is_not_shared_between_sections():
    a, b = SectionReport("A", None), SectionReport("B", None)
    a.not_converted.append(SkippedEntry("act entry", 0))
    assert b.not_converted == []


def test_format_shows_not_converted_only_when_nonzero():
    plan = SectionReport(PLAN.name, None, 8, 2, not_converted=list(PLAN_NC))
    lines = report_of(PROBLEMS, plan).format().splitlines()
    assert lines[1] == "  Problems           entries    2  resources    2  skipped   0"
    assert lines[2] == (
        "  Plan of Treatment  entries    8  resources    2  skipped   0  not converted   6"
    )


def test_format_lists_not_converted_reasons_most_common_first():
    plan = SectionReport(PLAN.name, None, 8, 2, not_converted=list(PLAN_NC))
    lines = report_of(PROBLEMS, plan).format().splitlines()
    assert lines[3] == "                       not converted: 4 x observation entry"
    assert lines[4] == "                       not converted: 2 x procedure entry"


def test_format_not_converted_with_null_flavor_and_reasons():
    sr = SectionReport(
        "Plan of Treatment",
        None,
        3,
        1,
        skipped=[SkippedEntry("some reason", 0)],
        null_flavor="NI",
        not_converted=[SkippedEntry("act entry", 1)],
    )
    lines = report_of(sr).format().splitlines()
    assert lines[1].endswith("skipped   1  not converted   1  [section nullFlavor=NI]")
    assert lines[2].strip() == "1 x some reason"
    assert lines[3].strip() == "not converted: 1 x act entry"
    assert lines[3] != lines[2]


def test_to_dict_carries_not_converted():
    plan = SectionReport(PLAN.name, None, 8, 2, not_converted=list(PLAN_NC))
    sections = report_of(PROBLEMS, plan).to_dict()["documents"][0]["sections"]
    assert sections[0]["not_converted"] == []
    assert sections[1]["not_converted"] == [
        {"reason": "observation entry", "ordinal": 0},
        {"reason": "observation entry", "ordinal": 1},
        {"reason": "observation entry", "ordinal": 2},
        {"reason": "observation entry", "ordinal": 3},
        {"reason": "procedure entry", "ordinal": 4},
        {"reason": "procedure entry", "ordinal": 5},
    ]
    assert sections[1]["skipped"] == []
