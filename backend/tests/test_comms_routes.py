"""Approving and discarding department drafts, and reading and acknowledging team channels (Claude stubbed)."""

import pytest
from sqlmodel import select

from app.impact.explain import Explained
from app.main import app
from app.models import ChannelPost, Department, MessageSent, Shipment, TeamMember, Update
from app.updates.routes import get_impact_explainer
from tests.test_impact_graph import add_product
from tests.test_review_graph import agent, intake_one, thread_state  # noqa: F401  (agent is a fixture)


class TwoActionExplainer:
    """Suggests pre-orders and customer notice for every product: drafts for store and support."""

    # One marker explanation and two actions per product.
    def __call__(self, facts, promo_factor):
        return {f.impact.product_id: Explained("x", ("enable_preorders", "notify_customers")) for f in facts}


# Accept a medium-risk update for user_a and return it, its shipment and its pending drafts.
def drafted(agent, db, explainer=None) -> tuple[Update, Shipment, list[MessageSent]]:
    if explainer:
        app.dependency_overrides[get_impact_explainer] = lambda: explainer
    client = agent.sign_in("user_a")
    update, shipment = intake_one(db, client)
    add_product(db, shipment)
    assert client.post(f"/api/updates/{update.id}/decision", json={"decision": "accept"}).status_code == 200
    rows = db.exec(select(MessageSent).where(MessageSent.shipment_id == shipment.id).order_by(MessageSent.id)).all()
    return update, shipment, list(rows)


# Approve a draft as user_a and return the response.
def approve(agent, message_id, json=None):
    return agent.sign_in("user_a").post(f"/api/messages/{message_id}/approve", json=json)


# Add someone to user_a's team.
def add_member(db, user_id, department, name="Maya"):
    db.add(TeamMember(owner_user_id="user_a", user_id=user_id, name=name, department=department))
    db.commit()


# ---------- Approve ----------


# Approving as written posts the draft to its department's channel and marks it sent.
def test_approve_as_written(agent, db):
    update, shipment, [draft] = drafted(agent, db)
    response = approve(agent, draft.id)
    assert response.status_code == 200
    body = response.json()
    assert body["draft"]["status"] == "sent"
    assert body["draft"]["email_id"] == update.email_id
    post = body["post"]
    assert (post["department"], post["body"], post["po_number"], post["shipment_id"]) == ("store", "drafted store", "PO-1042", shipment.id)
    assert post["acknowledged_at"] is None
    db.expire_all()
    stored = db.get(MessageSent, draft.id)
    assert stored.status == "sent" and stored.sent_at is not None
    assert db.exec(select(ChannelPost).where(ChannelPost.message_id == draft.id)).one().body == "drafted store"


# An edited body is trimmed and posted, and replaces the draft's text.
def test_approve_with_edit(agent, db):
    _, _, [draft] = drafted(agent, db)
    response = approve(agent, draft.id, json={"body": "  Turn on pre-orders for the oven today.  "})
    assert response.json()["post"]["body"] == "Turn on pre-orders for the oven today."
    db.expire_all()
    assert db.get(MessageSent, draft.id).body == "Turn on pre-orders for the oven today."


# A blank or oversized edit is refused and nothing is posted.
@pytest.mark.parametrize("edit", ["   ", "x" * 2001], ids=["blank", "too_long"])
def test_bad_edit_is_rejected(agent, db, edit):
    _, _, [draft] = drafted(agent, db)
    assert approve(agent, draft.id, json={"body": edit}).status_code == 422
    db.expire_all()
    assert db.get(MessageSent, draft.id).status == "draft"
    assert db.exec(select(ChannelPost)).all() == []


# A draft is settled once: a second approve, or approving a discarded draft, is a 409.
@pytest.mark.parametrize("first", ["approve", "discard"])
def test_settled_draft_cannot_be_approved(agent, db, first):
    _, _, [draft] = drafted(agent, db)
    assert agent.sign_in("user_a").post(f"/api/messages/{draft.id}/{first}").status_code == 200
    assert approve(agent, draft.id).status_code == 409
    assert len(db.exec(select(ChannelPost)).all()) == (1 if first == "approve" else 0)


# Someone else's draft, a team member included, is not found.
def test_other_users_draft_is_404(agent, db):
    _, _, [draft] = drafted(agent, db)
    add_member(db, "user_maya", Department.store)
    for user in ("user_b", "user_maya"):
        assert agent.sign_in(user).post(f"/api/messages/{draft.id}/approve").status_code == 404
        assert agent.sign_in(user).post(f"/api/messages/{draft.id}/discard").status_code == 404


# The review thread waits until every draft is settled, then ends with what happened to each.
def test_last_settled_draft_ends_the_review(agent, db):
    update, _, [store, support] = drafted(agent, db, TwoActionExplainer())
    assert (store.department, support.department) == (Department.store, Department.support)

    assert approve(agent, store.id).status_code == 200
    assert thread_state(db, agent.saver, update).next == ("comms_review",)

    assert agent.sign_in("user_a").post(f"/api/messages/{support.id}/discard").status_code == 200
    state = thread_state(db, agent.saver, update)
    assert state.next == ()
    assert state.values["comms"] == {"approved": [store.id], "discarded": [support.id]}


# Discarding posts nothing.
def test_discard(agent, db):
    _, _, [draft] = drafted(agent, db)
    response = agent.sign_in("user_a").post(f"/api/messages/{draft.id}/discard")
    assert response.status_code == 200 and response.json()["status"] == "discarded"
    assert db.exec(select(ChannelPost)).all() == []


# ---------- Drafts panel ----------


# The shipment page lists its pending drafts with their source email; settled ones drop off.
def test_shipment_drafts(agent, db):
    update, shipment, [store, support] = drafted(agent, db, TwoActionExplainer())
    approve(agent, store.id)
    [listed] = agent.sign_in("user_a").get(f"/api/shipments/{shipment.id}/drafts").json()
    assert (listed["id"], listed["department"], listed["email_id"]) == (support.id, "support", update.email_id)


# Another user's shipment has no drafts to show them.
def test_shipment_drafts_of_other_user_is_404(agent, db):
    _, shipment, _ = drafted(agent, db)
    assert agent.sign_in("user_b").get(f"/api/shipments/{shipment.id}/drafts").status_code == 404


# ---------- Channels ----------


# The owner reads the post in its department's channel, newest first, and not in other channels.
def test_owner_reads_channel(agent, db):
    _, _, [draft] = drafted(agent, db)
    approve(agent, draft.id)
    client = agent.sign_in("user_a")
    [post] = client.get("/api/channels/store").json()
    assert (post["body"], post["po_number"]) == ("drafted store", "PO-1042")
    assert client.get("/api/channels/marketing").json() == []


# A team member reads their department's channel for their owner's shipments.
def test_member_reads_their_department(agent, db):
    _, _, [draft] = drafted(agent, db)
    approve(agent, draft.id)
    add_member(db, "user_maya", Department.store)
    assert [p["body"] for p in agent.sign_in("user_maya").get("/api/channels/store").json()] == ["drafted store"]


# The page shows shipment and email links only to the owner, who is the one who can open them.
def test_post_says_whether_the_viewer_owns_it(agent, db):
    _, _, [draft] = drafted(agent, db)
    approve(agent, draft.id)
    add_member(db, "user_maya", Department.store)
    assert agent.sign_in("user_a").get("/api/channels/store").json()[0]["viewer_is_owner"] is True
    assert agent.sign_in("user_maya").get("/api/channels/store").json()[0]["viewer_is_owner"] is False


# Nobody else sees the post: not another account, not the owner's team in another department.
def test_channel_does_not_leak(agent, db):
    _, _, [draft] = drafted(agent, db)
    approve(agent, draft.id)
    add_member(db, "user_sam", Department.marketing)
    assert agent.sign_in("user_b").get("/api/channels/store").json() == []
    assert agent.sign_in("user_sam").get("/api/channels/store").json() == []


# Departments outside the fixed list are a validation error.
def test_unknown_department_is_422(agent, db):
    assert agent.sign_in("user_a").get("/api/channels/finance").status_code == 422


# An owner can open every channel; a member only theirs. Counts are posts still waiting for "Got it".
def test_list_channels(agent, db):
    _, _, [draft] = drafted(agent, db)
    approve(agent, draft.id)
    add_member(db, "user_maya", Department.store)
    owner = {c["department"]: c["unacknowledged"] for c in agent.sign_in("user_a").get("/api/channels").json()}
    assert owner == {"marketing": 0, "store": 1, "operations": 0, "support": 0}
    assert agent.sign_in("user_maya").get("/api/channels").json() == [{"department": "store", "unacknowledged": 1}]


# ---------- Acknowledge ----------


# The first "Got it" is recorded with the member's name; the next is a 409 that says who.
def test_acknowledge_once(agent, db):
    _, _, [draft] = drafted(agent, db)
    post_id = approve(agent, draft.id).json()["post"]["id"]
    add_member(db, "user_maya", Department.store, name="Maya")

    response = agent.sign_in("user_maya").post(f"/api/channel-posts/{post_id}/acknowledge")
    assert response.status_code == 200
    body = response.json()
    assert (body["acknowledged_by"], body["acknowledged_by_name"]) == ("user_maya", "Maya")
    assert body["acknowledged_at"] is not None

    again = agent.sign_in("user_a").post(f"/api/channel-posts/{post_id}/acknowledge")
    assert again.status_code == 409
    assert "Maya" in again.json()["detail"]


# Someone who cannot read the post cannot acknowledge it either.
@pytest.mark.parametrize("user, department", [("user_b", None), ("user_sam", Department.marketing)])
def test_acknowledge_without_access_is_404(agent, db, user, department):
    _, _, [draft] = drafted(agent, db)
    post_id = approve(agent, draft.id).json()["post"]["id"]
    if department:
        add_member(db, user, department)
    assert agent.sign_in(user).post(f"/api/channel-posts/{post_id}/acknowledge").status_code == 404
    db.expire_all()
    assert db.get(ChannelPost, post_id).acknowledged_at is None
