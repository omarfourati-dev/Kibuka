/** TDD RED: Eltern konnten ein misslungenes KI-Buch nicht melden. */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ReportBook } from "../ReportBook";

describe("ReportBook", () => {
  beforeEach(() => vi.stubGlobal("fetch", vi.fn()));
  afterEach(() => vi.unstubAllGlobals());

  function open() {
    render(<ReportBook bookId="b1" />);
    fireEvent.click(screen.getByRole("button", { name: "Problem melden" }));
  }

  it("stays out of the way until it is needed", () => {
    render(<ReportBook bookId="b1" />);
    expect(screen.queryByLabelText("Was stimmt nicht?")).toBeNull();
  });

  it("sends reason and message and says thank you", async () => {
    vi.mocked(fetch).mockResolvedValue(new Response(null, { status: 204 }));
    open();
    fireEvent.change(screen.getByLabelText("Was stimmt nicht?"), {
      target: { value: "wrong_language" },
    });
    fireEvent.change(screen.getByLabelText("Genauer (freiwillig)"), {
      target: { value: "Seite 2 ist Englisch" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Absenden" }));

    expect(await screen.findByRole("status")).toHaveTextContent(/Danke/);
    const [url, init] = vi.mocked(fetch).mock.calls[0];
    expect(url).toBe("/api/v1/books/b1/report");
    expect(JSON.parse(String(init?.body))).toEqual({
      reason: "wrong_language",
      message: "Seite 2 ist Englisch",
    });
  });

  it("keeps the text when sending fails", async () => {
    vi.mocked(fetch).mockResolvedValue(new Response("", { status: 429 }));
    open();
    fireEvent.change(screen.getByLabelText("Genauer (freiwillig)"), {
      target: { value: "Wichtig" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Absenden" }));
    await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
    expect(screen.getByLabelText("Genauer (freiwillig)")).toHaveValue(
      "Wichtig",
    );
  });
});
