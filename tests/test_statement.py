import re
from contextlib import closing
from datetime import datetime

import pytest

from medclaim import db
from medclaim.billing import statement
from medclaim.billing.statement import build_statement
from medclaim.claims import void_claim, void_claim_legacy
from medclaim.models import StatementLine


class FrozenDateTime(datetime):
    @classmethod
    def utcnow(cls):
        return cls(2024, 6, 30, 12, 0, 0)


@pytest.fixture
def statement_patient(client, mocker):
    mocker.patch("medclaim.billing.statement.datetime", FrozenDateTime)
    with closing(db.connect()) as conn, conn:
        conn.execute(
            "insert into patients (patient_id, name, mrn, payer_id) values (?, ?, ?, ?)",
            ("P-CHAR", "Test Patient", "MRN-CHAR", "BCBS-001"),
        )
    return "P-CHAR"


def test_simple_unpaid_claim(statement_patient, seed):
    claim = seed.claim(statement_patient, 10_000, service_date="2024-06-20")

    stmt = build_statement(statement_patient)

    assert stmt.lines == [StatementLine(claim.id, "2024-06-20", 10_000, False)]
    assert (stmt.total_charges_cents, stmt.total_adjustments_cents, stmt.balance_cents) == (
        10_000, 0, 10_000
    )
    assert "Contract as of 2024-06-20: 70% allowed" in stmt.rendered_text
    assert re.search(r"you may owe \(est\)\s+3000", stmt.rendered_text)
    assert re.search(r"Estimated to owe\s+3000", stmt.rendered_text)

    with closing(db.connect()) as conn:
        row = conn.execute(
            "select patient_id, generated_at, total_charges_cents, "
            "total_adjustments_cents, balance_cents from statements where id = ?",
            (stmt.statement_id,),
        ).fetchone()
    assert row is not None
    assert tuple(row) == (statement_patient, "2024-06-30T12:00:00", 10_000, 0, 10_000)


def test_multiple_claims_with_partial_payment_and_aging(statement_patient, seed):
    newer = seed.claim(statement_patient, 20_000, service_date="2024-06-15")
    older = seed.claim(statement_patient, 10_000, service_date="2024-03-01")
    paid = seed.claim(statement_patient, 6_000, service_date="2024-05-15")
    with closing(db.connect()) as conn, conn:
        conn.execute("update claims set status = 'processed' where id = ?", (paid.id,))
        conn.execute(
            "insert into remittances (id, claim_id, paid_cents, posted_date) "
            "values (?, ?, ?, ?)",
            ("R-CHAR", paid.id, 1_000, "2024-05-20"),
        )

    stmt = build_statement(statement_patient)

    assert stmt.lines == [
        StatementLine(older.id, "2024-03-01", 10_000, False),
        StatementLine(paid.id, "2024-05-15", 6_000, False),
        StatementLine(newer.id, "2024-06-15", 20_000, False),
    ]
    assert (stmt.total_charges_cents, stmt.total_adjustments_cents, stmt.balance_cents) == (
        36_000, 0, 35_000
    )
    text = stmt.rendered_text
    assert text.index("Service month 2024-03") < text.index("Service month 2024-05")
    assert text.index("Service month 2024-05") < text.index("Service month 2024-06")
    paid_month = text.split("Service month 2024-05", 1)[1].split("Service month 2024-06", 1)[0]
    assert re.search(rf"{re.escape(paid.id)}\s+6000 \[processed\]", paid_month)
    assert re.search(r"payer paid\s+-\s*1000", paid_month)
    assert "you may owe (est)" not in paid_month
    assert re.search(r"Estimated to owe\s+9000", text)
    assert "Aging  0-30 6000  31-60 0  61-90 0  90+ 3000" in text
    assert "** account past due: balance over 90 days **" in text
    assert "Claims on statement: 3" in text
    assert re.search(rf"{re.escape(paid.id)}\s+paid\s+1000\s+\(16% of charge\)", text)
    assert "Some claims are still with your insurer;" not in text
    for month, charges in (("2024-03", 10_000), ("2024-05", 6_000), ("2024-06", 20_000)):
        assert re.search(rf"{month}\s+charges\s+{charges}\s+adjust\s+0", text)


def test_adjusted_claim(statement_patient, seed):
    claim = seed.claim(
        statement_patient, 10_000, adjustment_cents=1_500, service_date="2024-06-20"
    )

    stmt = build_statement(statement_patient)

    assert stmt.lines == [StatementLine(claim.id, "2024-06-20", 10_000, False)]
    assert (stmt.total_charges_cents, stmt.total_adjustments_cents, stmt.balance_cents) == (
        10_000, 1_500, 8_500
    )
    assert re.search(r"adjustment\s+-\s*1500", stmt.rendered_text)
    assert re.search(r"you may owe \(est\)\s+1500", stmt.rendered_text)
    assert re.search(r"Estimated to owe\s+1500", stmt.rendered_text)
    assert "Adjustments reflect discounts or" in stmt.rendered_text


def test_adjustment_can_reduce_estimated_due_to_zero(statement_patient, seed):
    seed.claim(statement_patient, 10_000, adjustment_cents=4_000, service_date="2024-06-20")

    stmt = build_statement(statement_patient)

    assert (stmt.total_charges_cents, stmt.total_adjustments_cents, stmt.balance_cents) == (
        10_000, 4_000, 6_000
    )
    assert "you may owe (est)" not in stmt.rendered_text
    assert "Estimated to owe" not in stmt.rendered_text


def test_modern_void_legacy_void_and_null_deletion_flag(statement_patient, seed):
    modern = seed.claim(statement_patient, 3_000, service_date="2024-06-01")
    legacy = seed.claim(statement_patient, 5_000, service_date="2024-06-02")
    null_flag = seed.claim(statement_patient, 7_000, service_date="2024-06-03")
    void_claim(modern.id, reason="duplicate")
    void_claim_legacy(legacy.id, reason="duplicate")
    with closing(db.connect()) as conn, conn:
        conn.execute("update claims set is_deleted = null where id = ?", (null_flag.id,))

    stmt = build_statement(statement_patient)

    assert stmt.lines == [
        StatementLine(legacy.id, "2024-06-02", 5_000, False),
        StatementLine(null_flag.id, "2024-06-03", 7_000, False),
    ]
    assert (stmt.total_charges_cents, stmt.total_adjustments_cents, stmt.balance_cents) == (
        12_000, 0, 12_000
    )
    assert modern.id not in stmt.rendered_text
    assert legacy.id in stmt.rendered_text
    assert null_flag.id in stmt.rendered_text
    assert "Claims on statement: 2" in stmt.rendered_text


def test_claim_before_contract_boundary_uses_latest_rate(statement_patient, seed):
    claim = seed.claim(statement_patient, 10_000, service_date="2023-12-31")

    stmt = build_statement(statement_patient)

    assert stmt.lines == [StatementLine(claim.id, "2023-12-31", 10_000, False)]
    assert (stmt.total_charges_cents, stmt.total_adjustments_cents, stmt.balance_cents) == (
        10_000, 0, 10_000
    )
    assert "Contract as of 2023-12-31: 70% allowed" in stmt.rendered_text
    assert re.search(r"you may owe \(est\)\s+3000", stmt.rendered_text)
    assert re.search(r"Estimated to owe\s+3000", stmt.rendered_text)


def test_claims_across_contract_boundary_share_latest_rate(statement_patient, seed, mocker):
    before = seed.claim(statement_patient, 10_000, service_date="2023-12-31")
    after = seed.claim(statement_patient, 10_000, service_date="2024-01-01")
    resolver = mocker.spy(statement, "resolve_contract")

    stmt = build_statement(statement_patient)

    resolver.assert_called_once_with("BCBS-001", "2024-01-01")
    assert stmt.lines == [
        StatementLine(before.id, "2023-12-31", 10_000, False),
        StatementLine(after.id, "2024-01-01", 10_000, False),
    ]
    assert (stmt.total_charges_cents, stmt.total_adjustments_cents, stmt.balance_cents) == (
        20_000, 0, 20_000
    )
    assert "Contract as of 2024-01-01: 70% allowed" in stmt.rendered_text
    assert re.findall(r"you may owe \(est\)\s+(\d+)", stmt.rendered_text) == ["3000", "3000"]
    assert re.search(r"Estimated to owe\s+6000", stmt.rendered_text)
