import codecs
import html
import re
import time
import urllib.parse

import httpx

UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) personal-assistant"}


_HIDDEN = re.compile(r"(?i)<!--|<(script|style|noscript|svg|nav|footer|header)\b[^<>]*>")


def _drop_hidden(h: str) -> str:
    out, pos, unclosed = [], 0, set()
    for m in _HIDDEN.finditer(h):
        tag = (m.group(1) or "").lower()
        if m.start() < pos or tag in unclosed:
            continue
        end = re.compile(rf"(?i)</{tag}\s*>" if tag else "-->").search(h, m.end())
        if not end and tag not in ("", "script", "style"):
            unclosed.add(tag)
            continue
        out.append(h[pos:m.start()])
        pos = end.end() if end else len(h)
    out.append(h[pos:])
    return " ".join(out)


def _text(h: str) -> str:
    h = _drop_hidden(h)
    h = re.sub(r"<[^<>]+>", " ", h)
    return re.sub(r"\s+", " ", html.unescape(h)).strip()


def _private_host(url: str) -> bool:
    import ipaddress
    import socket
    from urllib.parse import urlparse
    host = urlparse(url).hostname or ""
    try:
        for info in socket.getaddrinfo(host, None):
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or not ip.is_global:
                return True
    except (socket.gaierror, ValueError):
        return False
    return False


def fetch_url(url: str, max_chars: int = 12000):
    if _private_host(url):
        return {"error": "That address is on this computer or the local network, so I will not open it."}
    r = scrape(url)
    if "error" in r:
        return {"error": r["error"]}
    return {"url": r["url"], "status": r["status"], "text": _text(r["html"])[:min(int(max_chars), 24000)]}


def fetch_url_full(url: str):
    if _private_host(url):
        return {"error": "That address is on this computer or the local network, so I will not open it."}
    r = scrape(url)
    if "error" in r:
        return {"error": r["error"]}
    text = _text(r["html"])
    return {"url": r["url"], "status": r["status"], "text": text, "chars": len(text)}


def fetch_and_extract(url: str, question: str):
    if _private_host(url):
        return {"error": "That address is on this computer or the local network, so I will not open it."}
    r = scrape(url)
    if "error" in r:
        return {"error": r["error"]}
    text = _text(r["html"])
    if len(text) < 500:
        return {"url": r["url"], "status": r["status"], "text": text, "note": "Page was short enough to return in full."}
    import subprocess
    try:
        result = subprocess.run(
            ["lm", "ask", f"From this web page text, answer: {question}. Be specific and quote relevant parts.", "-"],
            input=text[:60000], capture_output=True, text=True, timeout=30)
        answer = result.stdout.strip()
        if not answer:
            return {"url": r["url"], "status": r["status"], "text": text[:12000], "note": "Local model did not answer; returning page text."}
        return {"url": r["url"], "status": r["status"], "answer": answer, "page_chars": len(text)}
    except Exception:
        return {"url": r["url"], "status": r["status"], "text": text[:12000], "note": "Extraction failed; returning page text."}


PAGE_MAX_BYTES = 5_000_000


def scrape(url: str, timeout: float = 20, max_hops: int = 5) -> dict:
    r = get_public(str(url), max_bytes=PAGE_MAX_BYTES, accept=(), timeout=timeout, max_hops=max_hops, browser=True)
    if "error" in r:
        many = r["error"] == "Too many redirects."
        return {"error": "That page sent me through too many redirects." if many else r["error"], "url": r["url"]}
    try:
        html = r["body"].decode(r["encoding"], "replace")
    except LookupError:
        html = r["body"].decode("utf-8", "replace")
    return {"url": r["url"], "status": r["status"], "html": html}


class PublicResponse:
    def __init__(self, r: dict):
        self.url, self.status_code, self.content = r["url"], r["status"], r.get("body", b"")
        self.headers, self.encoding = {"content-type": r.get("content_type", "")}, r.get("encoding") or "utf-8"

    @property
    def text(self) -> str:
        try:
            return self.content.decode(self.encoding, "replace")
        except LookupError:
            return self.content.decode("utf-8", "replace")


class PublicClient:
    def __init__(self, max_bytes: int):
        self.max_bytes = max_bytes

    def get(self, url, headers=None, timeout: float = 20, follow_redirects: bool = True) -> PublicResponse:
        r = get_public(str(url), max_bytes=self.max_bytes, accept=(), timeout=timeout, headers=headers,
                       max_hops=5 if follow_redirects else 0)
        if "error" in r:
            raise RuntimeError(r["error"])
        return PublicResponse(r)


PUBLIC_PORTS = (80, 443)
_public_transport = None


def _resolve(host: str) -> list:
    import socket
    try:
        return [info[4][0] for info in socket.getaddrinfo(host, None)]
    except (socket.gaierror, UnicodeError, ValueError, OSError):
        return []


HOST_OK = re.compile(r"[a-z0-9._-]{1,253}")


def plain_url(url: str) -> str:
    # board #4490 why-release-security
    import ipaddress
    import idna
    p = urllib.parse.urlsplit(str(url).strip())
    port, host = p.port, p.hostname or ""
    if not host or p.username or p.password:
        return str(url).strip()
    if "%" in host:
        raise ValueError("bad site name")
    if ":" in host:
        host = f"[{ipaddress.IPv6Address(host)}]"
    else:
        if not host.isascii():
            try:
                host = idna.encode(host, uts46=True).decode("ascii")
            except idna.IDNAError as e:
                raise ValueError("bad site name") from e
        host = host.strip(".").lower()
        if not HOST_OK.fullmatch(host):
            raise ValueError("bad site name")
    return urllib.parse.urlunsplit((p.scheme, host + (f":{port}" if port is not None else ""), p.path, p.query, p.fragment))


def _check_public(url: str) -> tuple[str | None, list]:
    import ipaddress
    try:
        p = urllib.parse.urlsplit(plain_url(url))
        port = p.port
    except ValueError:
        return "That is not a valid web address.", []
    if p.scheme not in ("http", "https"):
        return "Only web addresses (http or https) are opened.", []
    if p.username or p.password:
        return "Addresses with a login in them are not opened.", []
    host = (p.hostname or "").strip(".")
    if not host:
        return "That web address has no site name.", []
    if port is not None and port not in PUBLIC_PORTS:
        return "Only the normal web ports are used.", []
    ips = _resolve(host)
    if not ips:
        return "That site name could not be looked up.", []
    for raw in ips:
        try:
            ip = ipaddress.ip_address(str(raw).split("%")[0])
        except ValueError:
            return "That site name could not be looked up.", []
        mapped = getattr(ip, "ipv4_mapped", None)
        if not ip.is_global or ip.is_multicast or (mapped is not None and (not mapped.is_global or mapped.is_multicast)):
            return "That address is on this computer or the local network, so it is not opened.", []
    return None, [str(x).split("%")[0] for x in ips]


def public_url_problem(url: str) -> str | None:
    return _check_public(url)[0]


def _pinned(url: str, ip: str) -> tuple[str, str, str]:
    p = urllib.parse.urlsplit(url)
    lit = f"[{ip}]" if ":" in ip else ip
    netloc = lit + (f":{p.port}" if p.port is not None else "")
    host = p.hostname + (f":{p.port}" if p.port is not None else "")
    return urllib.parse.urlunsplit((p.scheme, netloc, p.path or "/", p.query, "")), host, p.hostname


_browser_session = None


class _BrowserHop:
    # board #800 safety-no-redirects-no-cookies

    def __init__(self, url: str, ip: str, timeout: float):
        from curl_cffi import CurlOpt
        from curl_cffi.requests import Session
        p = urllib.parse.urlsplit(url)
        pin = f"{p.hostname}:{p.port or (443 if p.scheme == 'https' else 80)}:{f'[{ip}]' if ':' in ip else ip}"
        self.s = (_browser_session or Session)(impersonate="chrome", curl_options={CurlOpt.RESOLVE: [pin]}, trust_env=False,
                                               allow_redirects=False, discard_cookies=True)
        self.url, self.timeout, self.r = url, timeout, None

    def __enter__(self):
        self.r = self.s.get(self.url, stream=True, timeout=self.timeout)
        self.status_code, self.headers = self.r.status_code, self.r.headers
        return self

    def iter_bytes(self):
        return self.r.iter_content()

    def __exit__(self, *exc):
        if self.r is not None:
            self.r.close()
        self.s.close()


def _charset(content_type: str, body: bytes) -> str:
    header = re.search(r"charset=[\"']?([\w.:-]+)", content_type or "", re.I)
    meta = re.search(rb"<meta[^<>]{0,300}?charset\s*=\s*[\"']?\s*([\w.:-]+)", body[:4096], re.I)
    inside = meta.group(1).decode("ascii", "replace") if meta else ""
    if inside.lower().startswith(("utf-16", "utf-32")):
        inside = "utf-8"
    for name in (header.group(1) if header else "", inside):
        try:
            codec = codecs.lookup(name)
        except (LookupError, ValueError):
            continue
        if getattr(codec, "_is_text_encoding", True):
            return codec.name
    return "utf-8"


def get_public(url: str, *, max_bytes: int, accept: tuple = ("text/html", "application/xhtml+xml"), timeout: float = 15,
               headers: dict | None = None, stop=None, max_hops: int = 5, check=None, browser: bool = False) -> dict:
    import http.cookiejar
    cur = str(url)
    deadline = time.monotonic() + max(timeout * 4, 30)  # board #800 why-read-deadline
    with httpx.Client(transport=_public_transport, timeout=timeout, follow_redirects=False, headers=headers or UA, trust_env=False) as c:
        c.cookies.jar.set_policy(http.cookiejar.DefaultCookiePolicy(allowed_domains=[]))
        for _ in range(max_hops + 1):
            prob, ips = _check_public(cur)
            cur = cur if prob else plain_url(cur)
            prob = prob or (check(cur) if check else None)
            if prob:
                return {"error": prob, "url": cur, "blocked": True}
            target, host, sni = _pinned(cur, ips[0])
            c.cookies.clear()
            real_browser = browser and _public_transport is None
            try:
                with (_BrowserHop(cur, ips[0], timeout) if real_browser else
                      c.stream("GET", target, headers={"Host": host}, extensions={"sni_hostname": sni})) as r:
                    if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                        cur = urllib.parse.urljoin(cur, r.headers["location"])
                        continue
                    ctype = r.headers.get("content-type", "").split(";")[0].strip().lower()
                    if accept and not any(ctype.startswith(a) for a in accept):
                        return {"error": f"Not a readable page ({ctype or 'unknown type'}).", "url": cur, "status": r.status_code, "content_type": ctype}
                    try:
                        if int(r.headers.get("content-length") or 0) > max_bytes:
                            return {"error": "Too big.", "url": cur, "status": r.status_code, "content_type": ctype}
                    except ValueError:
                        pass
                    buf = bytearray()
                    for chunk in r.iter_bytes():
                        if stop is not None and stop.is_set():
                            return {"error": "Stopped.", "url": cur, "stopped": True}
                        if time.monotonic() > deadline:
                            return {"error": "Too slow (the page took over a minute).", "url": cur, "status": r.status_code}
                        buf += chunk
                        if len(buf) > max_bytes:
                            return {"error": "Too big.", "url": cur, "status": r.status_code, "content_type": ctype}
                    return {"url": cur, "status": r.status_code, "content_type": ctype, "body": bytes(buf), "encoding": _charset(r.headers.get("content-type", ""), bytes(buf))}
            except httpx.HTTPError as e:
                return {"error": f"{type(e).__name__}: {e}"[:200], "url": cur}
            except Exception as e:
                if not real_browser:
                    raise
                return {"error": f"{type(e).__name__}: {e}"[:200], "url": cur}
        return {"error": "Too many redirects.", "url": cur}


def web_search(query: str):
    try:
        r = httpx.post("https://html.duckduckgo.com/html/", data={"q": query}, headers=UA, timeout=20)
        if r.status_code in (202, 403, 429, 503) or "anomaly-modal" in r.text:
            return {"error": "The search site turned away the request (bot check or rate limit). Try again later.", "blocked": True}
        out = []
        for m in re.finditer(r'(?s)class="result__a" href="([^"]+)"[^>]*>(.*?)</a>.*?class="result__snippet"[^>]*>(.*?)</a>', r.text):
            u = m.group(1)
            q = urllib.parse.parse_qs(urllib.parse.urlparse(u).query).get("uddg")
            if "duckduckgo.com/y.js" in u:
                continue
            out.append({"title": _text(m.group(2)), "url": q[0] if q else u, "snippet": _text(m.group(3))})
            if len(out) >= 5:
                break
        return out or {"error": "No results (search may be blocked or down)."}
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"}


WMO = {0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "overcast", 45: "fog", 48: "fog", 51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 61: "light rain", 63: "rain", 65: "heavy rain",
       71: "light snow", 73: "snow", 75: "heavy snow", 80: "rain showers", 81: "rain showers", 82: "violent showers", 95: "thunderstorm", 96: "thunderstorm with hail", 99: "thunderstorm with hail"}


def weather(place: str = "", days: int = 3):
    import config
    import requests
    cfg = config.load()
    place = (place or (cfg.get("paper") or {}).get("place") or "").strip()
    if not place:
        return {"error": "Which place? No home area is set (Settings > Newspaper > Place)."}
    try:
        g = requests.get("https://geocoding-api.open-meteo.com/v1/search", params={"name": place, "count": 1}, timeout=10).json()
        if not g.get("results"):
            return {"error": f"I could not find a place called '{place}'."}
        loc = g["results"][0]
        w = requests.get("https://api.open-meteo.com/v1/forecast", params={
            "latitude": loc["latitude"], "longitude": loc["longitude"], "temperature_unit": "fahrenheit", "wind_speed_unit": "mph", "precipitation_unit": "inch", "timezone": "auto", "forecast_days": max(1, min(7, int(days))),
            "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m,precipitation",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,precipitation_sum"}, timeout=10).json()
        c, d = w["current"], w["daily"]
        days = [{"date": d["time"][i], "summary": WMO.get(d["weather_code"][i], "mixed"), "high_f": d["temperature_2m_max"][i], "low_f": d["temperature_2m_min"][i],
                 "rain_chance_pct": d["precipitation_probability_max"][i], "rain_in": d["precipitation_sum"][i]} for i in range(len(d["time"]))]
        return {"place": f"{loc['name']}, {loc.get('admin1', '')}", "now": {"temp_f": c["temperature_2m"], "feels_like_f": c["apparent_temperature"], "sky": WMO.get(c["weather_code"], "mixed"), "wind_mph": c["wind_speed_10m"]},
                "days": days, "source": "open-meteo.com"}
    except Exception as e:
        return {"error": f"Weather lookup failed: {type(e).__name__}: {e}"}


def _iter_ld(node):
    if isinstance(node, list):
        for x in node:
            yield from _iter_ld(x)
    elif isinstance(node, dict):
        yield node
        for v in node.values():
            if isinstance(v, (list, dict)):
                yield from _iter_ld(v)


def parse_recipe(page_html: str, url: str = "") -> dict | None:
    import json
    closed = page_html[:page_html.lower().rfind("</script>") + 9]
    for m in re.finditer(r'(?is)<script[^<>]+type=["\']application/ld\+json["\'][^<>]*>(.*?)</script>', closed):
        try:
            data = json.loads(m.group(1).strip())
        except ValueError:
            continue
        for node in _iter_ld(data):
            t = node.get("@type")
            if not (t == "Recipe" or (isinstance(t, list) and "Recipe" in t)):
                continue
            ings = [html.unescape(re.sub(r"<[^>]+>", "", str(i))).strip() for i in (node.get("recipeIngredient") or [])]
            steps = []
            for s in node.get("recipeInstructions") or []:
                if isinstance(s, str):
                    steps.append(s)
                elif isinstance(s, dict):
                    if s.get("@type") == "HowToSection":
                        steps += [x.get("text", "") for x in s.get("itemListElement", []) if isinstance(x, dict)]
                    else:
                        steps.append(s.get("text", ""))
            steps = [html.unescape(re.sub(r"<[^>]+>", "", x)).strip() for x in steps if x and x.strip()]
            if len(ings) < 3 or len(steps) < 2:
                continue
            ag = node.get("aggregateRating") or {}
            try:
                rating, count = float(ag.get("ratingValue") or 0), int(float(ag.get("ratingCount") or ag.get("reviewCount") or 0))
            except (TypeError, ValueError):
                rating, count = 0.0, 0
            y = node.get("recipeYield")
            return {"name": html.unescape(str(node.get("name", ""))), "url": url, "rating": rating, "reviews": count, "ingredients": ings, "steps": steps,
                    "total_time": node.get("totalTime", ""), "yield": (y[0] if isinstance(y, list) and y else y) or ""}
    return None


def recipe_score(r: dict) -> float:
    import math
    return r["rating"] * math.log10(r["reviews"] + 10) if r["rating"] else 0.5


LISTS = re.compile(r"/(?:collections?|categor(?:y|ies)|tags?|topics?|gallery|galleries|search|authors?|about)(?:/|$)", re.I)


NOT_A_DISH = re.compile(r"recipes|ideas|guide|policy|privacy|terms|contact|about|disclos|subscribe|newsletter|cookbook|how-to|what-is|meal-plan|\\.(?:jpe?g|png|webp|gif|pdf)$")


def recipe_links(page_html: str, url: str) -> list[str]:
    host, out = urllib.parse.urlparse(url).netloc, []
    for h in re.findall(r'(?i)<a\b[^>]*\bhref=["\']([^"\'#?]+)', page_html):
        u = urllib.parse.urljoin(url, html.unescape(h))
        p = urllib.parse.urlparse(u)
        slug = p.path.rstrip("/").rsplit("/", 1)[-1].lower()
        if p.scheme in ("http", "https") and p.netloc == host and not LISTS.search(p.path) and not NOT_A_DISH.search(slug) \
                and slug.count("-") >= (1 if "recipe" in p.path.lower() else 2) and u.rstrip("/") != url.rstrip("/"):
            out.append(u)
    return list(dict.fromkeys(out))


def find_recipe(query: str):
    from concurrent.futures import ThreadPoolExecutor
    import diet
    rules = diet.rules(diet.notes())
    for_diet = bool(rules) and bool(diet.ASKS.search(query) or diet.rules(query))
    if for_diet and diet.ASKS.search(query):
        query = diet.words(query, rules)
    res = web_search(query if "recipe" in query.lower() else query + " recipe")
    if isinstance(res, dict):
        return res
    skip = ("pinterest.", "youtube.", "facebook.", "instagram.", "tiktok.", "reddit.")
    urls = [x["url"] for x in res if not any(s in x["url"] for s in skip)][:6]

    def one(u):
        r = scrape(u, timeout=15)
        try:
            if "html" not in r:
                return None
            got = parse_recipe(r["html"], r["url"])
            if not got:
                more.append(recipe_links(r["html"], r["url"])[:4])
            return got
        except Exception:
            return None
    more: list = []
    with ThreadPoolExecutor(4) as ex:
        found = [r for r in ex.map(one, urls) if r]
        if not found or for_diet and all(diet.conflicts(r["ingredients"], rules) for r in found):
            inside = [u for group in list(more) for u in group][:8]
            found += [r for r in ex.map(one, inside) if r]
    if not found:
        return {"error": "I could not read real recipe data from the top results. Say so plainly; do not invent amounts. You can fetch_url one of: " + ", ".join(urls[:3])}
    found.sort(key=recipe_score, reverse=True)
    if for_diet:
        found.sort(key=lambda r: len(diet.conflicts(r["ingredients"], rules)))
    best = found[0]
    if rules:
        against = diet.conflicts(best["ingredients"], rules)
        best = {**best, "diet_rules": rules, "diet_conflicts": against or "none found in the ingredient list",
                **({"diet_note": "Tell the owner which ingredients break a saved diet rule and what to swap them for."} if against else {})}
    return {"best": best, "others": [{"name": r["name"], "url": r["url"], "rating": r["rating"], "reviews": r["reviews"]} for r in found[1:3]],
            "note": "Ingredients and steps are copied from the page's own recipe data. Put the source URL in anything you save, and say in one line why this one."}
