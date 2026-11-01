import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ApiError } from "../lib/api";
import type { SlotView } from "../lib/types";
import { BookingModal } from "./BookingModal";

const SLOT: SlotView = {
  id: "s1",
  date: "2026-12-01",
  start_time: "09:00",
  end_time: "09:30",
  start_at: "2026-12-01T08:00:00Z",
  end_at: "2026-12-01T08:30:00Z",
  status: "available",
  booking: null,
};

describe("BookingModal", () => {
  it("prefills initial values and submits them", async () => {
    const onSubmit = vi.fn().mockResolvedValue(undefined);
    render(
      <BookingModal
        slot={SLOT}
        initial={{ customer_name: "Max Mustermann", customer_phone: "+4915112345678" }}
        onSubmit={onSubmit}
        onClose={() => {}}
      />,
    );
    expect(screen.getByLabelText("Customer name")).toHaveValue("Max Mustermann");
    expect(screen.getByLabelText("Phone")).toHaveValue("+4915112345678");
    await userEvent.type(screen.getByLabelText("Email"), "max@example.com");
    await userEvent.click(screen.getByRole("button", { name: "Confirm booking" }));
    expect(onSubmit).toHaveBeenCalledWith(
      expect.objectContaining({ customer_name: "Max Mustermann", customer_email: "max@example.com" }),
    );
  });

  it("shows field errors from a 422 response", async () => {
    const onSubmit = vi.fn().mockRejectedValue(
      new ApiError(422, [{ loc: ["body", "customer_email"], msg: "value is not a valid email address" }]),
    );
    render(<BookingModal slot={SLOT} onSubmit={onSubmit} onClose={() => {}} />);
    await userEvent.click(screen.getByRole("button", { name: "Confirm booking" }));
    await waitFor(() => expect(screen.getByText("value is not a valid email address")).toBeInTheDocument());
    expect(screen.getByLabelText("Email")).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByRole("alert")).toHaveTextContent("Please correct the highlighted fields");
  });
});
