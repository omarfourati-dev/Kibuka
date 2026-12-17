import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "../../../components/ui/Button";
import { Card } from "../../../components/ui/Card";
import { useAppLanguage } from "../../../hooks/useAppLanguage";
import { formatDate } from "../../../lib/locale";

export interface Draft {
  id: string;
  created_at: string;
  cover_image_url: string | null;
  titles: Record<string, string>;
  pages: {
    page_number: number;
    illustration_url: string | null;
    texts: Record<string, string>;
    audio: Record<string, string>;
  }[];
}

const LANGUAGES = [
  { code: "de", name: "Deutsch" },
  { code: "ar", name: "العربية" },
  { code: "fr", name: "Français" },
  { code: "en", name: "English" },
];

interface Props {
  draft: Draft;
  disabled: boolean;
  onApprove: () => void;
  onDiscard: () => void;
}

/** Ein KI-Entwurf zum Lesen: alle Seiten in allen Sprachen, mit Bild und Ton. */
export function DraftBook({ draft, disabled, onApprove, onDiscard }: Props) {
  const { t } = useTranslation();
  const lang = useAppLanguage();
  const [confirming, setConfirming] = useState(false);

  return (
    <li>
      <Card>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h3 className="m-0 text-base font-semibold">
              {draft.titles.de ?? draft.id}
            </h3>
            <div className="text-sm text-slate-600 dark:text-slate-300">
              {formatDate(draft.created_at, lang)}
            </div>
          </div>
          <div className="flex flex-wrap gap-2">
            {confirming ? (
              <>
                <Button
                  type="button"
                  variant="secondary"
                  onClick={() => setConfirming(false)}
                >
                  {t("common.cancel")}
                </Button>
                <Button
                  type="button"
                  variant="danger"
                  disabled={disabled}
                  onClick={onDiscard}
                >
                  {t("adminBooks.discardFinal")}
                </Button>
              </>
            ) : (
              <>
                <Button
                  type="button"
                  variant="secondary"
                  onClick={() => setConfirming(true)}
                >
                  {t("adminBooks.discard")}
                </Button>
                <Button type="button" disabled={disabled} onClick={onApprove}>
                  {t("adminBooks.approve")}
                </Button>
              </>
            )}
          </div>
        </div>

        <details className="mt-4">
          <summary className="cursor-pointer font-medium">
            {t("adminBooks.read")}
          </summary>
          <div className="flex flex-col gap-6 mt-4">
            <Texts
              image={draft.cover_image_url}
              label={t("adminBooks.cover")}
              texts={draft.titles}
            />
            {draft.pages.map((page) => (
              <Texts
                key={page.page_number}
                image={page.illustration_url}
                label={t("adminBooks.page", { number: page.page_number })}
                texts={page.texts}
                audio={page.audio}
              />
            ))}
          </div>
        </details>
      </Card>
    </li>
  );
}

function Texts({
  image,
  label,
  texts,
  audio = {},
}: {
  image: string | null;
  label: string;
  texts: Record<string, string>;
  audio?: Record<string, string>;
}) {
  return (
    <section className="grid gap-4 sm:grid-cols-[12rem_1fr]">
      <div>
        <h4 className="text-sm font-semibold mt-0 mb-2">{label}</h4>
        {image && (
          <img
            src={image}
            alt={label}
            loading="lazy"
            className="w-full rounded-xl"
          />
        )}
      </div>
      <dl className="flex flex-col gap-3 m-0 min-w-0">
        {LANGUAGES.filter(({ code }) => texts[code]).map(({ code, name }) => (
          <div key={code} lang={code} dir={code === "ar" ? "rtl" : "ltr"}>
            <dt className="text-xs text-slate-600 dark:text-slate-300">
              {name}
            </dt>
            <dd className="m-0">{texts[code]}</dd>
            {audio[code] && (
              <audio
                controls
                preload="none"
                src={audio[code]}
                aria-label={`${label} – ${name}`}
                className="mt-1 h-8 w-full max-w-xs"
              />
            )}
          </div>
        ))}
      </dl>
    </section>
  );
}
