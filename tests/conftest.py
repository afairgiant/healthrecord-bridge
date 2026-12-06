from __future__ import annotations

import base64
from pathlib import Path

import pytest
from lxml import etree

from healthrecord_bridge.ccda import convert_bytes

FIXTURES = Path(__file__).parent / "fixtures"
SYNTHEA = sorted((FIXTURES / "synthea").glob("*.xml"))
HANDWRITTEN = FIXTURES / "handwritten" / "mychart_like_ccd.xml"
EPIC = FIXTURES / "epic" / "mychart_epic_synthetic.xml"
XDM_ZIP = FIXTURES / "xdm" / "mychart_export_letha284.zip"
XDM_SOURCE_XML = FIXTURES / "synthea" / "Letha284_Haag279_b9a32653-9fde-401f-bb32-9932e680c456.xml"
ALL_XML = [*SYNTHEA, HANDWRITTEN, EPIC]

NS = {"c": "urn:hl7-org:v3"}


def section_entry_counts(path: Path) -> dict[str, int]:
    """Independent count of ``entry`` elements per section LOINC code, straight from lxml."""
    tree = etree.parse(str(path))
    counts: dict[str, int] = {}
    for sec in tree.iterfind(".//c:section", NS):
        code = sec.find("c:code", NS)
        key = code.get("code") if code is not None else "?"
        counts[key] = counts.get(key, 0) + len(sec.findall("c:entry", NS))
    return counts


def component_observation_counts(path: Path, section_code: str) -> tuple[int, int]:
    """(organizers, component observations) in the section with ``section_code``."""
    tree = etree.parse(str(path))
    organizers = 0
    observations = 0
    for sec in tree.iterfind(".//c:section", NS):
        code = sec.find("c:code", NS)
        if code is None or code.get("code") != section_code:
            continue
        for entry in sec.findall("c:entry", NS):
            org = entry.find("c:organizer", NS)
            if org is not None:
                organizers += 1
                observations += len(org.findall("c:component/c:observation", NS))
            elif entry.find("c:observation", NS) is not None:
                observations += 1
    return organizers, observations


def by_type(bundle: dict) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for e in bundle["entry"]:
        r = e["resource"]
        out.setdefault(r["resourceType"], []).append(r)
    return out


@pytest.fixture(params=ALL_XML, ids=lambda p: p.stem[:24])
def fixture_path(request) -> Path:
    return request.param


PDF_B64 = base64.b64encode(b"%PDF-1.4\nJane Sampleton MRN 1234567").decode("ascii")
"""A base64 'scanned document' that names the handwritten fixture's patient."""


def non_xml_body_document() -> bytes:
    """The handwritten fixture with its structured body swapped for a base64 PDF."""
    data = HANDWRITTEN.read_bytes()
    start = data.index(b"<structuredBody>")
    end = data.index(b"</structuredBody>") + len(b"</structuredBody>")
    body = (
        b'<nonXMLBody><text mediaType="application/pdf" representation="B64">'
        + PDF_B64.encode()
        + b"</text></nonXMLBody>"
    )
    return data[:start] + body + data[end:]


def run_cli(capsys, tmp_path: Path, command: str, data: bytes) -> tuple[int, str]:
    """Run ``hrb <command>`` on ``data`` with a fixed seed; return the exit code and stderr."""
    from healthrecord_bridge.cli import main

    src = tmp_path / "in.xml"
    src.write_bytes(data)
    rc = main([command, str(src), str(tmp_path / "out.xml"), "--seed", "s"])
    return rc, capsys.readouterr().err


# ---- snippet documents (Plan of Treatment, Encounters and mood tests) --------------------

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
