/** TDD RED: Die Verwaltung hieß „MyApp“ und verlinkte zwei Seiten ohne Route. */
import { expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { Sidebar } from "../Sidebar";

it("is branded as Kibuka and links only pages that exist", () => {
  render(
    <MemoryRouter>
      <Sidebar />
    </MemoryRouter>,
  );
  expect(screen.getByRole("link", { name: "Kibuka" })).toHaveAttribute(
    "href",
    "/",
  );
  const targets = screen
    .getAllByRole("link")
    .map((a) => a.getAttribute("href"));
  expect(targets).toContain("/app/admin/books");
  expect(targets).not.toContain("/app/ai");
  expect(targets).not.toContain("/app/agents");
});
