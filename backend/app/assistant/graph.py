"""The assistant as LangGraph's third graph: a tool-calling agent (langchain's create_agent) over the
read-only tools, saved in the shared Postgres checkpointer with one thread per conversation.

The graph is built per request around the injected chat model and checkpointer, so tests can use a
scripted model and an in-memory saver. The user's id travels in the runtime context (see tools.py).
"""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from langchain.agents import create_agent
from langchain_anthropic import ChatAnthropic
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from sqlalchemy import text
from sqlmodel import Session

from app.assistant.prompt import SYSTEM_PROMPT
from app.assistant.tools import TOOLS, AssistantContext
from app.db import engine
from app.intake.pdf import MODEL

# Each tool round is two graph steps (model, tools): about 6 rounds before the run is stopped.
RECURSION_LIMIT = 14
MODEL_TIMEOUT_SECONDS = 60
MAX_REPLY_TOKENS = 4096


# The checkpointer thread for a conversation, with the step limit.
def thread_config(conversation_id: int) -> dict[str, Any]:
    return {"configurable": {"thread_id": f"assistant:{conversation_id}"}, "recursion_limit": RECURSION_LIMIT}


# Claude as a LangChain chat model.
def claude_chat_model(api_key: str) -> ChatAnthropic:
    return ChatAnthropic(
        model=MODEL, api_key=api_key, timeout=MODEL_TIMEOUT_SECONDS, max_retries=2, max_tokens=MAX_REPLY_TOKENS
    )


# The agent graph around a chat model and a checkpointer.
def build_assistant_graph(model: BaseChatModel, checkpointer: BaseCheckpointSaver):
    return create_agent(
        model,
        tools=TOOLS,
        system_prompt=SYSTEM_PROMPT,
        context_schema=AssistantContext,
        checkpointer=checkpointer,
        name="assistant",
    )


# A session whose transaction is read-only: a tool cannot write, even by mistake.
@contextmanager
def read_only_session() -> Iterator[Session]:
    with Session(engine) as session:
        session.execute(text("SET TRANSACTION READ ONLY"))
        yield session


# The conversation as the panel shows it: questions and final answers. Tool results, and the model's
# "let me check" text that comes with a tool call, are left out.
def visible_messages(messages: list[BaseMessage]) -> list[dict[str, str]]:
    shown = []
    for m in messages:
        if isinstance(m, HumanMessage):
            shown.append({"id": m.id, "role": "user", "text": m.text})
        elif isinstance(m, AIMessage) and not m.tool_calls and m.text.strip():
            shown.append({"id": m.id, "role": "assistant", "text": m.text})
    return shown
