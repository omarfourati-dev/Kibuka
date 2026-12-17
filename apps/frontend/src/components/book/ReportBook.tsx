import { useState } from "react";
import { useTranslation } from "react-i18next";

const REASONS = ["inappropriate", "wrong_language", "broken", "other"] as const;

const FIELD =
  "w-full px-3 py-2 rounded-xl border-[1.5px] text-base focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-primary-text)]";
const FIELD_STYLE = {
  borderColor: "var(--color-border)",
  backgroundColor: "var(--color-surface)",
  color: "var(--color-text-primary)",
};

/** Problem mit einem KI-Buch melden — ohne Konto und ohne persönliche Daten. */
export function ReportBook({ bookId }: { bookId: string }) {
  const { t } = useTranslation();
  const [state, setState] = useState<"closed" | "open" | "sending" | "sent">(
    "closed",
  );
  const [reason, setReason] = useState<string>(REASONS[0]);
  const [message, setMessage] = useState("");
  const [failed, setFailed] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setFailed(false);
    setState("sending");
    try {
      const res = await fetch(
        `/api/v1/books/${encodeURIComponent(bookId)}/report`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ reason, message }),
        },
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setState("sent");
    } catch {
      setFailed(true);
      setState("open");
    }
  };

  if (state === "sent") {
    return (
      <p
        role="status"
        className="m-0 text-sm"
        style={{ color: "var(--color-text-secondary)" }}
      >
        {t("report.thanks")}
      </p>
    );
  }

  if (state === "closed") {
    return (
      <button
        type="button"
        onClick={() => setState("open")}
        className="self-start min-h-11 text-sm underline rounded focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-primary-text)]"
        style={{ color: "var(--color-text-secondary)" }}
      >
        {t("report.open")}
      </button>
    );
  }

  return (
    <form
      onSubmit={(e) => void submit(e)}
      className="flex flex-col gap-3 w-full max-w-md text-sm"
      style={{ color: "var(--color-text-primary)" }}
    >
      <label className="flex flex-col gap-1 font-semibold">
        {t("report.reason")}
        <select
          value={reason}
          onChange={(e) => setReason(e.target.value)}
          className={FIELD}
          style={FIELD_STYLE}
        >
          {REASONS.map((r) => (
            <option key={r} value={r}>
              {t(`report.reasons.${r}`)}
            </option>
          ))}
        </select>
      </label>
      <label className="flex flex-col gap-1 font-semibold">
        {t("report.message")}
        <textarea
          value={message}
          onChange={(e) => setMessage(e.target.value)}
          maxLength={1000}
          rows={3}
          className={FIELD}
          style={FIELD_STYLE}
        />
      </label>
      {failed && (
        <p
          role="alert"
          className="m-0 font-medium"
          style={{ color: "var(--color-error-text)" }}
        >
          {t("report.failed")}
        </p>
      )}
      <button
        type="submit"
        disabled={state === "sending"}
        className="self-start h-11 px-5 rounded-xl font-bold transition-colors duration-200 hover:bg-[var(--color-primary-dark)] disabled:opacity-60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 focus-visible:ring-[var(--color-primary-text)]"
        style={{
          backgroundColor: "var(--color-primary)",
          color: "var(--color-on-primary)",
        }}
      >
        {t("report.send")}
      </button>
    </form>
  );
}
