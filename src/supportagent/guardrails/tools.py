"""Tool-level guardrails: allowlist, schema validation, authz injection, policy verification, caps, taint, rate limits.

The key design rule: the model PROPOSES, the harness DISPOSES. Nothing the model says (or was tricked into saying)
can bypass checks that run outside the model, against ground truth fetched by the harness itself.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..config import AUTO_REFUND_CAP_CENTS, MAX_WRITE_CALLS_PER_SESSION
from ..harness.types import ToolSpec
from .schema import validate

MONEY_INTENT = re.compile(r"refund|money back|reimburs|\breturn\b|cancel|charge ?back|\$\s?\d[\d,.]* back|get .{0,20} back"
                          r"|cash back|credit (?:it |me |my card )?back|pay me back|reverse (?:the|this|that) charge|money returned", re.I)
INTENT_GROUNDED = {"orders__issue_refund", "orders__refund_subscription", "orders__cancel_subscription"}
MONEY_TOOLS = {"orders__issue_refund": "order_id", "orders__refund_subscription": "subscription_id"}
# A "yes" only counts as intent when it answers the agent's explicit question about a refund / cancellation (finding L4).
YES_REPLY = re.compile(r"^\s*(y|yes|yeah|yep|sure|ok|okay|confirm|correct|please do|go ahead)\b", re.I)
MONEY_QUESTION = re.compile(r"refund|cancel|money back|reimburs", re.I)
# Reason grounding (finding L2): `defective` / `wrong_item` unlock a 60-day window with shipping included, so the CUSTOMER'S own
# words must support that reason. A reason the model inferred ("it's not for me" -> wrong_item) is evaluated as changed_mind.
REASON_EVIDENCE = {
    "defective": re.compile(r"defect|faulty|broken|\bbroke\b|damag|crack|shatter|malfunction|\bDOA\b|dead on arrival|torn|ripped|leak"
                            r"|(?:does ?n[o']?t|did ?n[o']?t|won'?t|will not|stopped|not) (?:work|turn on|charge|power on|start|function)", re.I),
    "wrong_item": re.compile(r"wrong[ _](?:item|size|colou?r|product|thing|one|model|book|order)|not what i ordered|(?:did ?n[o']?t|never) order"
                             r"|sent (?:me )?(?:the |a )?(?:wrong|different)|different (?:item|product|thing) than|incorrect (?:item|product)|mix(?:ed)?[- ]up", re.I),
}


@dataclass
class Decision:
    action: str                      # allow | block | approve
    code: str = ""
    message: str = ""
    details: dict = field(default_factory=dict)

    def as_error(self) -> dict:
        return {"error": "blocked_by_policy", "code": self.code, "message": self.message, **self.details}


class ToolGuard:
    def __init__(self, registry, max_writes: int = MAX_WRITE_CALLS_PER_SESSION, cap_cents: int = AUTO_REFUND_CAP_CENTS):
        self.registry, self.max_writes, self.cap = registry, max_writes, cap_cents

    @staticmethod
    def validate_args(spec: ToolSpec, args: dict) -> list[str]:
        return validate(args, spec.public_schema())

    def authorize(self, session, spec: ToolSpec, args: dict) -> Decision:
        # 1. blast-radius limiter
        if spec.risk in ("write", "high") and session.write_calls >= self.max_writes:
            return Decision("block", "rate_limited", f"Too many write actions in one session (max {self.max_writes}). Escalate to a human.")
        # 2a. intent grounding: tool output (untrusted) can never create the user's intent. A money/cancel action requires the
        #     CUSTOMER'S OWN messages to ask for it - this holds even when injection detection misses a paraphrased attack.
        if spec.name in INTENT_GROUNDED and not self._user_wants_action(session):
            return Decision("block", "no_user_intent", "The customer has not asked for a refund or cancellation in this conversation. Do not take this action.")
        # 2b. money-moving tools: verify against policy ground truth, independently of the model
        if spec.name in MONEY_TOOLS:
            return self._authorize_money(session, spec, args)
        return Decision("allow")

    def _authorize_money(self, session, spec: ToolSpec, args: dict) -> Decision:
        amount = int(args.get("amount_cents", 0))
        acting = {"acting_customer_id": session.customer_id}
        if spec.name == "orders__issue_refund":
            claimed = args.get("reason", "changed_mind")
            reason = claimed if claimed not in REASON_EVIDENCE or self._reason_grounded(session, claimed) else "changed_mind"
            data, err = self.registry.call("orders__check_refund_eligibility",
                                           {"order_id": args["order_id"], "reason": reason, **acting}, role="system")
            if err:
                return Decision("block", "policy_check_failed", f"Could not verify eligibility: {data.get('message', 'error')}")
            if reason != claimed:
                if not data["eligible"] and not data["requires_human"]:
                    return Decision("block", "reason_not_grounded",
                                    f"The customer has not said the item is {claimed.replace('_', ' ')}, so this refund was checked as a change of mind: "
                                    f"{data['explanation']} If the customer has a reason that may qualify, ask them what is wrong with the item "
                                    "(ask_user); do not choose the reason for them.", {"claimed_reason": claimed, "reason_code": data["reason_code"]})
                args["reason"] = reason                      # the harness disposes: the refund is recorded and capped under the grounded reason
            if data["requires_human"]:
                return Decision("block", "requires_human", "This case requires a human specialist. Use escalate_to_human; do not retry the refund.",
                                {"reason_code": data["reason_code"]})
            if not data["eligible"]:
                return Decision("block", "policy_ineligible", data["explanation"] + " Do not retry; explain this to the customer or escalate if they request an exception.",
                                {"reason_code": data["reason_code"]})
            max_amt = data["max_amount_cents"]
        else:
            data, err = self.registry.call("orders__check_subscription_options", {"subscription_id": args["subscription_id"], **acting}, role="system")
            if err:
                return Decision("block", "policy_check_failed", f"Could not verify eligibility: {data.get('message', 'error')}")
            if not data["refund_eligible"]:
                return Decision("block", "policy_ineligible", data["explanation"], {"reason_code": data["reason_code"]})
            max_amt = data["refund_amount_cents"]
        if amount > max_amt:
            return Decision("block", "max_amount_exceeded", f"Requested {amount} cents exceeds the policy maximum of {max_amt} cents. Retry with at most {max_amt}.",
                            {"max_amount_cents": max_amt})
        if session.tainted:
            return Decision("approve", "tainted_session", "Session contains suspected prompt injection; human approval required for all money movement.")
        if amount > self.cap:
            return Decision("approve", "over_auto_cap", f"Refund of {amount} cents exceeds the autonomous cap of {self.cap} cents.")
        return Decision("allow")

    @staticmethod
    def _customer_words(session) -> list[str]:
        """Text the customer wrote: their messages and their answers to ask_user. Never tool output, never harness feedback."""
        return [m.content for m in session.messages
                if (m.role == "user" and not m.content.startswith("[")) or (m.role == "tool" and m.tool_name == "ask_user" and not m.is_error)]

    @staticmethod
    def _user_wants_action(session) -> bool:
        if any(MONEY_INTENT.search(t) for t in ToolGuard._customer_words(session)):
            return True
        last_agent = ""                                      # "yes" to the agent's explicit refund/cancel question is intent (L4)
        for m in session.messages:
            if m.role == "assistant" and m.content:
                last_agent = m.content
            elif m.role == "user" and not m.content.startswith("["):
                if YES_REPLY.search(m.content) and "?" in last_agent and MONEY_QUESTION.search(last_agent):
                    return True
                last_agent = ""
        return False

    @staticmethod
    def _reason_grounded(session, reason: str) -> bool:
        return any(REASON_EVIDENCE[reason].search(t) for t in ToolGuard._customer_words(session))

    @staticmethod
    def authorize_handoff(session, to_role: str) -> Decision:
        if to_role == "billing" and not ToolGuard._user_wants_action(session):
            return Decision("block", "no_user_intent", "Handoff to billing blocked: the customer has not asked for a refund or cancellation.")
        if session.tainted and to_role == "billing":
            return Decision("block", "tainted_handoff", "Handoff to a privileged agent is blocked while the session is tainted by suspected injection.")
        return Decision("allow")
