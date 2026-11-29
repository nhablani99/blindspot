"""The assistant's routes: streamed chat, conversation history, the mic and Read aloud (Claude and ElevenLabs stubbed)."""

import json
from contextlib import nullcontext

import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.checkpoint.memory import InMemorySaver
from sqlmodel import select

from app.assistant import routes
from app.assistant.routes import get_chat_model, get_query_embedder, get_reply_audio_cache, get_tool_session_factory, get_transcriber
from app.assistant.stt import ElevenLabsTranscriber, TranscriptionError
from app.auth import require_user
from app.checkpoint import get_checkpointer
from app.config import settings
from app.db import get_session
from app.main import app
from app.models import AssistantConversation, RiskLevel
from app.updates.routes import SpeechCache, get_speaker
from tests.test_assistant_graph import AT_RISK_REPLY, ScriptedModel, scripted
from tests.test_assistant_indexing import FakeEmbedder
from tests.test_assistant_search import embedded_email
from tests.test_assistant_tools import shipment_for
from tests.test_comms_service import add_assessment


class Api:
    """The API on the rolled-back session with stubs; `model` is what the next chat will use."""

    def __init__(self, db):
        self.db = db
        self.model = ScriptedModel(responses=[AIMessage(content="Hello.")], seen=[])
        self.spoken: list[str] = []
        self.transcriber = lambda audio, content_type: "which shipments are at risk"

    # Requests as the given user.
    def client(self, user_id: str = "user_a") -> TestClient:
        app.dependency_overrides[require_user] = lambda: user_id
        return TestClient(app)


@pytest.fixture
def api(db):
    a = Api(db)
    saver = InMemorySaver()
    cache = SpeechCache()

    # Record what is read aloud and return fake audio.
    def speaker(text: str) -> bytes:
        a.spoken.append(text)
        return b"mp3:" + text.encode()

    app.dependency_overrides[get_session] = lambda: db
    app.dependency_overrides[get_checkpointer] = lambda: saver
    app.dependency_overrides[get_chat_model] = lambda: a.model
    app.dependency_overrides[get_tool_session_factory] = lambda: (lambda: nullcontext(db))
    app.dependency_overrides[get_transcriber] = lambda: a.transcriber
    app.dependency_overrides[get_speaker] = lambda: speaker
    app.dependency_overrides[get_reply_audio_cache] = lambda: cache
    app.dependency_overrides[get_query_embedder] = lambda: FakeEmbedder()
    yield a
    app.dependency_overrides.clear()


# The server-sent events in a response body, as (event, data) pairs.
def events(response) -> list[tuple[str, dict]]:
    found, name = [], None
    for line in response.text.replace("\r\n", "\n").split("\n"):
        if line.startswith("event:"):
            name = line[6:].strip()
        elif line.startswith("data:") and name:
            found.append((name, json.loads(line[5:].strip())))
            name = None
    return found


# Ask a question and return the events.
def ask(client: TestClient, message: str, conversation_id=None) -> list[tuple[str, dict]]:
    response = client.post("/api/assistant/chat", json={"message": message, "conversation_id": conversation_id})
    assert response.status_code == 200, response.text
    return events(response)


# ---------- Chat ----------


# Without a session token nothing is answered.
def test_chat_requires_sign_in(monkeypatch):
    monkeypatch.setattr(settings, "clerk_secret_key", "sk_test_placeholder")
    assert TestClient(app).post("/api/assistant/chat", json={"message": "hi"}).status_code == 401


# A new question starts a conversation and streams: conversation, tool, the reply, done.
def test_chat_streams_tool_and_reply_in_order(api, db):
    shipment = shipment_for(db)
    add_assessment(db, shipment, "OVEN", risk=RiskLevel.high)
    api.model = scripted("list_shipments", {"risk": "at_risk"}, AT_RISK_REPLY)
    found = ask(api.client(), "Which shipments are at risk?")

    names = [n for n, _ in found]
    assert names[0] == "conversation" and names[-1] == "done"
    assert ("tool", {"name": "list_shipments"}) in found
    assert names.index("tool") < names.index("done")
    assert "".join(d["text"] for n, d in found if n == "token") == AT_RISK_REPLY
    done = found[-1][1]
    assert done["text"] == AT_RISK_REPLY and done["message_id"]

    conversation = found[0][1]
    row = db.exec(select(AssistantConversation).where(AssistantConversation.id == conversation["id"])).one()
    assert (row.user_id, row.title) == ("user_a", "Which shipments are at risk?")


# The history route shows the questions and answers, and a follow-up continues the same thread.
def test_history_and_follow_up(api):
    client = api.client()
    api.model = ScriptedModel(responses=[AIMessage(content="First answer."), AIMessage(content="Second answer.")], seen=[])
    conversation_id = ask(client, "First?")[0][1]["id"]
    assert ask(client, "Second?", conversation_id)[0][1]["id"] == conversation_id
    history = client.get(f"/api/assistant/conversations/{conversation_id}").json()
    assert [(m["role"], m["text"]) for m in history["messages"]] == [
        ("user", "First?"), ("assistant", "First answer."), ("user", "Second?"), ("assistant", "Second answer."),
    ]


# Another user's conversation cannot be continued or read.
def test_conversations_are_private(api):
    conversation_id = ask(api.client("user_a"), "Mine")[0][1]["id"]
    other = api.client("user_b")
    assert other.post("/api/assistant/chat", json={"message": "hi", "conversation_id": conversation_id}).status_code == 404
    assert other.get(f"/api/assistant/conversations/{conversation_id}").status_code == 404


# An empty or over-long question is refused before Claude is asked.
@pytest.mark.parametrize("message", ["   ", "x" * 2001])
def test_bad_questions_are_refused(api, message):
    assert api.client().post("/api/assistant/chat", json={"message": message}).status_code == 422
    assert api.model.seen == []


# Without an Anthropic key the assistant says it is not configured.
def test_chat_without_api_key_is_503(api, monkeypatch):
    del app.dependency_overrides[get_chat_model]
    monkeypatch.setattr(settings, "anthropic_api_key", None)
    assert api.client().post("/api/assistant/chat", json={"message": "hi"}).status_code == 503


# A failing model ends the stream with an error event, not a broken connection.
def test_model_failure_streams_an_error(api):
    class Broken(ScriptedModel):
        """Fails like an API outage."""

        # Raise instead of answering.
        def _generate(self, *args, **kwargs):
            raise RuntimeError("anthropic down")

    api.model = Broken(responses=[AIMessage(content="never")], seen=[])
    found = ask(api.client(), "hi")
    assert found[-1] == ("error", {"message": "The assistant could not answer just now. Try again in a moment."})


# A model that never stops calling tools is cut off with a clear message.
def test_endless_tool_calls_are_stopped(api):
    class Looping(ScriptedModel):
        """Calls a tool every turn, each call with a fresh id as a real model would."""

        # Another tool call, never an answer.
        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            self.seen.append(list(messages))
            call = {"name": "list_pending_updates", "args": {}, "id": f"call_{len(self.seen)}"}
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content="", tool_calls=[call]))])

    api.model = Looping(responses=[AIMessage(content="never")], seen=[])
    found = ask(api.client(), "loop")
    assert found[-1] == ("error", {"message": "That question needed too many lookups. Try asking something narrower."})


# The chat route gives the tools its embedder, so a question in other words finds the email.
def test_chat_searches_email_by_meaning(api, db):
    embedded_email(db, "Heavy terminal congestion at Long Beach", subject="Delay notice")
    api.model = scripted("search_emails", {"query": "problem at the port"}, "Yes: terminal congestion at Long Beach.")
    found = ask(api.client(), "Was there a problem at the port?")
    assert ("tool", {"name": "search_emails"}) in found
    conversation_id = found[0][1]["id"]
    tool_result = api.model.seen[1][-1].text
    assert "Delay notice" in tool_result and '"match": "semantic"' in tool_result
    assert conversation_id


# ---------- Mic ----------


# Recorded audio comes back as text for the input box.
def test_transcribe_returns_text(api):
    seen = []
    api.transcriber = lambda audio, content_type: seen.append((audio, content_type)) or "which shipments are at risk"
    response = api.client().post("/api/assistant/transcribe", content=b"webm-bytes", headers={"Content-Type": "audio/webm;codecs=opus"})
    assert response.json() == {"text": "which shipments are at risk"}
    assert seen == [(b"webm-bytes", "audio/webm;codecs=opus")]


# Not audio, empty, too large, or ElevenLabs failing: each gets its own status.
def test_transcribe_rejections(api, monkeypatch):
    client = api.client()
    post = lambda body, kind="audio/webm": client.post("/api/assistant/transcribe", content=body, headers={"Content-Type": kind})  # noqa: E731
    assert post(b"x", "text/plain").status_code == 415
    assert post(b"").status_code == 422
    monkeypatch.setattr(routes, "MAX_AUDIO_BYTES", 4)
    assert post(b"12345").status_code == 413

    # ElevenLabs refusing the audio.
    def failing(audio, content_type):
        raise TranscriptionError("ElevenLabs returned 422")

    api.transcriber = failing
    assert post(b"1234").status_code == 502


# Without an ElevenLabs key voice input says it is not configured.
def test_transcribe_without_key_is_503(api, monkeypatch):
    del app.dependency_overrides[get_transcriber]
    monkeypatch.setattr(settings, "elevenlabs_api_key", None)
    response = api.client().post("/api/assistant/transcribe", content=b"x", headers={"Content-Type": "audio/webm"})
    assert response.status_code == 503


# The ElevenLabs client sends the key, the model and the audio as multipart, and returns the text.
def test_elevenlabs_transcriber_request():
    seen = []

    # Record the request and answer like ElevenLabs.
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"text": " Which shipments are at risk? ", "language_code": "en"})

    transcriber = ElevenLabsTranscriber("xi-test", model_id="scribe_v2", transport=httpx.MockTransport(handler))
    assert transcriber(b"audio-bytes", "audio/webm") == "Which shipments are at risk?"
    [request] = seen
    assert (request.method, str(request.url)) == ("POST", "https://api.elevenlabs.io/v1/speech-to-text")
    assert request.headers["xi-api-key"] == "xi-test"
    body = request.content
    assert b'name="model_id"' in body and b"scribe_v2" in body and b'name="file"' in body and b"audio-bytes" in body


# An ElevenLabs error is a TranscriptionError.
def test_elevenlabs_transcriber_error():
    transcriber = ElevenLabsTranscriber("xi", model_id="scribe_v2", transport=httpx.MockTransport(lambda r: httpx.Response(401)))
    with pytest.raises(TranscriptionError):
        transcriber(b"a", "audio/webm")


# ---------- Read aloud ----------


# A saved reply is read aloud from the thread (never from the browser), and replaying it is cached.
def test_speak_reply_reads_the_saved_reply_once(api):
    client = api.client()
    api.model = ScriptedModel(responses=[AIMessage(content="PO-1042 arrives Dec 10.")], seen=[])
    found = ask(client, "When does PO-1042 arrive?")
    conversation_id, message_id = found[0][1]["id"], found[-1][1]["message_id"]
    url = f"/api/assistant/conversations/{conversation_id}/messages/{message_id}/speak"
    first, second = client.post(url), client.post(url)
    assert first.status_code == 200 and first.headers["content-type"] == "audio/mpeg"
    assert first.content == second.content == b"mp3:PO-1042 arrives Dec 10."
    assert api.spoken == ["PO-1042 arrives Dec 10."]


# Unknown messages, the user's own question, and other users' conversations cannot be spoken.
def test_speak_reply_refusals(api):
    client = api.client()
    conversation_id = ask(client, "hi")[0][1]["id"]
    question_id = client.get(f"/api/assistant/conversations/{conversation_id}").json()["messages"][0]["id"]
    base = f"/api/assistant/conversations/{conversation_id}/messages"
    assert client.post(f"{base}/nope/speak").status_code == 404
    assert client.post(f"{base}/{question_id}/speak").status_code == 404
    assert api.client("user_b").post(f"{base}/{question_id}/speak").status_code == 404
    assert api.spoken == []
