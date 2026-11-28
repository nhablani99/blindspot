// Editable form state for a parsed PO, plus the rules for what still blocks confirming.
import type { ConfirmRequest, ParseResponse, ProductMatch, SupplierMatch } from "@/lib/api";

export type ItemDraft = {
  key: number;
  sku: string;
  name: string;
  quantity: string;
  // Product the parse matched; dropped once the user edits the SKU or name.
  match: ProductMatch | null;
};

export type Draft = {
  poNumber: string;
  supplierName: string;
  supplierEmail: string;
  readyDate: string; // YYYY-MM-DD or ""
  items: ItemDraft[];
  // Contact the parse matched; only valid while the supplier name is unchanged.
  supplierMatch: SupplierMatch | null;
  parsedSupplierName: string;
};

let nextKey = 1;

// A fresh empty item row.
export function emptyItem(): ItemDraft {
  return { key: nextKey++, sku: "", name: "", quantity: "", match: null };
}

// Build the editable draft from what the backend parsed; unknown fields start empty.
export function draftFromParse(res: ParseResponse): Draft {
  const { parsed } = res;
  const items = parsed.items.map((item, i) => ({
    key: nextKey++,
    sku: item.sku ?? "",
    name: item.name ?? "",
    quantity: item.quantity != null ? String(item.quantity) : "",
    match: res.product_matches[i] ?? null,
  }));
  return {
    poNumber: parsed.po_number ?? "",
    supplierName: parsed.supplier_name ?? "",
    supplierEmail: "",
    readyDate: parsed.expected_ready_date ?? "",
    items: items.length ? items : [emptyItem()],
    supplierMatch: res.supplier_match,
    parsedSupplierName: parsed.supplier_name ?? "",
  };
}

// The matched contact, unless the user has since retyped the supplier name.
export function currentSupplierMatch(d: Draft): SupplierMatch | null {
  return d.supplierName.trim() === d.parsedSupplierName.trim() ? d.supplierMatch : null;
}

// True when the supplier is known not to match a contact, so confirming will create one.
// After the name is edited the server decides, so the email stays optional here.
export function needsSupplierEmail(d: Draft): boolean {
  const name = d.supplierName.trim();
  return name !== "" && name === d.parsedSupplierName.trim() && !d.supplierMatch;
}

// True when a quantity string is a whole number above zero.
function validQuantity(q: string): boolean {
  return /^\d+$/.test(q.trim()) && Number(q) > 0;
}

// Field ids that must be filled before confirming, in reading order.
export function blockingGaps(d: Draft): string[] {
  const gaps: string[] = [];
  if (!d.poNumber.trim()) gaps.push("po_number");
  if (!d.supplierName.trim()) gaps.push("supplier_name");
  // Known to be a new contact (parsed name, no match): it needs an email to be created.
  if (needsSupplierEmail(d) && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(d.supplierEmail.trim())) {
    gaps.push("supplier_email");
  }
  d.items.forEach((item, i) => {
    if (!item.name.trim()) gaps.push(`items.${i}.name`);
    if (!validQuantity(item.quantity)) gaps.push(`items.${i}.quantity`);
    // A product that is not on file can only be created with a SKU.
    if (!item.match && !item.sku.trim()) gaps.push(`items.${i}.sku`);
  });
  return gaps;
}

// The request body for /api/po/confirm; call only when blockingGaps is empty.
export function toConfirmRequest(d: Draft): ConfirmRequest {
  return {
    po_number: d.poNumber.trim(),
    supplier_name: d.supplierName.trim(),
    supplier_email: d.supplierEmail.trim() || null,
    items: d.items.map((item) => ({
      sku: item.sku.trim() || null,
      name: item.name.trim(),
      quantity: Number(item.quantity),
    })),
    expected_ready_date: d.readyDate || null,
  };
}

// Rebuild a draft saved to the server; new item keys must not collide with restored ones.
export function restoreDraft(saved: Record<string, unknown> | null): Draft | null {
  if (!saved || !Array.isArray((saved as Draft).items)) return null;
  const draft = saved as Draft;
  nextKey = Math.max(nextKey, ...draft.items.map((i) => i.key + 1));
  return draft;
}

// The sidebar title for an order: its PO number once known, else the supplier, else "New order".
export function draftTitle(d: Draft | null): string {
  return d?.poNumber.trim() || d?.supplierName.trim() || "New order";
}
