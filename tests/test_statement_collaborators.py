import sqlite3
from contextlib import closing
from datetime import datetime

import pytest

from medclaim.billing import statement
from medclaim.models import Contract, StatementLine


class FrozenDateTime(datetime):
    @classmethod
    def utcnow(cls):
        return cls(2024, 6, 30, 12, 0, 0)


def test_aggregate_charges_collects_payments_totals_and_newest_date():
    claims = [
        {"id": "C-NEW", "service_date": "2024-06-15", "amount_cents": 10001,
         "adjustment_cents": None, "status": None},
        {"id": "C-OLD", "service_date": "2024-03-01", "amount_cents": 6000,
         "adjustment_cents": 100, "status": "processed"},
    ]
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("create table remittances (claim_id text, paid_cents integer)")
        conn.executemany(
            "insert into remittances values (?, ?)",
            [("C-OLD", 400), ("C-OLD", 600), ("OTHER", 999)],
        )

        result = statement.aggregate_charges(conn, claims)
        empty_result = statement.aggregate_charges(conn, [])

    working, charges, adjustments, payments, newest = result
    assert (charges, adjustments, payments, newest) == (16001, 100, 1000, "2024-06-15")
    assert working == [
        {"id": "C-NEW", "service_date": "2024-06-15", "month": "2024-06",
         "charge": 10001, "adjustment": 0, "paid": 0, "status": None},
        {"id": "C-OLD", "service_date": "2024-03-01", "month": "2024-03",
         "charge": 6000, "adjustment": 100, "paid": 1000, "status": "processed"},
    ]
    assert empty_result == ([], 0, 0, 0, None)


@pytest.mark.parametrize(
    ("newest", "contract", "expected_date", "expected_rate"),
    [
        ("2023-12-31", Contract(70), "2023-12-31", 70),
        (None, None, "2024-06-30", 0),
    ],
)
def test_resolve_statement_contract_uses_service_date_or_today(
    mocker, newest, contract, expected_date, expected_rate
):
    mocker.patch.object(statement, "datetime", FrozenDateTime)
    resolver = mocker.patch.object(statement, "resolve_contract", return_value=contract)

    assert statement.resolve_statement_contract("PAYER", newest) == (
        expected_date, contract, expected_rate
    )
    resolver.assert_called_once_with("PAYER", expected_date)


def test_render_statement_preserves_full_text_and_integer_money_calculations(mocker):
    mocker.patch.object(statement, "datetime", FrozenDateTime)
    working = [
        {"id": "C-OLD", "service_date": "2024-03-01", "month": "2024-03",
         "charge": 10001, "adjustment": 100, "paid": 0, "status": None},
        {"id": "C-PAID", "service_date": "2024-06-15", "month": "2024-06",
         "charge": 6000, "adjustment": 0, "paid": 1000, "status": "processed"},
    ]

    lines, balance, text = statement.render_statement(
        {"patient_id": "P-1"}, "PAYER", working, (16001, 100, 1000),
        ("2024-06-15", Contract(33, effective_date="2024-01-01"), 33),
    )

    assert lines == [
        StatementLine("C-OLD", "2024-03-01", 10001, False),
        StatementLine("C-PAID", "2024-06-15", 6000, False),
    ]
    assert balance == 14901
    assert text == """============================================
PATIENT STATEMENT
Account: P-1
Payer:   PAYER
Contract as of 2024-06-15: 33% allowed
============================================

Service month 2024-03
--------------------------------------------
  C-OLD             10001
      adjustment        -     100
      you may owe (est)      6601
  month charges     10001

Service month 2024-06
--------------------------------------------
  C-PAID             6000 [processed]
      payer paid        -    1000
  month charges      6000

============================================
Total charges          16001
Total adjustments        100
Payments received       1000
Balance due            14901
Estimated to owe        6601
** account past due: balance over 90 days **
Aging  0-30 0  31-60 0  61-90 0  90+ 6601
Claims on statement: 2
============================================

Payments received
--------------------------------------------
  C-PAID         paid     1000  (16% of charge)
  payments total          1000

Summary by service month
--------------------------------------------
  2024-03    charges    10001  adjust      100
  2024-06    charges     6000  adjust        0

Messages
--------------------------------------------
  Please remit the balance due by the date
  on your bill.
  Part of your balance is more than 90
  days old. Please contact billing to
  avoid further action.
  Adjustments reflect discounts or
  corrections already applied to your
  account.

============================================"""


def test_render_statement_without_claims_or_contract(mocker):
    mocker.patch.object(statement, "datetime", FrozenDateTime)

    lines, balance, text = statement.render_statement(
        {"patient_id": "P-1"}, "PAYER", [], (0, 0, 0), ("2024-06-30", None, 0)
    )

    assert lines == []
    assert balance == 0
    assert "Contract as of" not in text
    assert "Claims on statement: 0" in text
    assert "Your account is paid in full. Thank" in text
