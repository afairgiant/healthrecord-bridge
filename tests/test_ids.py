"""Deterministic ids and identifiers."""

from __future__ import annotations

import json
import uuid
import zipfile
from collections import Counter
from pathlib import Path

import pytest

from conftest import HANDWRITTEN, SYNTHEA, by_type
from healthrecord_bridge.ccda import NAMESPACE_HRB, convert, convert_many
from healthrecord_bridge.ccda.ids import CdaId, content_id, fallback_id, identifier, resource_id
from healthrecord_bridge.fhir.bundle import make_bundle, merge_bundles
from test_plan_of_treatment import ALLOWED_ENCOUNTER_KEYS


def test_namespace_is_fixed():
    assert uuid.uuid5(uuid.NAMESPACE_DNS, "healthrecord-bridge") == NAMESPACE_HRB
    assert str(NAMESPACE_HRB) == "c56c34af-5015-509c-ba3d-34930e66992b"


def test_resource_id_formula():
    cid = CdaId("1.2.3", "ABC")
    assert resource_id("Observation", cid) == str(
        uuid.uuid5(NAMESPACE_HRB, "Observation|1.2.3|ABC")
    )
    assert resource_id("Observation", CdaId("1.2.3")) == str(
        uuid.uuid5(NAMESPACE_HRB, "Observation|1.2.3|")
    )
    assert resource_id("Condition", cid) != resource_id("Observation", cid)
    content = ("http://loinc.org|2345-7", "20260301")
    assert resource_id("Observation", cid, *content) == str(
        uuid.uuid5(NAMESPACE_HRB, "Observation|1.2.3|ABC|@http://loinc.org|2345-7|20260301")
    )
    assert resource_id("Observation", cid, *content) != resource_id("Observation", cid)
    doc = CdaId("9.9", "DOC")
    assert fallback_id("Patient", doc, "recordTarget") == str(
        uuid.uuid5(NAMESPACE_HRB, "Patient|9.9|DOC|recordTarget")
    )
    assert content_id("Observation", "Patient/p", "29762-2", "http://loinc.org|1-8", "2024") == (
        str(
            uuid.uuid5(
                NAMESPACE_HRB, "Observation|#content|Patient/p|29762-2|http://loinc.org|1-8|2024"
            )
        )
    )


def test_identifier_shapes():
    assert identifier(CdaId("2.16.840.1.113883.19.5", "X1")) == {
        "system": "urn:oid:2.16.840.1.113883.19.5",
        "value": "X1",
    }
    assert identifier(CdaId("2.16.840.1.113883.19.5")) == {
        "system": "urn:ietf:rfc:3986",
        "value": "urn:oid:2.16.840.1.113883.19.5",
    }
    assert identifier(CdaId("5e09b6b3-5091-40f1-83ec-422879429da9")) == {
        "system": "urn:ietf:rfc:3986",
        "value": "urn:uuid:5e09b6b3-5091-40f1-83ec-422879429da9",
    }


def test_ids_are_deterministic_across_runs(fixture_path):
    first, _ = convert(fixture_path)
    second, _ = convert(fixture_path)
    assert first == second
    ids = [e["resource"]["id"] for e in first["entry"]]
    assert len(ids) == len(set(ids)), "ids must be unique within a bundle"
    resources = [e["resource"] for e in first["entry"]]
    # Epic reuses one CDA id on several observations; only the first keeps the plain id.
    seen = Counter(
        (r["resourceType"], str(r["identifier"][0])) for r in resources if "identifier" in r
    )
    for r in resources:
        if "identifier" in r and seen[(r["resourceType"], str(r["identifier"][0]))] == 1:
            cid = r["identifier"][0]
            if cid["system"] == "urn:ietf:rfc:3986":
                root = cid["value"].split(":", 2)[2]
                expected = resource_id(r["resourceType"], CdaId(root))
            else:
                root = cid["system"].split(":", 2)[2]
                expected = resource_id(r["resourceType"], CdaId(root, cid["value"]))
            if r["resourceType"] not in {"DocumentReference", "Provenance"}:
                assert r["id"] == expected, r["resourceType"]


def test_meta_source_names_the_document():
    bundle, _ = convert(HANDWRITTEN)
    for e in bundle["entry"]:
        assert e["resource"]["meta"]["source"] == (
            "urn:healthrecord-bridge:ccda:1.2.840.114350.1.13.999.2.7.8.688883.9999:CCD-2024-000042"
        )


def test_merge_dedupes_and_later_wins():
    bundle, report = convert_many([HANDWRITTEN, HANDWRITTEN])
    single, _ = convert(HANDWRITTEN)
    assert len(bundle["entry"]) == len(single["entry"])
    assert len(report.documents) == 2
    assert report.resource_counts["Patient"] == 2  # per-document counts are summed
    assert len(by_type(bundle)["Patient"]) == 1


def test_merge_distinct_documents():
    bundle, _ = convert_many(SYNTHEA[:2])
    a, _ = convert(SYNTHEA[0])
    b, _ = convert(SYNTHEA[1])
    assert len(bundle["entry"]) == len(a["entry"]) + len(b["entry"])
    assert len(by_type(bundle)["Patient"]) == 2


FIXTURES = Path(__file__).parent / "fixtures"


def test_fixture_ids_are_stable():
    """Every fixture's resource ids, as released: a change here changes ids for users."""
    expected = json.loads((FIXTURES / "expected_ids.json").read_text(encoding="utf-8"))
    for name, ids in expected.items():
        bundle, _ = convert(FIXTURES / name)
        got = sorted(
            f"{e['resource']['resourceType']}/{e['resource']['id']}" for e in bundle["entry"]
        )
        assert got == ids, name


NO_ID_DOCUMENT = """<?xml version="1.0" encoding="UTF-8"?>
<ClinicalDocument xmlns="urn:hl7-org:v3" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
  <templateId root="2.16.840.1.113883.10.20.22.1.2"/>
  <id root="1.2.3.4" extension="{doc}"/>
  <code code="34133-9" codeSystem="2.16.840.1.113883.6.1"/>
  <effectiveTime value="20260301"/>
  <recordTarget><patientRole><id root="1.2.3.4.5" extension="P-1"/>
    <patient><name><family>Testperson</family></name></patient></patientRole></recordTarget>
  <component><structuredBody><component><section>
    <code code="30954-2" codeSystem="2.16.840.1.113883.6.1"/>
    {entries}
  </section></component></structuredBody></component>
</ClinicalDocument>
"""


def no_id_lab(code: str, when: str = "20260301") -> str:
    return (
        '<entry><observation classCode="OBS" moodCode="EVN">'
        f'<code code="{code}" codeSystem="2.16.840.1.113883.6.1"/>'
        f'<statusCode code="completed"/><effectiveTime value="{when}"/>'
        '<value xsi:type="PQ" value="5" unit="mg/dL"/></observation></entry>'
    )


def write(tmp_path, doc: str, entries: str, section: str = "30954-2"):
    path = tmp_path / f"{doc}.xml"
    text = NO_ID_DOCUMENT.format(doc=doc, entries=entries).replace("30954-2", section)
    path.write_text(text, encoding="utf-8")
    return path


def test_entry_without_an_id_keeps_its_id_across_documents(tmp_path):
    first = write(tmp_path, "DOC-1", no_id_lab("2345-7"))
    # A newer export: another document id, another position, the same result.
    second = write(tmp_path, "DOC-2", no_id_lab("718-7") + no_id_lab("2345-7"))
    one, _ = convert(first)
    merged, _ = convert_many([first, second])
    observations = by_type(merged)["Observation"]
    assert len(observations) == 2  # the glucose result is one resource, not two
    glucose = next(o for o in observations if o["code"]["coding"][0]["code"] == "2345-7")
    assert glucose["id"] == by_type(one)["Observation"][0]["id"]


def test_entries_without_ids_are_keyed_by_content(tmp_path):
    path = write(
        tmp_path,
        "DOC-1",
        no_id_lab("2345-7")
        + no_id_lab("2345-7", "20260302")  # another day
        + no_id_lab("2345-7")  # identical: the same entry listed twice
        + no_id_lab("718-7"),
    )
    bundle, _ = convert(path)
    types = by_type(bundle)
    patient = f"Patient/{types['Patient'][0]['id']}"

    def expected(code, when="20260301"):
        return content_id(
            "Observation", patient, "30954-2", f"http://loinc.org|{code}", when, "5 mg/dL"
        )

    assert [o["id"] for o in types["Observation"]] == [
        expected("2345-7"),
        expected("2345-7", "20260302"),
        expected("718-7"),
    ]


def test_entries_with_nothing_to_key_on_stay_within_their_document(tmp_path):
    """No id, code or time: two documents' encounters must not merge into one."""
    blank = '<entry><encounter classCode="ENC" moodCode="EVN"/></entry>'
    paths = [write(tmp_path, doc, blank * 2, "46240-8") for doc in ("DOC-1", "DOC-2")]
    merged, _ = convert_many(paths)
    ids = [e["id"] for e in by_type(merged)["Encounter"]]
    assert ids == [
        fallback_id("Encounter", CdaId("1.2.3.4", doc), "46240-8", f"#{n}")
        for doc in ("DOC-1", "DOC-2")
        for n in (1, 2)
    ]


def _ids(*exts: str) -> str:
    return "".join(f'<id root="9.9" extension="{ext}"/>' for ext in exts)


def planned_encounter(
    ext: str | None,
    when: str = "20270115093000-0500",
    *,
    also: tuple[str, ...] = (),
    status: str = "active",
) -> str:
    """A planned encounter; ``also`` adds further ids after ``ext``; ``status`` is the CDA code."""
    ident = (_ids(ext) if ext else "") + _ids(*also)
    return (
        '<entry><encounter classCode="ENC" moodCode="APT">'
        f"{ident}"
        '<code code="185389009" codeSystem="2.16.840.1.113883.6.96"/>'
        f'<statusCode code="{status}"/><effectiveTime value="{when}"/></encounter></entry>'
    )


def finished_encounter(
    ext: str,
    when: str = "20270115093000-0500",
    *,
    also: tuple[str, ...] = (),
    status: str = "completed",
) -> str:
    """A finished encounter; ``also`` adds further ids after ``ext``; ``status`` is the CDA code."""
    return (
        '<entry><encounter classCode="ENC" moodCode="EVN">'
        f"{_ids(ext, *also)}"
        '<code code="185389009" codeSystem="2.16.840.1.113883.6.96"/>'
        f'<statusCode code="{status}"/><effectiveTime value="{when}"/></encounter></entry>'
    )


def test_planned_encounter_id_stable_across_documents(tmp_path):
    first = write(tmp_path, "DOC-1", planned_encounter("APT-1"), "18776-5")
    second = write(tmp_path, "DOC-2", planned_encounter("APT-1"), "18776-5")
    merged, _ = convert_many([first, second])
    (enc,) = by_type(merged)["Encounter"]
    assert enc["id"] == resource_id("Encounter", CdaId("9.9", "APT-1"))
    assert enc["status"] == "planned"


def test_planned_encounter_without_id_uses_content_id(tmp_path):
    first = write(tmp_path, "DOC-1", planned_encounter(None), "18776-5")
    second = write(tmp_path, "DOC-2", planned_encounter(None), "18776-5")
    one, _ = convert(first)
    merged, _ = convert_many([first, second])
    patient = f"Patient/{by_type(one)['Patient'][0]['id']}"
    expected = content_id(
        "Encounter",
        patient,
        "18776-5",
        "http://snomed.info/sct|185389009",
        "20270115093000-0500",
        "",
    )
    assert [e["id"] for e in by_type(one)["Encounter"]] == [expected]
    assert [e["id"] for e in by_type(merged)["Encounter"]] == [expected]


ENCOUNTERS_TIME = "20270115093000-0500"
PLAN_TIME = "20270201100000-0500"
LATER_TIME = "20270301110000-0500"
START = {
    ENCOUNTERS_TIME: "2027-01-15T09:30:00-05:00",
    PLAN_TIME: "2027-02-01T10:00:00-05:00",
    LATER_TIME: "2027-03-01T11:00:00-05:00",
}
# (CDA statusCode of a Plan copy, the FHIR status it maps to)
PLAN_STATUSES = [
    ("active", "planned"),
    ("cancelled", "cancelled"),
    ("completed", "finished"),
    ("nullified", "entered-in-error"),
]


def only_encounter(bundle: dict) -> dict:
    (enc,) = by_type(bundle)["Encounter"]
    assert enc["id"] == resource_id("Encounter", CdaId("9.9", "APT-1"))
    return enc


@pytest.mark.parametrize(("cda_status", "fhir_status"), PLAN_STATUSES)
def test_planned_then_finished_across_documents(tmp_path, cda_status, fhir_status):
    """Pins: a later Encounters copy replaces an earlier Plan copy, whatever the Plan status."""
    plan = write(
        tmp_path,
        "DOC-1",
        planned_encounter("APT-1", PLAN_TIME, status=cda_status),
        "18776-5",
    )
    done = write(tmp_path, "DOC-2", finished_encounter("APT-1", ENCOUNTERS_TIME), "46240-8")
    merged, _ = convert_many([plan, done])
    enc = only_encounter(merged)
    assert enc["status"] == "finished"
    assert enc["period"]["start"] == START[ENCOUNTERS_TIME]


@pytest.mark.parametrize(("cda_status", "fhir_status"), PLAN_STATUSES)
def test_finished_then_planned_across_documents(tmp_path, cda_status, fhir_status):
    """An Encounters copy is kept when a later input has a Plan copy: maintainer review item 1.

    This was a known limit (the later Plan copy replaced the finished visit); it is fixed. It
    holds whatever the Plan copy's status, including ``finished`` and ``entered-in-error``.
    """
    done = write(tmp_path, "DOC-1", finished_encounter("APT-1", ENCOUNTERS_TIME), "46240-8")
    plan = write(
        tmp_path,
        "DOC-2",
        planned_encounter("APT-1", PLAN_TIME, status=cda_status),
        "18776-5",
    )
    merged, _ = convert_many([done, plan])
    enc = only_encounter(merged)
    assert enc["status"] == "finished"
    assert enc["period"]["start"] == START[ENCOUNTERS_TIME]


def test_chain_plan_enc_plan_keeps_encounters_copy(tmp_path):
    first = write(tmp_path, "DOC-1", planned_encounter("APT-1", PLAN_TIME), "18776-5")
    second = write(tmp_path, "DOC-2", finished_encounter("APT-1", ENCOUNTERS_TIME), "46240-8")
    third = write(
        tmp_path, "DOC-3", planned_encounter("APT-1", LATER_TIME, status="completed"), "18776-5"
    )
    merged, _ = convert_many([first, second, third])
    enc = only_encounter(merged)
    assert enc["status"] == "finished"
    assert enc["period"]["start"] == START[ENCOUNTERS_TIME]


def test_chain_enc_plan_enc_keeps_later_encounters_copy(tmp_path):
    """Pins: the last Encounters copy wins; the Plan copy between them changes nothing."""
    first = write(tmp_path, "DOC-1", finished_encounter("APT-1", ENCOUNTERS_TIME), "46240-8")
    second = write(tmp_path, "DOC-2", planned_encounter("APT-1", PLAN_TIME), "18776-5")
    third = write(
        tmp_path, "DOC-3", finished_encounter("APT-1", LATER_TIME, status="cancelled"), "46240-8"
    )
    merged, _ = convert_many([first, second, third])
    enc = only_encounter(merged)
    assert enc["status"] == "cancelled"
    assert enc["period"]["start"] == START[LATER_TIME]


def test_encounters_copies_later_input_wins(tmp_path):
    """Pins: two Encounters copies keep the later input's, so a later cancelled replaces active."""
    first = write(
        tmp_path, "DOC-1", finished_encounter("APT-1", ENCOUNTERS_TIME, status="active"), "46240-8"
    )
    second = write(
        tmp_path, "DOC-2", finished_encounter("APT-1", LATER_TIME, status="cancelled"), "46240-8"
    )
    merged, _ = convert_many([first, second])
    enc = only_encounter(merged)
    assert enc["status"] == "cancelled"
    assert enc["period"]["start"] == START[LATER_TIME]


def _two_plan_copies(tmp_path, first: str, second: str) -> dict:
    a = write(tmp_path, "DOC-1", planned_encounter("APT-1", PLAN_TIME, status=first), "18776-5")
    b = write(tmp_path, "DOC-2", planned_encounter("APT-1", LATER_TIME, status=second), "18776-5")
    merged, _ = convert_many([a, b])
    return only_encounter(merged)


def test_plan_planned_then_plan_planned_keeps_later(tmp_path):
    """Pins: a reschedule. Two Plan copies keep the later input's, which may be the older one."""
    enc = _two_plan_copies(tmp_path, "active", "active")
    assert enc["status"] == "planned"
    assert enc["period"]["start"] == START[LATER_TIME]


def test_plan_planned_then_plan_finished_keeps_later(tmp_path):
    """Pins: a finished Plan copy arriving later replaces a planned one."""
    enc = _two_plan_copies(tmp_path, "active", "completed")
    assert enc["status"] == "finished"
    assert enc["period"]["start"] == START[LATER_TIME]


@pytest.mark.parametrize(
    ("first", "second", "expected"),
    [
        ("active", "cancelled", "cancelled"),
        ("cancelled", "completed", "finished"),
        ("completed", "completed", "finished"),
        ("completed", "nullified", "entered-in-error"),
        ("cancelled", "nullified", "entered-in-error"),
    ],
)
def test_plan_copies_outside_the_guards_keep_later(tmp_path, first, second, expected):
    """Pins: a later Plan copy wins when its status ranks at least as high (see the tests below)."""
    enc = _two_plan_copies(tmp_path, first, second)
    assert enc["status"] == expected
    assert enc["period"]["start"] == START[LATER_TIME]


def test_plan_finished_then_plan_planned_keeps_finished(tmp_path):
    enc = _two_plan_copies(tmp_path, "completed", "active")
    assert enc["status"] == "finished"
    assert enc["period"]["start"] == START[PLAN_TIME]


@pytest.mark.parametrize(
    ("first", "expected"), [("cancelled", "cancelled"), ("nullified", "entered-in-error")]
)
def test_plan_called_off_then_older_plan_planned_keeps_called_off(tmp_path, first, expected):
    """A newer document cancels the appointment; an older one, later in the zip, still has it."""
    enc = _two_plan_copies(tmp_path, first, "active")
    assert enc["status"] == expected
    assert enc["period"]["start"] == START[PLAN_TIME]


def test_plan_finished_then_plan_cancelled_keeps_finished(tmp_path):
    enc = _two_plan_copies(tmp_path, "completed", "cancelled")
    assert enc["status"] == "finished"
    assert enc["period"]["start"] == START[PLAN_TIME]


def test_xdm_earlier_encounters_copy_beats_later_plan_copy(tmp_path):
    """The reviewer's case: an XDM zip whose DOC0001.XML has the visit, DOC0004.XML its APT."""
    path = tmp_path / "export.zip"
    docs = {
        "IHE_XDM/SUBSET01/DOC0001.XML": (
            "DOC-A",
            finished_encounter("APT-1", ENCOUNTERS_TIME),
            "46240-8",
        ),
        "IHE_XDM/SUBSET01/DOC0004.XML": (
            "DOC-B",
            planned_encounter("APT-1", PLAN_TIME),
            "18776-5",
        ),
    }
    with zipfile.ZipFile(path, "w") as zf:
        for name, (doc, entries, section) in docs.items():
            text = NO_ID_DOCUMENT.format(doc=doc, entries=entries).replace("30954-2", section)
            zf.writestr(name, text)
    merged, report = convert_many([path])
    enc = only_encounter(merged)
    assert enc["status"] == "finished"
    assert enc["period"]["start"] == START[ENCOUNTERS_TIME]
    assert enc["meta"]["source"].endswith(":DOC-A")
    assert [d.document_id for d in report.documents] == ["1.2.3.4:DOC-A", "1.2.3.4:DOC-B"]


def test_merge_marker_not_serialized(tmp_path):
    """Pins: the Plan/Encounters source flag stays in memory, in no bundle entry or report."""
    done = write(tmp_path, "DOC-1", finished_encounter("APT-1", ENCOUNTERS_TIME), "46240-8")
    plan = write(tmp_path, "DOC-2", planned_encounter("APT-1", PLAN_TIME), "18776-5")
    merged, report = convert_many([done, plan])
    single, single_report = convert(done)
    assert all(set(e) == {"fullUrl", "resource"} for e in merged["entry"])
    assert set(merged) == set(single)
    for enc in by_type(merged)["Encounter"]:
        assert set(enc) <= ALLOWED_ENCOUNTER_KEYS
    got, want = report.to_dict(), single_report.to_dict()
    assert set(got) == set(want)
    assert [set(d) for d in got["documents"]] == [set(want["documents"][0])] * 2


def test_plan_extra_first_id_across_documents_pins_limit(tmp_path):
    """Pins a limit: across documents copies match only by resource id, derived from the first id.

    The Plan entry (apptId, CSN-1) and the Encounters entry (CSN-1) share an id, but their first
    ids differ, so they get different resource ids and both survive the merge.
    """
    done = write(tmp_path, "DOC-1", finished_encounter("CSN-1"), "46240-8")
    plan = write(tmp_path, "DOC-2", planned_encounter("APPT-1", also=("CSN-1",)), "18776-5")
    merged, _ = convert_many([done, plan])
    encs = by_type(merged)["Encounter"]
    assert sorted(e["status"] for e in encs) == ["finished", "planned"]
    assert {e["id"] for e in encs} == {
        resource_id("Encounter", CdaId("9.9", "CSN-1")),
        resource_id("Encounter", CdaId("9.9", "APPT-1")),
    }


def _enc(tag: str, status: str | None = "finished", key: str = "e1") -> dict:
    r = {"resourceType": "Encounter", "id": key, "tag": tag}
    if status is not None:
        r["status"] = status
    return r


def _tags(resources: list[dict]) -> list[str]:
    return [r["tag"] for r in resources]


def test_dedupe_by_source_length_mismatch_raises():
    from healthrecord_bridge.ccda import _dedupe_by_source

    with pytest.raises(ValueError, match="one flag per resource"):
        _dedupe_by_source([_enc("a"), _enc("b")], [True])


@pytest.mark.parametrize(
    ("flags", "winner"),
    [
        ([False, True], "first"),  # a Plan copy never replaces an Encounters copy
        ([True, False], "second"),  # a later Encounters copy replaces a Plan copy
        ([False, False], "second"),  # two Encounters copies: later wins
        ([True, True], "second"),  # two Plan copies: later wins
    ],
)
def test_dedupe_by_source_plan_copy_yields(flags, winner):
    from healthrecord_bridge.ccda import _dedupe_by_source

    out = _dedupe_by_source([_enc("first", "planned"), _enc("second", "finished")], flags)
    assert _tags(out) == [winner]


def test_dedupe_by_source_only_applies_to_encounters_and_keeps_first_position():
    from healthrecord_bridge.ccda import _dedupe_by_source

    obs = {"resourceType": "Observation", "id": "e1"}
    first = dict(obs, tag="first")
    second = dict(obs, tag="second")
    resources = [first, _enc("enc", key="x"), second, _enc("plan", key="x")]
    out = _dedupe_by_source(resources, [False, False, True, True])
    assert _tags(out) == ["second", "enc"]


def test_dedupe_by_source_tracks_replaced_source():
    from healthrecord_bridge.ccda import _dedupe_by_source

    out = _dedupe_by_source([_enc("plan-1"), _enc("enc"), _enc("plan-2")], [True, False, True])
    assert _tags(out) == ["enc"]


@pytest.mark.parametrize(
    ("kept", "new", "winner"),
    [
        ("finished", "planned", "first"),
        ("finished", "cancelled", "first"),
        ("finished", "finished", "second"),
        ("finished", "entered-in-error", "second"),
        ("planned", "planned", "second"),
        ("cancelled", "planned", "first"),
        ("cancelled", "cancelled", "second"),
        ("cancelled", "finished", "second"),
        ("cancelled", "entered-in-error", "second"),
        ("entered-in-error", "planned", "first"),
        ("entered-in-error", "cancelled", "first"),
        ("entered-in-error", "finished", "first"),
        ("entered-in-error", "entered-in-error", "second"),
        ("finished", None, "second"),  # a missing status is read with .get, so later wins
        (None, "planned", "second"),
    ],
)
def test_dedupe_by_source_settled_plan_copy_not_replaced(kept, new, winner):
    from healthrecord_bridge.ccda import _dedupe_by_source

    out = _dedupe_by_source([_enc("first", kept), _enc("second", new)], [True, True])
    assert _tags(out) == [winner]


@pytest.mark.parametrize(
    "order",
    [
        ("finished", "entered-in-error", "cancelled"),
        ("finished", "cancelled", "entered-in-error"),
        ("cancelled", "entered-in-error", "finished"),
        ("entered-in-error", "planned", "finished"),
        ("planned", "finished", "entered-in-error"),
    ],
)
def test_dedupe_by_source_plan_status_rank_is_order_independent(order):
    """Three Plan copies: the highest-ranked status is kept whatever the order of the copies."""
    from healthrecord_bridge.ccda import _dedupe_by_source

    out = _dedupe_by_source([_enc(st, st) for st in order], [True, True, True])
    assert _tags(out) == ["entered-in-error"]
    out = _dedupe_by_source([_enc(st, st) for st in order if st != "entered-in-error"], [True] * 2)
    assert _tags(out) == ["finished"]


def test_dedupe_by_source_finished_guard_is_between_plan_copies_only():
    from healthrecord_bridge.ccda import _dedupe_by_source

    # A finished Encounters copy is replaced by a later Encounters copy, planned or not.
    out = _dedupe_by_source([_enc("first"), _enc("second", "planned")], [False, False])
    assert _tags(out) == ["second"]
    # A later Encounters copy replaces a finished Plan copy.
    out = _dedupe_by_source([_enc("first"), _enc("second", "planned")], [True, False])
    assert _tags(out) == ["second"]


def _bundle(*resources: dict) -> dict:
    return make_bundle(list(resources))


def test_merge_documents_length_mismatch_raises():
    from healthrecord_bridge.ccda import _merge_documents

    with pytest.raises(ValueError):
        _merge_documents([_bundle(_enc("a"))], [set(), set()])


def test_merge_documents_empty_keys_later_wins():
    from healthrecord_bridge.ccda import _merge_documents

    merged = _merge_documents([_bundle(_enc("enc")), _bundle(_enc("plan"))], [set(), set()])
    assert _tags([e["resource"] for e in merged["entry"]]) == ["plan"]


def test_merge_documents_plan_copy_yields_across_bundles():
    from healthrecord_bridge.ccda import _merge_documents

    key = ("Encounter", "e1")
    bundles = [_bundle(_enc("enc")), _bundle(_enc("plan"))]
    merged = _merge_documents(bundles, [set(), {key}])
    assert _tags([e["resource"] for e in merged["entry"]]) == ["enc"]
    # Plan copy first, Encounters copy later: the Encounters copy wins.
    bundles = [_bundle(_enc("plan")), _bundle(_enc("enc"))]
    merged = _merge_documents(bundles, [{key}, set()])
    assert _tags([e["resource"] for e in merged["entry"]]) == ["enc"]


def test_merge_documents_non_encounters_later_wins():
    from healthrecord_bridge.ccda import _merge_documents

    obs = {"resourceType": "Observation", "id": "o1"}
    key = ("Observation", "o1")
    merged = _merge_documents(
        [_bundle(dict(obs, tag="first")), _bundle(dict(obs, tag="second"))], [set(), {key}]
    )
    assert _tags([e["resource"] for e in merged["entry"]]) == ["second"]


def test_merge_bundles_unchanged_later_wins():
    """Pins: the public helper keeps later-wins, even for an Encounters copy then a Plan copy."""
    merged = merge_bundles([_bundle(_enc("enc")), _bundle(_enc("plan", "planned"))])
    assert _tags([e["resource"] for e in merged["entry"]]) == ["plan"]
    obs = {"resourceType": "Observation", "id": "o1"}
    merged = merge_bundles([_bundle(dict(obs, tag="first")), _bundle(dict(obs, tag="second"))])
    assert _tags([e["resource"] for e in merged["entry"]]) == ["second"]
