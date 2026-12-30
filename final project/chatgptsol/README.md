# Multi-agent research assistant

[Design decisions and deviations](DESIGN_DECISIONS.txt) records the original proposal, who made each decision, what changed and why. [Project instructions](AGENTS.md) require future agents to update the log alongside each design change.

## Try it on this computer

Double-click **Start.cmd** in chatgptsol. Keep the console open while using the browser. Closing it stops the local server. The first scoring run loads MiniLM into memory.

1. Leave **Offline demo** selected and choose **Suggest questions**.
2. Edit, add or remove questions. The default cutoff is 0.40 and the default limit is 10 records per source per attempt. Choose **Approve plan and search** to start.
3. Check each paper's source and expand **Original abstract**. Open **All scores and exclusions** to see how individual records were handled.
4. Download the Markdown and JSON reports or open the run folder under reports. Each run has its own folder.

The demo uses a fixed topic, transformer models for natural language processing. Its 12 real arXiv records came from the arXiv metadata API by paper ID. The sample includes several BERT and attention papers so you can test ranking and see a gap for a different question. The default run uses the first 10 records. It replays the same sample on each attempt and uses prepared rewordings and the first sentence of each included abstract. The sample is useful for checking the workflow. It cannot establish the extent of research in a field. External source links require internet access.

## Live search

Choose **Live search**, enter an English topic and supply a free Groq key in the browser or through the GROQ_API_KEY environment variable. The browser field takes precedence. The app keeps the key in memory during the session and excludes it from logs and reports. Groq receives the topic for planning, candidate abstracts for screening and selected abstracts for summarisation. Groq hosts the openai/gpt-oss-120b model. A separate OpenAI account is unnecessary.

For Semantic Scholar, you can optionally enter a separate API key in Live search or set SEMANTIC_SCHOLAR_API_KEY before starting the app. Request one at https://www.semanticscholar.org/product/api#api-key-form. Anonymous requests share a quota. The app sends this key only to Semantic Scholar and excludes it from reports and logs.

### Request timing and rate limits

The Retriever starts independent searches together for each approved question, then hands the results to the Processor in the selected source order. The app, comparison and key checker share local timing controls. Each provider has its own lock. The timing files in the system temporary directory contain only clock values and quota counters. They cannot coordinate other software or devices.

- [arXiv API terms](https://info.arxiv.org/help/api/tou.html) require a single connection and at least three seconds between calls. The prototype uses 3.1 seconds between starts. A slow response can already consume that interval.
- [Semantic Scholar](https://webflow.semanticscholar.org/product/api) allows one request per second across endpoints for a starter key. The prototype uses 1.1 seconds across both search endpoints.
- [OpenAlex](https://help.openalex.org/api/authentication/) allows 30 requests per second with a free key or ten without. Searches with more than five Boolean operators allow two per second with a key or one without. The app uses 0.04 or 0.11 seconds for ordinary queries and 0.55 or 1.1 seconds for broader queries, respectively.
- [Groq](https://console.groq.com/docs/rate-limits) lists ten requests per minute and 8,000 tokens per minute for the free GPT-OSS 120B model. Requests start at least 6.2 seconds apart. The app reads available quota headers and estimates the next call's token needs. It waits for the token reset if necessary, or uses the fallback when the reported pause is too long. Account-specific limits may differ.
- [Ollama](https://docs.ollama.com/faq) runs locally and queues requests. The app sends calls in sequence without a fixed internet-service delay. A temporary overload can trigger one retry.

A 429 means a rate limit was reached. The app honours Retry-After, including HTTP dates, and defers waits longer than one minute. Semantic Scholar has a 15-second minimum retry delay. Other services have a four-second default. A second consecutive 429 within a minute pauses that source for at least 60 seconds across the app, key checker and comparison. The report distinguishes failed, deferred, empty and reused searches. If a rephrase produces the same query for a source within a question, the app reuses its earlier successful response, even if it was empty. A new question or run starts fresh. Restart Start.cmd after updating the server code.

For local inference, run Ollama with the llama3.2 model installed. A refused local connection stops that attempt immediately. Ollama has a 180-second inference timeout to allow for a cold start. A local timeout does not trigger a second request. If Groq has a long quota pause, the app shows the estimated reset in local time. Groq's daily request limit applies across the organisation. Check the [Groq limits page](https://console.groq.com/settings/limits) for your allocation. The app tries Ollama when Groq is unavailable or no key is set. All search services still receive search terms. If both models fail during planning, the app stops before retrieval. If summarisation fails, the report labels the abstract excerpt. If rephrasing fails, the Planner expands the approved search alternatives and records the failure.

Review the three editable requirements for each question. They cover the population or setting, exposure or method, and outcome. Separate alternatives within a requirement with |. If you edit a question, check its requirements again before approving the search.

The review screen lets you select arXiv, Semantic Scholar and OpenAlex before approval. All three start selected. Only selected sources receive queries. Each report records the selected sources, elapsed search time and the status of each request. OpenAlex accepts an optional key in the browser or via OPENALEX_API_KEY. It searches titles and abstracts of open-access works. Semantic Scholar uses its open-access filter. Free access does not establish a reuse licence. The app requests metadata and abstracts only. The app retries transient errors once and records failures alongside successful results. The service may limit anonymous requests. A valid source link in the report means the URL passed a format check. Check the paper page for availability, corrections and withdrawal notices.

## Design decisions

- A local Python server and a plain browser interface keep setup small. The server binds to loopback and accepts one active job at a time to avoid overlapping requests. The approved plan is frozen for the run.
- The limit range is 1–100 per source. Ten keeps the initial review manageable. Searches require each concept and group alternative terms with OR. Semantic Scholar uses its Boolean bulk endpoint, so the app applies the record limit to the returned page before local ranking. Retries expand alternatives while preserving the approved concepts. The fixed offline demo still uses its sample and similarity cutoff.
- The Processor checks each unique abstract against the approved requirements. It validates model quotations against the actual abstract. Missing evidence, mixed ages without separate results and ambiguous matches go to Needs review. Local checks can identify explicit under-five age bounds and some direct measurement statements when a model is unavailable. A missing age range cannot be inferred from preschool alone. These decisions are provisional and should be checked against the paper.
- The Processor deduplicates within each question using DOI, arXiv ID, URL or normalised title. The first usable record represents a match. The Processor reuses the scores and checks for previously screened records when a question is rephrased. A record can qualify separately for another question. The three-paper minimum counts only unique papers meeting every criterion and the cutoff across attempts.
- MiniLM compares the approved question with each title and abstract using cosine similarity. The model truncates long inputs to its token limit. All attempts use the original question as the reference so scores stay comparable. The cutoff is a screening heuristic. A score measures similarity, not research quality or factual accuracy.
- The Planner stops after three qualifying papers or two rephrases. It keeps all qualifying records and marks a shortfall as an evidence gap in this search. Agent messages and record IDs connect each result to the corresponding question.
- Storage verifies both files before publishing the run folder. The JSON preserves the individual retrieval records and the ranked IDs separately, so a later analysis can reconstruct which records were excluded. Reports include abstracts and may contain private research topics. Review them before sharing.

## Data retained for the future report

The JSON contains the approved questions, criteria, per-criterion judgments, supporting quotes, screening method, query wording, source, attempt, returned count, failure status, date, authors, subject labels when available, identifiers, scores, duplicate references and exclusion reasons. It also records the cutoff, limit, summary method, gaps and timed agent messages. This supports later investigation of source overlap, missing metadata, coverage by year and screening effects. Keep failed requests distinct from successful empty searches. The sample and per-source limit constrain what can be inferred. Visual design remains open.

## Reinstall or test

For a fresh Windows setup with Python 3.14, run these commands from chatgptsol in PowerShell. The model download is a one-time step and uses the public model repository for weights only.

```powershell
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt
.venv/Scripts/python -c "from huggingface_hub import snapshot_download; snapshot_download('sentence-transformers/all-MiniLM-L6-v2', local_dir='model', allow_patterns=['*.json','*.txt','model.safetensors'])"
.venv/Scripts/python -m pytest -q
```

## Compare Groq and Ollama on the same papers

Use **Start.cmd** on the feature/model-benchmark branch. Close the previous
server window first, or use the new address printed by the launcher.
For one-time setup on a new Windows machine, **Setup benchmark.cmd** offers
to install Ollama, download the default Llama 3.2 3B model, check local
inference and open the app. It needs about 6 GB of space. For manual setup,
install [Ollama for Windows](https://ollama.com/download/windows), start it,
run `ollama pull llama3.2` and install the requirements above.

1. Choose **Live search**. Enter the Groq key and any search keys in the
   session fields, or use the existing environment variables.
2. Enter a topic and choose **Suggest questions**, or enter the exact
   question and choose **Enter my own question** to skip the planning call.
   Fill the three criteria. For a first test, try *How does quantization change
   inference latency in large language models?* with *large language models |
   LLMs*, *quantization | quantisation* and *inference latency | inference speed*.
3. Review the sources, cutoff and limit. Tick **Compare Groq GPT-OSS 120B
   and Ollama Llama 3.2 3B** and select **Approve and compare models**.
   The comparison checks the local model before paper retrieval. Keep the
   server open until both downloads appear. The results are also saved in
   `reports/<run ID>/comparison.pdf` and `comparison.json`.

Each question uses one shared retrieval and MiniLM ranking. If either model
has fewer than three qualifying papers, the same approved concepts expand for
both, up to three attempts. Both models start each screening batch together.
For each paper accepted by either, both write a summary. This includes
summaries for papers a model rejected, so the two summaries can be compared.
The original search workflow remains available with the checkbox clear.

The PDF shows timings, linked titles, screening decisions, paired summaries,
counts, search queries and any errors. The JSON adds raw records, source
statuses, batch timestamps, checks and quotations. Model time includes quota
waits and retries. The wall time includes shared search and MiniLM, excluding
question planning, the local readiness check and report generation. The app
never substitutes another model or an extract. If a model fails, the PDF
identifies the partial run. An empty search or shared rule-based rejection
provides no paired model evidence. Agreement measures consistency. Compare
the summaries and accepted papers against the linked sources to judge quality.

The comparison can use one Groq request per screened candidate and one per
paper accepted by either model, plus any planning and retries. Start with one
question and a modest record limit to keep within the daily allowance. With
three sources, a limit of 5 and three attempts, up to 45 records can be
retrieved and up to 90 model requests made before retries and planning.
Duplicates and local exclusions reduce that number.

## Compare the three providers

To check the two search keys first, double-click **Check search keys.cmd**. Each supplied key gets one small search, without retries or a report. A successful response means that the search worked with that key supplied. A 401 indicates authentication failure, a 403 indicates denied access and a 429 indicates a rate limit. A 429 alone cannot confirm key validity. The checker shows the provider's Retry-After delay when available or the remaining local pause if a request is deferred. This check uses the regular search endpoint. Grouped searches in the app use the bulk endpoint. Both share the same per-second limit. Press Enter to skip a key if no corresponding environment variable is set. Use the actual API keys, not account passwords or verification codes.

Double-click **Repeat comparison.cmd** in chatgptsol to enter keys privately for one run. Paste your Semantic Scholar key, press Enter, then do the same for OpenAlex. The console hides the characters. Press Enter on a blank prompt to use the corresponding environment variable or anonymous access. The keys are passed directly to the search providers in memory. The app's browser fields are separate from this launcher. The comparison uses local MiniLM, so it does not request the Groq key.

Alternatively, run `.venv/Scripts/python -X utf8 compare_sources.py` from chatgptsol to repeat the five practice questions. This sends public search terms to all three sources and uses your configured keys if available. Each provider receives one query per question with the same three concepts. The fixed ten-record limit keeps the sample comparable. The script runs the Retriever and MiniLM without rephrasing, LLM screening or summarisation. Each dated folder under reports contains data.json with the queries, per-request response times, delays, statuses, rankings and deduplicated counts. Reports remain local. Each question's retrieval_seconds measures elapsed wall time across concurrent searches. Per-source times can overlap, so their sum is not the run duration.

A distinct paper can occur in multiple sources. An exclusive paper occurs in only one source in the returned sample. DOI, PubMed ID, arXiv ID, URL and normalised title are matched transitively. A failed or deferred search cannot establish an absence of papers. Successful empty searches count toward timing. The 0.40 similarity metric identifies candidates for review and does not establish eligibility.

The browser test uses Microsoft Edge. The tests cover the approval gate, real offline scoring, ranked results, duplicate handling, gaps, file verification and downloads. Groq and Ollama tests use simulated responses. The screen-time regression checks cover university students, an older age range, mixed ages, missing evidence and verified quotations. The earlier six-source comparison is historical. The final keyed run completed all five questions on each of the three retained sources. New comparisons use only arXiv, Semantic Scholar and OpenAlex. Live LLM responses remain unverified.
