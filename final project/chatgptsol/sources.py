"""Read metadata only. Each source returns the same fields, including missing values."""
import json
import math
import re
import time
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from tempfile import gettempdir

from filelock import FileLock
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, parse_qs, urlsplit
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET


def request(url, payload=None, headers=None, *, response_headers=None, timeout=40):
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"User-Agent": "ResearchAssistant/0.1 (local research prototype)", **(headers or {})}
    if data:
        headers["Content-Type"] = "application/json"
    with urlopen(Request(url, data, headers), timeout=timeout) as response:
        if response_headers is not None:
            response_headers.update((key.lower(), value) for key, value in response.headers.items())
        return response.read()


class RateLimited(RuntimeError):
    def __init__(self, message, seconds):
        super().__init__(message)
        self.seconds = seconds


def retry_after(headers):
    value = next((v.strip() for k, v in (headers or {}).items() if k.lower() == "retry-after"), "")
    if re.fullmatch(r"\d+(?:\.\d+)?", value):
        return math.ceil(float(value))
    if value:
        try:
            return max(0, math.ceil(parsedate_to_datetime(value).timestamp() - time.time()))
        except (ValueError, OverflowError, OSError):
            pass
    return 0


def retry(call, log, rate_delay=4, *, local=False, timeout=40):
    for attempt in range(2):
        try:
            return call()
        except (OSError, ValueError, KeyError, TypeError, ET.ParseError) as error:
            status = error.code if isinstance(error, HTTPError) else None
            cause = error.reason if isinstance(error, URLError) else error
            if status:
                messages = {
                    400: "The service rejected the request",
                    401: "The service rejected the API key",
                    403: "Access denied for this account or model",
                    404: "The requested endpoint or model was unavailable",
                    408: "The service timed out",
                    429: "Rate limit reached. Wait before trying again",
                }
                explanation = messages.get(status, "Service temporarily unavailable" if status >= 500 else "Request failed")
                reason = f"{explanation} (HTTP {status})"
            elif isinstance(cause, TimeoutError):
                reason = f"The service did not respond within {timeout} seconds"
                if local:
                    raise RuntimeError(reason) from error
            elif isinstance(cause, ConnectionRefusedError):
                reason = "Connection refused. Check that the service is running"
                if local:
                    raise RuntimeError("Connection refused on 127.0.0.1:11434. Start Ollama with llama3.2") from error
            elif isinstance(error, OSError):
                reason = "Could not reach the service. Check the connection"
            else:
                reason = "The service returned an unexpected response format"
            delay = rate_delay if status == 429 else 4
            if status:
                delay = max(delay, retry_after(error.headers))
            if status == 429 and (attempt or delay > 60):
                raise RateLimited(reason, max(60, delay)) from error
            if attempt or (status and status < 500 and status not in (408, 429)):
                raise RuntimeError(reason) from error
            if delay > 60:
                raise RuntimeError(f"{reason}, retry deferred by service") from error
            log(f"{reason}, retry in {delay}s")
            time.sleep(delay)


# The launcher, comparison and key checker can run in separate processes.
# Use the same monotonic clock for each provider, without storing credentials.
RATE_DIR = Path(gettempdir())
INTERVALS = {"arXiv": 3.1, "Semantic Scholar": 1.1, "Groq": 6.2}


def interval_for(service, url):
    if service != "OpenAlex":
        return INTERVALS[service]
    params = parse_qs(urlsplit(url).query)
    query = params.get("search.title_and_abstract", [""])[0]
    operators = re.findall(r"\b(?:AND|OR|NOT)\b", re.sub(r'"[^"]*"', "", query))
    if len(operators) > 5:
        return 0.55 if params.get("api_key") else 1.1
    return 0.04 if params.get("api_key") else 0.11


def groq_seconds(value):
    """Groq reset headers can contain durations such as 2m59.56s."""
    match = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+(?:\.\d+)?)s)?", value or "")
    if not match:
        return 0
    hours, minutes, seconds = match.groups()
    return int(hours or 0) * 3600 + int(minutes or 0) * 60 + float(seconds or 0)


def quota_wait(service, headers, token_estimate=0):
    """Use only the provider's numeric counters and durations."""
    if service == "Groq":
        if headers.get("x-ratelimit-remaining-requests") == "0":
            return groq_seconds(headers.get("x-ratelimit-reset-requests")) or 60
        remaining = headers.get("x-ratelimit-remaining-tokens", "")
        if remaining.isdigit() and int(remaining) < token_estimate:
            return groq_seconds(headers.get("x-ratelimit-reset-tokens"))
    if service == "OpenAlex" and headers.get("x-ratelimit-remaining") == "0":
        reset = headers.get("x-ratelimit-reset", "")
        return int(reset) if reset.isdigit() else 60
    return 0


def groq_pause(seconds, daily=False):
    reset = datetime.now() + timedelta(seconds=seconds)
    label = "Daily request limit reached" if daily else "Quota pause"
    return RateLimited(f"{label}. Retry after {reset:%d %b %Y at %H:%M:%S} local time", seconds)


def paced_request(service, url, payload=None, headers=None):
    """Keep calls sequential per provider and share pacing across local tools."""
    clock = RATE_DIR / f"chatgptsol-{service.lower().replace(' ', '-')}.rate"
    with FileLock(str(clock) + ".lock", timeout=45):
        try:
            state = json.loads(clock.read_text(encoding="ascii"))
        except (FileNotFoundError, ValueError):
            state = {}
        now = time.monotonic()
        last = state.get("last", 0)
        if last > now:  # Monotonic time restarted after a reboot.
            state = {}
            last = 0

        wait = max(0, last + interval_for(service, url) - now, state.get("resume", 0) - now)
        if service == "Groq" and state.get("token_reset", 0) > now:
            # A conservative estimate, not the model's exact token count.
            prompt_size = len(json.dumps(payload["messages"], ensure_ascii=False).encode("utf-8"))
            estimate = math.ceil(prompt_size / 3) + payload["max_completion_tokens"]
            if state["tokens"] < estimate:
                wait = max(wait, state["token_reset"] - now)
        if service == "Groq" and wait > 60:
            daily = state.get("daily_limit", False)
            # Older timing files recorded a successful daily reset as resume without a 429.
            if "daily_limit" not in state and not state.get("paused") and state.get("resume", 0) > now:
                daily = True
            raise groq_pause(math.ceil(wait), daily)
        if wait > 0 and state.get("paused"):
            seconds = math.ceil(wait)
            raise RateLimited(f"{service} paused after HTTP 429. Retry in {seconds}s.", seconds)
        if wait > 60:
            seconds = math.ceil(wait)
            raise RateLimited(f"{service} quota pause. Retry in {seconds}s.", seconds)
        if wait:
            time.sleep(wait)
        previous_limit = state.get("limited_at")
        state = {"last": time.monotonic()}
        clock.write_text(json.dumps(state), encoding="ascii")

        limits = {}
        try:
            if service == "Groq":
                result = request(url, payload, headers, response_headers=limits)
            elif service == "OpenAlex":
                result = request(url, response_headers=limits)
            elif headers:
                result = request(url, headers=headers)
            else:
                result = request(url)
        except HTTPError as error:
            if error.code == 429:
                response_headers = {k.lower(): v for k, v in (error.headers or {}).items()}
                delay = max(retry_after(error.headers), quota_wait(service, response_headers),
                            15 if service == "Semantic Scholar" else 4)
                now = time.monotonic()
                # A second 429 within a minute pauses all local callers, including the key checker.
                repeated = previous_limit is not None and now - previous_limit <= 60
                if repeated:
                    delay = max(60, delay)
                state.update(limited_at=now, resume=now + delay, paused=repeated or delay > 60)
                if service == "Groq":
                    state["daily_limit"] = response_headers.get("x-ratelimit-remaining-requests") == "0"
                clock.write_text(json.dumps(state), encoding="ascii")
                if delay > 60 and service == "Groq":
                    raise groq_pause(math.ceil(delay), state["daily_limit"]) from error
                if delay > 60:
                    raise RateLimited(f"HTTP 429. {service} requires a wait of {math.ceil(delay)}s",
                                      math.ceil(delay)) from error
                if repeated:
                    raise RateLimited("Repeated rate limit (HTTP 429)", 60) from error
            raise

        now = time.monotonic()
        if service == "Groq":
            remaining = limits.get("x-ratelimit-remaining-tokens", "")
            if remaining.isdigit():
                state["tokens"] = int(remaining)
                state["token_reset"] = now + groq_seconds(limits.get("x-ratelimit-reset-tokens"))
        delay = quota_wait(service, limits)
        if delay:
            state["resume"] = now + delay
            if service == "Groq":
                state["daily_limit"] = True
        if len(state) > 1:
            clock.write_text(json.dumps(state), encoding="ascii")
        return result


def arxiv(query, limit):
    params = urlencode({"search_query": query, "max_results": limit, "sortBy": "relevance"})
    feed = ET.fromstring(paced_request("arXiv", "https://export.arxiv.org/api/query?" + params))
    ns = {"a": "http://www.w3.org/2005/Atom", "ar": "http://arxiv.org/schemas/atom"}
    rows = []
    for entry in feed.findall("a:entry", ns):
        link = entry.findtext("a:id", "", ns).replace("http://", "https://")
        if not link.startswith("https://arxiv.org/abs/"):
            raise ValueError("Invalid arXiv result")
        rows.append({
            "title": entry.findtext("a:title", "", ns),
            "abstract": entry.findtext("a:summary", "", ns),
            "authors": [a.text for a in entry.findall("a:author/a:name", ns)],
            "year": entry.findtext("a:published", "", ns)[:4],
            "doi": entry.findtext("ar:doi", "", ns),
            "arxiv": link.split("/abs/")[-1], "url": link,
            "fields": [c.get("term") for c in entry.findall("a:category", ns)],
        })
    return rows


def scholar(query, limit, key=""):
    grouped = " + " in query
    params = urlencode({
        "query": query, "openAccessPdf": "",
        **({} if grouped else {"limit": limit}),
        "fields": "title,abstract,authors,year,externalIds,url,fieldsOfStudy,isOpenAccess",
    })
    endpoint = "search/bulk" if grouped else "search"
    url = "https://api.semanticscholar.org/graph/v1/paper/" + endpoint + "?" + params
    response = paced_request("Semantic Scholar", url, headers={"x-api-key": key} if key else None)
    result = json.loads(response)
    rows = []
    for paper in result["data"][:limit]:
        ids = paper.get("externalIds") or {}
        rows.append({
            "title": paper.get("title"), "abstract": paper.get("abstract"),
            "authors": [a.get("name") for a in paper.get("authors") or []],
            "pmid": ids.get("PubMed"),
            "year": paper.get("year"), "doi": ids.get("DOI"), "arxiv": ids.get("ArXiv"),
            "url": paper.get("url"), "fields": paper.get("fieldsOfStudy") or [],
            "open_access": paper.get("isOpenAccess"),
        })
    return rows


def unpack_abstract(index):
    """OpenAlex stores each word with the positions where it occurs."""
    words = [(position, token) for token, positions in (index or {}).items() for position in positions]
    return " ".join(token for _, token in sorted(words))


def openalex(query, limit, key=""):
    params = {
        "search.title_and_abstract": query, "filter": "is_oa:true", "per_page": limit,
        "select": "id,title,abstract_inverted_index,doi,open_access,authorships,publication_year,ids",
    }
    if key:
        params["api_key"] = key
    result = json.loads(paced_request("OpenAlex", "https://api.openalex.org/works?" + urlencode(params)))
    rows = []
    for work in result["results"]:
        ids = work.get("ids") or {}
        doi = (work.get("doi") or "").removeprefix("https://doi.org/")
        rows.append({
            "title": work.get("title"), "abstract": unpack_abstract(work.get("abstract_inverted_index")),
            "authors": [a["author"]["display_name"] for a in work.get("authorships") or []],
            "year": work.get("publication_year"), "doi": doi,
            "pmid": str(ids.get("pmid") or "").rstrip("/").split("/")[-1],
            "url": work["id"], "open_access": (work.get("open_access") or {}).get("is_oa"),
        })
    return rows
