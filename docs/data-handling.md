# Where your documents and questions go

Retriv keeps everything it stores on the machine it runs on (the Postgres database and the `appdata` volume). The
only things that leave that machine are the calls below, and each one depends on a setting. Read this before loading
documents that must not be shared with a vendor.

## What leaves the machine

| What is sent | To whom | When | Switch it off |
| --- | --- | --- | --- |
| The **question**, the recent **conversation** and the **passages** found for it, from every collection the person asked about | The answer model's vendor: Anthropic (`ANSWER_PROVIDER=anthropic`), Google (`gemini`) or Azure OpenAI (`azure_openai`) | Every answer that is not served from the cache and does not abstain | Use `ANSWER_PROVIDER=fake` (nothing is sent, but the answers are only quoted passages) |
| The same content again | The **fallback** model's vendor | Only if `FALLBACK_PROVIDER` is set and the main model is slow or fails | Leave `FALLBACK_PROVIDER` empty |
| Older conversation turns, to write a short summary | The answer model's vendor | When a conversation is longer than the memory window | Same as the first row |
| **Passages of each document** and each **question**, to be turned into vectors | The embedding vendor, only if `EMBEDDING_PROVIDER` is `gemini` or `azure_openai` | When documents are indexed and when a question is asked | Keep `EMBEDDING_PROVIDER=huggingface` (the default on the VM): the model runs on the machine and nothing is sent |
| **Scanned PDF pages** | Azure Document Intelligence | Only if `DOCUMENT_INTELLIGENCE_ENDPOINT` is set | Leave it unset (pages with no text are then skipped) |
| **Page addresses** (which contain document and conversation ids) and the visitor's IP address | PostHog (the analytics vendor) | Only if `POSTHOG_KEY` is set **and** the person accepted the cookie notice. No question, answer or document text is sent; session replay is switched off in the code | Leave `POSTHOG_KEY` empty |
| **Counts, durations, model names and error types** | The OTLP collector named in `OTEL_EXPORTER_OTLP_ENDPOINT` | Only if it is set | Leave it unset. No question, answer or passage text is ever attached |

## What never leaves

- The uploaded files themselves, the search index, accounts, password hashes and the audit log.
- Question and answer text in logs, traces or metrics (a test, `tests/api/test_telemetry_wiring.py`, searches every
  span for it).

## Things to know

- **Permissions apply before anything is sent.** Only passages from collections the asker can read are ever put in a
  prompt, and the answer cache is keyed by the set of collections, so one person never receives an answer built from
  another's.
- **There is no per-collection "do not send to a vendor" switch yet.** While a vendor key is set, every collection a
  person can read may be quoted to that vendor. If some documents must not leave the machine, keep them out of this
  deployment, or run it with `ANSWER_PROVIDER=fake`, until that switch exists.
- **Uploaders are not told in the app** that answers involve a vendor. Tell them.
- **What the vendors keep is theirs to say.** The terms below are not in this repository and have not been checked.
  Fill the table in once someone has read them, and record the date.

## Vendor record (to fill in)

| Vendor and use | Region | Retention and training terms | Terms checked (link and date) | Checked by |
| --- | --- | --- | --- | --- |
| Anthropic (answers) | | | | |
| Google Gemini (answers or embeddings) | | | | |
| Azure OpenAI (answers or embeddings) | | | | |
| Azure Document Intelligence (OCR) | | | | |
| PostHog (analytics) | EU by default (`eu.i.posthog.com`) | | | |

Spend: set a monthly limit on each vendor account as well as the app's own budgets (see
[security.md](security.md)). The app's figures are estimates.
