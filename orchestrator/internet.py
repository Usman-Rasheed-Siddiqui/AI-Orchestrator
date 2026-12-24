"""Searching and reading the web. The app does it and hands agents plain text, so any model can use it."""
import asyncio
import http.client
import ipaddress
import json
import re
import socket
import ssl
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser

USER_AGENT = "Mozilla/5.0 (compatible; Orchestrator/0.1)"
SEARCH_URL = "https://lite.duckduckgo.com/lite/?q="
BACKUP_URL = "https://en.wikipedia.org/w/api.php?action=query&list=search&format=json&srlimit=5&srsearch="
MAX_BYTES = 1_000_000    # of one page
RESULTS = 5
PAGES = 2                # results opened and read during a search
PAGE_CHARS = 2_000       # text kept from each of those
READ_CHARS = 6_000       # text kept when one page is asked for
TIMEOUT = 25             # seconds for a whole search or page


class WebError(Exception):
    """Something could not be searched or read. The message is shown to the user."""


# ---- only public websites: never this computer or the home network ----

def public_address(host, port):
    """The address to connect to, or WebError if the name leads anywhere private."""
    if port not in (80, 443):
        raise WebError(f"port {port} is not allowed")
    try:
        found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as error:
        raise WebError(f"could not find {host}") from error
    for item in found:
        address = ipaddress.ip_address(item[4][0].split("%")[0])
        address = getattr(address, "ipv4_mapped", None) or address
        if not address.is_global or address.is_multicast:
            raise WebError(f"{host} is not a public website")
    return found[0][4][0]


class _Connection(http.client.HTTPConnection):
    def connect(self):
        # Connect to the address that was just checked, so the name cannot change in between.
        self.sock = socket.create_connection((public_address(self.host, self.port), self.port), self.timeout)


class _SecureConnection(http.client.HTTPSConnection):
    def connect(self):
        plain = socket.create_connection((public_address(self.host, self.port), self.port), self.timeout)
        self.sock = self._context.wrap_socket(plain, server_hostname=self.host)


class _Http(urllib.request.HTTPHandler):
    def http_open(self, request):
        return self.do_open(_Connection, request)


class _Https(urllib.request.HTTPSHandler):
    def https_open(self, request):
        return self.do_open(_SecureConnection, request, context=ssl.create_default_context())


def _opener():
    # Built by hand: http and https only (no file or ftp), no proxy, no cookies. Redirects are checked too.
    opener = urllib.request.OpenerDirector()
    for handler in (_Http(), _Https(), urllib.request.HTTPRedirectHandler(), urllib.request.HTTPDefaultErrorHandler(),
                    urllib.request.HTTPErrorProcessor(), urllib.request.UnknownHandler()):
        opener.add_handler(handler)
    return opener


def fetch(url):
    """Download a text page. Returns (status, content type, text)."""
    if not url.lower().startswith(("http://", "https://")):
        raise WebError("only web addresses can be read")
    try:
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with _opener().open(request, timeout=12) as reply:
            kind = reply.headers.get_content_type()
            if not (kind.startswith("text/") or kind.endswith(("json", "xml"))):
                raise WebError(f"{kind} files cannot be read, only text pages")
            data = reply.read(MAX_BYTES)
            charset = reply.headers.get_content_charset() or "utf-8"
            status = reply.status
    except urllib.error.HTTPError as error:
        error.close()
        raise WebError(f"the site answered with error {error.code}") from error
    except (OSError, ValueError, http.client.HTTPException) as error:
        raise WebError("the page did not load") from error
    try:
        return status, kind, data.decode(charset, "replace")
    except LookupError:
        return status, kind, data.decode("utf-8", "replace")


# ---- turning pages into text ----

class _Text(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "template", "nav", "footer", "select", "button"}
    BREAK = {"p", "div", "li", "br", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "table"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.skipping = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skipping += 1
        elif tag in self.BREAK:
            self.parts.append("\n")
        elif tag in ("td", "th"):
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self.skipping = max(0, self.skipping - 1)
        elif tag in self.BREAK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skipping:
            self.parts.append(data.replace("\n", " "))


def page_text(html):
    parser = _Text()
    parser.feed(html)
    lines = (" ".join(line.split()) for line in "".join(parser.parts).split("\n"))
    return "\n".join(line for line in lines if line)


def excerpt(text, query, limit):
    """The lines that have the most to do with the query, in the order they appear."""
    words = {word for word in re.findall(r"\w+", query.lower()) if len(word) > 2}
    lines = [line[:600] for line in text.split("\n") if len(line) >= 30 or any(c.isdigit() for c in line)]
    ranked = sorted(range(len(lines)), key=lambda i: -sum(word in lines[i].lower() for word in words))
    chosen, used = [], 0
    for index in ranked:
        if used + len(lines[index]) <= limit:
            chosen.append(index)
            used += len(lines[index]) + 1
    return "\n".join(lines[index] for index in sorted(chosen))


# ---- searching ----

class _Results(HTMLParser):
    """Reads the result list of DuckDuckGo's lite page."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.results, self.current, self.field = [], None, ""

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a" and attrs.get("class") == "result-link":
            href = attrs.get("href") or ""
            query = urllib.parse.parse_qs(urllib.parse.urlparse(href).query)
            url = query.get("uddg", [href])[0]
            host = urllib.parse.urlparse(url).hostname or ""
            self.current = None
            if url.startswith(("http://", "https://")) and not host.endswith("duckduckgo.com"):   # no adverts
                self.current = {"title": "", "url": url, "snippet": ""}
                self.results.append(self.current)
                self.field = "title"
        elif tag == "td" and attrs.get("class") == "result-snippet":
            self.field = "snippet"

    def handle_endtag(self, tag):
        if tag in ("a", "td"):
            self.field = ""

    def handle_data(self, data):
        if self.current and self.field:
            self.current[self.field] += data


def parse_results(html):
    parser = _Results()
    parser.feed(html)
    for result in parser.results:
        for key in ("title", "snippet"):
            result[key] = " ".join(result[key].split())
    return parser.results[:RESULTS]


def find(query):
    """(where they came from, results). Wikipedia is used when DuckDuckGo does not answer."""
    try:
        status, _, html = fetch(SEARCH_URL + urllib.parse.quote_plus(query))
        results = parse_results(html) if status == 200 else []     # 202 is its "are you a robot?" page
        if results:
            return "DuckDuckGo", results
    except WebError:
        pass
    _, _, text = fetch(BACKUP_URL + urllib.parse.quote_plus(query))
    try:
        found = json.loads(text)["query"]["search"]
    except (ValueError, KeyError, TypeError) as error:
        raise WebError("the search did not answer") from error
    return "Wikipedia only", [
        {"title": item["title"], "snippet": page_text(item.get("snippet", "")),
         "url": "https://en.wikipedia.org/wiki/" + urllib.parse.quote(item["title"].replace(" ", "_"))}
        for item in found[:RESULTS]
    ]


def _open(url):
    """A page's text, or "" if it cannot be read."""
    try:
        _, kind, text = fetch(url)
    except WebError:
        return ""
    return page_text(text) if "html" in kind else text


async def _in_time(work):
    try:
        return await asyncio.wait_for(work, TIMEOUT)
    except asyncio.TimeoutError as error:
        raise WebError("it took too long") from error


async def search(query):
    """Returns (text for the agent, pages [{"title", "url"}], where it searched)."""
    async def work():
        source, results = await asyncio.to_thread(find, query)
        if not results:
            raise WebError("nothing was found")
        texts = await asyncio.gather(*(asyncio.to_thread(_open, item["url"]) for item in results[:PAGES]))
        blocks = []
        for number, item in enumerate(results):
            block = f"{number + 1}. {item['title']}\n{item['url']}\n{item['snippet']}"
            if number < len(texts) and texts[number]:
                block += "\nFrom the page:\n" + excerpt(texts[number], query, PAGE_CHARS)
            blocks.append(block)
        pages = [{"title": item["title"] or item["url"], "url": item["url"]} for item in results]
        return f'Search results for "{query}":\n\n' + "\n\n".join(blocks), pages, source

    return await _in_time(work())


async def read(url):
    """Returns the text of one page."""
    async def work():
        _, kind, text = await asyncio.to_thread(fetch, url)
        text = page_text(text) if "html" in kind else text
        if not text.strip():
            raise WebError("the page has no readable text")
        cut = "\n[the rest is cut off]" if len(text) > READ_CHARS else ""
        return f"Text of {url}:\n{text[:READ_CHARS]}{cut}"

    return await _in_time(work())
