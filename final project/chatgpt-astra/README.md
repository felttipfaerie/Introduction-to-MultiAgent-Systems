# Folio · Python research assistant

## First run on this PC

Double-click Start.cmd. Keep the console open while working. Use Ctrl+C in the console to stop the server. It serves one request at a time on a random loopback port. This keeps local use simple and serialises source calls. A live search can take several minutes.

1. Choose Offline sample, then Draft questions. Review both questions and approve at 0.40.
2. Expect three papers for Q1 and an evidence gap after three attempts for Q2. Expand each search to inspect exclusions. Open a source to review its sample note.
3. Draft again at 0.75. Only two papers should pass Q1 even after repeated retrieval. The sample uses fixed records, hand-written notes and scores tied to question position. Edits exercise approval only.
4. For live research choose Groq, create a private key at [Groq Console](https://console.groq.com/keys) and paste it into the password field. You can also set GROQ_API_KEY before launch. Close the tab to clear the field. Never put a key into the topic, code, chat or a report.
5. Enter an English topic. Edit the proposed questions, then approve. Check titles, summaries and links before use. Results are read-only to preserve the original audit. Download a Markdown copy for editing.
6. Each completed run creates reports/<timestamp-random suffix>/report.md and report.json. Both are read back and checked. Source verification checks the recorded link, not its current availability or the accuracy of generated text.

## Live services and privacy

Groq receives the planning topic, question text, query revisions and selected titles and abstracts. The local server forwards the key to Groq only. When the key is absent or Groq fails, the app tries Ollama at 127.0.0.1:11434 using llama3.2. Install Ollama separately and run `ollama pull llama3.2` or set OLLAMA_MODEL to an installed model. Choose Ollama only to keep LLM prompts local. Both live modes send search terms to external indexes. Check free quotas before running a large plan.

MiniLM runs on CPU and may fetch weights from Hugging Face on first use. Reports contain questions, queries, metadata and abstracts, including rejected records. They remain locally until you delete them. Review before sharing. No paper PDFs are requested.

## Semantic Scholar access and search coverage

Both live modes accept a separate optional Semantic Scholar key in the browser or via SEMANTIC_SCHOLAR_API_KEY. Request one at [Semantic Scholar](https://www.semanticscholar.org/product/api). The key goes only to Semantic Scholar after approval. The JSON records whether a key was supplied without saving it. Leave both blank for shared access.

Semantic Scholar requests start at least two seconds apart. A 429 triggers up to two retries with minimum waits of 10 and 20 seconds. Longer Retry-After instructions take precedence. After repeated throttling the next query observes a 40-second cooldown. When more than 60 seconds remain, Folio skips that source and records incomplete coverage until the cooldown expires.

A question below target is marked Search incomplete if any source request remained unresolved. A successful retry counts as completed. A different reformulation does not repair the missing results of an earlier query. Target met can coexist with partial coverage. Only completed low-yield searches get the Evidence gap label.

## Model checks and backup history

Groq uses openai/gpt-oss-120b. If Groq reports an unavailable or retired model, Folio tries openai/gpt-oss-20b before Ollama. Authentication and quota failures go directly to Ollama. Explicit Ollama mode never contacts Groq. See [Groq model retirements](https://console.groq.com/docs/deprecations).

Run the normal pytest suite offline. To check both deployed model IDs and the actual JSON response contract before a demonstration, set GROQ_API_KEY privately in your environment and run:

    $env:FOLIO_LIVE_TEST = "1"
    .venv\Scripts\python.exe -m pytest -q test_groq.py -k live

This sends a generic planning prompt to each model and uses your quota. Missing credentials skip these checks. A successful backup cannot mask a failed primary in these tests.

The page, Markdown and JSON include backup history. Planning applies to the whole run. Each subsequent switch includes a question and attempt number. Summary entries refer to the search that first found the paper. A failed backup is shown separately from a successful one. Retries on the same service remain in the detailed JSON log.

## Implementation choices

- Python standard library HTTP server and a plain HTML page keep the offline path dependency-free. The planner proposes three questions. The editable range of one to five limits prototype runtime. Approval applies to questions and subsequent query variants. The model is prompted to retain scope, which needs manual checking.
- The planner requests short phrases. arXiv joins them with AND. Semantic Scholar receives plain text after errors or zero hits. Only confirmed open-access records with usable metadata and HTTPS links qualify. Other transient failures get one retry, subject to backoff. Failed query generation uses topic words. Failed summarisation uses a labelled first-sentence excerpt.
- MiniLM compares the approved question to each title and abstract using cosine similarity of unit vectors. Long abstracts can be truncated by the encoder. The question stays fixed so scores are comparable across attempts. A score of 0.40 is an experimental cutoff, not a probability.
- A matching DOI, version-independent arXiv ID or normalised title merges records. First qualifying occurrence wins. Titles can collide and renamed versions can escape detection. Each paper counts once per question and is summarised once across questions. All eligible matches from the final batch are retained even above three.
- The JSON protocol records question IDs, requests, replies and model activity. The Markdown groups source-linked summaries by paper ID. No automated factuality check or retraction screening is included.

## Future reporting plan

Preserve schema version 1 as the baseline. No chart type has been selected.

| Review question | Data to use | Interpretation limit |
|---|---|---|
| Which questions have little coverage? | questions, attempts, terms, sources, errors, status, matches | Separate failed retrieval from completed searches below target. Inspect repeated terms. |
| What did filtering remove? | candidates, decision, source_rank, score, threshold | Count hits and distinct papers separately. Each hit has one primary reason. Recalculate deduplication for another threshold. |
| Are certain years or fields concentrated? | year, categories, source, authors, identifiers | Keep missing metadata visible. Source taxonomies differ. Never infer demographic attributes from names. |
| How does ranking change visibility? | source_rank within query, cosine scores, matches in descending order | Retrieval is capped. Low-ranked records outside the first ten are unobserved. |
| How sensitive are findings to the index? | source attempts, failure logs, overlap by identifier | Backup runs are conditional. A fair comparison would need matched searches of both sources under a separately approved protocol. |

Before choosing visuals, manually label relevance for a sample including exclusions, compare thresholds and record the denominator for each measure. Inspect a cross-section of summaries against abstracts. The saved candidate pool can support retrospective comparisons only for queries actually run. Additional searches could change the pool. The offline sample must be excluded from analysis.

## Portable setup on Windows

Extract the ZIP first. For the offline sample, Python 3.11+ and Start.cmd suffice. For live ranking and tests run these commands from the extracted folder in PowerShell.

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m pytest -q
.\Start.cmd
```

Optional browser smoke test with Edge installed: install playwright in the same environment and run browser_check.py with that Python. This creates a demo report.

Adapter references include [Groq](https://console.groq.com/docs/deprecations), [Ollama](https://docs.ollama.com/api/chat), [arXiv](https://info.arxiv.org/help/api/user-manual.html) and [Semantic Scholar](https://www.semanticscholar.org/product/api/tutorial).

