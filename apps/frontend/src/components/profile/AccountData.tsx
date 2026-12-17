import { useState } from "react";
import { useHistory } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { getAuthHeaders } from "@omarsapp/shared-stores";
import { logout } from "../../lib/session";

const BUTTON =
  "self-start h-11 px-4 rounded-xl text-[15px] font-bold border-2 transition-colors duration-200 hover:bg-[var(--color-surface)] disabled:opacity-60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 focus-visible:ring-[var(--color-primary-text)]";
const NEUTRAL = {
  borderColor: "var(--color-border)",
  color: "var(--color-text-primary)",
};
const DANGER = {
  borderColor: "var(--color-error-text)",
  color: "var(--color-error-text)",
};

/** Auskunft und Löschung durch die Eltern selbst (DSGVO Art. 15, 17, 20). */
export function AccountData() {
  const { t } = useTranslation();
  const history = useHistory();
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const run = async (action: () => Promise<void>, failure: string) => {
    setError(null);
    setBusy(true);
    try {
      await action();
    } catch {
      setError(failure);
    } finally {
      setBusy(false);
    }
  };

  const download = () =>
    run(async () => {
      const res = await fetch("/api/v1/users/me/export", {
        headers: getAuthHeaders(),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const url = URL.createObjectURL(await res.blob());
      const link = document.createElement("a");
      link.href = url;
      link.download = "kibuka-daten.json";
      link.click();
      URL.revokeObjectURL(url);
    }, t("profile.exportFailed"));

  const deleteAccount = () =>
    run(async () => {
      const res = await fetch("/api/v1/users/me", {
        method: "DELETE",
        headers: getAuthHeaders(),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      await logout();
      history.replace("/");
    }, t("profile.deleteFailed"));

  return (
    <section
      aria-labelledby="account-data-heading"
      className="flex flex-col gap-3 rounded-2xl p-6"
      style={{ backgroundColor: "var(--color-surface-raised)" }}
    >
      <h2
        id="account-data-heading"
        className="font-semibold"
        style={{ color: "var(--color-text-primary)" }}
      >
        {t("profile.dataTitle")}
      </h2>
      <p
        className="m-0 text-sm"
        style={{ color: "var(--color-text-secondary)" }}
      >
        {t("profile.dataText")}
      </p>
      <button
        type="button"
        disabled={busy}
        onClick={() => void download()}
        className={BUTTON}
        style={NEUTRAL}
      >
        {t("profile.exportData")}
      </button>

      {confirming ? (
        <>
          <p
            className="m-0 text-sm font-medium"
            style={{ color: "var(--color-text-primary)" }}
          >
            {t("profile.deleteWarning")}
          </p>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={() => setConfirming(false)}
              className={BUTTON}
              style={NEUTRAL}
            >
              {t("common.cancel")}
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => void deleteAccount()}
              className={BUTTON}
              style={DANGER}
            >
              {t("profile.deleteFinal")}
            </button>
          </div>
        </>
      ) : (
        <button
          type="button"
          onClick={() => setConfirming(true)}
          className={BUTTON}
          style={DANGER}
        >
          {t("profile.deleteAccount")}
        </button>
      )}

      {error && (
        <p
          role="alert"
          className="m-0 text-sm font-medium"
          style={{ color: "var(--color-error-text)" }}
        >
          {error}
        </p>
      )}
    </section>
  );
}
