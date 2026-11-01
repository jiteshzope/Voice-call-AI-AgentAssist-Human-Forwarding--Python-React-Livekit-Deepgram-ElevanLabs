import { render, screen } from "@testing-library/react";
import { highlight } from "./KnowledgeSearch";

describe("highlight", () => {
  it("marks query terms case-insensitively", () => {
    render(<p>{highlight("The emergency call-out fee is 89 EUR.", "Emergency fee")}</p>);
    const marks = screen.getAllByText((_, el) => el?.tagName === "MARK");
    expect(marks.map((m) => m.textContent)).toEqual(["emergency", "fee"]);
  });

  it("returns the text unchanged for short queries", () => {
    expect(highlight("abc", "a")).toEqual(["abc"]);
  });
});
