// Typed calls to the FastAPI backend. Shapes mirror backend/app/po/schemas.py.

const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export type ParsedItem = { sku: string | null; name: string | null; quantity: number | null };

export type ParsedPO = {
  po_number: string | null;
  supplier_name: string | null;
  items: ParsedItem[];
  expected_ready_date: string | null; // YYYY-MM-DD
};

export type SupplierMatch = { contact_id: number; name: string; company: string | null };
export type ProductMatch = { product_id: number; sku: string; name: string };

export type ParseResponse = {
  parsed: ParsedPO;
  supplier_match: SupplierMatch | null;
  product_matches: (ProductMatch | null)[];
};

export type ConfirmRequest = {
  po_number: string;
  supplier_name: string;
  supplier_email: string | null;
  items: { sku: string | null; name: string; quantity: number }[];
  expected_ready_date: string | null;
  conversation_id?: number | null;
};

export type ShipmentTask = {
  id: number;
  description: string;
  party_name: string | null;
  due_at: string;
  status: "waiting" | "done" | "overdue" | "escalated";
};

export type Shipment = {
  shipment_id: number;
  status: string;
  po_id: number;
  po_number: string;
  supplier_name: string;
  supplier_created: boolean;
  expected_ready_date: string | null;
  due_dates_estimated: boolean;
  items: { sku: string; name: string; quantity: number }[];
  tasks: ShipmentTask[];
};

// A failed call, with the field the server blamed when it named one (e.g. "items.0.sku").
export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly field: string | null = null,
  ) {
    super(message);
  }
}

// Turn FastAPI's error bodies (string, {message, field}, or a validation list) into one message.
function toApiError(status: number, body: unknown): ApiError {
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (typeof detail === "string") return new ApiError(detail, status);
  if (detail && typeof detail === "object" && "message" in detail) {
    const d = detail as { message: string; field?: string | null };
    return new ApiError(d.message, status, d.field ?? null);
  }
  if (status === 401) return new ApiError("Your session ended. Sign in again", status);
  if (status === 422) return new ApiError("Some fields are missing or invalid", status);
  return new ApiError("Something went wrong. Try again", status);
}

// Send a JSON request with the Clerk session token and return the parsed response, or throw ApiError.
async function request<T>(method: "GET" | "POST" | "PATCH" | "DELETE", path: string, token: string | null, body?: unknown): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${API_URL}${path}`, {
      method,
      headers: {
        ...(body !== undefined ? { "Content-Type": "application/json" } : {}),
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new ApiError("Could not reach the server", 0);
  }
  const json = await res.json().catch(() => null);
  if (!res.ok) throw toApiError(res.status, json);
  return json as T;
}

// Ask the backend to read a PO out of chat text. Saves nothing.
export function parsePo(text: string, token: string | null) {
  return request<ParseResponse>("POST", "/api/po/parse", token, { text });
}

// Save a confirmed PO and get back the shipment it opened.
export function confirmPo(body: ConfirmRequest, token: string | null) {
  return request<Shipment>("POST", "/api/po/confirm", token, body);
}

// ---------- Order conversations (history sidebar) ----------

export type ChatMessage = { role: "user" | "agent"; text: string; tone?: "error" | null };

export type ConversationSummary = {
  id: number;
  title: string;
  status: "draft" | "booked";
  updated_at: string;
};

export type Conversation = ConversationSummary & {
  messages: ChatMessage[];
  draft: Record<string, unknown> | null;
  shipment: Shipment | null;
  created_at: string;
};

export type ConversationPatch = {
  title?: string;
  messages?: ChatMessage[];
  draft?: Record<string, unknown> | null;
};

// The signed-in user's conversations, most recently touched first.
export function listConversations(token: string | null) {
  return request<ConversationSummary[]>("GET", "/api/conversations", token);
}

// Start an empty conversation for a new order.
export function createConversation(token: string | null) {
  return request<Conversation>("POST", "/api/conversations", token);
}

// One conversation with its messages, draft and shipment.
export function getConversation(id: number, token: string | null) {
  return request<Conversation>("GET", `/api/conversations/${id}`, token);
}

// Save the given fields of a conversation; omitted fields are left alone.
export function patchConversation(id: number, patch: ConversationPatch, token: string | null) {
  return request<Conversation>("PATCH", `/api/conversations/${id}`, token, patch);
}

// Delete a conversation from the history. A booked order's shipment stays on the Dashboard.
export function deleteConversation(id: number, token: string | null) {
  return request<null>("DELETE", `/api/conversations/${id}`, token);
}

// ---------- Orders (dashboard) ----------

export type OrderStage =
  | "draft"
  | "booked"
  | "in_transit"
  | "at_port"
  | "customs_hold"
  | "cleared"
  | "out_for_delivery"
  | "delivered";

export type OrderTask = {
  description: string;
  party_name: string | null;
  due_at: string;
  status: "waiting" | "done" | "overdue" | "escalated";
};

export type OrderRow = {
  conversation_id: number | null;
  stage: OrderStage;
  title: string;
  po_number: string | null;
  supplier_name: string | null;
  units: number | null;
  expected_ready_date: string | null; // YYYY-MM-DD
  tasks: OrderTask[];
};

// Every order of the signed-in user: booked by ready date, then drafts.
export function listOrders(token: string | null) {
  return request<OrderRow[]>("GET", "/api/orders", token);
}

// ---------- Shipments (live tracking) ----------

export type ShipmentStatus = Exclude<OrderStage, "draft">;

// Stockout risk from the impact engine, worst first.
export type RiskLevel = "high" | "medium" | "unknown" | "low" | "none";

export type ProductImpact = {
  product_id: number;
  name: string;
  risk_level: RiskLevel;
  stockout_date: string | null; // YYYY-MM-DD; null when the product is not selling
  available_date: string | null; // YYYY-MM-DD; null without an ETA
  gap_days: number | null; // null when the available date is unknown
  units_short: number | null; // null when the available date is unknown
  explanation: string;
  suggested_actions: string[];
};

export type ShipmentCard = {
  id: number;
  po_number: string;
  product: string | null; // the PO line with the most units
  more_products: number;
  status: ShipmentStatus;
  current_eta: string | null; // YYYY-MM-DD
  risk_level: RiskLevel | null; // worst across its products; null until first assessed
};

export type TimelineEntry = {
  id: number;
  event_type: string;
  description: string;
  occurred_at: string;
  email_id: number | null;
};

export type OpenTask = {
  id: number;
  description: string;
  party_name: string | null;
  due_at: string;
  status: "waiting" | "overdue" | "escalated";
};

export type ShipmentDetail = {
  id: number;
  po_number: string;
  supplier_name: string;
  status: ShipmentStatus;
  current_eta: string | null; // YYYY-MM-DD
  last_free_day: string | null; // YYYY-MM-DD
  vessel: string | null;
  container_no: string | null;
  booking_no: string | null;
  bl_no: string | null;
  updated_at: string;
  items: { name: string; quantity: number }[];
  timeline_events: TimelineEntry[]; // newest first
  tasks: OpenTask[]; // open only, soonest due first
  risk_level: RiskLevel | null; // worst across impact; null until first assessed
  impact_assessed_at: string | null; // when the forecast was made
  impact: ProductImpact[]; // worst risk first
};

// The signed-in user's shipments: soonest ETA first, undated last.
export function listShipments(token: string | null) {
  return request<ShipmentCard[]>("GET", "/api/shipments", token);
}

// One shipment with its facts, timeline and open tasks.
export function getShipment(id: number, token: string | null) {
  return request<ShipmentDetail>("GET", `/api/shipments/${id}`, token);
}

// ---------- Notifications (pending updates) ----------

export type NotificationItem = {
  id: number;
  event_type: string;
  summary: string;
  confidence: number;
  created_at: string;
  po_number: string;
  shipment_id: number;
  conversation_id: number | null;
  extracted: Record<string, unknown>;
  email: { id: number; subject: string; from_address: string; received_at: string; folder: string };
  link_method: string | null;
  link_confidence: number | null;
  check_closely: boolean;
};

export type ReviewResult = {
  id: number;
  status: "accepted" | "rejected";
  applied: Record<string, string>;
  conflicts: { field: string; kept: string; ignored: string }[];
};

export type IntakeRunResult = { processed: number; linked: number; unlinked: number; failed: number };

// Something the memory agent did or needs (backend/app/agents/routes.py AlertOut).
export type MemoryAlert = {
  id: number;
  kind: "reminder_sent" | "escalated" | "task_ambiguous";
  text: string;
  shipment_id: number;
  task_id: number | null;
  message_id: number | null;
  link: string; // the shipment page
  created_at: string;
};

export type MemoryRunResult = {
  marked_overdue: number;
  sent: number;
  escalated: number;
  waiting: number;
  failed: number;
  channel_reminders: number;
};

// Run the memory agent now over the user's shipments: overdue tasks, reminders, escalations.
export function runMemory(token: string | null) {
  return request<MemoryRunResult>("POST", "/api/memory/run", token);
}

// An escalated task the user has to act on (backend/app/tasks/routes.py NeedsYouOut).
export type NeedsYouTask = {
  task_id: number;
  shipment_id: number;
  po_number: string;
  description: string;
  due_at: string;
  reason: string | null; // why it was escalated; null when escalated without an alert
  escalated_at: string | null;
  link: string; // the shipment page
};

// The user's escalated tasks, oldest due first.
export function getNeedsYou(token: string | null) {
  return request<NeedsYouTask[]>("GET", "/api/tasks/needs-you", token);
}

// Close one of the user's open tasks by hand (handled outside the app).
export function markTaskDone(taskId: number, token: string | null) {
  return request<{ task_id: number; status: "done" }>("POST", `/api/tasks/${taskId}/done`, token);
}

export type Decision = "accept" | "reject";

// Accept (apply to the shipment) or reject (leave it alone) a pending update.
export function decideUpdate(id: number, decision: Decision, token: string | null) {
  return request<ReviewResult>("POST", `/api/updates/${id}/decision`, token, { decision });
}

export type EmailDetail = {
  id: number;
  from_address: string;
  subject: string;
  body: string;
  folder: string;
  received_at: string;
  attachments: string[];
};

// The source email behind a notification.
export function getEmail(id: number, token: string | null) {
  return request<EmailDetail>("GET", `/api/emails/${id}`, token);
}

// ---------- Department drafts and team channels (backend/app/comms/routes.py) ----------

export type Department = "marketing" | "store" | "operations" | "support";
export const DEPARTMENTS: Department[] = ["marketing", "store", "operations", "support"];

export type DepartmentDraft = {
  id: number;
  department: Department;
  subject: string;
  body: string;
  status: "draft" | "sent" | "discarded";
  update_id: number | null;
  email_id: number | null;
};

export type ChannelPost = {
  id: number;
  department: Department;
  shipment_id: number;
  po_number: string;
  body: string;
  posted_at: string;
  email_id: number | null;
  acknowledged_by: string | null;
  acknowledged_by_name: string | null;
  acknowledged_at: string | null;
  reminded_at: string | null; // when the memory agent reminded the channel nobody had said "Got it"
  viewer_is_owner: boolean; // only the owner can open the shipment page and the source email
};

export type ChannelSummary = { department: Department; unacknowledged: number };

export const MAX_DRAFT_CHARS = 2000; // the server's limit on an edited message

// The shipment's department drafts waiting for review.
export function getShipmentDrafts(shipmentId: number, token: string | null) {
  return request<DepartmentDraft[]>("GET", `/api/shipments/${shipmentId}/drafts`, token);
}

// Post a draft to its department's channel; `body` is the edited text, or null to post it as written.
export function approveDraft(id: number, body: string | null, token: string | null) {
  return request<{ draft: DepartmentDraft; post: ChannelPost }>("POST", `/api/messages/${id}/approve`, token, body === null ? {} : { body });
}

// Drop a draft without posting it.
export function discardDraft(id: number, token: string | null) {
  return request<DepartmentDraft>("POST", `/api/messages/${id}/discard`, token);
}

// The channels the user can open, with posts still waiting for "Got it".
export function listChannels(token: string | null) {
  return request<ChannelSummary[]>("GET", "/api/channels", token);
}

// One department's posts, newest first.
export function getChannel(department: Department, token: string | null) {
  return request<ChannelPost[]>("GET", `/api/channels/${department}`, token);
}

// "Got it" on a post.
export function acknowledgePost(id: number, token: string | null) {
  return request<ChannelPost>("POST", `/api/channel-posts/${id}/acknowledge`, token);
}

export type StreamHandlers = {
  onSnapshot: (items: NotificationItem[]) => void;
  onAdd: (item: NotificationItem) => void;
  onRemove: (id: number) => void;
  onShipmentUpdated?: (shipmentId: number) => void;
  onChannelPost?: (post: ChannelPost) => void; // a new post, or one just acknowledged: upsert it by id
  onMemoryAlert?: (alert: MemoryAlert) => void; // a reminder sent, or a task that needs the user
  onChannelReminder?: (post: ChannelPost) => void; // a post nobody acknowledged within 4 hours
};

// Read the live notification stream until it ends or `signal` aborts. EventSource cannot send the
// Clerk token as a header (and a token in the URL ends up in logs), so this reads the SSE body with
// fetch. Resolves when the server closes the stream; the caller reconnects with a fresh token.
export async function readNotificationStream(token: string | null, handlers: StreamHandlers, signal: AbortSignal) {
  let res: Response;
  try {
    res = await fetch(`${API_URL}/api/notifications/stream`, {
      headers: { Accept: "text/event-stream", ...(token ? { Authorization: `Bearer ${token}` } : {}) },
      signal,
      cache: "no-store",
    });
  } catch {
    if (signal.aborted) return;
    throw new ApiError("Could not reach the server", 0);
  }
  if (!res.ok || !res.body) throw toApiError(res.status, await res.json().catch(() => null));

  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) return;
      // sse-starlette ends lines with \r\n; a \r at the end of a chunk waits for the next one.
      buffer = (buffer + value).replace(/\r\n|\r(?!$)/g, "\n");
      let end: number;
      while ((end = buffer.indexOf("\n\n")) !== -1) {
        dispatchEvent(buffer.slice(0, end), handlers);
        buffer = buffer.slice(end + 2);
      }
    }
  } catch (e) {
    if (signal.aborted) return;
    throw e;
  }
}

// Hand one SSE event block ("event: x" / "data: y" lines) to its handler; comments (pings) are skipped.
function dispatchEvent(block: string, handlers: StreamHandlers) {
  let event = "message";
  const data: string[] = [];
  for (const line of block.split("\n")) {
    if (line.startsWith("event:")) event = line.slice(6).trim();
    else if (line.startsWith("data:")) data.push(line.slice(5).replace(/^ /, ""));
  }
  if (!data.length) return;
  const payload = JSON.parse(data.join("\n"));
  if (event === "snapshot") handlers.onSnapshot(payload as NotificationItem[]);
  else if (event === "notification") handlers.onAdd(payload as NotificationItem);
  else if (event === "removed") handlers.onRemove((payload as { id: number }).id);
  else if (event === "shipment_updated") handlers.onShipmentUpdated?.((payload as { shipment_id: number }).shipment_id);
  else if (event === "channel_post" || event === "channel_post_acked") handlers.onChannelPost?.(payload as ChannelPost);
  else if (event === "memory_alert") handlers.onMemoryAlert?.(payload as MemoryAlert);
  else if (event === "channel_post_reminder") handlers.onChannelReminder?.(payload as ChannelPost);
}

// Run the intake agent over unprocessed emails.
export function runIntake(token: string | null) {
  return request<IntakeRunResult>("POST", "/api/intake/run", token);
}

// MP3 of an update's summary, read by ElevenLabs.
export async function speakUpdate(id: number, token: string | null): Promise<Blob> {
  let res: Response;
  try {
    res = await fetch(`${API_URL}/api/updates/${id}/speak`, {
      method: "POST",
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
  } catch {
    throw new ApiError("Could not reach the server", 0);
  }
  if (!res.ok) throw toApiError(res.status, await res.json().catch(() => null));
  return res.blob();
}

// ---------- Assistant (backend/app/assistant/routes.py) ----------

export type AssistantMessage = { id: string; role: "user" | "assistant"; text: string };
export type AssistantConversation = { id: number; title: string; messages: AssistantMessage[] };
export const MAX_QUESTION_CHARS = 2000; // the server's limit on one question

export type AssistantHandlers = {
  onConversation: (conversation: { id: number; title: string }) => void;
  onTool: (name: string) => void; // the agent is looking something up; text streamed so far was it thinking aloud
  onToken: (text: string) => void;
  onDone: (reply: { message_id: string; text: string }) => void;
  onError: (message: string) => void;
};

// Ask the assistant a question and read the streamed reply. The request is a POST with a JSON body,
// so this reads the SSE body with fetch rather than EventSource. Resolves when the stream ends.
export async function askAssistant(
  question: { conversation_id: number | null; message: string },
  token: string | null,
  handlers: AssistantHandlers,
  signal: AbortSignal,
) {
  let res: Response;
  try {
    res = await fetch(`${API_URL}/api/assistant/chat`, {
      method: "POST",
      headers: {
        Accept: "text/event-stream",
        "Content-Type": "application/json",
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body: JSON.stringify(question),
      signal,
    });
  } catch {
    if (signal.aborted) return;
    throw new ApiError("Could not reach the server", 0);
  }
  if (!res.ok || !res.body) throw toApiError(res.status, await res.json().catch(() => null));

  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) return;
      buffer = (buffer + value).replace(/\r\n|\r(?!$)/g, "\n");
      let end: number;
      while ((end = buffer.indexOf("\n\n")) !== -1) {
        dispatchAssistantEvent(buffer.slice(0, end), handlers);
        buffer = buffer.slice(end + 2);
      }
    }
  } catch (e) {
    if (signal.aborted) return;
    throw e;
  }
}

// Hand one assistant SSE block to its handler; pings and unknown events are skipped.
function dispatchAssistantEvent(block: string, handlers: AssistantHandlers) {
  let event = "message";
  const data: string[] = [];
  for (const line of block.split("\n")) {
    if (line.startsWith("event:")) event = line.slice(6).trim();
    else if (line.startsWith("data:")) data.push(line.slice(5).replace(/^ /, ""));
  }
  if (!data.length) return;
  const payload = JSON.parse(data.join("\n"));
  if (event === "conversation") handlers.onConversation(payload);
  else if (event === "tool") handlers.onTool(payload.name);
  else if (event === "token") handlers.onToken(payload.text);
  else if (event === "done") handlers.onDone(payload);
  else if (event === "error") handlers.onError(payload.message);
}

// A conversation's questions and answers, to resume it.
export function getAssistantConversation(id: number, token: string | null) {
  return request<AssistantConversation>("GET", `/api/assistant/conversations/${id}`, token);
}

// The words in a recorded question, for the input box.
export async function transcribeQuestion(audio: Blob, token: string | null): Promise<string> {
  let res: Response;
  try {
    res = await fetch(`${API_URL}/api/assistant/transcribe`, {
      method: "POST",
      headers: { "Content-Type": audio.type || "audio/webm", ...(token ? { Authorization: `Bearer ${token}` } : {}) },
      body: audio,
    });
  } catch {
    throw new ApiError("Could not reach the server", 0);
  }
  if (!res.ok) throw toApiError(res.status, await res.json().catch(() => null));
  return ((await res.json()) as { text: string }).text;
}

// MP3 of a saved reply, read by ElevenLabs.
export async function speakReply(conversationId: number, messageId: string, token: string | null): Promise<Blob> {
  let res: Response;
  try {
    res = await fetch(`${API_URL}/api/assistant/conversations/${conversationId}/messages/${encodeURIComponent(messageId)}/speak`, {
      method: "POST",
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
  } catch {
    throw new ApiError("Could not reach the server", 0);
  }
  if (!res.ok) throw toApiError(res.status, await res.json().catch(() => null));
  return res.blob();
}

// ---------- Search debug (backend/app/assistant/debug.py) ----------

type DebugHitBase = {
  rank: number;
  email_id: number;
  subject: string;
  from: string;
  date: string;
  attachment: string | null;
  text: string;
};
export type DebugKeywordHit = DebugHitBase & { score: number };
export type DebugSemanticHit = DebugHitBase & { distance: number };
export type DebugMergedHit = DebugHitBase & {
  match: "keyword" | "semantic" | "both";
  rrf: number;
  keyword_rank: number | null;
  semantic_rank: number | null;
  rerank_score: number | null;
};
export type SearchDebug = {
  query: string;
  semantic_status: "used" | "unavailable" | "not configured";
  rerank_status: "off" | "used" | "unavailable";
  semantic_margin: number; // a match must be within this of the closest one...
  semantic_ceiling: number; // ...and never past this
  semantic_threshold: number | null; // the limit this query used; null when nothing was near
  rrf_k: number;
  candidates: number;
  keyword: DebugKeywordHit[];
  semantic: DebugSemanticHit[];
  merged: DebugMergedHit[];
  reranked: DebugMergedHit[] | null;
  results: DebugMergedHit[];
};

// Every stage of the email search for one query (404 when SEARCH_DEBUG_ENABLED is off on the server).
export function getSearchDebug(q: string, token: string | null) {
  return request<SearchDebug>("GET", `/api/search/debug?q=${encodeURIComponent(q)}`, token);
}
