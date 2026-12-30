"""Read metadata only. Each source returns the same fields, including missing values."""
import json
import math
import time
from email.utils import parsedate_to_datetime
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET


def request(url, payload=None, headers=None):
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"User-Agent": "ResearchAssistant/0.1 (local research prototype)", **(headers or {})}
    if data:
        headers["Content-Type"] = "application/json"
    with urlopen(Request(url, data, headers), timeout=40) as response:
        return response.read()


class RateLimited(RuntimeError):
    def __init__(self, message, seconds):
        super().__init__(message)
        self.seconds = seconds


def retry_after(headers):
    value = headers.get("Retry-After", "").strip() if headers else ""
    if value.isdigit():
        return int(value)
    if value:
        try:
            return max(0, math.ceil(parsedate_to_datetime(value).timestamp() - time.time()))
        except (ValueError, OverflowError, OSError):
            pass
    return 0


def retry(call, log, rate_delay=4):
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
                reason = "The service did not respond within 40 seconds"
            elif isinstance(cause, ConnectionRefusedError):
                reason = "Connection refused. Check that the service is running"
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


def arxiv(query, limit):
    params = urlencode({"search_query": query, "max_results": limit, "sortBy": "relevance"})
    feed = ET.fromstring(request("https://export.arxiv.org/api/query?" + params))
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
    params = urlencode({
        "query": query, "limit": limit, "openAccessPdf": "",
        "fields": "title,abstract,authors,year,externalIds,url,fieldsOfStudy,isOpenAccess",
    })
    url = "https://api.semanticscholar.org/graph/v1/paper/search?" + params
    response = request(url, headers={"x-api-key": key}) if key else request(url)
    result = json.loads(response)
    rows = []
    for paper in result.get("data", []):
        ids = paper.get("externalIds") or {}
        rows.append({
            "title": paper.get("title"), "abstract": paper.get("abstract"),
            "authors": [a.get("name") for a in paper.get("authors") or []],
            "year": paper.get("year"), "doi": ids.get("DOI"), "arxiv": ids.get("ArXiv"),
            "url": paper.get("url"), "fields": paper.get("fieldsOfStudy") or [],
            "open_access": paper.get("isOpenAccess"),
        })
    return rows
