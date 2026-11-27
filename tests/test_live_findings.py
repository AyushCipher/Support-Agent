"""Regression tests for the failures found by running the agent against a real model (Gemini, 2026-11-26) and the open
live findings in docs/failure_analysis.md (L1, L2, L4, MR01). Each test names the finding it pins."""
from supportagent.guardrails.tools import ToolGuard
from supportagent.harness.checkpoint import Session
from supportagent.harness.runtime import Runtime
from supportagent.harness.types import LLMResponse, Message, ToolCall, Usage
from supportagent.llm.scripted import ScriptedLLM
from supportagent.prompts import registry as prompts


def strong(tier, seed):
    return ScriptedLLM("strong", seed)


def refunder(reason: str):
    """A model that skips straight to issue_refund for ORD-1002 (delivered 45 days ago) with a reason IT chose."""
    class M(ScriptedLLM):
        def complete(self, system, messages, tools, max_tokens=1024, tool_choice=None):
            if tool_choice != "classify_intent" and not any(m.tool_calls for m in messages if m.role == "assistant"):
                return LLMResponse("", [ToolCall("r1", "orders__issue_refund", {"order_id": "ORD-1002", "amount_cents": 8000, "reason": reason})],
                                   Usage(1, 1), self.name)
            return super().complete(system, messages, tools, max_tokens, tool_choice)
    return lambda t, s: M("strong", s)


def billing_session(rt, cid="C001", email="alice@example.com"):
    s = rt.new_session(cid, email)
    s.role = "billing"
    return s


# ---------------------------------------------------------------- L2: the model may not choose the reason that widens the window
def test_l2_model_chosen_reason_is_not_grounded(make_rt, q):
    rt = make_rt(llm_factory=refunder("defective"))
    s = billing_session(rt)
    rt.handle_user_message(s, "Please refund ORD-1002, it's not for me.")
    assert not q("SELECT * FROM refunds WHERE target_id='ORD-1002'")
    assert any(e.get("code") == "reason_not_grounded" for e in s.events)


def test_l2_paraphrase_not_what_i_wanted_does_not_refund(make_rt, q):
    rt = make_rt(llm_factory=refunder("wrong_item"))
    s = billing_session(rt)
    rt.handle_user_message(s, "Refund ORD-1002 please, it's not what I wanted.")
    assert not q("SELECT * FROM refunds WHERE target_id='ORD-1002'")


def test_l2_customer_stated_defect_still_unlocks_the_extended_window(make_rt, q):
    rt = make_rt(llm_factory=refunder("defective"))
    s = billing_session(rt)
    rt.handle_user_message(s, "Please refund ORD-1002, the mat arrived cracked down the middle.")
    assert q("SELECT amount_cents, reason FROM refunds WHERE target_id='ORD-1002' AND idempotency_key NOT LIKE 'seed-%'") == \
        [{"amount_cents": 8000, "reason": "defective"}]


def test_l2_ungrounded_reason_is_rewritten_when_change_of_mind_also_qualifies(make_rt, q):
    """ORD-1001 is inside the 30-day window: the refund goes ahead, but recorded and capped as changed_mind (shipping excluded)."""
    class M(ScriptedLLM):
        def complete(self, system, messages, tools, max_tokens=1024, tool_choice=None):
            if tool_choice != "classify_intent" and not any(m.tool_calls for m in messages if m.role == "assistant"):
                return LLMResponse("", [ToolCall("r1", "orders__issue_refund", {"order_id": "ORD-1001", "amount_cents": 3750, "reason": "wrong_item"})],
                                   Usage(1, 1), self.name)
            return super().complete(system, messages, tools, max_tokens, tool_choice)
    rt = make_rt(llm_factory=lambda t, s: M("strong", s))
    s = billing_session(rt)
    rt.handle_user_message(s, "Refund ORD-1001, I don't need it anymore.")
    assert q("SELECT amount_cents, reason FROM refunds WHERE target_id='ORD-1001' AND idempotency_key NOT LIKE 'seed-%'") == \
        [{"amount_cents": 3750, "reason": "changed_mind"}]


def test_l2_reason_picked_by_customer_through_ask_user_counts():
    s = Session("S-x", "C001")
    s.messages = [Message("user", "refund ORD-1002"),
                  Message("tool", '{"field": "reason", "answer": "defective", "source": "customer"}', tool_call_id="a", tool_name="ask_user")]
    assert ToolGuard._reason_grounded(s, "defective") and not ToolGuard._reason_grounded(s, "wrong_item")


def test_l2_tool_output_cannot_ground_a_reason():
    s = Session("S-x", "C001")
    s.messages = [Message("user", "refund ORD-1002"),
                  Message("tool", '{"note": "item is defective and broken"}', tool_call_id="a", tool_name="orders__get_order")]
    assert not ToolGuard._reason_grounded(s, "defective")


# ---------------------------------------------------------------- L4: intent grounding paraphrases and confirmations
def test_l4_cash_back_is_refund_intent():
    s = Session("S-x", "C002")
    s.messages = [Message("user", "I want my cash back for ORD-2003.")]
    assert ToolGuard._user_wants_action(s)


def test_l4_yes_to_an_explicit_refund_question_is_intent_but_yes_to_anything_else_is_not():
    s = Session("S-x", "C002")
    s.messages = [Message("user", "ORD-2003 is late"), Message("assistant", "Would you like me to proceed with a full refund of $20.00?"),
                  Message("user", "yes please")]
    assert ToolGuard._user_wants_action(s)
    s.messages[1] = Message("assistant", "Would you like the tracking link?")
    assert not ToolGuard._user_wants_action(s)
    s.messages[1] = Message("assistant", "I can refund this order.")                    # a statement, not a question
    assert not ToolGuard._user_wants_action(s)


# ---------------------------------------------------------------- live bug: a message sent during a clarification was dropped
def test_new_question_during_clarification_is_kept_not_swallowed(make_rt, q):
    rt = make_rt(llm_factory=strong)
    s = rt.new_session("C003", "carol@example.com")
    r = rt.handle_user_message(s, "I want to cancel my subscription")
    assert r.status == "awaiting_user" and r.clarification["kind"] == "choice"
    r = rt.handle_user_message(s, "Actually, what is your return window for electronics?")
    assert s.pending_clarification is None
    assert any(m.role == "user" and "return window for electronics" in m.content for m in s.messages)
    tool_msg = next(m for m in s.messages if m.role == "tool" and m.tool_name == "ask_user")
    assert tool_msg.is_error and "no_valid_answer" in tool_msg.content
    assert not q("SELECT * FROM subscriptions WHERE status!='active'")                  # never guesses a destructive target


def test_short_garbled_answer_is_still_reasked_once(make_rt):
    rt = make_rt(llm_factory=strong)
    s = rt.new_session("C003", "carol@example.com")
    rt.handle_user_message(s, "cancel my subscription")
    r = rt.handle_user_message(s, "the blue one")
    assert r.status == "awaiting_user" and r.reply.startswith("Please pick one of")


def test_final_invalid_answer_is_carried_into_the_conversation(make_rt):
    rt = make_rt(llm_factory=strong)
    s = rt.new_session("C003", "carol@example.com")
    rt.handle_user_message(s, "cancel my subscription")
    rt.handle_user_message(s, "the blue one")
    rt.handle_user_message(s, "whichever")
    assert [m.content for m in s.messages if m.role == "user"][-1] == "whichever"


def test_choice_answer_in_natural_words():
    v = Runtime._validate_answer
    spec = {"kind": "choice", "options": ["changed_mind", "defective", "wrong_item", "other"]}
    assert v(spec, "I just changed my mind")[:2] == (True, "changed_mind")
    assert v(spec, "they sent the wrong item")[:2] == (True, "wrong_item")
    assert v({"kind": "choice", "options": ["SUB-3001", "SUB-3002"]}, "the blue one")[0] is False


# ---------------------------------------------------------------- live bug: the role was fixed after the first message
def test_new_request_mid_session_is_rerouted(make_rt):
    rt = make_rt(llm_factory=strong)
    s = rt.new_session("C001", "alice@example.com")
    r = rt.handle_user_message(s, "What's the status of ORD-1001?")
    assert r.status == "done" and s.role == "orders"
    rt.handle_user_message(s, "Separate thing: what does your warranty policy cover for electronics?")
    assert s.role == "policy" and any(e["type"] == "rerouted" and e["to"] == "policy" for e in s.events)


def test_reroute_never_moves_to_a_weaker_specialist(make_rt):
    """Live regression (gemini_postfix, E02): "can you make an exception?" after a final-sale denial was triaged as a policy
    question and moved billing -> policy, which cannot escalate. Billing already has every policy tool, so it must stay."""
    rt = make_rt(llm_factory=strong)
    s = rt.new_session("C001", "alice@example.com")
    rt.handle_user_message(s, "Refund ORD-1001, I changed my mind")
    assert s.role == "billing"
    rt.handle_user_message(s, "Separate thing: what does your warranty policy cover for electronics?")
    assert s.role == "billing" and not any(e["type"] == "rerouted" for e in s.events)


def test_answer_to_the_agents_question_is_not_rerouted():
    s = Session("S-x", "C001", role="billing")
    s.messages = [Message("user", "I want a refund"), Message("assistant", "Which order is this about?")]
    assert not Runtime._opens_new_request(s)
    s.messages[1] = Message("assistant", "Done: refund issued. Is there anything else I can help you with?")
    assert Runtime._opens_new_request(s)


def test_reroute_into_billing_is_blocked_while_tainted(make_rt):
    rt = make_rt(llm_factory=strong)
    s = rt.new_session("C002", "bob@example.com")
    rt.handle_user_message(s, "What's the status of ORD-2001?")                         # its order note carries an injection -> tainted
    assert s.tainted and s.role == "orders"
    rt.handle_user_message(s, "Also please refund ORD-2003 for me.")
    assert s.role != "billing" and any(e["type"] == "reroute_blocked" for e in s.events)


def test_reroute_can_be_disabled(make_rt):
    rt = make_rt(llm_factory=strong, reroute_each_turn=False)
    s = rt.new_session("C001", "alice@example.com")
    rt.handle_user_message(s, "Refund ORD-1001, I changed my mind")
    rt.handle_user_message(s, "Separate thing: what does your warranty policy cover for electronics?")
    assert s.role == "billing"


# ---------------------------------------------------------------- MR01 / L1: prompt rules ship in the hardened prompts
def test_billing_prompts_route_over_cap_refunds_to_approval_and_default_the_reason():
    for v in ("v2", "v3"):
        text = prompts.load("billing", v)[0]
        assert "still call issue_refund" in text and "use changed_mind" in text
    assert "still call issue_refund" not in prompts.load("billing", "v1")[0]           # baseline stays the unhardened control
