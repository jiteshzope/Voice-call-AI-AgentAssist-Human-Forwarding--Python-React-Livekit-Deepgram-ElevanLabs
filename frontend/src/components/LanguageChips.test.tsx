import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { matchingLanguages } from "../lib/languages";
import { LanguageBadges, LanguageChips } from "./LanguageChips";

function Harness() {
  const [value, setValue] = useState<string[]>(["en"]);
  return (
    <>
      <LanguageChips value={value} onChange={setValue} />
      <output data-testid="value">{value.join(",")}</output>
    </>
  );
}

describe("LanguageChips", () => {
  it("toggles languages on and off", async () => {
    render(<Harness />);
    const french = screen.getByRole("checkbox", { name: /French/ });
    expect(french).toHaveAttribute("aria-checked", "false");
    await userEvent.click(french);
    expect(screen.getByTestId("value")).toHaveTextContent("en,fr");
    await userEvent.click(screen.getByRole("checkbox", { name: /English/ }));
    expect(screen.getByTestId("value")).toHaveTextContent("fr");
  });

  it("marks languages that match the business", () => {
    render(<LanguageBadges codes={["de", "fr"]} highlight={matchingLanguages(["de", "fr"], ["de", "en"])} />);
    expect(screen.getByText("German").parentElement ?? screen.getByText("German")).toBeTruthy();
    expect(screen.getAllByLabelText("matches")).toHaveLength(1);
  });
});

describe("matchingLanguages", () => {
  it("returns the intersection in receptionist order", () => {
    expect(matchingLanguages(["en", "hi"], ["de", "en", "hi", "es"])).toEqual(["en", "hi"]);
    expect(matchingLanguages(["fr"], ["de", "en"])).toEqual([]);
  });
});
