import { useEffect, useRef, useState, type FormEvent } from "react";
import { ApiError } from "../lib/api";
import { formatDateHeading, type SlotView } from "../lib/types";

export interface BookingFormValues {
  customer_name: string;
  customer_email: string;
  customer_phone: string;
  notes: string;
  preferred_language?: string | null;
}

interface Props {
  slot: SlotView | null;
  initial?: Partial<BookingFormValues>;
  onSubmit: (values: BookingFormValues) => Promise<void>;
  onClose: () => void;
}

export function BookingModal({ slot, initial, onSubmit, onClose }: Props) {
  const ref = useRef<HTMLDialogElement>(null);
  const [values, setValues] = useState<BookingFormValues>({
    customer_name: "",
    customer_email: "",
    customer_phone: "",
    notes: "",
  });
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (slot) {
      setValues({
        customer_name: initial?.customer_name ?? "",
        customer_email: initial?.customer_email ?? "",
        customer_phone: initial?.customer_phone ?? "",
        notes: initial?.notes ?? "",
        preferred_language: initial?.preferred_language ?? null,
      });
      setFieldErrors({});
      setError(null);
      const dialog = ref.current;
      if (dialog && !dialog.open) {
        if (typeof dialog.showModal === "function") dialog.showModal();
        else dialog.setAttribute("open", "");
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [slot?.id]);

  if (!slot) return null;

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setFieldErrors({});
    try {
      await onSubmit(values);
    } catch (err) {
      if (err instanceof ApiError) {
        const fields = err.fieldErrors();
        setFieldErrors(fields);
        setError(Object.keys(fields).length ? "Please correct the highlighted fields" : err.message);
      } else {
        setError("Could not book the slot");
      }
    } finally {
      setBusy(false);
    }
  }

  const field = (key: keyof BookingFormValues, label: string, type = "text") => (
    <div>
      <label className="label" htmlFor={`bk-${key}`}>
        {label}
      </label>
      <input
        id={`bk-${key}`}
        type={type}
        className="input"
        value={(values[key] as string) ?? ""}
        onChange={(e) => setValues((v) => ({ ...v, [key]: e.target.value }))}
        aria-invalid={Boolean(fieldErrors[key])}
        aria-describedby={fieldErrors[key] ? `bk-${key}-error` : undefined}
      />
      {fieldErrors[key] && (
        <p id={`bk-${key}-error`} className="mt-1 text-xs text-rose-600">
          {fieldErrors[key]}
        </p>
      )}
    </div>
  );

  return (
    <dialog
      ref={ref}
      aria-labelledby="booking-title"
      className="m-auto w-full max-w-md rounded-xl p-0 shadow-xl backdrop:bg-slate-900/40"
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
    >
      <form className="space-y-4 p-6" onSubmit={submit} noValidate>
        <div>
          <h2 id="booking-title" className="text-lg font-semibold">
            Book appointment
          </h2>
          <p className="text-sm text-slate-500">
            {formatDateHeading(slot.date)}, {slot.start_time}–{slot.end_time}
          </p>
        </div>
        {field("customer_name", "Customer name")}
        {field("customer_email", "Email", "email")}
        {field("customer_phone", "Phone", "tel")}
        <div>
          <label className="label" htmlFor="bk-notes">
            Notes
          </label>
          <textarea
            id="bk-notes"
            rows={2}
            className="input"
            value={values.notes}
            onChange={(e) => setValues((v) => ({ ...v, notes: e.target.value }))}
          />
          {fieldErrors.notes && <p className="mt-1 text-xs text-rose-600">{fieldErrors.notes}</p>}
        </div>
        {error && (
          <p role="alert" className="rounded-lg bg-rose-50 px-3 py-2 text-sm text-rose-700">
            {error}
          </p>
        )}
        <div className="flex justify-end gap-2">
          <button type="button" className="btn-secondary" onClick={onClose}>
            Cancel
          </button>
          <button type="submit" className="btn-primary" disabled={busy}>
            Confirm booking
          </button>
        </div>
      </form>
    </dialog>
  );
}
