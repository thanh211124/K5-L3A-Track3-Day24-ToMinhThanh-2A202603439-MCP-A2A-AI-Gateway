"""L3A multi-agent workflow: coordinator, specialist agents and a verifier.

Every fact used in a conclusion comes from the MCP Evidence Gateway; the customer message is
only used to decide *which* specialist to ask (a routing hint), never as evidence.

Actors and the only tools each one may call:

- coordinator   : no tool. Reads the complaint, assigns tasks, merges findings into the output.
- order-agent   : get_order, get_order_items
- payment-agent : get_payments
- shipment-agent: get_shipment
- refund-agent  : get_refunds
- policy-agent  : get_policy
- verifier      : no tool. Checks invariants and downgrades the conclusion if one fails.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from . import OUTPUT_SCHEMA_VERSION
from .resilience import ResilientGateway
from .trace import TraceWriter

AGENT_TOOLS: dict[str, frozenset[str]] = {
    "order-agent": frozenset({"get_order", "get_order_items"}),
    "payment-agent": frozenset({"get_payments"}),
    "shipment-agent": frozenset({"get_shipment"}),
    "refund-agent": frozenset({"get_refunds"}),
    "policy-agent": frozenset({"get_policy"}),
}

# Routing hints from the customer's words. They choose which agent to ask, nothing more.
DELIVERY_HINT = re.compile(
    r"\blate\b|never received|promised date|arrived|deliver|package|shipping", re.I
)
PAYMENT_HINT = re.compile(r"charge|payment|amount|twice|double", re.I)

MONEY_EPS = 0.005


def _money(value: float) -> float:
    return round(float(value) + 0.0, 2)


def _ts(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "").replace("T", " "))


# --------------------------------------------------------------------------- case context


@dataclass
class CaseContext:
    """Per-case state shared by the agents. Created fresh for every case: no cross-case reuse."""

    case: dict[str, Any]
    gateway: ResilientGateway
    trace: TraceWriter
    received_refs: set[str] = field(default_factory=set)  # every ref the gateway gave us
    consumed_refs: set[str] = field(default_factory=set)  # refs announced in the trace

    @property
    def case_id(self) -> str:
        return self.case["case_id"]

    def assign(self, agent: str, code: str) -> None:
        self.trace.emit(case_id=self.case_id, event_type="task_assigned", actor="coordinator",
                        target=agent, decision_code=code)

    def handoff(self, agent: str, code: str, refs: list[str] | None = None) -> None:
        self.trace.emit(case_id=self.case_id, event_type="handoff", actor=agent,
                        target="coordinator", decision_code=code, evidence_refs=refs or None)

    async def fetch(self, agent: str, tool: str, **arguments: str) -> dict[str, Any]:
        """Call one tool on behalf of ``agent`` and record that the agent consumed it."""
        if tool not in AGENT_TOOLS[agent]:
            raise PermissionError(f"{agent} may not call {tool}")
        evidence = await self.gateway.call(tool, case_id=self.case_id, **arguments)
        ref = evidence["evidence_ref"]
        self.received_refs.add(ref)
        self.consumed_refs.add(ref)
        self.trace.emit(case_id=self.case_id, event_type="tool_result_consumed", actor=agent,
                        tool_name=tool, evidence_refs=[ref])
        return evidence


# --------------------------------------------------------------------------- specialists


async def order_agent(ctx: CaseContext, order_id: str, *, with_items: bool) -> dict[str, Any]:
    ctx.assign("order-agent", "LOOKUP_ORDER")
    order = await ctx.fetch("order-agent", "get_order", order_id=order_id)
    found = order["data"].get("found", True)
    result: dict[str, Any] = {"order": order, "found": found, "items": None}
    if found and with_items:
        result["items"] = await ctx.fetch("order-agent", "get_order_items", order_id=order_id)
    ctx.handoff("order-agent", "ORDER_FOUND" if found else "ORDER_NOT_FOUND")
    return result


async def order_items(ctx: CaseContext, order_id: str) -> dict[str, Any]:
    ctx.assign("order-agent", "LOOKUP_ITEMS")
    items = await ctx.fetch("order-agent", "get_order_items", order_id=order_id)
    ctx.handoff("order-agent", "ITEMS_FOUND")
    return items


async def payment_agent(ctx: CaseContext, order_id: str, goods_total: float | None) -> dict[str, Any]:
    """Classify captures: duplicate (same authorization + amount), overcharge, valid split."""
    ctx.assign("payment-agent", "CHECK_PAYMENTS")
    evidence = await ctx.fetch("payment-agent", "get_payments", order_id=order_id)
    payments = [p for p in evidence["data"].get("payments") or [] if p.get("status") == "captured"]
    captured = _money(sum(p["payment_value"] for p in payments))

    seen: dict[tuple[str, float], dict[str, Any]] = {}
    duplicates: list[dict[str, Any]] = []
    for payment in sorted(payments, key=lambda p: p.get("payment_sequential", 0)):
        key = (payment.get("authorization_id"), _money(payment["payment_value"]))
        if key in seen:
            duplicates.append(payment)  # later capture of the same authorization
        else:
            seen[key] = payment

    if duplicates:
        code = "DUPLICATE_CAPTURE"
    elif goods_total is None:
        code = "PAYMENTS_CAPTURED" if captured > 0 else "NO_CAPTURE"
    elif captured - goods_total > MONEY_EPS:
        code = "OVERCHARGE"
    elif abs(captured - goods_total) <= MONEY_EPS:
        code = "SPLIT_PAYMENT_VALID" if len(payments) > 1 else "SINGLE_PAYMENT_MATCHES"
    else:
        code = "UNDERCHARGE"
    ctx.handoff("payment-agent", code)
    return {"evidence": evidence, "payments": payments, "captured": captured,
            "duplicates": duplicates, "code": code}


async def shipment_agent(ctx: CaseContext, order_id: str) -> dict[str, Any]:
    ctx.assign("shipment-agent", "CHECK_SHIPMENT")
    evidence = await ctx.fetch("shipment-agent", "get_shipment", order_id=order_id)
    found = evidence["data"].get("found", True)
    ctx.handoff("shipment-agent", "SHIPMENT_FOUND" if found else "SHIPMENT_NOT_FOUND")
    return {"evidence": evidence, "found": found}


async def refund_agent(ctx: CaseContext, order_id: str) -> dict[str, Any]:
    ctx.assign("refund-agent", "CHECK_REFUNDS")
    evidence = await ctx.fetch("refund-agent", "get_refunds", order_id=order_id)
    refunds = evidence["data"].get("refunds") or []
    if any(r.get("status") == "failed" for r in refunds):
        code = "REFUND_FAILED"
    elif any(r.get("status") == "pending" for r in refunds):
        code = "REFUND_PENDING"
    else:
        code = "NO_REFUND_RECORD"
    ctx.handoff("refund-agent", code)
    return {"evidence": evidence, "refunds": refunds, "code": code}


async def policy_agent(ctx: CaseContext, topic: str) -> dict[str, Any]:
    ctx.assign("policy-agent", f"LOOKUP_POLICY_{topic.upper()}")
    evidence = await ctx.fetch("policy-agent", "get_policy", topic=topic)
    ctx.trace.emit(case_id=ctx.case_id, event_type="policy_decided", actor="policy-agent",
                   decision_code=f"POLICY_{topic.upper()}",
                   evidence_refs=[evidence["evidence_ref"]])
    ctx.handoff("policy-agent", f"POLICY_{topic.upper()}_APPLIED")
    return evidence


# --------------------------------------------------------------------------- output builder


@dataclass
class Draft:
    primary_issue: str
    case_status: str
    confidence: float
    cause: str
    parties: list[dict[str, Any]]
    refs: list[str]
    refund_lines: list[dict[str, Any]] = field(default_factory=list)
    actions: list[str] = field(default_factory=list)
    order_ids: list[str] = field(default_factory=list)
    item_ids: list[str] = field(default_factory=list)
    seller_ids: list[str] = field(default_factory=list)
    payment_refs: list[str] = field(default_factory=list)
    shipment_ids: list[str] = field(default_factory=list)
    conflicts: list[dict[str, Any]] = field(default_factory=list)

    def to_output(self, case_id: str) -> dict[str, Any]:
        lines = [{**line, "amount_brl": _money(line["amount_brl"])} for line in self.refund_lines]
        return {
            "schema_version": OUTPUT_SCHEMA_VERSION,
            "case_id": case_id,
            "assessment": {"primary_issue": self.primary_issue, "case_status": self.case_status,
                           "confidence": round(self.confidence, 2)},
            "affected_entities": {
                "order_ids": _unique(self.order_ids), "item_ids": _unique(self.item_ids),
                "seller_ids": _unique(self.seller_ids),
                "payment_references": _unique(self.payment_refs),
                "shipment_ids": _unique(self.shipment_ids),
            },
            "root_cause_analysis": {
                "ranked_causes": [{"cause_code": self.cause, "rank": 1}],
                "responsible_parties": self.parties,
            },
            "evidence_refs": _unique(self.refs),
            "data_conflicts": self.conflicts,
            "financial_resolution": {
                "currency": "BRL",
                "recommended_refund_brl": _money(sum(line["amount_brl"] for line in lines)),
                "refund_lines": lines,
            },
            "resolution_actions": _unique(self.actions),
        }


def _unique(values: list[str]) -> list[str]:
    return list(dict.fromkeys(v for v in values if v))


def _ref(evidence: dict[str, Any]) -> str:
    return evidence["evidence_ref"]


def _item_entities(items: dict[str, Any] | None) -> tuple[list[str], list[str], float]:
    rows = (items or {}).get("data", {}).get("items") or []
    goods = _money(sum(i["price"] + i["freight_value"] for i in rows))
    return [i["item_id"] for i in rows], [i["seller_id"] for i in rows], goods


# --------------------------------------------------------------------------- domain reasoning


async def _solve_canceled_or_unavailable(
    ctx: CaseContext, order_id: str, order: dict[str, Any], status: str
) -> Draft:
    refunds = await refund_agent(ctx, order_id)
    if refunds["code"] != "NO_REFUND_RECORD":
        return await _solve_refund(ctx, order_id, refunds)

    unavailable = status == "unavailable"
    items = await order_items(ctx, order_id) if unavailable else None
    payment = await payment_agent(ctx, order_id, None)
    if payment["captured"] <= MONEY_EPS:
        return await _unsupported(ctx, order_id, [_ref(order), _ref(payment["evidence"])],
                                  "NO_CAPTURE_FOUND")
    policy = await policy_agent(ctx, "refund")
    item_ids, seller_ids, _ = _item_entities(items)
    if unavailable:
        issue, cause, reason = ("unavailable_order_paid", "ITEM_UNAVAILABLE_PAYMENT_CAPTURED",
                                "UNAVAILABLE_ORDER_FULL_REFUND")
        # Out of stock: the seller is responsible. Without items the seller id is unknown,
        # so it is left null instead of guessed.
        parties = ([{"party_type": "seller", "party_id": s} for s in _unique(seller_ids)]
                   or [{"party_type": "seller", "party_id": None}])
        refs = [_ref(order), _ref(items), _ref(payment["evidence"]), _ref(policy)]
    else:
        issue, cause, reason = ("canceled_order_paid", "ORDER_CANCELED_PAYMENT_CAPTURED",
                                "CANCELED_ORDER_FULL_REFUND")
        parties = [{"party_type": "platform", "party_id": None}]
        refs = [_ref(order), _ref(payment["evidence"]), _ref(policy)]
    # Policy "refund": refund the full amount captured, one line per order_id.
    return Draft(
        primary_issue=issue, case_status="action_required", confidence=0.93, cause=cause,
        parties=parties, refs=refs,
        refund_lines=[{"reason_code": reason, "amount_brl": payment["captured"],
                       "entity_id": order_id}],
        actions=["REFUND_FULL_CAPTURED_AMOUNT", "NOTIFY_CUSTOMER"],
        order_ids=[order_id], item_ids=item_ids, seller_ids=seller_ids,
        payment_refs=[p["payment_reference"] for p in payment["payments"]],
    )


async def _solve_refund(ctx: CaseContext, order_id: str, refunds: dict[str, Any]) -> Draft:
    policy = await policy_agent(ctx, "refund_sla")
    refs = [_ref(refunds["evidence"]), _ref(policy)]
    failed = [r for r in refunds["refunds"] if r.get("status") == "failed"]
    payment_refs = [r["payment_reference"] for r in refunds["refunds"]]
    if failed:
        # Policy "refund_sla": re-issue the full refund amount; the payment provider failed it.
        return Draft(
            primary_issue="refund_failed", case_status="action_required", confidence=0.93,
            cause="REFUND_FAILED_AT_PAYMENT_PROVIDER",
            parties=[{"party_type": "payment_provider", "party_id": None}], refs=refs,
            refund_lines=[{"reason_code": "REISSUE_FAILED_REFUND", "amount_brl": r["amount"],
                           "entity_id": r["refund_id"]} for r in failed],
            actions=["REISSUE_REFUND", "NOTIFY_CUSTOMER"],
            order_ids=[order_id], payment_refs=payment_refs,
        )
    received = _ts(ctx.case.get("received_at"))
    pending = [r for r in refunds["refunds"] if r.get("status") == "pending"]
    within_sla = all(received is None or received <= _ts(r["expected_by"]) for r in pending)
    # Policy "refund_sla": pending within SLA -> no new refund, tell the customer the date.
    return Draft(
        primary_issue="refund_pending",
        case_status="no_action" if within_sla else "needs_investigation",
        confidence=0.9 if within_sla else 0.6,
        cause="REFUND_PROCESSING_WITHIN_SLA" if within_sla else "REFUND_PENDING_PAST_SLA",
        parties=[{"party_type": "payment_provider", "party_id": None}], refs=refs,
        actions=["INFORM_CUSTOMER_EXPECTED_REFUND_DATE"] if within_sla
        else ["ESCALATE_TO_MANUAL_REVIEW"],
        order_ids=[order_id], payment_refs=payment_refs,
    )


async def _solve_payment(ctx: CaseContext, order_id: str, order: dict[str, Any]) -> Draft:
    items = await order_items(ctx, order_id)
    item_ids, seller_ids, goods = _item_entities(items)
    payment = await payment_agent(ctx, order_id, goods)
    policy = await policy_agent(ctx, "payments")
    pay_refs = [p["payment_reference"] for p in payment["payments"]]
    base = dict(order_ids=[order_id], payment_refs=pay_refs)

    if payment["code"] == "DUPLICATE_CAPTURE":
        # Policy: same authorization_id and amount -> refund the duplicate capture.
        return Draft(
            primary_issue="duplicate_charge", case_status="action_required", confidence=0.95,
            cause="DUPLICATE_CAPTURE_SAME_AUTHORIZATION",
            parties=[{"party_type": "payment_provider", "party_id": None}],
            refs=[_ref(payment["evidence"]), _ref(policy)],
            refund_lines=[{"reason_code": "DUPLICATE_CAPTURE", "amount_brl": p["payment_value"],
                           "entity_id": p["payment_reference"]} for p in payment["duplicates"]],
            actions=["REFUND_DUPLICATE_CAPTURE", "NOTIFY_CUSTOMER"], **base,
        )
    refs = [_ref(items), _ref(payment["evidence"]), _ref(policy)]
    if payment["code"] == "OVERCHARGE":
        # Policy: captured total above items price + freight -> refund the difference.
        return Draft(
            primary_issue="payment_mismatch", case_status="action_required", confidence=0.92,
            cause="CAPTURED_TOTAL_EXCEEDS_ORDER_TOTAL",
            parties=[{"party_type": "platform", "party_id": None}], refs=refs,
            refund_lines=[{"reason_code": "OVERCHARGE_DIFFERENCE",
                           "amount_brl": _money(payment["captured"] - goods),
                           "entity_id": order_id}],
            actions=["REFUND_OVERCHARGE_DIFFERENCE", "NOTIFY_CUSTOMER"],
            item_ids=item_ids, **base,
        )
    if payment["code"] in ("SPLIT_PAYMENT_VALID", "SINGLE_PAYMENT_MATCHES"):
        # Policy: several captures are valid when their sum equals items price + freight.
        multiple = payment["code"] == "SPLIT_PAYMENT_VALID"
        return Draft(
            primary_issue="valid_split_payment" if multiple else "unsupported_claim",
            case_status="no_action", confidence=0.9 if multiple else 0.8,
            cause="CAPTURES_SUM_TO_ORDER_TOTAL" if multiple else "PAYMENT_MATCHES_ORDER_TOTAL",
            parties=[{"party_type": "customer", "party_id": None}], refs=refs,
            actions=["EXPLAIN_PAYMENT_BREAKDOWN_TO_CUSTOMER"], item_ids=item_ids, **base,
        )
    # Undercharge or nothing captured: no policy covers it, do not guess.
    return Draft(
        primary_issue="insufficient_evidence", case_status="needs_investigation",
        confidence=0.3, cause=payment["code"],
        parties=[{"party_type": "unknown", "party_id": None}], refs=refs,
        actions=["ESCALATE_TO_MANUAL_REVIEW"], **base,
    )


async def _solve_delivery(ctx: CaseContext, order_id: str, order: dict[str, Any]) -> Draft:
    items = await order_items(ctx, order_id)
    item_ids, seller_ids, _ = _item_entities(items)
    shipment = await shipment_agent(ctx, order_id)
    if not shipment["found"]:
        return Draft(
            primary_issue="insufficient_evidence", case_status="needs_investigation",
            confidence=0.3, cause="SHIPMENT_NOT_FOUND",
            parties=[{"party_type": "unknown", "party_id": None}],
            refs=[_ref(order), _ref(shipment["evidence"])],
            actions=["ESCALATE_TO_MANUAL_REVIEW"], order_ids=[order_id],
        )
    ship = shipment["evidence"]["data"]
    odata = order["data"]
    policy = await policy_agent(ctx, "late_delivery")
    refs = [_ref(order), _ref(items), _ref(shipment["evidence"]), _ref(policy)]
    conflicts: list[dict[str, Any]] = []

    delivered = ship.get("delivered_at")
    order_delivered = odata.get("order_delivered_customer_date")
    if order_delivered and delivered and order_delivered != delivered:
        sources = await policy_agent(ctx, "data_sources")
        refs.append(_ref(sources))
        # Policy "data_sources": carrier tracking (shipment) is authoritative over the order.
        conflicts.append({"field": "delivered_at", "sources": ["order", "shipment"],
                          "selected_source": "shipment",
                          "resolution_code": "CARRIER_TRACKING_AUTHORITATIVE"})
    delivered = delivered or order_delivered
    estimated = ship.get("estimated_delivery_date") or odata.get("order_estimated_delivery_date")
    entities = dict(order_ids=[order_id], item_ids=item_ids, seller_ids=seller_ids,
                    shipment_ids=[ship["shipment_id"]] if ship.get("shipment_id") else [])
    confidence_penalty = 0.05 if conflicts else 0.0

    if not delivered or not estimated:
        return Draft(
            primary_issue="insufficient_evidence", case_status="needs_investigation",
            confidence=0.3, cause="DELIVERY_NOT_COMPLETED",
            parties=[{"party_type": "unknown", "party_id": None}], refs=refs,
            actions=["ESCALATE_TO_MANUAL_REVIEW"], conflicts=conflicts, **entities,
        )
    # Late is decided on calendar days (policy "late_delivery").
    late = _ts(delivered).date() > _ts(estimated).date()
    if not late:
        return Draft(
            primary_issue="unsupported_claim", case_status="no_action",
            confidence=0.88 - confidence_penalty, cause="DELIVERED_ON_TIME_PER_TRACKING",
            parties=[{"party_type": "customer", "party_id": None}], refs=refs,
            actions=["SHARE_DELIVERY_EVIDENCE_WITH_CUSTOMER"], conflicts=conflicts, **entities,
        )
    # Responsibility compares exact timestamps: handoff after the latest shipping limit.
    rows = items["data"].get("items") or []
    limit = max((_ts(i["shipping_limit_date"]) for i in rows), default=None) \
        or _ts(ship.get("shipping_limit_date"))
    handed = _ts(ship.get("handed_to_carrier_at") or odata.get("order_delivered_carrier_date"))
    freight = _money(sum(i["freight_value"] for i in rows))
    if handed and limit and handed > limit:
        issue, cause = "late_delivery_seller", "SELLER_LATE_HANDOFF_TO_CARRIER"
        parties = [{"party_type": "seller", "party_id": s} for s in _unique(seller_ids)]
    else:
        issue, cause = "late_delivery_logistics", "CARRIER_DELIVERED_AFTER_ESTIMATE"
        parties = [{"party_type": "logistics_provider", "party_id": ship.get("carrier_id")}]
    return Draft(
        primary_issue=issue, case_status="action_required",
        confidence=0.92 - confidence_penalty, cause=cause, parties=parties, refs=refs,
        refund_lines=[{"reason_code": "LATE_DELIVERY_FREIGHT_REFUND", "amount_brl": freight,
                       "entity_id": order_id}],
        actions=["REFUND_FREIGHT", "NOTIFY_CUSTOMER"], conflicts=conflicts, **entities,
    )


async def _unsupported(ctx: CaseContext, order_id: str, refs: list[str], cause: str) -> Draft:
    return Draft(
        primary_issue="unsupported_claim", case_status="no_action", confidence=0.75,
        cause=cause, parties=[{"party_type": "customer", "party_id": None}], refs=refs,
        actions=["SHARE_EVIDENCE_WITH_CUSTOMER"], order_ids=[order_id],
    )


# --------------------------------------------------------------------------- verifier


def verify(ctx: CaseContext, output: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """Check invariants; on failure downgrade (never "fix" numbers to look right)."""
    problems: list[str] = []
    assessment = output["assessment"]
    finance = output["financial_resolution"]
    total = _money(sum(line["amount_brl"] for line in finance["refund_lines"]))
    if abs(total - finance["recommended_refund_brl"]) > MONEY_EPS:
        problems.append("REFUND_TOTAL_MISMATCH")
    refs = output["evidence_refs"]
    if not refs:
        problems.append("NO_EVIDENCE")
    if any(ref not in ctx.received_refs for ref in refs):
        problems.append("FOREIGN_EVIDENCE_REF")
    if any(ref not in ctx.consumed_refs for ref in refs):
        problems.append("REF_NOT_TRACED")
    if assessment["case_status"] == "no_action" and finance["recommended_refund_brl"] > 0:
        problems.append("NO_ACTION_WITH_REFUND")
    if assessment["case_status"] == "action_required" and not output["resolution_actions"]:
        problems.append("ACTION_REQUIRED_WITHOUT_ACTION")
    if assessment["primary_issue"] == "insufficient_evidence" and (
        finance["recommended_refund_brl"] > 0 or assessment["confidence"] > 0.5
    ):
        problems.append("INSUFFICIENT_EVIDENCE_TOO_CONFIDENT")
    if not 0 <= assessment["confidence"] <= 1:
        problems.append("CONFIDENCE_OUT_OF_RANGE")
    referenced = set(ctx.case.get("referenced_order_ids") or [])
    if any(o not in referenced for o in output["affected_entities"]["order_ids"]):
        problems.append("ORDER_OUT_OF_SCOPE")
    sellers = set(output["affected_entities"]["seller_ids"])
    for party in output["root_cause_analysis"]["responsible_parties"]:
        if party["party_type"] == "seller" and party["party_id"] and party["party_id"] not in sellers:
            problems.append("SELLER_NOT_IN_ENTITIES")

    if not problems:
        return output, "PASS"
    # Downgrade: keep only refs we really received, no money, low confidence.
    output["assessment"] = {"primary_issue": "insufficient_evidence",
                            "case_status": "needs_investigation", "confidence": 0.2}
    output["evidence_refs"] = [r for r in refs if r in ctx.consumed_refs]
    output["financial_resolution"] = {"currency": "BRL", "recommended_refund_brl": 0,
                                      "refund_lines": []}
    output["resolution_actions"] = ["ESCALATE_TO_MANUAL_REVIEW"]
    output["root_cause_analysis"] = {
        "ranked_causes": [{"cause_code": "VERIFIER_DOWNGRADE", "rank": 1}],
        "responsible_parties": [{"party_type": "unknown", "party_id": None}],
    }
    return output, "DOWNGRADED_" + problems[0]


# --------------------------------------------------------------------------- coordinator


async def solve_case(
    case: dict[str, Any], gateway: ResilientGateway, trace: TraceWriter
) -> dict[str, Any]:
    """Coordinator: route the complaint to specialists, merge findings, run the verifier.

    Uses ``gateway.call``: if a source stays unreachable after retries the ``GatewayError``
    propagates and the CLI writes the ``insufficient_evidence`` fallback for this case.
    """
    ctx = CaseContext(case, gateway, trace)
    order_ids = case.get("referenced_order_ids") or []
    message = case.get("customer_message") or ""

    if not order_ids:
        # Nothing to look up: no evidence can be requested, so nothing may be concluded.
        trace.emit(case_id=ctx.case_id, event_type="verification_completed", actor="verifier",
                   decision_code="NO_ORDER_REFERENCED")
        return Draft(
            primary_issue="insufficient_evidence", case_status="needs_investigation",
            confidence=0.2, cause="NO_ORDER_REFERENCED",
            parties=[{"party_type": "unknown", "party_id": None}], refs=[],
            actions=["REQUEST_ORDER_ID_FROM_CUSTOMER"],
        ).to_output(ctx.case_id)

    order_id = order_ids[0]
    found = await order_agent(ctx, order_id, with_items=False)
    order = found["order"]

    if not found["found"]:
        # Evidence of absence: the referenced order does not exist at the source.
        draft = Draft(
            primary_issue="insufficient_evidence", case_status="needs_investigation",
            confidence=0.25, cause="ORDER_NOT_FOUND",
            parties=[{"party_type": "unknown", "party_id": None}], refs=[_ref(order)],
            actions=["REQUEST_ORDER_DETAILS_FROM_CUSTOMER", "ESCALATE_TO_MANUAL_REVIEW"],
        )
    else:
        status = (order["data"].get("order_status") or "").lower()
        if status in ("canceled", "unavailable"):
            draft = await _solve_canceled_or_unavailable(ctx, order_id, order, status)
        elif DELIVERY_HINT.search(message) and not PAYMENT_HINT.search(message):
            draft = await _solve_delivery(ctx, order_id, order)
        elif PAYMENT_HINT.search(message):
            draft = await _solve_payment(ctx, order_id, order)
        else:
            draft = await _solve_delivery(ctx, order_id, order)

    output, verdict = verify(ctx, draft.to_output(ctx.case_id))
    trace.emit(case_id=ctx.case_id, event_type="verification_completed", actor="verifier",
               decision_code=verdict, evidence_refs=output["evidence_refs"] or None,
               attributes={"primary_issue": output["assessment"]["primary_issue"]})
    return output
