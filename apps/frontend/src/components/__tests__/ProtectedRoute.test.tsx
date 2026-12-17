/**
 * TDD RED: /app ist der Verwaltungsbereich aus der Vorlage („MyApp“,
 * Englisch) — jedes normale Elternkonto konnte ihn öffnen.
 */
import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Switch } from "react-router-dom";
import { useAuthStore } from "@omarsapp/shared-stores";
import { ProtectedRoute } from "../ProtectedRoute";

function open(role: "admin" | "owner" | "member" | null) {
  useAuthStore.setState({
    user: role && { id: "u1", email: "o@example.com", name: "O", role },
    isAuthenticated: role !== null,
    accessToken: role && "t",
  });
  render(
    <MemoryRouter initialEntries={["/app"]}>
      <Switch>
        <ProtectedRoute path="/app" adminOnly>
          <div>Verwaltung</div>
        </ProtectedRoute>
        <Route path="/login" render={() => <div>LoginTarget</div>} />
        <Route exact path="/" render={() => <div>HomeTarget</div>} />
      </Switch>
    </MemoryRouter>,
  );
}

describe("ProtectedRoute adminOnly", () => {
  it.each(["admin", "owner"] as const)("lets %s in", (role) => {
    open(role);
    expect(screen.getByText("Verwaltung")).toBeInTheDocument();
  });

  it("sends normal accounts to the home page", () => {
    open("member");
    expect(screen.getByText("HomeTarget")).toBeInTheDocument();
  });

  it("sends anonymous visitors to the login", () => {
    open(null);
    expect(screen.getByText("LoginTarget")).toBeInTheDocument();
  });
});
