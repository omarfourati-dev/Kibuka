/**
 * TDD RED: Auskunft und Löschung (DSGVO Art. 15/17/20) gab es nur in der API
 * bzw. versteckt im englischen Vorlagen-Bereich — Eltern konnten ihr Konto
 * nicht selbst löschen.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Switch } from "react-router-dom";
import { useAuthStore } from "@omarsapp/shared-stores";
import { AccountData } from "../AccountData";

function renderIt() {
  return render(
    <MemoryRouter initialEntries={["/profile"]}>
      <Switch>
        <Route exact path="/profile" component={AccountData} />
        <Route exact path="/" render={() => <div>HomeTarget</div>} />
      </Switch>
    </MemoryRouter>,
  );
}

const deleteCalls = () =>
  vi
    .mocked(fetch)
    .mock.calls.filter(([, init]) => init?.method === "DELETE")
    .map(([url]) => String(url));

describe("AccountData", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn());
    useAuthStore.setState({
      user: { id: "u1", email: "o@example.com", name: "O", role: "member" },
      isAuthenticated: true,
      accessToken: "tok",
    });
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("downloads everything Kibuka stores as a JSON file", async () => {
    vi.mocked(fetch).mockResolvedValue(
      new Response('{"user":{"id":"u1"}}', { status: 200 }),
    );
    URL.createObjectURL = vi.fn(() => "blob:kibuka");
    URL.revokeObjectURL = vi.fn();
    let saved = "";
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      saved = this.download;
    });

    renderIt();
    fireEvent.click(
      screen.getByRole("button", { name: "Meine Daten herunterladen" }),
    );

    await waitFor(() => expect(saved).toBe("kibuka-daten.json"));
    const [url, init] = vi.mocked(fetch).mock.calls[0];
    expect(url).toBe("/api/v1/users/me/export");
    expect(init?.headers).toMatchObject({ Authorization: "Bearer tok" });
  });

  it("says so when the download fails", async () => {
    vi.mocked(fetch).mockResolvedValue(new Response("", { status: 500 }));
    renderIt();
    fireEvent.click(
      screen.getByRole("button", { name: "Meine Daten herunterladen" }),
    );
    expect(await screen.findByRole("alert")).toBeInTheDocument();
  });

  it("deletes nothing before the second confirmation", () => {
    renderIt();
    fireEvent.click(screen.getByRole("button", { name: "Konto löschen" }));
    expect(screen.getByText(/nicht rückgängig/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Abbrechen" }));
    expect(screen.queryByText(/nicht rückgängig/)).not.toBeInTheDocument();
    expect(fetch).not.toHaveBeenCalled();
  });

  it("deletes the account, signs out and leaves the page", async () => {
    vi.mocked(fetch).mockResolvedValue(new Response(null, { status: 204 }));
    renderIt();
    fireEvent.click(screen.getByRole("button", { name: "Konto löschen" }));
    fireEvent.click(screen.getByRole("button", { name: "Endgültig löschen" }));

    expect(await screen.findByText("HomeTarget")).toBeInTheDocument();
    expect(deleteCalls()).toEqual(["/api/v1/users/me"]);
    expect(useAuthStore.getState().isAuthenticated).toBe(false);
  });

  it("keeps the user signed in and explains when deletion fails", async () => {
    vi.mocked(fetch).mockResolvedValue(new Response("", { status: 502 }));
    renderIt();
    fireEvent.click(screen.getByRole("button", { name: "Konto löschen" }));
    fireEvent.click(screen.getByRole("button", { name: "Endgültig löschen" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      /nicht gelöscht/,
    );
    expect(useAuthStore.getState().isAuthenticated).toBe(true);
  });
});
