/** TDD RED: Am Handy nahm die Seitenleiste 256 von 320 px — Bücher ließen sich nicht lesen. */
import { expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { AppLayout } from "../AppLayout";

it("hides the sidebar on small screens", () => {
  render(
    <MemoryRouter>
      <AppLayout>Inhalt</AppLayout>
    </MemoryRouter>,
  );
  const sidebar = screen.getByRole("complementary").parentElement;
  expect(sidebar).toHaveClass("hidden", "md:block");
  expect(screen.getByRole("main")).toHaveClass("min-w-0");
});
