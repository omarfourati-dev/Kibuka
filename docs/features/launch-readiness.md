# Was fehlt bis zum Verkauf

Stand: 15.12.2026. Grundlage ist eine Code-Durchsicht. Stripe-Dashboard, Server-`.env` und die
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

## 2. Sofort prüfen (Omar)

- [ ] **`ENABLE_BILLING` steht laut Notiz vom 28.10. in Produktion auf `true`** (mit Sandbox-Keys).
      GitHub-Secret auf `false` setzen, damit die Kaufbuttons bis zur Freigabe verschwinden.

- [ ] **Der tägliche Buch-Job liefert offenbar nichts mehr.** In der Produktions-DB liegen nur 3 Bücher
      (21.–23.10.2026, Abfrage vom 15.12.). Laut Code soll täglich um 06:00 UTC eins entstehen.
      Ursache offen, zuerst die Worker-Logs prüfen. Ohne neue Bücher ist das Abo nicht verkaufbar (siehe R12)

## 3. Offen — Technik, vor dem Verkauf nötig

- [ ] Käufe: Unique-Constraint (Nutzer + Buch) und Speicherung verarbeiteter Stripe-Event-IDs (doppelte Webhooks)
- [ ] `charge.refunded` und `charge.dispute.*` verarbeiten (Zugang entziehen)
- [ ] Checkout-Session: `locale="de"`, AGB-Zustimmung (`consent_collection`), `custom_text`,
      `invoice_creation` für Einzelkäufe
- [ ] Steuer: `automatic_tax` — erst nach Entscheidung R7
- [ ] SMTP in Produktion sicherstellen. Ohne SMTP geht keine Kündigungs- oder Vertragsbestätigung raus
- [ ] Kündigungsmail zeigt UTC statt deutscher Zeit
- [ ] Pflichtlinks (Footer) fehlen auf Reader, Login, Landing und `/app`
- [ ] Werbung: AdSense-Skript lädt vor der Einwilligung, Kennzeichnung für Kinderangebote fehlt
- [ ] Google Fonts selbst hosten (Abruf überträgt die IP an Google; bremst außerdem das Laden)
- [ ] Datenexport enthält nur Stammdaten. Löschung lässt Kinderprofile, Lesefortschritt, Chats und Refresh-Tokens stehen
- [ ] Registrierung: Link zur Datenschutzerklärung, Bestätigung der Volljährigkeit
- [ ] AI-Chat und Agents sind für alle Nutzer offen und nicht moderiert (Kostenrisiko, Jugendschutz):
      `ENABLE_AI`, `ENABLE_AGENTS`, `ENABLE_RAG` in Produktion aus oder nur für Admins
- [ ] Bücher: Freigabe durch einen Menschen, Melde-Funktion, Buch zurückziehen, Bilder moderieren

## 4. Offen — Technik, sinnvoll

- [ ] Täglicher Buch-Job: Wiederholung bei Fehlern, Alarm bei fehlendem Tagesbuch, Sentry im Worker, `/health` prüft DB und Redis
- [ ] Startseite zeigt bei Serverfehlern einen leeren Katalog statt einer Fehlermeldung
- [ ] Preise an einer Stelle pflegen (Frontend, Config und DB-Default 1,99 sind getrennt)
- [ ] Playwright in die CI. Es fehlen E2E-Tests für Registrierung und einen echten Stripe-Test-Checkout.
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
2. Stripe: Live-Konto, Produkte und Preise, Webhook mit denselben Events, Kundenportal
3. GitHub-Secrets auf Live-Werte setzen, Testkauf mit eigener Karte und Erstattung
4. `ENABLE_BILLING=true` als letzter Schritt
