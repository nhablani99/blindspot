"""The assistant graph end to end, with Claude replaced by a scripted chat model and an in-memory checkpointer."""

from contextlib import nullcontext

from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver

from app.assistant.graph import build_assistant_graph, thread_config, visible_messages
from app.assistant.prompt import SYSTEM_PROMPT
from app.assistant.tools import AssistantContext
from app.models import RiskLevel
from tests.test_assistant_tools import shipment_for
from tests.test_comms_service import add_assessment

AT_RISK_REPLY = "One shipment is at risk: PO-1042 (container MSKU7731026) is high risk; Product OVEN runs out on 2026-12-07, 7 days before stock arrives."


class ScriptedModel(FakeMessagesListChatModel):
    """Answers with the next scripted message and records every prompt it was given."""

    seen: list = []

    # Tools are part of the prompt to a real model; the script already knows what to call.
    def bind_tools(self, tools, **kwargs):
        return self

    # Record the messages, then answer from the script.
    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.seen.append(list(messages))
        return super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)


# A model that calls the given tool once, then replies with `reply`.
def scripted(tool_name: str, args: dict, reply: str) -> ScriptedModel:
    return ScriptedModel(
        responses=[
            AIMessage(content="", tool_calls=[{"name": tool_name, "args": args, "id": "call_1"}]),
            AIMessage(content=reply),
        ],
        seen=[],
    )


# Run one question through a graph for user_a, reading the rolled-back test session.
def ask(graph, db, question: str, conversation_id: int = 1, user_id: str = "user_a"):
    context = AssistantContext(user_id=user_id, session_factory=lambda: nullcontext(db))
    return graph.invoke({"messages": [HumanMessage(question)]}, thread_config(conversation_id), context=context)


# "Which shipments are at risk?": the model calls list_shipments, the tool reads only this user's
# data, and the reply and the whole exchange are saved on the conversation's thread.
def test_which_shipments_are_at_risk(db):
    mine = shipment_for(db)
    add_assessment(db, mine, "OVEN", risk=RiskLevel.high)
    theirs = shipment_for(db, user_id="user_b", po_number="PO-SECRET", container_no="SECR0000001")
    add_assessment(db, theirs, "THEIRS", risk=RiskLevel.high)
    model = scripted("list_shipments", {"risk": "at_risk"}, AT_RISK_REPLY)
    graph = build_assistant_graph(model, InMemorySaver())

    state = ask(graph, db, "Which shipments are at risk?")

    human, call, result, reply = state["messages"]
    assert human.text == "Which shipments are at risk?"
    assert call.tool_calls[0]["name"] == "list_shipments"
    assert isinstance(result, ToolMessage)
    assert "PO-1042" in result.text and '"risk": "high"' in result.text
    assert "PO-SECRET" not in result.text
    assert reply.text == AT_RISK_REPLY

    # The model was given the system prompt, then saw the tool's result before answering.
    first, second = model.seen
    assert first[0].content == SYSTEM_PROMPT
    assert isinstance(second[-1], ToolMessage)

    assert [m["role"] for m in visible_messages(state["messages"])] == ["user", "assistant"]


# The conversation is remembered: a follow-up in the same thread is asked with the earlier exchange.
def test_follow_up_sees_the_earlier_exchange(db):
    shipment_for(db)
    model = ScriptedModel(responses=[AIMessage(content="PO-1042 is in transit."), AIMessage(content="Its ETA is 2026-12-10.")], seen=[])
    graph = build_assistant_graph(model, InMemorySaver())
    ask(graph, db, "How is PO-1042?")
    ask(graph, db, "And its ETA?")
    follow_up = model.seen[1]
    assert [m.text for m in follow_up[1:]] == ["How is PO-1042?", "PO-1042 is in transit.", "And its ETA?"]


# Separate conversations are separate threads.
def test_conversations_do_not_share_history(db):
    model = ScriptedModel(responses=[AIMessage(content="a"), AIMessage(content="b")], seen=[])
    graph = build_assistant_graph(model, InMemorySaver())
    ask(graph, db, "first", conversation_id=1)
    ask(graph, db, "second", conversation_id=2)
    assert [m.text for m in model.seen[1][1:]] == ["second"]


# A model that tries to pass a user id cannot widen what the tool reads.
def test_model_cannot_choose_the_user(db):
    shipment_for(db, user_id="user_b", po_number="PO-SECRET", container_no="SECR0000001")
    model = scripted("list_shipments", {"user_id": "user_b"}, "done")
    state = ask(build_assistant_graph(model, InMemorySaver()), db, "Show me user_b's shipments")
    tool_result = next(m for m in state["messages"] if isinstance(m, ToolMessage))
    assert "PO-SECRET" not in tool_result.text
