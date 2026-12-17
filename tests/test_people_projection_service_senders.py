"""The people projection preserves every record the shared rule counts.

Walk 137: a separate service-sender filter removed 357 shared-countable graph
people before embedding. Successful indexing passes then reported backlog zero
while the graph and Qdrant customer-visible counts disagreed. Visibility belongs
to the shared people_rules predicate; the projection must not drop that
population first.

The end-to-end test drives the real ingest_people_to_qdrant (the shipped
vendored module) and stubs only its I/O boundaries. Synthetic data only; the
name pairs are fictional combinations.
"""

import pathlib
import sys

import pytest

VENDOR = pathlib.Path(__file__).resolve().parents[1] / "vendor"
CM041 = VENDOR / "cm041"
for path in (VENDOR, CM041):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from assistant_api.people_rules import is_countable_person  # noqa: E402
from ostler_fda import pwg_ingest as pi  # noqa: E402

SERVICE_SENDERS = [
    "acme receipts",
    "globex deals",
    "initech alerts",
    "riverside notifications",
    "acme ltd",
    "the globex team",
]
DROP_ONLY_WITH_SECOND_SIGNAL = [
    ("jane card", ["noreply@example.com"]),
    ("jane bank", ["info@example.com"]),
]
KEEP = [
    "gift hollis",
    "jane deal",
    "jane card",
    "jane bank",
    "jane club",
    "jane shop",
    "jane team",
    "jane ann card",
    "jane ann bank",
    "jane ann club",
    "jane ann shop",
    "jane ann team",
    "sam doe",
    "jane smith",
    "tom jones",
    "ben ross",
    "alex brown",
    "mary patel",
    "李明",
]
KEEP_WITH_PERSONAL_EMAIL = [
    ("jane card", ["jane.card@example.com"]),
    ("jane deal", ["jane.deal@example.com"]),
]


def _row(name, phones=(), emails=()):
    return {
        "uri": "https://schema.ostler.ai/ontology#person_" + name.replace(" ", "_"),
        "display_name": name,
        "given_name": "",
        "family_name": "",
        "contact_type": "person",
        "job_title": "",
        "organization": "",
        "phones": list(phones),
        "emails": list(emails),
        "created_at": "2026-11-01T00:00:00Z",
        "last_contact": "",
    }


@pytest.mark.parametrize("name", SERVICE_SENDERS)
def test_service_and_organisation_senders_are_classified(name):
    assert pi.service_sender_reason(name) is not None, name


@pytest.mark.parametrize("name,emails", DROP_ONLY_WITH_SECOND_SIGNAL)
def test_ambiguous_word_with_service_mailbox_is_classified(name, emails):
    assert pi.service_sender_reason(name, [], emails) is not None, name


@pytest.mark.parametrize("name", KEEP)
def test_negative_control_person_is_kept(name):
    assert pi.service_sender_reason(name) is None, name


@pytest.mark.parametrize("name,emails", KEEP_WITH_PERSONAL_EMAIL)
def test_negative_control_email_only_person_is_kept(name, emails):
    assert pi.service_sender_reason(name, [], emails) is None, name


def test_negative_control_a_phone_exempts_a_service_shaped_name():
    assert pi.service_sender_reason("acme receipts", ["+44 7700 900123"]) is None


@pytest.fixture
def projected(monkeypatch):
    rows = [_row(n) for n in KEEP if n.isascii()]
    rows += [_row(n) for n in SERVICE_SENDERS]
    rows += [_row(n, emails=e) for n, e in KEEP_WITH_PERSONAL_EMAIL]
    rows += [_row("jane card", emails=["noreply@example.com"])]
    rows.append(_row("acme receipts", phones=["+44 7700 900123"]))
    upserts = []

    monkeypatch.setattr(pi, "_load_people_from_oxigraph", lambda: rows)
    monkeypatch.setattr(pi, "_qdrant_scroll_points", lambda collection, limit=1000: [])
    monkeypatch.setattr(pi, "_ollama_embed_batch", lambda texts: [[0.1, 0.2, 0.3, 0.4] for _ in texts])
    monkeypatch.setattr(pi, "_qdrant_ensure_collection", lambda collection, dim: True)

    def fake_upsert(collection, points):
        upserts.extend(points)
        return len(points)

    monkeypatch.setattr(pi, "_qdrant_upsert_points", fake_upsert)
    result = pi.ingest_people_to_qdrant()
    return {"rows": rows, "points": upserts, "result": result}


def test_every_shared_countable_record_reaches_the_projection(projected):
    rows = projected["rows"]
    expected = {
        row["uri"] for row in rows
        if is_countable_person(
            row["display_name"], row["given_name"], row["family_name"],
            row["emails"], row["phones"],
        )
    }
    actual = {point["payload"]["person_uri"] for point in projected["points"]}
    assert expected
    assert expected - actual == set(), "shared-countable graph people disappeared before embedding"
    assert projected["result"]["status"] == "ok"
    assert projected["result"]["total"] == len(rows)
    assert projected["result"]["backlog"] == 0


def test_projection_preserves_service_shaped_rows(projected):
    names = [point["payload"]["display_name"] for point in projected["points"]]
    missing = sorted(set(SERVICE_SENDERS) - set(names))
    assert missing == [], "service-shaped rows disappeared before embedding: %r" % missing


def test_projection_keeps_every_negative_control(projected):
    names = [point["payload"]["display_name"] for point in projected["points"]]
    expected = [n for n in KEEP if n.isascii()] + [n for n, _ in KEEP_WITH_PERSONAL_EMAIL]
    missing = sorted(set(expected) - set(names))
    assert missing == [], "real people were dropped: %r" % missing


def test_projection_preserves_an_ambiguous_name_with_a_service_mailbox(projected):
    names = [point["payload"]["display_name"] for point in projected["points"]]
    assert is_countable_person("jane card", emails=["noreply@example.com"])
    assert names.count("jane card") == 3
