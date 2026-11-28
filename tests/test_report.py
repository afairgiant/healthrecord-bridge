"""Report rendering: the ``not_converted`` count."""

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


def test_section_report_not_converted_defaults_to_zero():
    assert SectionReport("X", None).not_converted == 0


def test_format_shows_not_converted_only_when_nonzero():
    plan = SectionReport(PLAN.name, None, 8, 2, not_converted=6)
    lines = report_of(PROBLEMS, plan).format().splitlines()
    assert lines[1] == "  Problems           entries    2  resources    2  skipped   0"
    assert lines[2] == (
        "  Plan of Treatment  entries    8  resources    2  skipped   0  not converted   6"
    )


def test_format_not_converted_with_null_flavor_and_reasons():
    sr = SectionReport(
        "Plan of Treatment",
        None,
        3,
        1,
        skipped=[SkippedEntry("some reason", 0)],
        null_flavor="NI",
        not_converted=1,
    )
    lines = report_of(sr).format().splitlines()
    assert lines[1].endswith("skipped   1  not converted   1  [section nullFlavor=NI]")
    assert lines[2].strip() == "1 x some reason"


def test_to_dict_carries_not_converted():
    plan = SectionReport(PLAN.name, None, 8, 2, not_converted=6)
    sections = report_of(PROBLEMS, plan).to_dict()["documents"][0]["sections"]
    assert sections[0]["not_converted"] == 0
    assert sections[1]["not_converted"] == 6
    assert sections[1]["skipped"] == []
