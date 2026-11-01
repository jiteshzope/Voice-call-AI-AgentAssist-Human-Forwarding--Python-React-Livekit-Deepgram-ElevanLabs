import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { AppRoutes } from "../App";

describe("Layout navigation", () => {
  it("renders the three role links", () => {
    render(
      <MemoryRouter>
        <AppRoutes />
      </MemoryRouter>,
    );
    const nav = screen.getByRole("navigation", { name: "Main" });
    for (const label of ["Admin", "Business", "Receptionist"]) {
      expect(nav).toContainElement(screen.getByRole("link", { name: label }));
    }
  });
});
