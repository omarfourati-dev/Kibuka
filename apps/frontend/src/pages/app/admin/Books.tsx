import { useState } from "react";
import { useTranslation } from "react-i18next";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiClient } from "@omarsapp/shared-api";
import { Button } from "../../../components/ui/Button";
import { Card } from "../../../components/ui/Card";
import { useAppLanguage } from "../../../hooks/useAppLanguage";
import { usePageTitle } from "../../../hooks/usePageTitle";
import { formatDate } from "../../../lib/locale";
import { DraftBook, type Draft } from "./DraftBook";

interface AdminBook {
  id: string;
  title: string;
  published_at: string;
  is_daily_book: boolean;
  reports: {
    id: string;
    reason: string;
    message: string | null;
    created_at: string;
  }[];
}

const QUERY_KEY = ["admin", "books"];
const DRAFTS_KEY = [...QUERY_KEY, "drafts"];

/** Bücher prüfen: Entwürfe freigeben, Meldungen lesen, Bücher offline nehmen. */
export default function Books() {
  const { t } = useTranslation();
  const lang = useAppLanguage();
  const queryClient = useQueryClient();
  const [confirmId, setConfirmId] = useState<string | null>(null);
  usePageTitle(t("adminBooks.title"));

  const { data, isLoading, isError } = useQuery({
    queryKey: QUERY_KEY,
    queryFn: () =>
      apiClient.get<{ items: AdminBook[]; total: number }>(
        "/admin/books?page_size=100",
      ),
  });
  const drafts = useQuery({
    queryKey: DRAFTS_KEY,
    queryFn: () => apiClient.get<{ items: Draft[] }>("/admin/books/drafts"),
  });
  const action = useMutation({
    mutationFn: (run: () => Promise<unknown>) => run(),
    onSettled: () => {
      setConfirmId(null);
      void queryClient.invalidateQueries({ queryKey: QUERY_KEY });
    },
  });

  return (
    <div className="p-4 sm:p-6 max-w-4xl mx-auto text-slate-900 dark:text-white">
      <h1 className="text-2xl font-bold mb-1">{t("adminBooks.title")}</h1>
      <p className="text-sm text-slate-600 dark:text-slate-300 mb-6">
        {t("adminBooks.intro")}
      </p>

      {(isError || drafts.isError || action.isError) && (
        <p
          role="alert"
          className="mb-4 text-sm font-medium text-red-700 dark:text-red-300"
        >
          {t("adminBooks.failed")}
        </p>
      )}
      {isLoading && (
        <div
          role="status"
          aria-label={t("common.loading")}
          className="h-24 rounded-xl animate-pulse bg-slate-200 dark:bg-slate-800"
        />
      )}
      {!!drafts.data?.items.length && (
        <section className="mb-8">
          <h2 className="text-lg font-semibold mb-1">
            {t("adminBooks.waiting")}
          </h2>
          <p className="text-sm text-slate-600 dark:text-slate-300 mb-3">
            {t("adminBooks.waitingHint")}
          </p>
          <ul className="flex flex-col gap-3 m-0 p-0 list-none">
            {drafts.data.items.map((draft) => (
              <DraftBook
                key={draft.id}
                draft={draft}
                disabled={action.isPending}
                onApprove={() =>
                  action.mutate(() =>
                    apiClient.post(`/admin/books/${draft.id}/approve`),
                  )
                }
                onDiscard={() =>
                  action.mutate(() =>
                    apiClient.delete(`/admin/books/${draft.id}`),
                  )
                }
              />
            ))}
          </ul>
        </section>
      )}
      {data?.items.length === 0 && <p>{t("adminBooks.empty")}</p>}

      <ul className="flex flex-col gap-3 m-0 p-0 list-none">
        {data?.items.map((book) => (
          <li key={book.id}>
            <Card>
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <div className="font-semibold">{book.title}</div>
                  <div className="text-sm text-slate-600 dark:text-slate-300">
                    {formatDate(book.published_at, lang)}
                    {book.is_daily_book && ` · ${t("hero.badge")}`}
                  </div>
                </div>
                <div className="flex flex-wrap gap-2">
                  {book.reports.length > 0 && (
                    <Button
                      type="button"
                      variant="secondary"
                      disabled={action.isPending}
                      onClick={() =>
                        action.mutate(() =>
                          apiClient.post(
                            `/admin/books/${book.id}/reports/dismiss`,
                          ),
                        )
                      }
                    >
                      {t("adminBooks.dismiss")}
                    </Button>
                  )}
                  {confirmId === book.id ? (
                    <>
                      <Button
                        type="button"
                        variant="secondary"
                        onClick={() => setConfirmId(null)}
                      >
                        {t("common.cancel")}
                      </Button>
                      <Button
                        type="button"
                        variant="danger"
                        disabled={action.isPending}
                        onClick={() =>
                          action.mutate(() =>
                            apiClient.delete(`/admin/books/${book.id}`),
                          )
                        }
                      >
                        {t("adminBooks.withdrawFinal")}
                      </Button>
                    </>
                  ) : (
                    <Button
                      type="button"
                      variant="secondary"
                      onClick={() => setConfirmId(book.id)}
                    >
                      {t("adminBooks.withdraw")}
                    </Button>
                  )}
                </div>
              </div>
              {confirmId === book.id && (
                <p className="mt-3 mb-0 text-sm">
                  {t("adminBooks.withdrawHint")}
                </p>
              )}
              {book.reports.length > 0 && (
                <ul className="mt-3 mb-0 ps-5 list-disc text-sm">
                  {book.reports.map((r) => (
                    <li key={r.id}>
                      {t(`report.reasons.${r.reason}`)}
                      {r.message && `: ${r.message}`}
                    </li>
                  ))}
                </ul>
              )}
            </Card>
          </li>
        ))}
      </ul>
    </div>
  );
}
