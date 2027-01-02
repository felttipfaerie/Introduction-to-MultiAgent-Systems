# Multi-agent research assistant

[Design decisions and deviations](DESIGN_DECISIONS.txt) records the original proposal, who made each decision, what changed and why. [Project instructions](AGENTS.md) require future agents to update the log alongside each design change.

## Try it on this computer

Double-click **Start.cmd** in chatgptsol. Keep the console open while using the browser. Closing it stops the local server. The first scoring run loads MiniLM into memory.

1. Leave **Offline demo** selected and choose **Suggest questions**.
2. Edit, add or remove questions. The default limit is 10 records per source and question. Choose **Approve plan and search** to start.
3. Review **Search coverage** and select a question or cluster. Expand **Original abstract** under a paper to check its evidence.
4. Download the Markdown and JSON reports or open the run folder under reports. Each run has its own folder.

The demo uses a fixed topic, transformer models for natural language processing. Its 12 real arXiv records came from the arXiv metadata API by paper ID. The default run uses the first 10 for each question. Each distinct paper appears once with an abstract excerpt. The sample is useful for checking the workflow. It cannot establish the extent of research in a field. External source links require internet access.

## Explore a report

Choose **Open a saved report** on the start screen to open a local run without sending new queries. The app builds the same dashboard from earlier reports, including usable records previously below a cutoff. Original downloads remain as saved.

- **Search coverage** counts all returned records. Hover, focus or tap a total for its definition. **Cleaned** counts usable papers once across the run. **Duplicates** counts distinct papers with multiple usable records. **Extra copies** counts the additional records beyond the first. One paper found 30 times gives one duplicate and 29 extra copies. **Unique to Source** counts papers found by just one database. **Missing Abstract** counts records without an abstract, including records where another source supplied one. Rate limits include successful retries. Expand **Search details and queries** for failed and deferred searches.
- **Research question** expands to show the full question text. Select one question or **All questions** to change the paper list, shared keywords and findings chart together. All questions uses the highest score per paper across its matches.
- **Keywords** filter the list to a cluster of papers with shared terms. Select the same button again to clear it. The app compares titles and abstracts using TF-IDF and average-linkage clustering. Papers outside clusters remain in the full list.
- **Claim to compare** offers up to three sentences from matching abstracts or **Choose your own**. The suggestions use wording that indicates results or comparisons. Check the context before choosing one. **Analyse with local Llama** makes one local model call per unreviewed paper and can take time. It uses up to 5,500 characters of the abstract. A missing or invalid response leaves a paper awaiting review.
- **Findings** plot Llama's estimate of a paper's direction against the claim, from −100 for a clear challenge to +100 for clear support. Zero represents mixed or balanced findings. Height shows relevance to the selected question. The score is a judgement of the abstract's wording. Check the original sentence before interpreting it. Insufficient evidence and unreviewed papers remain in the list. Select a count to filter the list or select a point to open its abstract. Findings reset when you change the claim.
- **Citations** filters to the most or least cited papers in the selected question and keyword group, including ties. **Sort by** also orders the full list by citation count, relevance or date in either direction. Semantic Scholar and OpenAlex provide citation counts with their search responses. Each paper shows the counts by source. Sorting and filtering use the highest available count. Missing counts sort last and are excluded from both citation filters. Older reports and the offline sample may lack counts. A reported zero is a valid count. A publication year is used when a full date is unavailable. Undated and unscored papers sort last. arXiv dates refer to first submission.

## Live search

Start Ollama with Llama 3.2 3B installed. On a new machine, install [Ollama for Windows](https://ollama.com/download/windows) and run `ollama pull llama3.2` once. Choose **Live search** and enter an English topic. Planning, findings and summaries run locally without a model key.

### Save your search keys

Choose **Live search**. Both key fields appear directly if either service lacks a configured key. Paste your Semantic Scholar key and choose **Save key**. Repeat for OpenAlex. The fields clear after saving. When both services have saved or environment keys, **Search API keys** starts collapsed on the next visit. Expand it to edit or remove a key. You can leave both fields blank for future searches, including after restarting Start.cmd.

Saving is optional. Windows Credential Manager keeps each saved key for your Windows account on this computer. The app only returns the saved status to the browser. The keys stay out of reports and activity logs. Only the corresponding selected service receives its key during retrieval. Saving checks the format. Use **Check search keys.cmd** to test whether a service accepts its key.

- **One search** — leave a key in its field and approve the search without saving. This overrides the configured key for that search.
- **Replace** — paste the new value and choose **Save key** again.
- **Remove** — choose **Forget saved key** for that service. This removes its Windows entry. A configured environment variable still applies.

The app uses a typed key first, then the service's environment variable, then the Windows entry. The variables are SEMANTIC_SCHOLAR_API_KEY and OPENALEX_API_KEY. With no key, the app uses anonymous access. [Semantic Scholar keys](https://www.semanticscholar.org/product/api#api-key-form) and [OpenAlex keys](https://help.openalex.org/api/authentication/) are separate. arXiv requires no key.

### Request timing and rate limits

The Retriever starts independent searches together for each approved question, then hands the results to the Processor in the selected source order. The app, comparison and key checker share local timing controls. Each provider has its own lock. The timing files in the system temporary directory contain only clock values and quota counters. They cannot coordinate other software or devices.

- [arXiv API terms](https://info.arxiv.org/help/api/tou.html) require a single connection and at least three seconds between calls. The prototype uses 3.1 seconds between starts. A slow response can already consume that interval.
- [Semantic Scholar](https://webflow.semanticscholar.org/product/api) allows one request per second across endpoints for a starter key. The prototype uses 1.1 seconds across both search endpoints.
- [OpenAlex](https://help.openalex.org/api/authentication/) allows 30 requests per second with a free key or ten without. Searches with more than five Boolean operators allow two per second with a key or one without. The app uses 0.04 or 0.11 seconds for ordinary queries and 0.55 or 1.1 seconds for broader queries, respectively.
- [Ollama](https://docs.ollama.com/faq) runs locally and queues requests. The app sends calls in sequence without a fixed internet-service delay. A temporary overload can trigger one retry.

A 429 means a rate limit was reached. The app honours Retry-After, including HTTP dates, and defers waits longer than one minute. Semantic Scholar has a 15-second minimum retry delay. Other services have a four-second default. A second consecutive 429 within a minute pauses that source for at least 60 seconds across the app, key checker and comparison. The report distinguishes failed, deferred and empty searches. Restart Start.cmd after updating the server code.

A refused local connection stops that request immediately. If planning fails, use **Enter three questions** to enter the plan manually. If summarisation fails, the report labels the first sentence of the abstract as an excerpt.

Llama receives the approved question, title and first 5,500 characters of each abstract. It is asked to indicate when the abstract does not answer the question. Summaries can be a string or a list of one or two non-empty strings. Two entries are joined with a space. The combined limit is 600 characters. Question planning requires three strings.

Choose **Suggest questions** and edit the three questions before approving the search. Live search uses the question wording alone. Each distinct paper with a valid source link, title and abstract is ranked and summarised. The similarity score determines the order. The live workflow has no eligibility checks, review queue or minimum score.

The review screen lets you select arXiv, Semantic Scholar and OpenAlex before approval. All three start selected. Only selected sources receive queries. Each report records the selected sources, elapsed search time and the status of each request. It searches titles and abstracts of open-access works. Semantic Scholar uses its open-access filter. Free access does not establish a reuse licence. The app requests metadata and abstracts only. The app retries transient errors once and records failures alongside successful results. The service may limit anonymous requests. A valid source link in the report means the URL passed a format check. Check the paper page for availability, corrections and withdrawal notices.

## Design decisions

- A local Python server and a plain browser interface keep setup small. The server binds to loopback and accepts one active job at a time to avoid overlapping requests. The approved plan is frozen for the run.
- The limit range is 1–100 per source. Ten keeps the initial review manageable. Semantic Scholar receives the question as a regular relevance search. arXiv and OpenAlex search for alternative phrases from the question. The offline demo uses its fixed sample.
- The Processor groups records by DOI, arXiv ID, PubMed ID, URL or normalised title across the run. The first usable record represents each paper. The summary uses its first matching question. Each question keeps its own relevance scores.
- MiniLM compares the approved question with each title and abstract using cosine similarity. The model truncates long inputs to its token limit. A score measures similarity, not research quality or factual accuracy.
- The Planner searches each selected source once per approved question, subject to service retries and the record limit. It retains all usable papers from that response. The three-paper stopping rule, automatic rephrasing and demo cutoff have been removed.
- Storage verifies both files before publishing the run folder. The JSON preserves the individual retrieval records and the ranked IDs separately, so a later analysis can reconstruct which records were excluded. Reports include abstracts and may contain private research topics. Review them before sharing.

## Data retained for the future report

The JSON contains approved questions, query wording, source, returned count, failure status, date, authors, subject labels when available, identifiers, scores and duplicate references. Raw retrieval records remain available for coverage auditing. The dashboard lists distinct papers with a title, abstract and valid source link. It retains matching questions, sources, coverage counts and clusters. The sample and per-source limit constrain what can be inferred.

## Reinstall or test

For a fresh Windows setup with Python 3.14, run these commands from chatgptsol in PowerShell. The model download is a one-time step and uses the public model repository for weights only.

```powershell
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt
.venv/Scripts/python -c "from huggingface_hub import snapshot_download; snapshot_download('sentence-transformers/all-MiniLM-L6-v2', local_dir='model', allow_patterns=['*.json','*.txt','model.safetensors'])"
.venv/Scripts/python -m pytest -q
```

## Compare the three providers

To check the two search keys first, double-click **Check search keys.cmd**. Each supplied key gets one small search, without retries or a report. A successful response means that the search worked with that key supplied. A 401 indicates authentication failure, a 403 indicates denied access and a 429 indicates a rate limit. A 429 alone cannot confirm key validity. The checker shows the provider's Retry-After delay when available or the remaining local pause if a request is deferred. This check uses the regular search endpoint. The separate source comparison uses the bulk endpoint. Both share the same per-second limit. The checker uses configured keys automatically. For a missing key, paste it privately or press Enter to skip. Use the actual API keys, not account passwords or verification codes.

Double-click **Repeat comparison.cmd** in chatgptsol to use saved or environment keys. The console prompts only for missing keys. Paste a key for this run or press Enter for anonymous access. The console hides the characters. For a private one-run override, run `.venv/Scripts/python -X utf8 compare_sources.py --prompt-keys`. Leave either prompt blank to use its configured key. The comparison uses local MiniLM.

Alternatively, run `.venv/Scripts/python -X utf8 compare_sources.py` from chatgptsol to repeat the five practice questions. This sends public search terms to all three sources and uses your configured keys if available. Each provider receives one query per question with the same three concepts. The fixed ten-record limit keeps the sample comparable. The script runs the Retriever and MiniLM without rephrasing, LLM screening or summarisation. Each dated folder under reports contains data.json with the queries, per-request response times, delays, statuses, rankings and deduplicated counts. Reports remain local. Each question's retrieval_seconds measures elapsed wall time across concurrent searches. Per-source times can overlap, so their sum is not the run duration.

A distinct paper can occur in multiple sources. An exclusive paper occurs in only one source in the returned sample. DOI, PubMed ID, arXiv ID, URL and normalised title are matched transitively. A failed or deferred search cannot establish an absence of papers. Successful empty searches count toward timing. The 0.40 similarity metric identifies candidates for review and does not establish eligibility.

The browser test uses Microsoft Edge. The tests cover the approval gate, real offline scoring, ranked results, duplicate handling, search coverage, saved dashboards, claim review, file verification and downloads. Ollama tests use simulated responses. Live ranking tests cover mixed ages, low scores, duplicate papers and missing publication dates. The earlier six-source comparison is historical. The final keyed run completed all five questions on each of the three retained sources. New comparisons use only arXiv, Semantic Scholar and OpenAlex. The live workflow uses the installed local Llama model.
