import type { ReactNode } from "react";
import { formatDateHeading, groupByDate, type SlotView } from "../lib/types";

interface Props {
  slots: SlotView[];
  emptyText?: string;
  /** Actions rendered at the end of each slot row */
  renderActions?: (slot: SlotView) => ReactNode;
}

export function SlotStatusBadge({ slot }: { slot: SlotView }) {
  if (slot.status === "available") {
    return <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-xs font-medium text-emerald-700">Available</span>;
  }
  return (
    <span className="rounded-full bg-amber-50 px-2 py-0.5 text-xs font-medium text-amber-800">
      Booked{slot.booking ? ` · ${slot.booking.customer_name}` : ""}
    </span>
  );
}

/** Slots sectioned under date headings, in chronological order. */
export function SlotList({ slots, emptyText = "No appointment slots yet.", renderActions }: Props) {
  if (slots.length === 0) {
    return <p className="rounded-lg border border-dashed border-slate-300 p-6 text-center text-sm text-slate-500">{emptyText}</p>;
  }
  return (
    <div className="space-y-5">
      {groupByDate(slots).map((group) => (
        <section key={group.date} aria-label={formatDateHeading(group.date)} data-testid={`slot-group-${group.date}`}>
          <h3 className="mb-2 text-sm font-semibold text-slate-700">{formatDateHeading(group.date)}</h3>
          <ul className="divide-y divide-slate-100 rounded-xl border border-slate-200 bg-white">
            {group.slots.map((slot) => (
              <li
                key={slot.id}
                data-testid={`slot-${slot.id}`}
                data-slot-time={`${slot.start_time}-${slot.end_time}`}
                className="flex flex-wrap items-center justify-between gap-3 px-4 py-3"
              >
                <div className="flex flex-wrap items-center gap-3">
                  <span className="font-mono text-sm font-medium tabular-nums">
                    {slot.start_time}–{slot.end_time}
                  </span>
                  <SlotStatusBadge slot={slot} />
                  {slot.booking && (
                    <span className="text-xs text-slate-500">
                      {slot.booking.customer_email} · {slot.booking.customer_phone}
                      {slot.booking.booked_by_name ? ` · by ${slot.booking.booked_by_name}` : ""}
                    </span>
                  )}
                </div>
                {renderActions && <div className="flex items-center gap-2">{renderActions(slot)}</div>}
              </li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
}
