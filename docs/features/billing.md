# Billing (Stripe)

Einzelbuch-Kauf und Monats-/Jahresabo über Stripe Checkout. Stand: 16.12.2026.

**Schalter:** `ENABLE_BILLING`, Standard `false`. Ist er aus, antworten beide Checkout-Routen und das
Kundenportal mit 404, und das Frontend zeigt keine Kaufbuttons. Der Webhook und `/kuendigen`
arbeiten weiter, damit bestehende Kunden kündigen und Erstattungen wirken können.

## Ablauf

| Route                                        | Zweck                                                                                |
| -------------------------------------------- | ------------------------------------------------------------------------------------ |
| `POST /api/v1/billing/checkout/book`         | Einzelkauf. 409, wenn das Buch schon gekauft ist                                     |
| `POST /api/v1/billing/checkout/subscription` | Abo. 409, wenn eins läuft oder eine Zahlung offen ist. Testphase nur beim ersten Abo |
| `POST /api/v1/billing/portal`                | Stripe-Kundenportal                                                                  |
| `GET /api/v1/billing/subscription/me`        | Abo-Status; `payment_due` = Zahlung offen                                            |
| `POST /api/v1/contracts/cancellation`        | Kündigung ohne Login (§ 312k BGB)                                                    |
| `POST /api/v1/billing/webhook`               | Ereignisse von Stripe, Signaturprüfung Pflicht                                       |

Preise werden beim Checkout mitgeschickt (`price_data`). Im Dashboard müssen keine Produkte angelegt werden.

## Webhook

Grundregel: Ein Ereignis ist nur der Anlass. Den gültigen Stand fragt das Backend bei Stripe ab.
Doppelte, verspätete oder vertauschte Ereignisse schaden deshalb nicht, und eine Tabelle
verarbeiteter Event-IDs ist nicht nötig.

| Ereignis                                                                 | Wirkung                                                |
| ------------------------------------------------------------------------ | ------------------------------------------------------ |
| `checkout.session.completed`, `checkout.session.async_payment_succeeded` | Buchkauf verbuchen, wenn bezahlt und nicht erstattet   |
| `customer.subscription.created` / `.updated` / `.deleted`                | Abo-Status übernehmen                                  |
| `charge.refunded`                                                        | Volle Erstattung sperrt das Buch, Teilerstattung nicht |
| `charge.dispute.created` / `.closed`                                     | Rückbuchung sperrt, gewonnenes Verfahren gibt frei     |

- Eine Stripe-Zahlung ergibt höchstens einen Kauf (Unique-Constraint, Migration 0006).
- Erstattete Käufe bleiben als Beleg gespeichert (`revoked_at`).
- Wird ein Buch trotz allem zweimal bezahlt (zwei offene Tabs), werden beide Zahlungen gespeichert, und im Log
  steht `paid twice … refund pi_…`. Die Erstattung erfolgt von Hand.
- Ist Stripe nicht erreichbar, antwortet der Webhook mit 500, und Stripe stellt das Ereignis erneut zu.

## Zugang beim Abo

| Stripe-Status                    | Lesen | Neues Abo möglich              | Kündbar über `/kuendigen` |
| -------------------------------- | ----- | ------------------------------ | ------------------------- |
| `trialing`, `active`             | ja    | nein                           | ja                        |
| `past_due`, `unpaid`, `paused`   | nein  | nein, Zahlung im Portal klären | ja                        |
| `canceled`, `incomplete_expired` | nein  | ja, ohne Testphase             | –                         |

## Tests

`tests/integration/test_stripe_flow.py` fährt den ganzen Ablauf mit echtem Stripe-SDK und echten Signaturen gegen
einen nachgebauten Stripe-Server. Netz und Schlüssel sind nicht nötig.
