/** TDD RED: Admins konnten ein schlechtes Buch nicht offline nehmen. */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import Books from "../Books";

const BOOKS = {
  total: 2,
  items: [
    {
      id: "b1",
      title: "Der Löwe",
      published_at: "2026-12-17T06:00:00Z",
      is_daily_book: true,
      reports: [
        {
          id: "r1",
          reason: "inappropriate",
          message: "Seite 3 ist zu gruselig",
          created_at: "2026-12-17T09:00:00Z",
        },
      ],
    },
    {
      id: "b2",
      title: "Die Ente",
      published_at: "2026-12-16T06:00:00Z",
      is_daily_book: false,
      reports: [],
    },
  ],
};

const DRAFT = {
  id: "neu",
  created_at: "2026-12-18T06:00:00Z",
  cover_image_url: null,
  titles: { de: "Die Maus", fr: "La souris" },
  pages: [
    {
      page_number: 1,
      illustration_url: null,
      texts: { de: "Die Maus lacht.", fr: "La souris rit." },
      audio: { de: "https://example.com/de.mp3" },
    },
  ],
};

function mockApi(list: () => Response, drafts: unknown[] = []) {
  vi.mocked(fetch).mockImplementation((url, init) =>
    Promise.resolve(
      init?.method !== "GET"
        ? new Response(null, { status: 204 })
        : String(url).includes("/drafts")
          ? Response.json({ items: drafts })
          : list(),
    ),
  );
}

const writes = () =>
  vi
    .mocked(fetch)
    .mock.calls.filter(([, init]) => init?.method !== "GET")
    .map(([url, init]) => `${init?.method} ${String(url)}`);

function renderBooks() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <Books />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const row = async (title: string) =>
  (await screen.findByText(title)).closest("li") as HTMLElement;

const draftRow = async (title: string) =>
  (await screen.findByRole("heading", { name: title })).closest(
    "li",
  ) as HTMLElement;

describe("Admin – Bücher", () => {
  beforeEach(() => vi.stubGlobal("fetch", vi.fn()));
  afterEach(() => vi.unstubAllGlobals());

  it("shows open reports at the book", async () => {
    mockApi(() => Response.json(BOOKS));
    renderBooks();
    const lion = within(await row("Der Löwe"));
    expect(lion.getByText(/Nicht für Kinder geeignet/)).toBeInTheDocument();
    expect(lion.getByText(/zu gruselig/)).toBeInTheDocument();
  });

  it("withdraws a book only after a second confirmation", async () => {
    mockApi(() => Response.json(BOOKS));
    renderBooks();
    const duck = within(await row("Die Ente"));
    fireEvent.click(duck.getByRole("button", { name: "Zurückziehen" }));
    expect(writes()).toEqual([]);
    fireEvent.click(
      duck.getByRole("button", { name: "Wirklich zurückziehen" }),
    );
    await waitFor(() =>
      expect(writes()).toEqual(["DELETE /api/v1/admin/books/b2"]),
    );
  });

  it("dismisses reports that were checked", async () => {
    mockApi(() => Response.json(BOOKS));
    renderBooks();
    const lion = within(await row("Der Löwe"));
    fireEvent.click(lion.getByRole("button", { name: "Meldungen erledigt" }));
    await waitFor(() =>
      expect(writes()).toEqual(["POST /api/v1/admin/books/b1/reports/dismiss"]),
    );
  });

  it("lets the admin read a waiting book in every language", async () => {
    mockApi(() => Response.json(BOOKS), [DRAFT]);
    renderBooks();
    expect(
      await screen.findByRole("heading", { name: "Wartet auf deine Freigabe" }),
    ).toBeInTheDocument();
    const draft = within(await draftRow("Die Maus"));
    expect(draft.getByText("Die Maus lacht.")).toBeInTheDocument();
    const french = draft.getByText("La souris rit.");
    expect(french.closest("[lang]")).toHaveAttribute("lang", "fr");
  });

  it("publishes a waiting book", async () => {
    mockApi(() => Response.json(BOOKS), [DRAFT]);
    renderBooks();
    const draft = within(await draftRow("Die Maus"));
    fireEvent.click(draft.getByRole("button", { name: "Freigeben" }));
    await waitFor(() =>
      expect(writes()).toEqual(["POST /api/v1/admin/books/neu/approve"]),
    );
  });

  it("discards a waiting book only after a second confirmation", async () => {
    mockApi(() => Response.json(BOOKS), [DRAFT]);
    renderBooks();
    const draft = within(await draftRow("Die Maus"));
    fireEvent.click(draft.getByRole("button", { name: "Verwerfen" }));
    expect(writes()).toEqual([]);
    fireEvent.click(draft.getByRole("button", { name: "Wirklich verwerfen" }));
    await waitFor(() =>
      expect(writes()).toEqual(["DELETE /api/v1/admin/books/neu"]),
    );
  });

  it("shows no review section when nothing waits", async () => {
    mockApi(() => Response.json(BOOKS));
    renderBooks();
    await row("Der Löwe");
    expect(screen.queryByText("Wartet auf deine Freigabe")).toBeNull();
  });

  it("shows an error and an empty state", async () => {
    mockApi(() => new Response("", { status: 500 }));
    renderBooks();
    expect(await screen.findByRole("alert")).toBeInTheDocument();
  });

  it("says when there is no book yet", async () => {
    mockApi(() => Response.json({ items: [], total: 0 }));
    renderBooks();
    expect(
      await screen.findByText("Noch keine Bücher veröffentlicht."),
    ).toBeInTheDocument();
  });
});
