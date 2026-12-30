"""Read metadata only. Each source returns the same fields, including missing values."""
from html import unescape
import json
import re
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
    grouped = " + " in query
    params = urlencode({
        "query": query, "openAccessPdf": "",
        **({} if grouped else {"limit": limit}),
        "fields": "title,abstract,authors,year,externalIds,url,fieldsOfStudy,isOpenAccess",
    })
    endpoint = "search/bulk" if grouped else "search"
    url = "https://api.semanticscholar.org/graph/v1/paper/" + endpoint + "?" + params
    response = request(url, headers={"x-api-key": key}) if key else request(url)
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


def pubmed(query, limit):
    """Retrieve abstract metadata only, restricted to records with free full text."""
    base = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"
    params = {"db": "pubmed", "tool": "chatgptsol", "term": query, "retmax": limit,
              "sort": "relevance", "retmode": "json"}
    response = json.loads(request(base + "esearch.fcgi?" + urlencode(params)))
    result = response["esearchresult"]
    if result.get("errorlist") or result.get("ERROR"):
        raise ValueError("PubMed could not interpret this query.")
    ids = result["idlist"]
    if not ids:
        return []
    time.sleep(0.4)
    params = {"db": "pubmed", "tool": "chatgptsol", "id": ",".join(ids), "retmode": "xml"}
    root = ET.fromstring(request(base + "efetch.fcgi?" + urlencode(params)))
    rows = []
    for record in root.findall("PubmedArticle"):
        citation = record.find("MedlineCitation")
        article = citation.find("Article")
        pmid = citation.findtext("PMID")
        title = article.find("ArticleTitle")
        abstract = article.findall("Abstract/AbstractText")
        rows.append({
            "title": "".join(title.itertext()) if title is not None else "",
            "abstract": " ".join("".join(part.itertext()) for part in abstract),
            "authors": [" ".join(filter(None, (a.findtext("ForeName"), a.findtext("LastName"))))
                        for a in article.findall("AuthorList/Author")],
            "year": article.findtext("Journal/JournalIssue/PubDate/Year") or article.findtext("ArticleDate/Year"),
            "pmid": pmid, "doi": record.findtext("PubmedData/ArticleIdList/ArticleId[@IdType='doi']"),
            "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
            "fields": [d.text for d in citation.findall("MeshHeadingList/MeshHeading/DescriptorName")],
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
    result = json.loads(request("https://api.openalex.org/works?" + urlencode(params)))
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


def eric(query, limit):
    params = {"search": query, "format": "json", "rows": limit,
              "fields": "id,title,description,author,publicationdateyear,subject,url,e_fulltextactual,peerreviewed"}
    result = json.loads(request("https://api.ies.ed.gov/eric/?" + urlencode(params)))
    if result.get("error"):
        raise ValueError("ERIC rejected the query.")
    rows = []
    for item in result["response"]["docs"]:
        doi = re.search(r"doi\.org/(10\.\S+)", item.get("url") or "", re.I)
        rows.append({
            "title": unescape(item.get("title") or ""), "abstract": unescape(item.get("description") or ""),
            "authors": item.get("author") or [], "year": item.get("publicationdateyear"),
            "doi": doi.group(1) if doi else "", "url": "https://eric.ed.gov/?id=" + item["id"],
            "fields": item.get("subject") or [], "open_access": str(item.get("e_fulltextactual")) == "1",
            "peer_reviewed": item.get("peerreviewed") == "T",
        })
    return rows


def europe_pmc(query, limit):
    params = {"query": query, "format": "json", "pageSize": limit, "resultType": "core"}
    base = "https://www.ebi.ac.uk/europepmc/webservices/rest/search?"
    result = json.loads(request(base + urlencode(params)))
    rows = []
    for record in result["resultList"]["result"]:
        authors = (record.get("authorList") or {}).get("author") or []
        abstract = re.sub(r"<[^>]+>", " ", record.get("abstractText") or "")
        rows.append({
            "title": unescape(record.get("title") or ""), "abstract": " ".join(unescape(abstract).split()),
            "authors": [a.get("fullName") for a in authors], "year": record.get("pubYear"),
            "doi": record.get("doi"), "pmid": record.get("pmid"),
            "url": f'https://europepmc.org/article/{record["source"]}/{record["id"]}',
            "open_access": record.get("isOpenAccess") == "Y",
        })
    return rows
