"use client";

import { useId, type ReactNode } from "react";
import { CloseIcon, PlusIcon } from "./icons";
import {
  blockingGaps,
  currentSupplierMatch,
  emptyItem,
  needsSupplierEmail,
  type Draft,
  type ItemDraft,
} from "./draft";

type ServerError = { message: string; field: string | null } | null;

// Why each kind of field is flagged, in the user's terms.
function gapHint(field: string): string {
  if (field === "supplier_email") return "New contact: add their email";
  if (field.endsWith(".sku")) return "Not on file: add a SKU to create it";
  if (field.endsWith(".quantity")) return "A whole number of units";
  return "Not in your message";
}

// Input styling; a missing value gets the dashed "blind spot" outline from the logo,
// sodium when it blocks saving and grey when it only lowers confidence.
function inputClass(missing: boolean, extra = "", soft = false) {
  return [
    "h-10 w-full min-w-0 rounded-[var(--radius-control)] border bg-white px-3 text-[14px] text-ink-900",
    "placeholder:text-ink-400 transition-colors duration-150 focus:border-ink-900/40 focus:outline-none",
    !missing ? "border-ink-900/10" : soft ? "border-dashed border-ink-400" : "border-dashed border-sodium-ink/70 bg-sodium/[0.04]",
    extra,
  ].join(" ");
}

type FieldProps = {
  label: string;
  hint?: string | null;
  soft?: boolean; // flagged, but does not block confirming
  children: (props: { id: string; describedBy?: string; missing: boolean }) => ReactNode;
};

// A labelled input with an optional flag line underneath.
function Field({ label, hint, soft, children }: FieldProps) {
  const id = useId();
  const hintId = `${id}-hint`;
  return (
    <div className="min-w-0">
      <label htmlFor={id} className="mb-2 block text-[13px] text-ink-500">
        {label}
      </label>
      {children({ id, describedBy: hint ? hintId : undefined, missing: Boolean(hint) })}
      {hint && (
        <p id={hintId} className={`mt-2 text-[12px] ${soft ? "text-ink-500" : "text-sodium-ink"}`}>
          {hint}
        </p>
      )}
    </div>
  );
}

type Props = {
  draft: Draft;
  onChange: (next: Draft) => void;
  onConfirm: () => void;
  submitting: boolean;
  serverError: ServerError;
};

// The parsed PO as an editable form; unknown fields are flagged until filled in.
export function ConfirmCard({ draft, onChange, onConfirm, submitting, serverError }: Props) {
  const gaps = blockingGaps(draft);
  const flagged = new Set(gaps);
  if (serverError?.field) flagged.add(serverError.field);
  const hintFor = (field: string) =>
    serverError?.field === field ? serverError.message : flagged.has(field) ? gapHint(field) : null;

  const match = currentSupplierMatch(draft);
  const showEmail = !match;
  const supplierEdited = draft.supplierName.trim() !== draft.parsedSupplierName.trim();

  const set = (patch: Partial<Draft>) => onChange({ ...draft, ...patch });
  // Editing what identifies an item drops the product it was matched to.
  const setItem = (key: number, patch: Partial<ItemDraft>) =>
    set({
      items: draft.items.map((it) =>
        it.key !== key ? it : { ...it, ...patch, match: "sku" in patch || "name" in patch ? null : it.match },
      ),
    });

  return (
    <form
      className="rounded-[var(--radius-card)] border border-ink-900/[0.08] bg-white p-6"
      onSubmit={(e) => {
        e.preventDefault();
        if (gaps.length === 0 && !submitting) onConfirm();
      }}
      noValidate
    >
      <div className="flex items-baseline justify-between gap-4">
        <h2 className="text-[15px] font-medium text-ink-900">Check the PO before it is saved</h2>
        <span className={`shrink-0 font-mono text-[12px] whitespace-nowrap tabular-nums ${gaps.length ? "text-sodium-ink" : "text-ink-500"}`}>
          {gaps.length === 0 ? "Ready" : gaps.length === 1 ? "1 field to fill" : `${gaps.length} fields to fill`}
        </span>
      </div>

      <div className="mt-6 grid gap-4 sm:grid-cols-2">
        <Field label="PO number" hint={hintFor("po_number")}>
          {({ id, describedBy, missing }) => (
            <input
              id={id}
              value={draft.poNumber}
              onChange={(e) => set({ poNumber: e.target.value })}
              aria-invalid={missing}
              aria-describedby={describedBy}
              className={inputClass(missing, "font-mono")}
            />
          )}
        </Field>
        <Field
          label="Cargo ready date"
          soft
          hint={draft.readyDate ? null : "Not in your message: task dates will be estimates"}
        >
          {({ id, describedBy, missing }) => (
            <input
              id={id}
              type="date"
              value={draft.readyDate}
              onChange={(e) => set({ readyDate: e.target.value })}
              aria-describedby={describedBy}
              className={inputClass(missing, "font-mono tabular-nums", true)}
            />
          )}
        </Field>

        <div className="sm:col-span-2">
          <Field label="Supplier" hint={hintFor("supplier_name")}>
            {({ id, describedBy, missing }) => (
              <input
                id={id}
                value={draft.supplierName}
                onChange={(e) => set({ supplierName: e.target.value })}
                aria-invalid={missing}
                aria-describedby={describedBy}
                className={inputClass(missing)}
              />
            )}
          </Field>
          {draft.supplierName.trim() && (
            <p className="mt-2 flex items-center gap-2 text-[12px] text-ink-500">
              <span className={`size-1.5 shrink-0 rounded-full ${match ? "bg-clear" : "bg-ink-200"}`} />
              {match
                ? `Matches ${match.company ?? match.name}${match.company ? ` · ${match.name}` : ""}`
                : supplierEdited
                  ? "Checked against your contacts when you save"
                  : "No matching contact: saving adds them"}
            </p>
          )}
        </div>

        {showEmail && (
          <div className="sm:col-span-2">
            <Field
              label={needsSupplierEmail(draft) ? "Supplier email" : "Supplier email, if they are new"}
              hint={hintFor("supplier_email")}
            >
              {({ id, describedBy, missing }) => (
                <input
                  id={id}
                  type="email"
                  value={draft.supplierEmail}
                  onChange={(e) => set({ supplierEmail: e.target.value })}
                  aria-invalid={missing}
                  aria-describedby={describedBy}
                  className={inputClass(missing)}
                />
              )}
            </Field>
          </div>
        )}
      </div>

      <fieldset className="mt-8">
        <legend className="text-[13px] text-ink-500">Items</legend>
        <ul className="mt-2 divide-y divide-ink-900/[0.06]">
          {draft.items.map((item, i) => (
            <ItemRow
              key={item.key}
              item={item}
              index={i}
              hintFor={hintFor}
              onChange={(patch) => setItem(item.key, patch)}
              onRemove={draft.items.length > 1 ? () => set({ items: draft.items.filter((it) => it.key !== item.key) }) : null}
            />
          ))}
        </ul>
        <button
          type="button"
          onClick={() => set({ items: [...draft.items, emptyItem()] })}
          className="mt-2 inline-flex h-8 items-center gap-2 rounded-[var(--radius-control)] px-2 text-[13px] text-ink-500 transition-colors duration-150 hover:bg-ink-50 hover:text-ink-900"
        >
          <PlusIcon />
          Add item
        </button>
      </fieldset>

      <div className="mt-8 flex flex-col-reverse items-stretch gap-4 border-t border-ink-900/[0.06] pt-6 sm:flex-row sm:items-center sm:justify-between">
        <p role="status" className="text-[13px] text-sodium-ink">
          {serverError && !serverError.field ? serverError.message : ""}
        </p>
        <button
          type="submit"
          disabled={gaps.length > 0 || submitting}
          className="h-10 shrink-0 rounded-[var(--radius-control)] bg-ink-900 px-5 text-[14px] font-medium text-paper transition-[background-color,opacity,transform] duration-150 hover:bg-ink-700 active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:bg-ink-900"
        >
          {submitting ? "Creating shipment" : "Create shipment"}
        </button>
      </div>
    </form>
  );
}

type ItemRowProps = {
  item: ItemDraft;
  index: number;
  hintFor: (field: string) => string | null;
  onChange: (patch: Partial<ItemDraft>) => void;
  onRemove: (() => void) | null;
};

// One PO line: SKU, product name and quantity, with what it matched in the catalog.
function ItemRow({ item, index, hintFor, onChange, onRemove }: ItemRowProps) {
  const f = (name: string) => `items.${index}.${name}`;
  return (
    <li className="grid grid-cols-[minmax(0,1fr)_32px] gap-x-2 py-4 sm:grid-cols-[148px_minmax(0,1fr)_112px_32px] sm:items-start">
      <div className="col-span-1 grid gap-4 sm:col-span-3 sm:grid-cols-subgrid">
        <Field label="SKU" hint={hintFor(f("sku"))}>
          {({ id, describedBy, missing }) => (
            <input
              id={id}
              value={item.sku}
              onChange={(e) => onChange({ sku: e.target.value })}
              aria-invalid={missing}
              aria-describedby={describedBy}
              className={inputClass(missing, "font-mono")}
            />
          )}
        </Field>
        <Field label="Product" hint={hintFor(f("name"))}>
          {({ id, describedBy, missing }) => (
            <input
              id={id}
              value={item.name}
              onChange={(e) => onChange({ name: e.target.value })}
              aria-invalid={missing}
              aria-describedby={describedBy}
              className={inputClass(missing)}
            />
          )}
        </Field>
        <Field label="Units" hint={hintFor(f("quantity"))}>
          {({ id, describedBy, missing }) => (
            <input
              id={id}
              inputMode="numeric"
              value={item.quantity}
              onChange={(e) => onChange({ quantity: e.target.value.replace(/[,\s]/g, "") })}
              aria-invalid={missing}
              aria-describedby={describedBy}
              className={inputClass(missing, "text-right font-mono tabular-nums")}
            />
          )}
        </Field>
        <p className="font-mono text-[12px] text-ink-500 sm:col-span-3">
          {item.match ? `On file as ${item.match.sku} · ${item.match.name}` : item.sku.trim() ? "New product" : ""}
        </p>
      </div>
      {onRemove && (
        <button
          type="button"
          onClick={onRemove}
          aria-label={`Remove item ${index + 1}`}
          className="mt-7 grid size-8 place-items-center rounded-[var(--radius-control)] text-ink-400 transition-colors duration-150 hover:bg-ink-50 hover:text-ink-900"
        >
          <CloseIcon />
        </button>
      )}
    </li>
  );
}
