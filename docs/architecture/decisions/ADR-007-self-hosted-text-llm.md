# ADR-007: Text-KI per Config auf selbst gehostetes LLM (Ollama) umschaltbar

**Status:** Accepted. Umstellung in Produktion von Omar am 17.12.2026 entschieden (Workflow `deploy-docker.yml`)
**Date:** 2026-12-15
**Deciders:** Omar Fourati

---

## Kontext

Kibuka erzeugt täglich ein Buch: Story (DE), Übersetzungen (AR, FR, EN),
Sicherheitsprüfung, 9 Bilder, 36 TTS-Spuren. Bisher war OpenAI an sechs
Stellen fest verdrahtet, teils mit eigenen `AsyncOpenAI()`-Instanzen auf
Modulebene (`rag_chain`, `retriever`, `document_ingester`, `agent_loop`).

Ziel: KI-Kosten senken und Abhängigkeit reduzieren, indem Text-KI auf einem
kleinen Modell auf dem eigenen Server (myvps, 6 vCPU, keine GPU) laufen kann.
Ein Ollama-Container soll von Kibuka und PromptToInvoice gemeinsam genutzt
werden.

## Entscheidung

1. **Zentrale Client-Fabrik** `src/adapters/output/ai/llm_client.py`:
   - `create_text_client(settings)` → OpenAI oder jeder OpenAI-kompatible
     Endpunkt (`LLM_BASE_URL`, z. B. `http://ollama:11434/v1`).
   - `create_openai_client(settings)` → immer OpenAI.
   - `get_text_client()` → prozessweit geteilt (Chat, RAG, Agents).
     Kein Modul legt mehr eine eigene `AsyncOpenAI()`-Instanz an.
2. **Was umschaltbar ist (Text-Client):** Buch-Story, Übersetzungen, Chat,
   RAG-Antworten, Agents, Embeddings.
3. **Was bei OpenAI bleibt (fest):**
   - Moderation (`omni-moderation-latest`) als harte Schranke,
   - das SAFE/UNSAFE-Urteil (`SAFETY_MODEL`, Standard seit 18.12.2026 `gpt-6-luna` mit `SAFETY_REASONING_EFFORT=none`) —
     bewusst ein _anderes_ Modell als der Generator, damit Kindersicherheit
     nie allein an einem kleinen Modell hängt,
   - Bilder (`IMAGE_MODEL`, seit 17.12.2026 `gpt-image-2.6-flare`) — ohne GPU lokal viel zu langsam,
   - TTS (Google Cloud).
     Damit bleibt der OpenAI-Key Pflicht, auch im lokalen Modus.
4. **Schutz für kleine Modelle** im `BookGenerationService`: JSON-Modus für
   die Story, `<think>…</think>` wird entfernt, die Story-Struktur wird
   geprüft (Titel, 3–16 Seiten als Text), leere Übersetzungen brechen ab.
5. **Standard bleibt OpenAI.** Ohne neue Variablen ändert sich nichts.

### Konfiguration

| Variable                   | Standard                        | Bedeutung                                                          |
| -------------------------- | ------------------------------- | ------------------------------------------------------------------ |
| `LLM_BASE_URL`             | leer (OpenAI)                   | z. B. `http://ollama:11434/v1`                                     |
| `LLM_API_KEY`              | leer                            | nur für lokale Endpunkte; der OpenAI-Key wird nie an sie gesendet  |
| `LLM_STORY_MODEL`          | `gpt-4.1`                       | Story + Übersetzungen                                              |
| `LLM_CHAT_MODEL`           | `gpt-4.1-mini` (bis 14.01.2027) | Chat, RAG, Agents (alt: `DEFAULT_CHAT_MODEL`, wird weiter gelesen) |
| `LLM_EMBEDDING_MODEL`      | `text-embedding-3-small`        | alt: `EMBEDDING_MODEL`, wird weiter gelesen                        |
| `LLM_EMBEDDING_DIMENSIONS` | `1536`                          | muss zur pgvector-Spalte passen                                    |
| `LLM_TIMEOUT_SECONDS`      | `120`                           | lokal ohne GPU: `600`                                              |
| `SAFETY_MODEL`             | `gpt-6-luna`                    | immer OpenAI                                                       |
| `SAFETY_REASONING_EFFORT`  | `none`                          | sonst denkt das Modell und antwortet leer (jedes Buch UNSAFE)      |

Im lokalen Modus erlaubt `/api/v1/ai/chat` nur `LLM_CHAT_MODEL` (kein
bezahlter Umweg über OpenAI-Modelle) und bucht 0 USD Kosten.

## Embeddings: Dimension und Neuindizierung

`document_chunks.embedding` ist `vector(1536)` mit HNSW-Index
(`alembic/versions/0001_initial.py`). Lokale Embedding-Modelle liefern
andere Dimensionen (z. B. `bge-m3` und `qwen3-embedding:0.6b` 1024,
`nomic-embed-text` 768). Vektoren verschiedener Modelle sind nicht
vergleichbar — ein Wechsel heißt immer: **alles neu indizieren.**

Schutz im Code: `check_embedding_dimensions` wirft `EmbeddingDimensionError`,
sobald das Modell eine andere Länge liefert als `LLM_EMBEDDING_DIMENSIONS`.
Ein Modellwechsel ohne Migration scheitert also laut, statt stille
Datenmüll-Vektoren zu speichern.

**Stand heute:** RAG ist in Kibuka nicht verdrahtet (`/ai/rag`,
`/ai/documents` liefern Platzhalter, `ingest_document` wird nirgends
aufgerufen). In Produktion sind **0 Vektoren** gespeichert (geprüft am 15.12.2026).
Prüfen auf dem Server (nur lesend, nach OK):

```sql
SELECT count(*) FROM document_chunks;
```

**Empfehlung:** Embeddings bei OpenAI lassen, solange RAG nicht genutzt
wird (Kosten: Bruchteile eines Cents). Wechsel erst, wenn RAG kommt.

**Migrationsweg bei einem Wechsel** (z. B. auf `bge-m3`, 1024 Dimensionen):

1. Neue Alembic-Migration:
   ```sql
   DROP INDEX IF EXISTS document_chunks_embedding_hnsw_idx;
   -- Vektoren sind nach dem Wechsel wertlos; Chunk-Texte bleiben erhalten
   ALTER TABLE document_chunks ADD COLUMN embedding_new vector(1024);
   ```
2. Neuindizierung: für jeden Chunk `content` mit dem neuen Modell
   einbetten und in `embedding_new` schreiben (Batches à 64, idempotent:
   nur Zeilen mit `embedding_new IS NULL`).
3. Zweite Migration: alte Spalte löschen, `embedding_new` → `embedding`,
   `NOT NULL` setzen, HNSW-Index neu anlegen.
4. `Vector(1536)` in `models.py` auf `Vector(1024)` ändern,
   `LLM_EMBEDDING_DIMENSIONS=1024`, `LLM_EMBEDDING_MODEL=bge-m3`.
5. Erst dann Backend und Worker mit neuer Config starten.

Der Test `test_default_embedding_dimensions_match_db_column` stellt sicher,
dass Spalte und Standard-Config zusammenpassen.

## Konsequenzen

- (+) Text-KI per Umgebungsvariable umschaltbar, Rückweg = Variable leeren.
- (+) RAG- und Agent-Module sind erstmals importierbar (vorher kaputte
  Relativ-Importe und Netzwerkzugriff beim Import).
- (−) Lokal ohne GPU dauert eine Story Minuten statt Sekunden; der
  Worker-Timeout ist auf 30 min erhöht.
- (−) Der Kostenhebel ist klein: Text macht nur einen Bruchteil der
  Kosten pro Buch aus, die Bilder dominieren (siehe Messung im Guide
  `docs/guides/ollama-self-hosted-llm.md`).
