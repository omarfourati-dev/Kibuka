# Was fehlt bis zum Verkauf

Stand: 17.12.2026. Grundlage ist eine Code-Durchsicht. Stripe-Dashboard, Server-`.env` und die
Rechtstexte auf `omarfourati.de` wurden **nicht** geprüft.

**Sperre:** Kein Live-Verkauf, bevor die Ausländerbehörde die Selbstständigkeit erlaubt
(Termin 05.01.2027). Bis dahin: `ENABLE_BILLING=false` und keine Live-Keys.

> Die rechtlichen Punkte sind eine technische Sammlung und **keine Rechtsberatung**.
> Vor dem Start muss sie eine Anwältin oder ein Anwalt prüfen.

## 1. Erledigt

- [x] Webhook-Signaturprüfung, Widerrufsverzicht im Backend erzwungen (422), Kündigungsseite
      `/kuendigen` ohne Login (kündigt bei Stripe)
- [x] Solange `ENABLE_BILLING=false`: keine Kaufbuttons, Hinweis „starten bald“ auf Preis- und Buchseite
- [x] Kontolöschung kündigt zuerst das Stripe-Abo. Schlägt Stripe fehl, wird nicht gelöscht (502)
- [x] Moderation prüft jetzt auch Titel und alle Übersetzungen, **bevor** Bilder und Audio entstehen
- [x] Hinweis „inkl. MwSt.“ und KI-Kennzeichnung auf der Buchseite
- [x] Jahresersparnis korrekt: „Spare 45 %“ statt „Spare 2 Monate“
- [x] E2E prüft den Verkaufsschalter und die Weiterleitung zum Login (vorher war der Test immer grün)
- [x] Profil: „Meine Daten herunterladen“ und „Konto löschen“. Export und Löschung umfassen Kinderprofile,
      Lesestand, Chats, Agenten-Läufe, Benachrichtigungen und Protokolle. Käufe und Kündigungen bleiben als Beleg
- [x] Registrierung nur mit Bestätigung „mindestens 18“ (auch im Backend, sonst 422) und Link zum Datenschutz
- [x] Schriften liegen im eigenen Bundle, kein Abruf mehr bei Google
- [x] Anzeigen sind als „für Kinder“ und „unter Einwilligungsalter“ gekennzeichnet
- [x] Pflichtlinks auch auf Login und im Reader. Die Vorlagen-Seite `/landing` ist entfernt, `/app` nur noch für Admins
- [x] AI-Chat, RAG und Agents nur noch für Admins
- [x] Kündigungsmail nennt deutsche Zeit
- [x] Buch-Job: Nachholtermine um 8, 10 und 14 Uhr UTC, höchstens ein Buch pro Tag, Fehler stehen als `ERROR` im Log
- [x] `GET /api/v1/health/daily-book` liefert 503, wenn das Tagesbuch älter als 30 Stunden ist
- [x] Jeder kann ein Buch melden. Admins sehen Meldungen unter `/app/admin/books` und können Bücher zurückziehen
- [x] Neue Bücher sind Entwürfe und erscheinen erst nach Freigabe durch einen Admin
- [x] Monitoring: Website, Container und fehlendes Tagesbuch lösen Alarm aus (`server-monitoring`, live seit 17.12.)
- [x] Startseite zeigt bei Serverfehlern eine Fehlermeldung mit „Nochmal versuchen“

## 2. Sofort prüfen (Omar)

- [ ] **`ENABLE_BILLING` steht laut Notiz vom 28.10. in Produktion auf `true`** (mit Sandbox-Keys).
      GitHub-Secret auf `false` setzen, damit die Kaufbuttons bis zur Freigabe verschwinden.

- [ ] **Seit 23.10.2026 kein neues Buch.** Ursache laut Worker-Log vom 17.12.: OpenAI hat `gpt-image-1` abgeschaltet.
      Behoben mit `gpt-image-2.6-flare` (austauschbar per `IMAGE_MODEL`). Erledigt, sobald live ein neues Buch
      entsteht. Ohne neue Bücher ist das Abo nicht verkaufbar (siehe R12)
- [x] **Sicherheitsurteil vor dem 14.01.2027 umgestellt:** `gpt-6-luna` statt `gpt-4.1-mini` (18.12.2026, live mit einem
      harmlosen und einem brutalen Probetext geprüft). Noch offen: Die OpenAI-Standards für Geschichten (`gpt-4.1`) und
      den Admin-Chat (`gpt-4.1-mini`) fallen am 14.01.2027 weg. Das betrifft nur eine Rückkehr von Ollama zu OpenAI

## 3. Offen — Technik, vor dem Verkauf nötig

- [ ] Stripe-Ablauf einmal in der Sandbox durchspielen (Abschnitt 7)
- [ ] Checkout-Session: `locale="de"`, AGB-Zustimmung (`consent_collection`), `custom_text`,
      `invoice_creation` für Einzelkäufe
- [ ] Steuer: `automatic_tax` — erst nach Entscheidung R7
- [ ] SMTP in Produktion sicherstellen. Ohne SMTP geht keine Kündigungs- oder Vertragsbestätigung raus
- [ ] Werbung: Das AdSense-Skript lädt weiterhin vor der Einwilligung, weil Googles Einwilligungsfenster selbst
      darin steckt. Zusätzlich im AdSense-Konto die Seite als Angebot für Kinder kennzeichnen. Ob Werbung hier
      überhaupt zulässig ist: R9. Sicherste Lösung: AdSense abschalten
- [ ] Bücher: Das lokale LLM macht Sprachfehler. Arabisch, Französisch und Englisch muss jemand lesen, der die Sprache
      sicher beherrscht. Fehler lassen sich nur verwerfen, nicht korrigieren. Ohne tägliche Freigabe gibt es kein Buch des Tages (R12)
- [ ] Zurückgezogene Bücher verschwinden auch für Käufer: Geld von Hand erstatten. Bild- und Tondateien bleiben
      unter ihrer direkten Adresse abrufbar

## 4. Offen — Technik, sinnvoll

- [ ] Sentry im Worker, `/health` prüft DB und Redis
- [ ] Der Verwaltungsbereich enthält noch Platzhalter der Vorlage (Analytics, Users, Feature Flags)
- [ ] Preise an einer Stelle pflegen (Frontend, Config und DB-Default 1,99 sind getrennt)
- [ ] Playwright in WebKit stabil machen: Seiten laden vereinzelt nicht fertig, am 17.12. auch in Chromium (Timeout bei `page.goto`, Ursache offen,
      nicht die externen Abrufe). Danach Playwright in die CI. Es fehlen E2E-Tests für Registrierung und einen echten Stripe-Test-Checkout.
      Der RTL-Test im Reader (`reading-flow.spec.ts:157`) überspringt sich selbst
- [ ] Willkommensmail-Vorlage; `billing.md`, `auth.md`, `observability.md` aktualisieren

## 5. Offen — Recht (Omar, mit fachlicher Prüfung)

| Nr. | Thema                                                                                                                        |
| --- | ---------------------------------------------------------------------------------------------------------------------------- |
| R1  | AGB                                                                                                                          |
| R2  | Widerrufsbelehrung und Muster-Widerrufsformular                                                                              |
| R3  | Vertragsbestätigung auf dauerhaftem Datenträger (§ 312f BGB). Ohne sie ist der Widerrufsverzicht voraussichtlich wirkungslos |
| R4  | Widerrufsbutton (Richtlinie (EU) 2023/2673)                                                                                  |
| R5  | Jahresabo: Texte „Jederzeit kündbar“ / „Monatlich kündbar“ passen nicht zu einer Jahreslaufzeit                              |
| R6  | Button-Beschriftung und Pflichtangaben direkt vor der Bestellung                                                             |
| R7  | Umsatzsteuer: Kleinunternehmer oder nicht, OSS, Stripe Tax. Davon hängt der Text „inkl. MwSt.“ ab                            |
| R8  | Datenschutzerklärung (Kinderdaten, OpenAI, Google TTS, Stripe, AdSense), AV-Verträge — im Repo liegt keine Liste             |
| R9  | Werbung in einem Angebot für Kinder                                                                                          |
| R10 | Vertragsschluss nur durch Erwachsene                                                                                         |
| R11 | Jugendschutz, KI-Kennzeichnung (Art. 50 KI-Verordnung)                                                                       |
| R12 | Verfügbarkeitsversprechen („jeden Tag ein neues Buch“)                                                                       |
| R13 | Zahlungsregeln der App-Stores bei einer App-Veröffentlichung                                                                 |
| R14 | Barrierefreiheit (BFSG): Geltung und Ausnahmen                                                                               |
| R15 | Preisangaben und Werbung mit Ersparnis                                                                                       |

## 6. Live-Schaltung (erst nach Freigabe)

1. Gewerbe/Behörde, R1–R8 fertig, Abschnitt 3 abgearbeitet
2. Stripe-Dashboard im Live-Modus einrichten (Abschnitt 7)
3. GitHub-Secrets auf Live-Werte setzen, Testkauf mit eigener Karte und Erstattung
4. `ENABLE_BILLING=true` als letzter Schritt

## 7. Stripe im Detail

Geprüft am 16.12.2026 nur lokal: echtes Stripe-SDK und echte Signaturen gegen einen nachgebauten
Stripe-Server. **Nicht geprüft:** echte Sandbox, Dashboard-Einstellungen, Produktion. Technik: `docs/features/billing.md`.

### Was geht

- [x] Verkauf aus: Standard ist `false`, beide Checkout-Routen antworten mit 404 und rufen Stripe nicht auf
- [x] Gefälschte, veränderte und veraltete Webhooks werden abgelehnt
- [x] Doppelte, gleichzeitige und vertauschte Ereignisse führen nicht zu falschem Zugang
- [x] Kauf schaltet frei; Abo schaltet je nach Status frei und sperrt
- [x] Ordentliche Kündigung zum Laufzeitende über `/kuendigen`, Kundenportal

Dabei gefundene und behobene Fehler:

- [x] Erstattungen und Rückbuchungen haben den Zugang nicht entzogen
- [x] Abo mit offener Zahlung: Die Kündigung über `/kuendigen` lief ins Leere, obwohl Stripe weiter abbucht
- [x] Abo mit offener Zahlung: Ein zweites Abo war möglich (doppelte Abbuchung), und das Profil zeigte „Kein Abo“
- [x] Ein gekauftes Buch konnte noch einmal bezahlt werden, und die zweite Zahlung wurde nirgends gespeichert
- [x] Nach einem Wechsel zwischen Monats- und Jahresabo im Portal wurde der alte Plan angezeigt

### Was fehlt

- [ ] Zwei gleichzeitig offene Abo-Checkouts können zwei Abos erzeugen. `/kuendigen` und die Kontolöschung
      beenden dann nur eins. Abhilfe: Dashboard-Einstellung 4
- [ ] Die Erstattung einer Abo-Rechnung beendet das Abo nicht. Es muss im Dashboard zusätzlich gekündigt werden
- [ ] Kein Alarm bei doppelter Zahlung oder fehlgeschlagenem Webhook, nur Logeinträge
- [ ] Ist der Verkauf aus, ist auch das Kundenportal aus. Bestehende Kunden können dann nur über `/kuendigen` kündigen
- [ ] Außerordentliche Kündigungen werden nur gespeichert und müssen von Hand bearbeitet werden

### Was Omar im Stripe-Dashboard tun muss

Zuerst in der Sandbox, später noch einmal im Live-Modus. Die Einstellungen gelten je Modus getrennt.

1. **Webhook-Ziel** `https://kibuka.omarfourati.de/api/v1/billing/webhook` mit genau diesen Ereignissen:
   `checkout.session.completed`, `checkout.session.async_payment_succeeded`,
   `customer.subscription.created`, `customer.subscription.updated`, `customer.subscription.deleted`,
   **neu:** `charge.refunded`, `charge.dispute.created`, `charge.dispute.closed`.
   Ohne die drei neuen Ereignisse greift die Sperre nach einer Erstattung nicht.
2. **Kundenportal** aktivieren und speichern: Kündigung zum Laufzeitende, Zahlungsmittel ändern, Rechnungen.
   Planwechsel ausgeschaltet lassen.
3. **Fehlgeschlagene Zahlungen:** Nach den Wiederholungen das Abo **kündigen**, nicht auf „unbezahlt“ lassen.
   Sonst kann der Kunde kein neues Abo abschließen. E-Mails an Kunden bei fehlgeschlagener Zahlung einschalten.
4. **Checkout:** Kunden auf ein Abo begrenzen.
5. **Steuern / Managed Payments:** erst nach R7 entscheiden.
6. **Öffentliche Angaben:** Firmenname, Support-Adresse, Links zu AGB und Datenschutz, Text auf dem Kontoauszug.

**Ist-Stand der Sandbox, an der die Website hängt** (16.12.2026, nur gelesen):

- [ ] Webhook ist aktiv, aber `charge.refunded`, `charge.dispute.created` und `charge.dispute.closed` fehlen
- [ ] Kundenportal ist noch nicht gespeichert (keine Konfiguration), es lässt sich so voraussichtlich nicht öffnen

### Probelauf in der Sandbox

Skript: `apps/backend/scripts/stripe_sandbox_check.py`. Es braucht eine **eigene, leere Sandbox**. In der Sandbox der
Website bricht es ab, weil die Testkäufe sonst auch beim Produktions-Webhook ankämen. **Noch nicht gelaufen.**

Von Hand:

Kauf mit Testkarte, Buch lesen, voll erstatten, Buch gesperrt. Abo abschließen, im Portal und über `/kuendigen`
kündigen. Fehlgeschlagene Zahlung mit einer Test-Uhr (Test Clock) auslösen.
