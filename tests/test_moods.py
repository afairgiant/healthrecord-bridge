"""moodCode and statusCode in the Encounters and Immunizations sections (issue #27).

An Encounters entry in a planned mood becomes a planned ``Encounter`` like a Plan of Treatment
one; other non-event moods are not converted. A ``nullified`` encounter is ``entered-in-error``.
An immunization in INT mood (intended, not given) is not converted.
"""

from __future__ import annotations

import pytest

from conftest import (
    ENCOUNTERS,
    PLAN,
    by_type,
    cda_id,
    convert_sections,
    document,
    enc,
    encounters_of,
    section,
)
from healthrecord_bridge.ccda import convert_many
from healthrecord_bridge.ccda.report import SkippedEntry

IMMUNIZATIONS = "11369-6"


def _only_encounter(bundle: dict) -> dict:
    found = encounters_of(bundle)
    assert len(found) == 1
    return found[0]


@pytest.mark.parametrize(
    ("mood", "status", "expected"),
    [
        ("EVN", "completed", "finished"),
        (None, "completed", "finished"),  # a missing moodCode counts as EVN
        ("EVN", "active", "in-progress"),
        ("EVN", "nullified", "entered-in-error"),
        ("EVN", "cancelled", "cancelled"),
        ("APT", "active", "planned"),
        ("INT", None, "planned"),
        ("ARQ", "new", "planned"),
        ("APT", "cancelled", "cancelled"),
        ("APT", "aborted", "cancelled"),
        ("APT", "nullified", "entered-in-error"),
        ("APT", "completed", "finished"),
    ],
)
def test_encounters_section_status_by_mood(mood, status, expected):
    bundle, report = convert_sections(
        section(ENCOUNTERS, enc(mood, ids=(cda_id("1.9", "E-1"),), status=status))
    )
    assert _only_encounter(bundle)["status"] == expected
    sr = report.documents[0].section("Encounters")
    assert sr.not_converted == []
    assert sr.skipped == []


def test_issue_27_nullified_encounter_is_entered_in_error():
    """The issue's Part B: a control and a nullified Encounter Activity, both in EVN mood."""
    bundle, _ = convert_sections(
        section(
            ENCOUNTERS,
            enc("EVN", ids=(cda_id("2.16.840.1.113883.19.5", "ENC-1"),), status="completed")
            + enc("EVN", ids=(cda_id("2.16.840.1.113883.19.5", "ENC-2"),), status="nullified"),
        )
    )
    statuses = {e["identifier"][0]["value"]: e["status"] for e in encounters_of(bundle)}
    assert statuses == {"ENC-1": "finished", "ENC-2": "entered-in-error"}


@pytest.mark.parametrize(
    ("mood", "reason"),
    [
        ("GOL", "encounter in mood GOL"),
        ("EVN.CRT", "encounter in mood EVN.CRT"),
        ("SECRET-TEXT", "encounter in an unrecognised mood"),
    ],
)
def test_encounters_section_other_moods_not_converted(mood, reason):
    bundle, report = convert_sections(
        section(ENCOUNTERS, enc("EVN") + enc(mood, ids=(cda_id("1.9", "E-2"),)))
    )
    assert len(encounters_of(bundle)) == 1
    sr = report.documents[0].section("Encounters")
    assert sr.not_converted == [SkippedEntry(reason, 1)]
    assert sr.skipped == []
    assert sr.resources_produced == 1
    assert f"not converted: 1 x {reason}" in report.format()


@pytest.mark.parametrize("plan_first", [False, True])
@pytest.mark.parametrize(
    ("enc_status", "plan_status", "expected"),
    [
        ("active", "cancelled", "cancelled"),  # a planned copy never undoes a cancellation
        ("cancelled", "active", "cancelled"),
        ("active", "completed", "finished"),
        ("nullified", "active", "entered-in-error"),
        ("active", "active", "planned"),
    ],
)
def test_planned_encounters_entry_and_plan_copy_ranked_by_status(
    plan_first, enc_status, plan_status, expected
):
    """The same appointment in a planned mood in both sections: neither copy is skipped, and
    the copy whose status ranks higher is kept whatever the order of the sections."""
    same = cda_id("1.9", "APT-1")
    secs = [
        section(ENCOUNTERS, enc("APT", ids=(same,), status=enc_status)),
        section(PLAN, enc("APT", ids=(same,), status=plan_status)),
    ]
    bundle, report = convert_sections(*(reversed(secs) if plan_first else secs))
    assert _only_encounter(bundle)["status"] == expected
    assert report.documents[0].section("Plan of Treatment").skipped == []


def test_event_encounters_entry_still_hides_plan_copy():
    """A real (EVN) visit in Encounters makes the Plan entry a duplicate, whatever its status."""
    same = cda_id("1.9", "APT-1")
    bundle, report = convert_sections(
        section(ENCOUNTERS, enc("EVN", ids=(same,), status="completed")),
        section(PLAN, enc("APT", ids=(same,), status="nullified")),
    )
    assert _only_encounter(bundle)["status"] == "finished"
    plan = report.documents[0].section("Plan of Treatment")
    assert plan.skipped == [SkippedEntry("also in Encounters section", 0)]


@pytest.mark.parametrize("cancelled_first", [False, True])
def test_planned_encounters_copy_across_documents_does_not_undo_cancellation(
    tmp_path, cancelled_first
):
    """One document cancels the appointment in Plan of Treatment; another still lists it in a
    planned mood in its Encounters section. The cancellation is kept whatever the input order."""
    same = cda_id("1.9", "APT-1")
    cancelled = tmp_path / "plan.xml"
    cancelled.write_text(
        document(section(PLAN, enc("APT", ids=(same,), status="cancelled")), doc="DOC-A"),
        encoding="utf-8",
    )
    planned = tmp_path / "enc.xml"
    planned.write_text(
        document(section(ENCOUNTERS, enc("APT", ids=(same,), status="active")), doc="DOC-B"),
        encoding="utf-8",
    )
    paths = [cancelled, planned] if cancelled_first else [planned, cancelled]
    bundle, _ = convert_many(paths)
    assert _only_encounter(bundle)["status"] == "cancelled"


def test_unconverted_encounters_entry_does_not_hide_plan_copy():
    """An Encounters entry that is not converted does not make a Plan entry a duplicate."""
    same = cda_id("1.9", "APT-1")
    bundle, report = convert_sections(
        section(ENCOUNTERS, enc("GOL", ids=(same,))),
        section(PLAN, enc("APT", ids=(same,))),
    )
    assert _only_encounter(bundle)["status"] == "planned"
    doc = report.documents[0]
    assert doc.section("Plan of Treatment").skipped == []
    assert doc.section("Plan of Treatment").resources_produced == 1
    assert doc.section("Encounters").not_converted == [SkippedEntry("encounter in mood GOL", 0)]


def immunization(mood: str | None, ext: str, cvx: str, status: str = "completed") -> str:
    attrs = f' moodCode="{mood}"' if mood is not None else ""
    return (
        f'<entry><substanceAdministration classCode="SBADM"{attrs}>'
        '<templateId root="2.16.840.1.113883.10.20.22.4.52" extension="2015-08-01"/>'
        f'<id root="2.16.840.1.113883.19.5" extension="{ext}"/>'
        f'<statusCode code="{status}"/><effectiveTime value="20230115"/>'
        '<consumable><manufacturedProduct classCode="MANU"><manufacturedMaterial>'
        f'<code code="{cvx}" codeSystem="2.16.840.1.113883.12.292"/>'
        "</manufacturedMaterial></manufacturedProduct></consumable>"
        "</substanceAdministration></entry>"
    )


def test_issue_27_intended_immunization_is_not_converted():
    """The issue's Part A: a given control dose and an intended (INT) one."""
    bundle, report = convert_sections(
        section(
            IMMUNIZATIONS,
            immunization("EVN", "IMM-1", "141")
            + immunization("INT", "IMM-2", "115", status="active"),
        )
    )
    imms = by_type(bundle).get("Immunization", [])
    assert len(imms) == 1
    assert imms[0]["status"] == "completed"
    assert imms[0]["vaccineCode"]["coding"][0]["code"] == "141"
    sr = report.documents[0].section("Immunizations")
    assert sr.not_converted == [SkippedEntry("substanceAdministration in mood INT", 1)]
    assert sr.skipped == []
    assert "not converted: 1 x substanceAdministration in mood INT" in report.format()


@pytest.mark.parametrize("status", ["completed", "active", "cancelled", "nullified"])
def test_intended_immunization_not_converted_whatever_its_status(status):
    bundle, report = convert_sections(
        section(IMMUNIZATIONS, immunization("INT", "IMM-2", "115", status=status))
    )
    assert "Immunization" not in by_type(bundle)
    sr = report.documents[0].section("Immunizations")
    assert [e.reason for e in sr.not_converted] == ["substanceAdministration in mood INT"]


def test_immunization_without_mood_is_converted():
    bundle, _ = convert_sections(section(IMMUNIZATIONS, immunization(None, "IMM-1", "141")))
    assert [i["status"] for i in by_type(bundle)["Immunization"]] == ["completed"]
