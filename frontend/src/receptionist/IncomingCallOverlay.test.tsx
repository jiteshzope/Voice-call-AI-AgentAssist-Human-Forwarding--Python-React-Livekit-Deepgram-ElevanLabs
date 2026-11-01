import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { IncomingCallOverlay, secondsLeft } from "./IncomingCallOverlay";
import { ReceptionistCallCtx, type CallCtx, type Offer } from "./ReceptionistCallContext";

const OFFER: Offer = {
  call_id: "c1",
  handoff_id: "h1",
  business_id: "b1",
  business_name: "Müller Haustechnik GmbH",
  preferred_language: "hi",
  customer_concern: "Wants a quote for a new boiler",
  reason: "Caller asked for a person",
  customer_phone_number: "+494066969103",
  offer_expires_at: new Date(Date.now() + 15_000).toISOString(),
};

function renderWith(partial: Partial<CallCtx>) {
  const value: CallCtx = {
    offer: null,
    active: null,
    notice: null,
    muted: false,
    accept: vi.fn().mockResolvedValue(undefined),
    decline: vi.fn().mockResolvedValue(undefined),
    endCall: vi.fn(),
    toggleMute: vi.fn(),
    dismiss: vi.fn(),
    refreshContext: vi.fn(),
    ...partial,
  };
  render(
    <ReceptionistCallCtx.Provider value={value}>
      <IncomingCallOverlay />
    </ReceptionistCallCtx.Provider>,
  );
  return value;
}

describe("IncomingCallOverlay", () => {
  it("shows business, language, concern and countdown with green/red buttons", async () => {
    const ctx = renderWith({ offer: OFFER });
    expect(screen.getByRole("alertdialog", { name: "Incoming call" })).toBeInTheDocument();
    expect(screen.getByTestId("incoming-business")).toHaveTextContent("Müller Haustechnik GmbH");
    expect(screen.getByTestId("incoming-language")).toHaveTextContent("Hindi");
    expect(screen.getByTestId("incoming-concern")).toHaveTextContent("Wants a quote for a new boiler");
    expect(screen.getByTestId("incoming-countdown")).toHaveTextContent(/Offer expires in 1[45]s/);

    await userEvent.click(screen.getByRole("button", { name: "Accept call" }));
    expect(ctx.accept).toHaveBeenCalledOnce();
    await userEvent.click(screen.getByRole("button", { name: "Decline call" }));
    expect(ctx.decline).toHaveBeenCalledOnce();
  });

  it("renders nothing without an offer and shows notices as a toast", () => {
    renderWith({ notice: "The call was taken by someone else or the offer expired." });
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("taken by someone else");
  });

  it("computes the remaining seconds", () => {
    const now = Date.parse("2026-11-01T10:00:00Z");
    expect(secondsLeft({ ...OFFER, offer_expires_at: "2026-11-01T10:00:20Z" }, now)).toBe(20);
    expect(secondsLeft({ ...OFFER, offer_expires_at: "2026-11-01T09:59:00Z" }, now)).toBe(0);
    expect(secondsLeft({ ...OFFER, offer_expires_at: null }, now)).toBeNull();
  });
});
