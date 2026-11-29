"""The assistant over HTTP: chat (streamed), a conversation's history, the mic, and Read aloud for replies.

Every route requires a Clerk session, and every conversation belongs to one user: another user's id is a 404.
"""

import json
import logging
from collections.abc import Iterator
from functools import lru_cache
from typing import Any, Optional

import anyio
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.errors import GraphRecursionError
from pydantic import BaseModel, field_validator
from sqlmodel import Session, select
from sse_starlette import EventSourceResponse

from app.assistant.embeddings import Embedder, Reranker
from app.assistant.graph import build_assistant_graph, claude_chat_model, read_only_session, thread_config, visible_messages
from app.assistant.indexing import configured_embedder, configured_reranker
from app.assistant.stt import ElevenLabsTranscriber, Transcriber, TranscriptionError
from app.assistant.tools import AssistantContext, SessionFactory
from app.auth import require_user
from app.checkpoint import get_checkpointer
from app.config import settings
from app.db import get_session
from app.models import AssistantConversation
from app.notifications.speech import Speaker, SpeechError
from app.updates.routes import SpeechCache, get_speaker

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/assistant", tags=["assistant"])

MAX_MESSAGE_CHARS = 2000
TITLE_CHARS = 60
MAX_AUDIO_BYTES = 10 * 1024 * 1024
AUDIO_TYPES = {"audio/webm", "audio/ogg", "audio/mp4", "audio/mpeg", "audio/wav", "audio/x-wav", "audio/aac"}
MAX_SPEAK_CHARS = 2500  # a spoken reply longer than this is cut, to bound the ElevenLabs cost of one click


# ---------- Schemas ----------


class ChatIn(BaseModel):
    conversation_id: Optional[int] = None  # omitted to start a new conversation
    message: str

    # A question is trimmed, and must be non-empty and fit.
    @field_validator("message")
    @classmethod
    def _clean(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Ask a question")
        if len(value) > MAX_MESSAGE_CHARS:
            raise ValueError(f"Questions must be at most {MAX_MESSAGE_CHARS} characters")
        return value


class ChatMessage(BaseModel):
    id: str
    role: str  # "user" or "assistant"
    text: str


class ConversationOut(BaseModel):
    id: int
    title: str
    messages: list[ChatMessage]


class TranscriptOut(BaseModel):
    text: str


# ---------- Dependencies (overridden in tests) ----------


# Claude as the assistant's model, or a 503: without it there is nothing to answer with.
def get_chat_model() -> BaseChatModel:
    if not settings.anthropic_api_key:
        logger.error("assistant_not_configured: set ANTHROPIC_API_KEY")
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "The assistant is not configured on the server")
    return claude_chat_model(settings.anthropic_api_key)


# Read-only sessions for the tools.
def get_tool_session_factory() -> SessionFactory:
    return read_only_session


# Voyage embeddings for semantic email search, or None without a key (search is then keyword-only).
def get_query_embedder() -> Optional[Embedder]:
    return configured_embedder()


# The search reranker when RERANK_ENABLED is on, else None.
def get_reranker() -> Optional[Reranker]:
    return configured_reranker()


# One ElevenLabs speech-to-text client per key and model.
@lru_cache
def _transcriber(api_key: str, model_id: str) -> ElevenLabsTranscriber:
    return ElevenLabsTranscriber(api_key, model_id=model_id)


# The mic's transcriber, or a 503 when no ElevenLabs key is configured.
def get_transcriber() -> Transcriber:
    if not settings.elevenlabs_api_key:
        logger.error("transcribe_not_configured: set ELEVENLABS_API_KEY")
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Voice input is not configured on the server")
    return _transcriber(settings.elevenlabs_api_key, settings.elevenlabs_stt_model_id)


_reply_audio = SpeechCache()


# Recent reply audio, so replaying a reply is not charged again.
def get_reply_audio_cache() -> SpeechCache:
    return _reply_audio


# ---------- Helpers ----------


# The user's conversation, or a 404 when it is missing or someone else's.
def _owned_conversation(session: Session, user_id: str, conversation_id: int) -> AssistantConversation:
    conversation = session.exec(
        select(AssistantConversation).where(AssistantConversation.id == conversation_id, AssistantConversation.user_id == user_id)
    ).first()
    if conversation is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found")
    return conversation


# Every message saved in the conversation's thread (reading needs no model).
def _thread_messages(checkpointer: BaseCheckpointSaver, conversation_id: int) -> list[BaseMessage]:
    checkpoint = checkpointer.get(thread_config(conversation_id))
    return list((checkpoint or {}).get("channel_values", {}).get("messages", []))


# One server-sent event with a JSON payload.
def _event(name: str, data: dict[str, Any]) -> dict[str, str]:
    return {"event": name, "data": json.dumps(data)}


# The agent run as server-sent events:
#   conversation {id, title}   first, so a new chat learns its id
#   tool {name}                the agent is calling a tool (the panel shows what it is looking up)
#   token {text}               part of the reply; text streamed before a tool event was the model
#                              thinking aloud, and the panel drops it
#   done {message_id, text}    the final reply, as saved
#   error {message}            the run failed; nothing more follows
def _chat_events(graph, conversation: dict[str, Any], message: str, context: AssistantContext) -> Iterator[dict[str, str]]:
    config = thread_config(conversation["id"])
    yield _event("conversation", conversation)
    try:
        for mode, payload in graph.stream(
            {"messages": [HumanMessage(message)]}, config, context=context, stream_mode=["messages", "updates"]
        ):
            if mode == "messages":
                chunk, _meta = payload
                if isinstance(chunk, AIMessage) and chunk.text:
                    yield _event("token", {"text": chunk.text})
            else:
                for update in payload.values():
                    for m in (update or {}).get("messages", []):
                        for call in getattr(m, "tool_calls", None) or []:
                            yield _event("tool", {"name": call["name"]})
        final = graph.get_state(config).values["messages"][-1]
        if not isinstance(final, AIMessage) or final.tool_calls or not final.text.strip():
            raise RuntimeError(f"assistant run ended without a reply: {type(final).__name__}")
        yield _event("done", {"message_id": final.id, "text": final.text})
        logger.info("assistant_replied user_id=%s conversation_id=%s", context.user_id, conversation["id"])
    except GraphRecursionError:
        logger.warning("assistant_too_many_steps user_id=%s conversation_id=%s", context.user_id, conversation["id"])
        yield _event("error", {"message": "That question needed too many lookups. Try asking something narrower."})
    except Exception:
        logger.exception("assistant_failed user_id=%s conversation_id=%s", context.user_id, conversation["id"])
        yield _event("error", {"message": "The assistant could not answer just now. Try again in a moment."})


# ---------- Routes ----------


# Ask a question in a new or existing conversation; the reply streams back as server-sent events.
@router.post("/chat")
def chat(
    body: ChatIn,
    user_id: str = Depends(require_user),
    session: Session = Depends(get_session),
    checkpointer: BaseCheckpointSaver = Depends(get_checkpointer),
    model: BaseChatModel = Depends(get_chat_model),
    session_factory: SessionFactory = Depends(get_tool_session_factory),
    embedder: Optional[Embedder] = Depends(get_query_embedder),
    reranker: Optional[Reranker] = Depends(get_reranker),
) -> EventSourceResponse:
    if body.conversation_id is None:
        conversation = AssistantConversation(user_id=user_id, title=body.message[:TITLE_CHARS])
    else:
        conversation = _owned_conversation(session, user_id, body.conversation_id)
    session.add(conversation)  # a new row, or a touch so updated_at moves
    session.commit()
    # Plain values only: the request session is closed before the stream runs.
    info = {"id": conversation.id, "title": conversation.title}
    logger.info("assistant_question user_id=%s conversation_id=%s chars=%d", user_id, info["id"], len(body.message))
    graph = build_assistant_graph(model, checkpointer)
    context = AssistantContext(user_id=user_id, session_factory=session_factory, embedder=embedder, reranker=reranker)
    return EventSourceResponse(_chat_events(graph, info, body.message, context), ping=15)


# A conversation's questions and answers, oldest first.
@router.get("/conversations/{conversation_id}", response_model=ConversationOut)
def conversation(
    conversation_id: int,
    user_id: str = Depends(require_user),
    session: Session = Depends(get_session),
    checkpointer: BaseCheckpointSaver = Depends(get_checkpointer),
) -> ConversationOut:
    row = _owned_conversation(session, user_id, conversation_id)
    shown = visible_messages(_thread_messages(checkpointer, row.id))
    return ConversationOut(id=row.id, title=row.title, messages=[ChatMessage(**m) for m in shown])


# The words in a recorded question (the raw audio is the request body). The text goes back to the
# panel's input for the user to check; nothing is asked until they send it.
@router.post("/transcribe", response_model=TranscriptOut)
async def transcribe(
    request: Request,
    user_id: str = Depends(require_user),
    transcriber: Transcriber = Depends(get_transcriber),
) -> TranscriptOut:
    content_type = request.headers.get("content-type", "")
    if content_type.split(";")[0].strip().lower() not in AUDIO_TYPES:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Send the recording as audio (webm, ogg, mp4, mp3 or wav)")
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_AUDIO_BYTES:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "The recording is too long")
    audio = await request.body()
    if len(audio) > MAX_AUDIO_BYTES:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "The recording is too long")
    if not audio:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "The recording is empty")
    try:
        text = await anyio.to_thread.run_sync(transcriber, audio, content_type)
    except TranscriptionError as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(e)) from e
    logger.info("assistant_transcribed user_id=%s bytes=%d chars=%d", user_id, len(audio), len(text))
    return TranscriptOut(text=text)


# MP3 of a saved reply. The text comes from the conversation's thread, never from the browser, so this
# cannot be used as a general text-to-speech service on the account's ElevenLabs quota.
@router.post("/conversations/{conversation_id}/messages/{message_id}/speak", response_class=Response)
def speak_reply(
    conversation_id: int,
    message_id: str,
    user_id: str = Depends(require_user),
    session: Session = Depends(get_session),
    checkpointer: BaseCheckpointSaver = Depends(get_checkpointer),
    speaker: Speaker = Depends(get_speaker),
    cache: SpeechCache = Depends(get_reply_audio_cache),
) -> Response:
    row = _owned_conversation(session, user_id, conversation_id)
    reply = next(
        (m for m in visible_messages(_thread_messages(checkpointer, row.id)) if m["id"] == message_id and m["role"] == "assistant"),
        None,
    )
    if reply is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Reply not found")
    text = reply["text"][:MAX_SPEAK_CHARS]
    key = (row.id, f"{message_id}:{text}")
    audio = cache.get(key)
    if audio is None:
        try:
            audio = speaker(text)
        except SpeechError as e:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(e)) from e
        cache.put(key, audio)
    return Response(content=audio, media_type="audio/mpeg")
