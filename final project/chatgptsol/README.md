# Multi-agent research assistant

## Try it on this computer

Double-click **Start.cmd** in chatgptsol. Keep the console open while using the browser. Closing it stops the local server. The first scoring run loads MiniLM into memory.

1. Leave **Offline demo** selected and choose **Suggest questions**.
2. Edit, add or remove questions. The default cutoff is 0.40 and the default limit is 10 records per source per attempt. Choose **Approve plan and search** to start.
3. Check each paper's source and expand **Original abstract**. Open **All scores and exclusions** to see how individual records were handled.
4. Download the Markdown and JSON reports or open the run folder under reports. Each run has its own folder.

The demo uses a fixed topic, transformer models for natural language processing. Its 12 real arXiv records came from the arXiv metadata API by paper ID. The sample includes several BERT and attention papers so you can test ranking and see a gap for a different question. The default run uses the first 10 records. It replays the same sample on each attempt and uses prepared rewordings and the first sentence of each included abstract. The sample is useful for checking the workflow. It cannot establish the extent of research in a field. External source links require internet access.

## Live search

Choose **Live search**, enter an English topic and supply a free Groq key in the browser or through the GROQ_API_KEY environment variable. The browser field takes precedence. The app keeps the key in memory during the session and excludes it from logs and reports. Groq receives the topic for planning and the selected titles and abstracts for summarisation. Groq hosts the openai/gpt-oss-120b model. A separate OpenAI account is unnecessary.

For Semantic Scholar, you can optionally enter a separate API key in Live search or set SEMANTIC_SCHOLAR_API_KEY before starting the app. Request one at https://www.semanticscholar.org/product/api#api-key-form. Anonymous requests share a quota. The app sends this key only to Semantic Scholar and excludes it from reports and logs.

A 429 means a rate limit was reached. The Retriever waits at least 15 seconds before one retry, honours longer Retry-After instructions and defers waits longer than a minute. If the limit persists, the app continues with arXiv and pauses Semantic Scholar requests in that run for at least 60 seconds. The report records each deferred attempt separately from a successful empty search. The delay is a local backoff, not a guarantee of how soon the service will accept a request.

For local inference, run Ollama with the llama3.2 model installed. The app tries Ollama when Groq is unavailable or no key is set. Both search services still receive search terms. If both models fail during planning, the app stops before retrieval. If summarisation fails, the report labels the abstract excerpt. If rephrasing fails, the Planner records the failure and the shortfall.

The Retriever queries arXiv and Semantic Scholar on every live attempt, using the latter's open-access filter. It requests metadata and abstracts only. The app retries transient errors once and records failures alongside successful results. The service may limit anonymous requests. A valid source link in the report means the URL passed a format check. Check the paper page for availability, corrections and withdrawal notices.

## Design decisions

- A local Python server and a plain browser interface keep setup small. The server binds to loopback and accepts one active job at a time to avoid overlapping requests. The approved plan is frozen for the run.
- The limit range is 1–100 per source. Ten keeps the initial review manageable. Each question starts with a keyword query derived from its wording. arXiv uses OR across terms to broaden recall. Semantic Scholar receives the same terms as a phrase of search words.
- The Processor deduplicates within each question using DOI, arXiv ID, URL or normalised title. The first usable record represents a match. A record can qualify separately for another question. The three-paper minimum counts unique papers across attempts.
- MiniLM compares the approved question with each title and abstract using cosine similarity. The model truncates long inputs to its token limit. All attempts use the original question as the reference so scores stay comparable. The cutoff is a screening heuristic. A score measures similarity, not research quality or factual accuracy.
- The Planner stops after three qualifying papers or two rephrases. It keeps all qualifying records and marks a shortfall as an evidence gap in this search. Agent messages and record IDs connect each result to the corresponding question.
- Storage verifies both files before publishing the run folder. The JSON preserves the individual retrieval records and the ranked IDs separately, so a later analysis can reconstruct which records were excluded. Reports include abstracts and may contain private research topics. Review them before sharing.

## Data retained for the future report

The JSON contains the approved questions, query wording, source, attempt, returned count, failure status, date, authors, subject labels when available, identifiers, scores, duplicate references and exclusion reasons. It also records the cutoff, limit, summary method, gaps and timed agent messages. This supports later investigation of source overlap, missing metadata, coverage by year and screening effects. Keep failed requests distinct from successful empty searches. The sample and per-source limit constrain what can be inferred. Visual design remains open.

## Reinstall or test

For a fresh Windows setup with Python 3.14, run these commands from chatgptsol in PowerShell. The model download is a one-time step and uses the public model repository for weights only.

```powershell
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt
.venv/Scripts/python -c "from huggingface_hub import snapshot_download; snapshot_download('sentence-transformers/all-MiniLM-L6-v2', local_dir='model', allow_patterns=['*.json','*.txt','model.safetensors'])"
.venv/Scripts/python -m pytest -q
```

The browser test uses Microsoft Edge. The tests cover the approval gate, real offline scoring, ranked results, duplicate handling, gaps, file verification and downloads. Groq and Ollama tests use simulated responses. A live arXiv metadata check succeeded. Semantic Scholar returned HTTP 429 on both attempts. Live LLM responses and successful live Semantic Scholar results remain unverified.
