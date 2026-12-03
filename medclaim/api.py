"""HTTP API (era 3, current team).

Thin FastAPI layer over the billing/claims logic. Pydantic models at the
boundary; the interesting work lives in the modules this delegates to. Most of
the exercises drive those modules directly rather than going over HTTP.
"""
from __future__ import annotations

import csv
import io

from fastapi import FastAPI, HTTPException, Response
from pydantic import BaseModel

from medclaim.billing.history import get_statement_history
from medclaim.billing.render_legacy import render_statement_legacy
from medclaim.billing.statement import build_statement

app = FastAPI(title="med-claim-lite", version="0.1.0")


class StatementLineOut(BaseModel):
    claim_id: str
    service_date: str
    charge_cents: int
    is_voided: bool


class StatementOut(BaseModel):
    patient_id: str
    total_charges_cents: int
    total_adjustments_cents: int
    balance_cents: int
    lines: list[StatementLineOut]


def cents_to_dollars(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    absolute_cents = abs(cents)
    return f"{sign}{absolute_cents // 100}.{absolute_cents % 100:02d}"


@app.get("/patients/{patient_id}/statement", response_model=StatementOut)
def patient_statement(patient_id: str) -> StatementOut:
    stmt = build_statement(patient_id)
    return StatementOut(
        patient_id=stmt.patient_id,
        total_charges_cents=stmt.total_charges_cents,
        total_adjustments_cents=stmt.total_adjustments_cents,
        balance_cents=stmt.balance_cents,
        lines=[
            StatementLineOut(
                claim_id=ln.claim_id,
                service_date=ln.service_date,
                charge_cents=ln.charge_cents,
                is_voided=ln.is_voided,
            )
            for ln in stmt.lines
        ],
    )


@app.get("/patients/{patient_id}/history", response_model=list[StatementLineOut])
def patient_history(patient_id: str) -> list[StatementLineOut]:
    return [
        StatementLineOut(
            claim_id=ln.claim_id,
            service_date=ln.service_date,
            charge_cents=ln.charge_cents,
            is_voided=ln.is_voided,
        )
        for ln in get_statement_history(patient_id)
    ]


@app.get("/patients/{patient_id}/statement.csv")
def patient_statement_csv(patient_id: str) -> Response:
    stmt = build_statement(patient_id)
    output = io.StringIO()
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow([
        "claim_id",
        "service_date",
        "charge",
        "voided",
        "total_charges",
        "total_adjustments",
        "balance",
    ])
    for line in stmt.lines:
        writer.writerow([
            line.claim_id,
            line.service_date,
            cents_to_dollars(line.charge_cents),
            str(line.is_voided).lower(),
            "",
            "",
            "",
        ])
    writer.writerow([
        "TOTALS",
        "",
        "",
        "",
        cents_to_dollars(stmt.total_charges_cents),
        cents_to_dollars(stmt.total_adjustments_cents),
        cents_to_dollars(stmt.balance_cents),
    ])

    return Response(
        content=output.getvalue(),
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="{patient_id}-statement.csv"',
        },
    )


@app.get("/patients/{patient_id}/statement.txt")
def patient_statement_legacy_text(patient_id: str) -> Response:
    # the ONE remaining caller of the deprecated renderer (ADR-004). A downstream
    # print job still parses this exact fixed-width text. Do not "modernise" it.
    stmt = build_statement(patient_id)
    if not stmt.lines:
        raise HTTPException(status_code=404, detail="no statement for patient")
    return Response(content=render_statement_legacy(stmt), media_type="text/plain")
