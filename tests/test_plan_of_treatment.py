"""Plan of Treatment: Planned Encounters become ``Encounter`` resources.

The status is ``planned`` unless the plan was called off or already happened. Other entries are
listed in ``not_converted`` with a fixed reason and their position.
"""

from __future__ import annotations

import dataclasses
import json

import pytest

from conftest import by_type
from healthrecord_bridge.ccda import convert_bytes, convert_many, sections
from healthrecord_bridge.ccda.context import Context
from healthrecord_bridge.ccda.ids import CdaId, content_id, fallback_id, resource_id

PLAN = "18776-5"
ENCOUNTERS = "46240-8"
PLAN_TEMPLATE = "2.16.840.1.113883.10.20.22.2.10"
ENCOUNTERS_TEMPLATE = "2.16.840.1.113883.10.20.22.2.22"
ENCOUNTERS_TEMPLATE_V1 = "2.16.840.1.113883.10.20.22.2.22.1"

DOCUMENT = """<?xml version="1.0" encoding="UTF-8"?>
<ClinicalDocument xmlns="urn:hl7-org:v3" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
  <templateId root="2.16.840.1.113883.10.20.22.1.2"/>
  <id root="1.2.3.4" extension="{doc}"/>
  <code code="34133-9" codeSystem="2.16.840.1.113883.6.1"/>
  <title>Snippet</title>
  <effectiveTime value="20260301"/>
  <recordTarget>
    <patientRole>
      <id root="1.2.3.4.5" extension="P-1"/>
      <patient>
        <name><given>Alex</given><family>Testperson</family></name>
        <administrativeGenderCode code="F" codeSystem="2.16.840.1.113883.5.1"/>
        <birthTime value="19800101"/>
      </patient>
    </patientRole>
  </recordTarget>
  <component><structuredBody>{sections}</structuredBody></component>
</ClinicalDocument>
"""


def section(
    code: str | None = PLAN,
    entries: str = "",
    *,
    template: str | None = None,
    null_flavor: str | None = None,
) -> str:
    """One ``<component><section>``; ``code=None`` leaves the ``<code>`` element out."""
    attrs = f' nullFlavor="{null_flavor}"' if null_flavor else ""
    tpl = f'<templateId root="{template}"/>' if template else ""
    cod = f'<code code="{code}" codeSystem="2.16.840.1.113883.6.1"/>' if code else ""
    return f"<component><section{attrs}>{tpl}{cod}{entries}</section></component>"


def document(*secs: str, doc: str = "DOC-1") -> str:
    """The document text with ``secs`` as its sections and ``doc`` as its document id."""
    return DOCUMENT.format(sections="".join(secs), doc=doc)


def convert_sections(*secs: str):
    return convert_bytes(document(*secs).encode("utf-8"), "snippet.xml")


def cda_id(root: str, ext: str | None = None) -> str:
    return f'<id root="{root}"' + (f' extension="{ext}"' if ext else "") + "/>"


NULL_ID = '<id nullFlavor="NI"/>'

ALLOWED_ENCOUNTER_KEYS = frozenset(
    {
        "resourceType",
        "id",
        "meta",
        "status",
        "identifier",
        "type",
        "class",
        "subject",
        "period",
        "participant",
        "reasonCode",
        "location",
        "hospitalization",
    }
)


def enc(
    mood: str | None = "APT",
    *,
    ids: tuple[str, ...] = (),
    status: str | None = "active",
    code: str | None = "185389009",
    time: str | None = '<effectiveTime value="20270115093000-0500"/>',
    extra: str = "",
) -> str:
    """An ``<entry><encounter>`` with synthetic content."""
    attrs = f' moodCode="{mood}"' if mood is not None else ""
    return (
        f'<entry><encounter classCode="ENC"{attrs}>'
        + "".join(ids)
        + (f'<code code="{code}" codeSystem="2.16.840.1.113883.6.96"/>' if code else "")
        + (f'<statusCode code="{status}"/>' if status else "")
        + (time or "")
        + extra
        + "</encounter></entry>"
    )


def encounters_of(bundle: dict) -> list[dict]:
    return by_type(bundle).get("Encounter", [])


def test_apt_appointment_becomes_planned_encounter():
    extra = (
        "<performer><assignedEntity><assignedPerson><name><given>Pat</given>"
        "<family>Clinician</family></name></assignedPerson></assignedEntity></performer>"
        '<participant typeCode="LOC"><participantRole><playingEntity>'
        "<name>Example Clinic</name></playingEntity></participantRole></participant>"
    )
    bundle, _ = convert_sections(section(entries=enc(ids=(cda_id("9.9", "APT-1"),), extra=extra)))
    (e,) = encounters_of(bundle)
    assert e["status"] == "planned"
    assert e["period"]["start"] == "2027-01-15T09:30:00-05:00"
    assert e["class"]["code"] == "AMB"
    assert e["type"][0]["coding"][0]["code"] == "185389009"
    assert e["participant"] == [{"individual": {"display": "Pat Clinician"}}]
    assert e["location"] == [{"location": {"display": "Example Clinic"}}]
    assert e["id"] == resource_id("Encounter", CdaId("9.9", "APT-1"))


@pytest.mark.parametrize("mood", ["INT", "ARQ", "PRMS", "PRP", "RQO", "APT"])
def test_planned_moods_map_to_planned(mood):
    bundle, _ = convert_sections(section(entries=enc(mood, ids=(cda_id("9.9", "M"),))))
    (e,) = encounters_of(bundle)
    assert e["status"] == "planned"


def test_planned_period_with_low_and_high():
    time = '<effectiveTime><low value="20270115"/><high value="20270116"/></effectiveTime>'
    bundle, _ = convert_sections(section(entries=enc(time=time)))
    (e,) = encounters_of(bundle)
    assert e["period"] == {"start": "2027-01-15", "end": "2027-01-16"}


def test_planned_observation_and_procedure_not_converted():
    obs = (
        '<entry><observation classCode="OBS" moodCode="PRP">'
        '<templateId root="2.16.840.1.113883.10.20.22.4.44"/>'
        '<code code="2345-7" codeSystem="2.16.840.1.113883.6.1"/></observation></entry>'
    )
    proc = (
        '<entry><procedure classCode="PROC" moodCode="INT">'
        '<templateId root="2.16.840.1.113883.10.20.22.4.41"/>'
        '<code code="73761001" codeSystem="2.16.840.1.113883.6.96"/></procedure></entry>'
    )
    act = (
        '<entry><act classCode="ACT" moodCode="INT">'
        '<code code="711000087100" codeSystem="2.16.840.1.113883.6.96"/></act></entry>'
    )
    bundle, report = convert_sections(section(entries=enc() + obs + proc + act))
    assert len(encounters_of(bundle)) == 1
    assert set(by_type(bundle)) == {
        "Patient",
        "Encounter",
        "DocumentReference",
        "Provenance",
    }
    sr = report.documents[0].section("Plan of Treatment")
    assert sr is not None
    assert (sr.entries_seen, sr.resources_produced) == (4, 1)
    assert sr.skipped == []
    assert not_converted_of(sr) == [
        ("observation entry", 1),
        ("procedure entry", 2),
        ("act entry", 3),
    ]
    text = report.format()
    assert "unsupported statement" not in text
    assert "not converted   3" in text
    assert "    not converted: 1 x observation entry" in text


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("cancelled", "cancelled"),
        ("aborted", "cancelled"),
        ("nullified", "entered-in-error"),
        ("completed", "finished"),
        # Pins: every other status keeps the planned mapping.
        ("active", "planned"),
        ("held", "planned"),
        ("suspended", "planned"),
        ("new", "planned"),
        (None, "planned"),
    ],
)
def test_status_overrides(status, expected):
    bundle, _ = convert_sections(section(entries=enc(status=status)))
    (e,) = encounters_of(bundle)
    assert e["status"] == expected


def test_event_mood_encounter_is_not_converted():
    bundle, report = convert_sections(section(entries=enc("EVN", status="completed")))
    assert encounters_of(bundle) == []
    sr = report.documents[0].section("Plan of Treatment")
    assert sr.skipped == []
    assert not_converted_of(sr) == [("encounter in mood EVN", 0)]


def test_missing_mood_is_not_converted():
    bundle, report = convert_sections(section(entries=enc(None)))
    assert encounters_of(bundle) == []
    sr = report.documents[0].section("Plan of Treatment")
    assert sr.skipped == []
    assert not_converted_of(sr) == [("encounter in mood EVN", 0)]


def not_converted_of(sr) -> list[tuple[str, int]]:
    """The section's not-converted entries as ``(reason, ordinal)`` pairs."""
    return [(n.reason, n.ordinal) for n in sr.not_converted]


UNRECOGNISED_MOOD = "encounter in an unrecognised mood"


@pytest.mark.parametrize(
    ("mood", "reason"),
    [
        ("GOL", "encounter in mood GOL"),
        ("DEF", "encounter in mood DEF"),
        ("RSK", "encounter in mood RSK"),
        ("EXPEC", "encounter in mood EXPEC"),
        ("EVN.CRT", "encounter in mood EVN.CRT"),
        ("XYZ", UNRECOGNISED_MOOD),
    ],
)
def test_non_planned_mood_is_not_converted(mood, reason):
    bundle, report = convert_sections(section(entries=enc(mood)))
    assert encounters_of(bundle) == []
    sr = report.documents[0].section("Plan of Treatment")
    assert sr.skipped == []
    assert not_converted_of(sr) == [(reason, 0)]


def test_non_planned_encounter_records_its_entry_position():
    """Pins: the ordinal is the entry's zero-based position, not a constant."""
    bundle, report = convert_sections(section(entries=enc("INT") + enc("GOL")))
    assert len(encounters_of(bundle)) == 1
    sr = report.documents[0].section("Plan of Treatment")
    assert not_converted_of(sr) == [("encounter in mood GOL", 1)]


@pytest.mark.parametrize("mood", ["GOL.CRT", "XYZ"])
def test_unlisted_mood_gives_fixed_reason(mood):
    """A mood outside the reportable set is never named in the report."""
    _, report = convert_sections(section(entries=enc(mood)))
    sr = report.documents[0].section("Plan of Treatment")
    assert not_converted_of(sr) == [(UNRECOGNISED_MOOD, 0)]
    assert mood not in report.format()


def test_mood_with_newline_gives_fixed_reason():
    """An inner newline in moodCode reaches neither the reason nor the report layout."""
    _, report = convert_sections(section(entries=enc("EVN&#10;GOL")))
    sr = report.documents[0].section("Plan of Treatment")
    assert not_converted_of(sr) == [(UNRECOGNISED_MOOD, 0)]
    reason_lines = [ln.strip() for ln in report.format().splitlines() if "not converted:" in ln]
    assert reason_lines == [f"not converted: 1 x {UNRECOGNISED_MOOD}"]
    assert "GOL" not in report.format()


def test_very_long_mood_gives_fixed_reason():
    _, report = convert_sections(section(entries=enc("X" * 10_000)))
    sr = report.documents[0].section("Plan of Treatment")
    assert not_converted_of(sr) == [(UNRECOGNISED_MOOD, 0)]
    assert len(report.format()) < 1_000
    assert len(json.dumps(report.to_dict())) < 2_000


def test_unknown_statement_is_skipped_without_echo():
    """Pins: an unknown or foreign-namespace element is no clinical statement, so it is skipped."""
    unknown = '<entry><secretThing classCode="OBS" moodCode="INT"/></entry>'
    foreign = '<entry><x:encounter xmlns:x="urn:secret-ns" moodCode="APT"/></entry>'
    _, report = convert_sections(section(entries=unknown + foreign))
    sr = report.documents[0].section("Plan of Treatment")
    assert [(s.reason, s.ordinal) for s in sr.skipped] == [
        ("entry has no clinical statement", 0),
        ("entry has no clinical statement", 1),
    ]
    assert sr.not_converted == []
    shown = report.format() + json.dumps(report.to_dict())
    assert "secretThing" not in shown
    assert "secret-ns" not in shown


def test_whitespace_only_mood_is_not_converted():
    """Pins: attr() turns a whitespace-only moodCode into None, so mood() gives EVN."""
    bundle, report = convert_sections(section(entries=enc("   ")))
    assert encounters_of(bundle) == []
    sr = report.documents[0].section("Plan of Treatment")
    assert not_converted_of(sr) == [("encounter in mood EVN", 0)]


def test_padded_planned_mood_is_converted():
    """Pins: attr() strips whitespace, so moodCode=" APT" reads as APT and is converted."""
    bundle, report = convert_sections(section(entries=enc(" APT")))
    (e,) = encounters_of(bundle)
    assert e["status"] == "planned"
    assert report.documents[0].section("Plan of Treatment").not_converted == []


def test_lowercase_planned_mood_is_converted():
    """Pins: mood() upper-cases, so moodCode="apt" is the planned mood APT."""
    bundle, _ = convert_sections(section(entries=enc("apt")))
    (e,) = encounters_of(bundle)
    assert e["status"] == "planned"


def test_lowercase_mood():
    bundle, report = convert_sections(section(entries=enc("evn")))
    assert encounters_of(bundle) == []
    sr = report.documents[0].section("Plan of Treatment")
    assert sr.skipped == []
    assert not_converted_of(sr) == [("encounter in mood EVN", 0)]


def test_planned_without_effective_time():
    bundle, _ = convert_sections(section(entries=enc(time=None)))
    (e,) = encounters_of(bundle)
    assert e["status"] == "planned"
    assert "period" not in e


def test_planned_time_without_offset():
    bundle, _ = convert_sections(
        section(entries=enc(time='<effectiveTime value="20270115093000"/>'))
    )
    (e,) = encounters_of(bundle)
    assert e["period"]["start"] == "2027-01-15"


def test_section_null_flavor():
    bundle, report = convert_sections(section(null_flavor="NI"))
    doc = report.documents[0]
    sr = doc.section("Plan of Treatment")
    assert sr is not None
    assert sr.null_flavor == "NI"
    assert sr.resources_produced == 0
    assert PLAN not in [u.code for u in doc.unknown_sections]
    assert encounters_of(bundle) == []


def test_matched_by_template_only():
    code = "99999-9"
    assert code not in sections.KNOWN_UNMAPPED
    assert all(s.loinc != code for s in sections.SECTION_SPECS)
    bundle, report = convert_sections(
        section(code, enc(ids=(cda_id("9.9", "T"),)), template=PLAN_TEMPLATE)
    )
    assert report.documents[0].section("Plan of Treatment") is not None
    assert report.documents[0].unknown_sections == []
    (e,) = encounters_of(bundle)
    assert e["status"] == "planned"


# ---- the same encounter in Plan of Treatment and Encounters --------------------------

SAME = cda_id("9.9", "SAME")
OTHER = cda_id("9.9", "OTHER")
THIRD = cda_id("9.9", "THIRD")

ACT_WITH_ENCOUNTER = (
    f'<entry><act classCode="ACT" moodCode="EVN">{SAME}<entryRelationship typeCode="COMP">'
    f'<encounter classCode="ENC" moodCode="EVN">{SAME}</encounter>'
    "</entryRelationship></act></entry>"
)


def finished(*ids: str) -> str:
    return enc("EVN", ids=ids, status="completed", time='<effectiveTime value="20260301"/>')


CLASH = "also in Encounters section"
NOT_CONVERTED = object()


SAME_ID = resource_id("Encounter", CdaId("9.9", "SAME"))
OTHER_ID = resource_id("Encounter", CdaId("9.9", "OTHER"))


@pytest.mark.parametrize(
    ("plan_first", "plan_ids", "enc_ids", "plan_mood", "enc_by_template", "outcome", "expected_id"),
    [
        (True, (SAME,), (SAME,), "APT", False, CLASH, SAME_ID),
        (False, (SAME,), (SAME,), "APT", False, CLASH, SAME_ID),
        (False, (NULL_ID, SAME), (NULL_ID, SAME), "APT", False, CLASH, SAME_ID),
        (True, (NULL_ID, SAME), (NULL_ID, SAME), "APT", False, CLASH, SAME_ID),
        (False, (SAME,), (SAME,), "APT", True, CLASH, SAME_ID),
        (False, (SAME,), (SAME,), "EVN", False, NOT_CONVERTED, None),
        (False, (NULL_ID, OTHER), (NULL_ID, SAME), "APT", False, None, None),
        # The Plan entry's first id is the Encounters entry's second id; any shared id is a clash.
        (False, (SAME, OTHER), (OTHER, SAME), "APT", False, CLASH, OTHER_ID),
        # The reviewer's case (maintainer review item 4): Plan (apptId, CSN-1), Encounters (CSN-1).
        (False, (OTHER, SAME), (SAME,), "APT", False, CLASH, SAME_ID),
        # Covers collecting the Encounters entry's non-first ids: only its second id matches.
        (False, (SAME,), (OTHER, SAME), "APT", False, CLASH, OTHER_ID),
    ],
    ids=[
        "plan-before",
        "plan-after",
        "null-then-same",
        "null-then-same-plan-before",
        "encounters-by-template",
        "event-mood-is-not-converted",
        "null-then-different",
        "plan-first-equals-second-only",
        "plan-second-equals-first",
        "plan-only-id-is-encounters-second",
    ],
)
def test_same_id_in_encounters_and_plan(
    plan_first, plan_ids, enc_ids, plan_mood, enc_by_template, outcome, expected_id
):
    plan = section(entries=enc(plan_mood, ids=plan_ids))
    if enc_by_template:
        encs = section(None, finished(*enc_ids), template=ENCOUNTERS_TEMPLATE_V1)
    else:
        encs = section(ENCOUNTERS, finished(*enc_ids))
    bundle, report = convert_sections(*((plan, encs) if plan_first else (encs, plan)))
    sr = report.documents[0].section("Plan of Treatment")
    found = encounters_of(bundle)
    if outcome is None:
        assert sorted(e["status"] for e in found) == ["finished", "planned"]
        assert sr.skipped == []
        assert sr.not_converted == []
        return
    if outcome is NOT_CONVERTED:
        assert [e["status"] for e in found] == ["finished"]
        assert sr.skipped == []
        assert not_converted_of(sr) == [("encounter in mood EVN", 0)]
        return
    (e,) = found
    assert e["status"] == "finished"
    assert e["id"] == expected_id
    assert [s.reason for s in sr.skipped] == [outcome]
    assert sr.not_converted == []


def test_duplicate_plan_entry_records_its_entry_position():
    """Pins: the clash skip's ordinal is the entry's zero-based position, not a constant."""
    plan = section(entries=enc(ids=(OTHER,)) + enc(ids=(SAME,)))
    encs = section(ENCOUNTERS, finished(SAME))
    bundle, report = convert_sections(encs, plan)
    assert sorted(e["status"] for e in encounters_of(bundle)) == ["finished", "planned"]
    sr = report.documents[0].section("Plan of Treatment")
    assert [(s.reason, s.ordinal) for s in sr.skipped] == [(CLASH, 1)]
    assert sr.not_converted == []


def test_shared_root_only_id_skips_plan_entry():
    """Documents an accepted limit: a root-only id (no extension) shared by unrelated entries skips.

    The Plan entry's own first id differs; only its second id, a bare root, equals one of the
    Encounters entry's ids, so the entry is taken for a copy of it.
    """
    root_only = '<id root="9.9.9"/>'
    plan = section(entries=enc(ids=(OTHER, root_only)))
    encs = section(ENCOUNTERS, finished(SAME, root_only))
    bundle, report = convert_sections(encs, plan)
    (e,) = encounters_of(bundle)
    assert e["status"] == "finished"
    sr = report.documents[0].section("Plan of Treatment")
    assert [s.reason for s in sr.skipped] == [CLASH]


def test_same_id_nested_in_act_is_not_a_clash():
    plan = section(entries=enc(ids=(SAME,)))
    encs = section(ENCOUNTERS, ACT_WITH_ENCOUNTER)
    bundle, report = convert_sections(encs, plan)
    (e,) = encounters_of(bundle)
    assert e["status"] == "planned"
    assert report.documents[0].section("Plan of Treatment").skipped == []


def test_mixed_plan_section_counts():
    apt = enc(ids=(cda_id("9.9", "A1"),)) + enc(ids=(cda_id("9.9", "A2"),))
    prp = (
        '<entry><observation classCode="OBS" moodCode="PRP">'
        '<code code="2345-7"/></observation></entry>'
    )
    proc = (
        '<entry><procedure classCode="PROC" moodCode="INT">'
        '<code code="73761001"/></procedure></entry>'
    )
    bundle, report = convert_sections(section(entries=apt + prp * 5 + proc))
    assert len(encounters_of(bundle)) == 2
    doc = report.documents[0]
    sr = doc.section("Plan of Treatment")
    assert (sr.entries_seen, sr.resources_produced) == (8, 2)
    assert sr.skipped == []
    assert not_converted_of(sr) == [
        ("observation entry", 2),
        ("observation entry", 3),
        ("observation entry", 4),
        ("observation entry", 5),
        ("observation entry", 6),
        ("procedure entry", 7),
    ]
    assert sr.entries_seen == sr.resources_produced + len(sr.skipped) + len(sr.not_converted)
    assert doc.unknown_sections == []


def test_entry_without_statement_is_still_skipped():
    _, report = convert_sections(section(entries="<entry><text>x</text></entry>"))
    sr = report.documents[0].section("Plan of Treatment")
    assert [s.reason for s in sr.skipped] == ["entry has no clinical statement"]
    assert sr.not_converted == []


def test_nested_planned_encounter_is_not_searched():
    nested = (
        '<entry><act classCode="ACT" moodCode="INT"><entryRelationship typeCode="COMP">'
        '<encounter classCode="ENC" moodCode="APT"><statusCode code="active"/></encounter>'
        "</entryRelationship></act></entry>"
    )
    bundle, report = convert_sections(section(entries=nested))
    assert encounters_of(bundle) == []
    sr = report.documents[0].section("Plan of Treatment")
    assert not_converted_of(sr) == [("act entry", 0)]


def test_encounters_code_wins_over_plan_template():
    """A section with the Encounters code and the Plan template stays Encounters (spec order)."""
    bundle, report = convert_sections(section(ENCOUNTERS, finished(SAME), template=PLAN_TEMPLATE))
    (e,) = encounters_of(bundle)
    assert e["status"] == "finished"
    assert report.documents[0].section("Encounters") is not None


def test_encounters_id_set_built_once(monkeypatch):
    recorded: list[frozenset] = []
    real = next(s.mapper for s in sections.SECTION_SPECS if s.loinc == PLAN)

    def wrapper(ctx, sec, sr):
        if not recorded:
            recorded.append(ctx.encounter_ids)
        return real(ctx, sec, sr)

    patched = tuple(
        dataclasses.replace(s, mapper=wrapper) if s.loinc == PLAN else s
        for s in sections.SECTION_SPECS
    )
    monkeypatch.setattr(sections, "SECTION_SPECS", patched)
    plans = [section(entries=enc(ids=(cda_id("9.9", f"P{i}"),))) for i in range(2)]
    encs = section(ENCOUNTERS, finished(SAME))
    convert_sections(*plans, encs)
    assert recorded == [frozenset({CdaId("9.9", "SAME")})]


def test_encounters_id_set_work_is_linear(monkeypatch):
    calls = 0
    real = Context.ids_of

    def counting(self, el):
        nonlocal calls
        calls += 1
        return real(self, el)

    monkeypatch.setattr(Context, "ids_of", counting)

    def count(n: int) -> int:
        nonlocal calls
        secs = []
        for i in range(n):
            secs.append(section(entries=enc(ids=(cda_id("9.9", f"P{i}"),))))
            secs.append(section(ENCOUNTERS, finished(cda_id("9.9", f"E{i}"))))
        calls = 0
        convert_sections(*secs)
        return calls

    small, large = count(10), count(50)
    assert large < 10 * small


def test_codeless_plan_section_keeps_encounters_ids():
    """A code-less Plan section must not share the "" section key with an Encounters one."""

    def doc(plan_entry: str | None, enc_entry: str):
        secs = []
        if plan_entry is not None:
            secs.append(section(None, plan_entry, template=PLAN_TEMPLATE))
        secs.append(section(None, enc_entry, template=ENCOUNTERS_TEMPLATE))
        return convert_sections(*secs)

    # Case 1: no ids, same code and time.
    plan_entry = enc("APT", time='<effectiveTime value="20270115093000-0500"/>')
    enc_entry = enc("EVN", status="completed", time='<effectiveTime value="20270115093000-0500"/>')
    alone, _ = doc(None, enc_entry)
    both, _ = doc(plan_entry, enc_entry)
    (lone,) = encounters_of(alone)
    assert {e["status"] for e in encounters_of(both)} == {"finished", "planned"}
    ids = {e["status"]: e["id"] for e in encounters_of(both)}
    assert ids["finished"] != ids["planned"]
    assert ids["finished"] == lone["id"]
    patient = f"Patient/{by_type(both)['Patient'][0]['id']}"
    assert ids["planned"] == content_id(
        "Encounter",
        patient,
        PLAN,
        "http://snomed.info/sct|185389009",
        "20270115093000-0500",
        "",
    )

    # Case 2: no id, code or time: the Encounters one keeps fallback #1.
    blank_plan = enc("APT", code=None, time=None, status=None)
    blank_enc = enc("EVN", code=None, time=None, status="completed")
    alone, _ = doc(None, blank_enc)
    both, _ = doc(blank_plan, blank_enc)
    (lone,) = encounters_of(alone)
    assert lone["id"] == fallback_id("Encounter", CdaId("1.2.3.4", "DOC-1"), "", "#1")
    finished_ids = [e["id"] for e in encounters_of(both) if e["status"] == "finished"]
    assert finished_ids == [lone["id"]]
    assert len(encounters_of(both)) == 2


def test_no_new_fields_leak():
    extra = (
        "<performer><assignedEntity>"
        '<telecom value="tel:+1-555-0100"/><addr><streetAddressLine>1 Test Street'
        "</streetAddressLine></addr>"
        "<assignedPerson><name><given>Zelda</given><family>Quillfeather</family></name>"
        "</assignedPerson></assignedEntity></performer>"
        '<participant typeCode="LOC"><participantRole><playingEntity>'
        "<name>Example Clinic</name></playingEntity></participantRole></participant>"
    )
    other = (
        '<entry><observation classCode="OBS" moodCode="PRP">'
        '<code code="SECRET-OBS-CODE" codeSystem="2.16.840.1.113883.6.1"/>'
        "<text>SECRET-OBS-TEXT</text></observation></entry>"
    )
    bundle, report = convert_sections(
        section(entries=enc(ids=(cda_id("9.9", "SECRET-APT-77"),), extra=extra) + other)
    )
    (e,) = encounters_of(bundle)
    assert set(e) <= ALLOWED_ENCOUNTER_KEYS
    shown = report.format() + json.dumps(report.to_dict())
    for secret in (
        "SECRET-APT-77",
        "20270115",
        "2027-01-15",
        "Quillfeather",
        "Zelda",
        "SECRET-OBS-CODE",
        "SECRET-OBS-TEXT",
    ):
        assert secret not in shown
    # Reasons come only from the fixed vocabulary: statement names and reportable moods.
    sr = report.documents[0].section("Plan of Treatment")
    assert not_converted_of(sr) == [("observation entry", 1)]
    dumped = json.dumps(bundle)
    assert "tel:+1-555-0100" not in dumped
    assert "1 Test Street" not in dumped


def _timed(low: str, high: str) -> str:
    return f'<effectiveTime><low value="{low}"/><high value="{high}"/></effectiveTime>'


def _within_document(*, encounters_first: bool):
    """One document: an Encounters-by-template section and a Plan section, both coded 18776-5.

    Each holds an id-less encounter with the same code and start, so they get one id; the end
    time tells the two copies apart.
    """
    from_encounters = enc(
        "EVN", status="completed", time=_timed("20270115093000-0500", "20270115103000-0500")
    )
    from_plan = enc(
        "APT", status="active", time=_timed("20270115093000-0500", "20270115113000-0500")
    )
    encounters_section = section(PLAN, from_encounters, template=ENCOUNTERS_TEMPLATE)
    plan_section = section(PLAN, from_plan)
    secs = (
        (encounters_section, plan_section)
        if encounters_first
        else (plan_section, encounters_section)
    )
    bundle, _ = convert_sections(*secs)
    return bundle


def test_within_document_encounters_copy_wins_enc_first():
    bundle = _within_document(encounters_first=True)
    (e,) = encounters_of(bundle)
    assert e["status"] == "finished"
    assert e["period"]["end"] == "2027-01-15T10:30:00-05:00"


def test_within_document_encounters_copy_wins_plan_first():
    """Pins: a later Encounters copy already replaced an earlier Plan copy of the same id."""
    bundle = _within_document(encounters_first=False)
    (e,) = encounters_of(bundle)
    assert e["status"] == "finished"
    assert e["period"]["end"] == "2027-01-15T10:30:00-05:00"


def test_encounters_copy_in_same_document_shields_key_from_later_plan_copy(tmp_path):
    """Document A holds both copies under one id-less key, document B only the Plan copy.

    The Encounters copy survives A's own merge, so the Plan copy from B must not replace it.
    """
    from_encounters = enc(
        "EVN", status="completed", time=_timed("20270115093000-0500", "20270115103000-0500")
    )
    a_plan = enc("APT", status="active", time=_timed("20270115093000-0500", "20270115113000-0500"))
    b_plan = enc(
        "APT", status="completed", time=_timed("20270115093000-0500", "20270115123000-0500")
    )
    doc_a = document(
        section(PLAN, from_encounters, template=ENCOUNTERS_TEMPLATE),
        section(PLAN, a_plan),
        doc="DOC-A",
    )
    doc_b = document(section(PLAN, b_plan), doc="DOC-B")
    path_a = tmp_path / "a.xml"
    path_b = tmp_path / "b.xml"
    path_a.write_text(doc_a, encoding="utf-8")
    path_b.write_text(doc_b, encoding="utf-8")
    bundle, _ = convert_many([path_a, path_b])
    (e,) = encounters_of(bundle)
    assert e["status"] == "finished"
    assert e["period"]["end"] == "2027-01-15T10:30:00-05:00"
    assert e["meta"]["source"].endswith(":DOC-A")
