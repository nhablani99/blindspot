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
async function request<T>(method: "GET" | "POST" | "PATCH", path: string, token: string | null, body?: unknown): Promise<T> {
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
  email: { subject: string; from_address: string; received_at: string; folder: string };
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

// Window event fired whenever the pending count may have changed (review, inbox check).
export const NOTIFICATIONS_CHANGED = "blindspot:notifications-changed";

// The user's pending updates, newest first.
export function listNotifications(token: string | null) {
  return request<NotificationItem[]>("GET", "/api/notifications", token);
}

// How many updates wait for review.
export function countNotifications(token: string | null) {
  return request<{ pending: number }>("GET", "/api/notifications/count", token);
}

// Accept an update: it is applied to its shipment.
export function acceptNotification(id: number, token: string | null) {
  return request<ReviewResult>("POST", `/api/notifications/${id}/accept`, token);
}

// Reject an update: the shipment is left alone.
export function rejectNotification(id: number, token: string | null) {
  return request<ReviewResult>("POST", `/api/notifications/${id}/reject`, token);
}

// Run the intake agent over unprocessed emails.
export function runIntake(token: string | null) {
  return request<IntakeRunResult>("POST", "/api/intake/run", token);
}

// MP3 of a notification's summary, read by ElevenLabs.
export async function speakNotification(id: number, token: string | null): Promise<Blob> {
  let res: Response;
  try {
    res = await fetch(`${API_URL}/api/notifications/${id}/speech`, {
      method: "POST",
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
  } catch {
    throw new ApiError("Could not reach the server", 0);
  }
  if (!res.ok) throw toApiError(res.status, await res.json().catch(() => null));
  return res.blob();
}
