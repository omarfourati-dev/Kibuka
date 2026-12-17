# Selbst gehostetes LLM (Ollama) auf myvps — Betrieb und Messung

Stand: 17.12.2026 (Messung vom 15.12.). Entscheidung und Architektur: `docs/architecture/decisions/ADR-007-self-hosted-text-llm.md`.

## Was läuft wo

|                             |                                                                                                                                                                     |
| --------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Container                   | `ollama` (Image `ollama/ollama:0.40.22`), Compose in `myvps:~/shared-llm/docker-compose.yml` (Quelle: eigener Stack `C:\private\shared-llm`, nicht Teil von Kibuka) |
| Erreichbar                  | nur intern: `http://ollama:11434/v1` im Docker-Netz `llm` (`--internal`, kein Port nach außen, kein Caddy)                                                          |
| Grenzen                     | 7 GiB RAM (myvps hat **keinen Swap**), 4 von 6 vCPU, 1 Modell geladen, 1 Anfrage gleichzeitig, Warteschlange 4                                                      |
| Leerlauf                    | Modell wird nach 5 min entladen (`OLLAMA_KEEP_ALIVE=5m`)                                                                                                            |
| Modelle (geladen am 15.12.) | `gemma3:4b` 3,4 GB · `gemma4:e2b` 4,6 GB · `qwen3:4b` 2,5 GB · `qwen3.5:4b` 3,3 GB · `qwen3.5:9b` 6,6 GB · `qwen3:8b` 5,2 GB (zusammen ~26 GB Platte)               |
| Monitoring                  | `server-monitoring`: Container im Alarm „Container läuft nicht“, `OllamaMemoryNearLimit` (> 95 % RAM-Limit, 10 min) — ausgerollt am 17.12.2026                      |

**Entscheidung vom 17.12.2026 (Omar):** Kibuka schreibt Geschichten und Übersetzungen mit `gemma4:e2b`, entgegen der
Empfehlung unten. Wegen der gemessenen Sprachfehler erscheint kein Buch mehr ungelesen: Jedes neue Buch wartet unter
`/app/admin/books` auf Freigabe. Warten drei, entstehen keine neuen.

## Messung (myvps, CPU, 4 vCPU, 15.12.2026)

Methode: `apps/backend/scripts/llm_benchmark.py`. Es verwendet exakt den Produktionspfad
(`BookGenerationService._generate_story_german` / `_translate_page`) mit JSON-Modus,
Strukturprüfung und `reasoning_effort=none`. Gelaufen ist es im Image `kibuka-backend` im
Netz `llm`, mit 3 Geschichten je Modell (Tiere 3–5, Freundschaft 5–8, Werte 8–10) und
Übersetzung nach AR, FR und EN. Einen OpenAI-Vergleichslauf gab es nicht (Omars Entscheidung).

### Geschwindigkeit

| Modell     | Tokens/s | Story (Median) | Übersetzung je Sprache (Median) | RAM im Container      | Fehlläufe      |
| ---------- | -------- | -------------- | ------------------------------- | --------------------- | -------------- |
| gemma3:4b  | ~17      | 16 s           | 14–16 s                         | 4,5 GiB               | 0/3            |
| gemma4:e2b | ~16      | 14 s           | 6–11 s                          | 5,1 GiB               | 0/3 (1× Retry) |
| qwen3.5:4b | ~17      | 17 s           | 13–15 s                         | 4,7 GiB               | **2/3**        |
| qwen3.5:9b | ~8       | 32 s           | 38–44 s                         | **6,8 GiB (Limit 7)** | 0/3 (1× Retry) |
| qwen3:8b   | ~7,5     | 28 s           | 18–21 s                         | 6,1 GiB               | 0/3            |

Damit dauert die gesamte Textarbeit eines Buchs auf dem Server **unter 3 Minuten**. Geschwindigkeit ist also kein Problem.

### Denkmodus

Qwen3, Qwen3.5 und Gemma 4 „denken“ standardmäßig. Ohne `reasoning_effort=none` ging das
ganze Token-Budget (600) ins Nachdenken, die Antwort blieb leer (Qwen3.5: 46–82 s für nichts).
Deshalb gibt es `LLM_REASONING_EFFORT` (lokal `none`). Bei `qwen3:4b` landet das englische
Nachdenken trotzdem im Antworttext; das Modell ist unbrauchbar.

### Sprachqualität (Deutsch) — das entscheidende Kriterium

- **gemma4:e2b:** flüssig und kindgerecht, aber mit Grammatikfehlern, auch im Titel
  („Fritz der kleine _Waldtier_“), dazu „Er liebte es zu spielen im Garten“ und „_Sie_ nannte sie Mila“.
- **gemma3:4b:** meist korrekt und einfach. Fehler wie „Er _warrot_“ und „etwas _Blau_“, die Handlung ist teils unlogisch.
- **qwen3:8b:** oft nur ein Satz pro Seite, eine Geschichte ist inhaltlich sinnlos
  („der Baum … gab goldenen Zucker aus“), dazu „eine kleine Fuchs-Tochter“.
- **qwen3.5:9b:** „großes _schwarzes Herz_“, „Max nickt glücklichen Smiley“, „Bällefänger“.
- **qwen3.5:4b:** „frisches _Nusseln_“. Zwei von drei Läufen sind gescheitert, einer davon mit
  Verweigerung („Anweisung verletzt …“ für 8–10 Jahre; der Prompt-Fehler ist inzwischen behoben).

### Übersetzungen — Ausschlusskriterium

- gemma4:e2b schreibt in der **französischen** Fassung einen **spanischen** Satz („Lo escucha en el gran árbol viejo“).
- gemma3:4b setzt **japanische** Zeichen („楽しい“) mitten in den **arabischen** Text.
- qwen3:8b mischt **russische** und **englische** Wörter in den arabischen Text („деревو“, „الدّaddy“).
- Namen werden verstümmelt (Fritz → „فريت“).

Modellvergleich für alle Apps (Tokens/s, RAM, DE/EN/FR/AR) und Rohdaten: `shared-llm/README.md`.

Kibuka ist eine Sprachlern-App für Kinder. Ein falscher Satz in einer falschen Sprache ist hier
ein Produktfehler, kein Schönheitsfehler, und kein Prüfschritt (Moderation, SAFE/UNSAFE)
erkennt ihn.

### Kosten — der Hebel ist klein

Schätzung pro Buch mit Listenpreisen, gerundet (nicht aus der Abrechnung):

| Posten                                                         | Menge pro Buch                   | ca. Kosten                                      |
| -------------------------------------------------------------- | -------------------------------- | ----------------------------------------------- |
| Text (gpt-4.1: Story + 27 Übersetzungen, gpt-4.1-mini: Urteil) | ~4k Eingabe-, ~3k Ausgabe-Tokens | ~0,03 $                                         |
| Bilder (gpt-image-1, 1024², medium)                            | 9                                | ~0,35–0,40 $                                    |
| TTS (Google WaveNet)                                           | 36 Spuren, ~10k Zeichen          | 0,04–0,17 $ je nach Tarif (Preis nicht geprüft) |

Seit 17.12.2026 entstehen die Bilder mit `gpt-image-2.6-flare`, weil OpenAI `gpt-image-1` am 23.10.2026 abgeschaltet hat.
Schätzung damit: ~0,50 $ pro Buch für 9 Bilder (gleicher Tokenpreis wie `gpt-image-2`, dort 0,053 $ je Bild). Noch nicht gemessen.

Text macht weniger als 10 % der KI-Kosten pro Buch aus. Bei einem Buch pro Tag spart die
Umstellung **rund 1 $ im Monat** und verschlechtert die Qualität deutlich.

## Empfehlung nach der Messung (15.12., durch die Entscheidung oben überholt)

1. **Kibuka bleibt bei OpenAI** für Story und Übersetzungen. Die Umschaltung ist fertig und getestet, aber nicht aktivieren.
2. Will man Textkosten trotzdem senken, ist `LLM_STORY_MODEL=gpt-4.1-mini` der sinnvollere Schritt
   (gleicher Anbieter, ~5× günstiger). Vorher die Qualität an echten Büchern prüfen.
3. Der Ollama-Container lohnt sich eher für **PromptToInvoice**, falls dort strukturierte
   Extraktion ohne Kinder-Sprachqualität gefragt ist. Kandidaten nach dieser Messung:
   `gemma3:4b` oder `gemma4:e2b` (schnell, < 5,5 GiB). Nicht `qwen3.5:9b`: Es läuft am RAM-Limit.
4. Nicht benötigte Modelle löschen (`docker exec ollama ollama rm qwen3:4b qwen3.5:4b qwen3.5:9b`),
   wenn PromptToInvoice sein Modell gewählt hat. **Nur nach Omars OK.**

## So ist Kibuka umgeschaltet

Der Workflow `deploy-docker.yml` schreibt bei jedem Deploy in die Server-`.env`:

```
COMPOSE_FILE=docker-compose.yml:deploy/docker-compose.llm.yml
LLM_BASE_URL=http://ollama:11434/v1
LLM_STORY_MODEL=gemma4:e2b
LLM_CHAT_MODEL=gemma4:e2b
LLM_REASONING_EFFORT=none
LLM_TIMEOUT_SECONDS=600
```

Zurück zu OpenAI: den Block im Workflow löschen und deployen. Von Hand in der Server-`.env` geändert, überschreibt es der nächste Deploy.
Moderation, SAFE/UNSAFE-Urteil und Bilder laufen in jedem Fall weiter über OpenAI.
Embeddings nicht umstellen (siehe ADR-007, Neuindizierung).

## Messung wiederholen

```
# auf myvps, Bundle mit aktuellem apps/backend/src + scripts in ~/shared-llm/bench
docker run --rm --network llm -v "$PWD/bench:/bench" -w /bench/results \
  --entrypoint python kibuka-backend:latest /bench/scripts/llm_benchmark.py \
  --base-url http://ollama:11434/v1 --model gemma4:e2b --runs 3 --reasoning-effort none
```
