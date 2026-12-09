"""gb shop: free-only price comparison across optional providers.

Amazon itself is never fetched. Amazon prices come from third-party comparison
pages (Bing Shopping, Slickdeals) read with the optional local firecrawl-local
binary. A page that answers with a challenge, captcha or 403 is marked blocked
and skipped for a while: no stealth headers, proxies or challenge solvers.

Providers:
  bing        Bing Shopping via firecrawl-local (no key)
  slickdeals  Slickdeals deal search via firecrawl-local (no key)
  upcitemdb   UPCitemdb trial lookup by UPC/EAN/ISBN-13 (no key)
  ebay        eBay Browse API (EBAY_CLIENT_ID + EBAY_CLIENT_SECRET)
  bestbuy     Best Buy Products API (BESTBUY_API_KEY)
"""
from __future__ import annotations

import concurrent.futures as cf
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path

def cache_dir() -> Path:
    env = os.environ.get("GB_SHOP_CACHE")
    if env:
        return Path(env)
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "gb" / "shop"


EXIT_NO_PROVIDER = 3
TTL_S = 30 * 60          # offers
BLOCK_TTL_S = 6 * 3600   # a blocked site is not retried for 6 h
STALE_DAYS = 30

BLOCK_MARKERS = re.compile(
    r"(just a moment|unusual traffic|access denied|attention required|verify you are|"
    r"are you a robot|captcha|complete the following challenge|bots use duckduckgo|"
    r"request blocked|403 error|enable javascript and cookies)", re.I)


@dataclass
class Offer:
    price: float
    site: str
    title: str
    src: str                 # provider that produced it
    cond: str = "new"
    url: str = ""
    asof: str = ""           # YYYY-MM-DD, or fetch date when the page has none
    was: float | None = None
    note: str = ""           # stale, expired, deal, list-price

    def line(self) -> str:
        flags = (" [" + self.note + "]") if self.note else ""
        was = f" (was {self.was:.2f})" if self.was else ""
        t = self.title if len(self.title) <= 58 else self.title[:57] + "…"
        return f"${self.price:>8.2f}{was}  {self.site[:18]:<18} {self.cond:<4} {t}  {self.asof}  {self.src}{flags}" + (f"  {self.url}" if self.url else "")


@dataclass
class Result:
    offers: list = field(default_factory=list)
    status: dict = field(default_factory=dict)   # provider -> "ok N" | "blocked: why" | "skipped: why" | "error: why"


# ---------------------------------------------------------------- cache
def _cpath(key: str) -> Path:
    return cache_dir() / (hashlib.sha1(key.encode()).hexdigest()[:20] + ".json")


def cache_get(key: str, ttl: int):
    p = _cpath(key)
    try:
        d = json.loads(p.read_text())
        if time.time() - d["t"] < ttl:
            return d["v"]
    except Exception:
        pass
    return None


def cache_put(key: str, val) -> None:
    try:
        cache_dir().mkdir(parents=True, exist_ok=True)
        _cpath(key).write_text(json.dumps({"t": time.time(), "v": val}))
    except OSError:
        pass


# ------------------------------------------------------------ firecrawl
FIRECRAWL_BIN = "firecrawl-local"


class Blocked(Exception):
    """The site answered with a bot check, captcha or 403."""


class Skipped(Exception):
    """The provider cannot handle this query (e.g. it needs a barcode)."""


def firecrawl_available() -> bool:
    return shutil.which(FIRECRAWL_BIN) is not None


def fc_scrape(url: str, timeout: int = 45) -> str:
    """Plain local scrape. Raises Blocked on a bot check / 403.

    Never passes --public-only. Forces FIRECRAWL_CLOUD=off.
    """
    host = urllib.parse.urlparse(url).netloc
    if cache_get("block:" + host, BLOCK_TTL_S):
        raise Blocked(f"{host} was blocked earlier (remembered 6h)")
    binary = shutil.which(FIRECRAWL_BIN)
    if not binary:
        raise Skipped("needs firecrawl-local on PATH")
    env = os.environ.copy()
    env["FIRECRAWL_CLOUD"] = "off"
    cmd = [binary, "scrape", url, "--markdown", "--timeout", str(timeout * 1000)]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 15, env=env)
    except subprocess.TimeoutExpired as e:
        raise RuntimeError(f"{host}: firecrawl-local timed out") from e
    body, err = p.stdout or "", p.stderr or ""
    if "did not serve the page" in err or (len(body) < 3000 and BLOCK_MARKERS.search(body)):
        cache_put("block:" + host, 1)
        raise Blocked(f"challenge/403 from {host}")
    if p.returncode != 0 or not body.strip():
        msg = (err.strip().splitlines() or ["empty response"])[-1]
        raise RuntimeError(f"{host}: {msg[:100]}")
    return body


# --------------------------------------------------------------- parsers
_PRICE = re.compile(r"^\$([\d,]+(?:\.\d\d)?)$")
_TAG = re.compile(r"(viewed|price drop|^sale$|^sponsored$|·|^free shipping|^curbside|^in stock|^top pick|^best seller|ratings?$|-star$|^\d+%$|^[\d.]+$)", re.I)


def parse_bing(md: str, today: str) -> list[Offer]:
    """Bing Shopping markdown; handles the product-card and seller-panel layouts."""
    lines = [l.strip() for l in md.splitlines() if l.strip()]
    out: list[Offer] = []
    i = 0
    while i < len(lines):
        m = _PRICE.match(lines[i])
        if not m or (i > 0 and _PRICE.match(lines[i - 1])):
            i += 1
            continue
        price = float(m.group(1).replace(",", ""))
        j, was = i + 1, None
        if j < len(lines) and _PRICE.match(lines[j]):
            was = float(_PRICE.match(lines[j]).group(1).replace(",", ""))
            j += 1
        seller = lines[j] if j < len(lines) else ""
        if len(seller) <= 2 and j + 1 < len(lines):   # seller-panel layout: avatar letter, then name
            j += 1
            seller = lines[j]
        k = i - 1
        while k >= 0 and (lines[k].startswith("!") or _TAG.search(lines[k])):
            k -= 1
        title = lines[k] if k >= 0 else ""
        lm = re.match(r"^\[(.+?)\]\(.*\)$", title)
        if lm:
            title = lm.group(1)
        if seller and not seller.startswith(("!", "$", "[", "#", "*")) and title and len(seller) < 40:
            if was is not None and was < price:
                price, was = was, price
            out.append(Offer(price, seller, title, "bing", url="", asof=today, was=was))
        i = j
    return out


_SD_STORE = re.compile(r"at[ \t]+([^\s\n\[\](][^\n\[\]()]{0,40}?)\s*$", re.M)
_SD_BLOCKS = re.compile(r"\n(?=- )")
# Image-wrapped thread link "[![alt](img)](thread)"; dropped before picking the title.
_SD_IMG_WRAP = re.compile(r"\[!\[[^\]]*\]\([^)]*\)\]\(https://slickdeals\.net/f/[^)\s]+\)")
# Link text may contain one level of [brackets], e.g. "[NEW] $14.90 | Lodge Skillet".
_SD_TITLE = re.compile(
    r"(?<!!)\[((?:[^\[\]]|\[[^\[\]]*\])+)\]\((https://slickdeals\.net/f/[^)\s#?]+)"
)
_SD_PRICE = re.compile(r"\[\$([\d,]+(?:\.\d+)?)(?:\$([\d,]+(?:\.\d+)?))?")
_SD_DATE = re.compile(r"• ([A-Z][a-z]{2} \d{1,2}, \d{4})")


def _age_days(day: str) -> float:
    try:
        return (time.time() - time.mktime(time.strptime(day, "%Y-%m-%d"))) / 86400
    except ValueError:
        return 9999.0


def _was(price, digits):
    """Slickdeals glues '$25$30 16% off' into digits '3016'; split it on the discount."""
    if not digits:
        return None
    d = digits.replace(",", "")
    for k in (2, 1):  # discount percent is the trailing 1-2 digits
        if len(d) > k:
            try:
                was, pct = float(d[:-k]), int(d[-k:])
            except ValueError:
                continue
            if 0 < pct < 100 and abs(was * (1 - pct / 100) - price) <= 1.01:
                return was
    val = float(d)
    return val if price < val < price * 3 else None


def parse_slickdeals(md: str, today: str) -> list[Offer]:
    out: list[Offer] = []
    for blk in _SD_BLOCKS.split(md):
        # The deal title is the thread link above "Found by"; links below it are the
        # price, the comment count and the last commenter (a forum username).
        head = _SD_IMG_WRAP.sub("", blk.split("Found by")[0])
        cands = _SD_TITLE.findall(head)
        cands = [
            c for c in cands
            if not c[0].strip().isdigit()
            and not re.fullmatch(r"\$[\d,.]+(?:\$[\d,.]+)?(?:\d+% off)?", c[0].strip())
        ]
        if not cands:
            continue
        title, url = cands[0]
        pm = _SD_PRICE.search(blk)
        price = was = None
        if pm:
            price = float(pm.group(1).replace(",", ""))
            was = _was(price, pm.group(2))
        tp = re.search(r"\$([\d,]+(?:\.\d\d)?)", title)
        if tp:
            tprice = float(tp.group(1).replace(",", ""))
            if price is None or abs(tprice - price) <= 1.0:
                price = tprice
        if price is None:
            continue
        sm = _SD_STORE.search(blk)
        dm = _SD_DATE.search(blk)
        asof = today
        if dm:
            try:
                asof = time.strftime("%Y-%m-%d", time.strptime(dm.group(1), "%b %d, %Y"))
            except ValueError:
                pass
        note = "deal"
        if "Expired%3ATrue" in blk or blk.lstrip("- ").startswith("Expired"):
            note += ",expired"
        elif _age_days(asof) > STALE_DAYS:
            note += ",old"
        out.append(Offer(price, sm.group(1) if sm else "?", title, "slickdeals",
                         url=url, asof=asof, was=was, note=note))
    return out


# ------------------------------------------------------------- providers
USER_AGENT = "grokbot-comptools/gb-shop"


def _http_json(url, headers=None, data=None, timeout=15):
    """GET/POST JSON. Errors never echo the URL (it can carry an API key)."""
    h = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    h.update(headers or {})
    req = urllib.request.Request(url, headers=h, data=data)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code}") from None
    except urllib.error.URLError as e:
        raise RuntimeError(f"network error: {e.reason}") from None


def is_barcode(q: str) -> bool:
    code = re.sub(r"[-\s]", "", q.strip())
    return code.isdigit() and 8 <= len(code) <= 14


def p_bing(q, today):
    return parse_bing(fc_scrape("https://www.bing.com/shop?q=" + urllib.parse.quote_plus(q)), today)


def p_slickdeals(q, today):
    url = ("https://slickdeals.net/newsearch.php?searcharea=deals&searchin=first&q="
           + urllib.parse.quote_plus(q))
    return parse_slickdeals(fc_scrape(url), today)


def p_upcitemdb(q, today):
    """UPCitemdb trial lookup by UPC/EAN/ISBN-13. No key; offers are often old."""
    if not is_barcode(q):
        raise Skipped("needs a UPC/EAN/ISBN-13 barcode")
    code = re.sub(r"[-\s]", "", q.strip())
    d = _http_json("https://api.upcitemdb.com/prod/trial/lookup?upc=" + code)
    out = []
    for it in d.get("items", []) or []:
        for o in it.get("offers", []) or []:
            try:
                price = float(o.get("price") or 0)
            except (TypeError, ValueError):
                continue
            if price <= 0:
                continue
            ts = o.get("updated_t")
            asof = time.strftime("%Y-%m-%d", time.gmtime(ts)) if ts else ""
            stale = (time.time() - ts) / 86400 > STALE_DAYS if ts else True
            # Trial offer links redirect through upcitemdb, so they are left out.
            out.append(Offer(price, o.get("merchant", "?"), it.get("title", ""), "upcitemdb",
                             cond=(o.get("condition") or "new").lower()[:4], asof=asof,
                             note="stale" if stale else ""))
    return out


def p_ebay(q, today):
    import base64
    cid, sec = os.environ["EBAY_CLIENT_ID"], os.environ["EBAY_CLIENT_SECRET"]
    basic = base64.b64encode(f"{cid}:{sec}".encode()).decode()
    # The access token stays in memory for this run only (never written to disk).
    tok = _http_json(
        "https://api.ebay.com/identity/v1/oauth2/token",
        headers={"Authorization": "Basic " + basic,
                 "Content-Type": "application/x-www-form-urlencoded"},
        data=b"grant_type=client_credentials&scope=https%3A%2F%2Fapi.ebay.com%2Foauth%2Fapi_scope",
    )["access_token"]
    d = _http_json(
        "https://api.ebay.com/buy/browse/v1/item_summary/search?limit=20&q="
        + urllib.parse.quote_plus(q),
        headers={"Authorization": "Bearer " + tok, "X-EBAY-C-MARKETPLACE-ID": "EBAY_US"},
    )
    out = []
    for it in d.get("itemSummaries", []) or []:
        pr = it.get("price") or {}
        if pr.get("currency") != "USD":
            continue
        out.append(Offer(float(pr["value"]), "eBay", it.get("title", ""), "ebay",
                         cond=(it.get("condition") or "?").lower()[:4],
                         url=it.get("itemWebUrl", ""), asof=today))
    return out


def p_bestbuy(q, today):
    key = os.environ["BESTBUY_API_KEY"]
    words = "&".join("search=" + urllib.parse.quote(w) for w in q.split())
    url = (f"https://api.bestbuy.com/v1/products({words})?apiKey={urllib.parse.quote(key)}"
           "&format=json&pageSize=15&show=sku,name,salePrice,regularPrice,url,onlineAvailability")
    out = []
    for it in _http_json(url).get("products", []) or []:
        if it.get("salePrice") is None:
            continue
        sale = float(it["salePrice"])
        reg = it.get("regularPrice")
        out.append(Offer(sale, "Best Buy", it.get("name", ""), "bestbuy", url=it.get("url", ""),
                         asof=today, was=float(reg) if reg and float(reg) > sale else None,
                         note="" if it.get("onlineAvailability", True) else "unavailable-online"))
    return out


# name -> (fn, enabled, how to enable)
PROVIDERS = {
    "bing": (p_bing, lambda: firecrawl_available(), "needs firecrawl-local on PATH (free, local)"),
    "slickdeals": (p_slickdeals, lambda: firecrawl_available(), "needs firecrawl-local on PATH (free, local)"),
    "upcitemdb": (p_upcitemdb, lambda: True,
                  "no key (free trial; UPC/EAN/ISBN-13 only; 100 lookups/day)"),
    "ebay": (p_ebay, lambda: bool(os.environ.get("EBAY_CLIENT_ID") and os.environ.get("EBAY_CLIENT_SECRET")),
             "set EBAY_CLIENT_ID + EBAY_CLIENT_SECRET (free: developer.ebay.com)"),
    "bestbuy": (p_bestbuy, lambda: bool(os.environ.get("BESTBUY_API_KEY")),
                "set BESTBUY_API_KEY (free: developer.bestbuy.com)"),
}


def run(query: str, sites=None, use_cache: bool = True) -> Result:
    today = time.strftime("%Y-%m-%d")
    res = Result()
    names = sites or list(PROVIDERS)
    jobs = {}
    with cf.ThreadPoolExecutor(max_workers=6) as ex:
        for n in names:
            if n not in PROVIDERS:
                res.status[n] = "skipped: unknown provider"
                continue
            fn, enabled, how = PROVIDERS[n]
            if not enabled():
                res.status[n] = "skipped: " + how
                continue
            ck = f"offers:{n}:{query.strip().lower()}"
            hit = cache_get(ck, TTL_S) if use_cache else None
            if hit is not None:
                res.offers += [Offer(**o) for o in hit]
                res.status[n] = f"ok {len(hit)} (cached)"
                continue
            jobs[ex.submit(fn, query, today)] = (n, ck)
        for f in cf.as_completed(jobs):
            n, ck = jobs[f]
            try:
                offs = f.result()
            except Blocked as e:
                res.status[n] = f"blocked: {e} (skipped)"
            except Skipped as e:
                res.status[n] = f"skipped: {e}"
            except Exception as e:  # noqa: BLE001 -- one provider never fails the command
                res.status[n] = f"error: {str(e)[:100]}"
            else:
                if use_cache:
                    cache_put(ck, [asdict(o) for o in offs])
                res.offers += offs
                res.status[n] = f"ok {len(offs)}"
    seen, uniq = set(), []
    for o in res.offers:
        key = (round(o.price, 2), o.site.lower(), o.title.lower()[:30])
        if key not in seen:
            seen.add(key)
            uniq.append(o)
    res.offers = uniq
    return res


def relevant(o: Offer, q: str, ratio: float = 0.5) -> bool:
    if is_barcode(q):
        return True
    toks = [t for t in re.findall(r"[a-z0-9.]+", q.lower()) if len(t) > 2]
    if not toks:
        return True
    t = o.title.lower()
    return sum(1 for w in toks if w in t) / len(toks) >= ratio


def is_amazon(o: Offer) -> bool:
    return o.site.lower().startswith("amazon")


def _is_old(o: Offer) -> bool:
    return "expired" in o.note or "old" in o.note or o.note.startswith("stale")


def filter_offers(res: Result, query: str, *, amazon: bool = False, stale: bool = False,
                  max_price: float | None = None, limit: int = 12) -> list[Offer]:
    offs = [o for o in res.offers if relevant(o, query)]
    if not stale:  # old/expired deal threads and stale barcode offers are history
        offs = [o for o in offs if not _is_old(o)]
    if amazon:
        offs = [o for o in offs if is_amazon(o)]
    if max_price is not None:
        offs = [o for o in offs if o.price <= max_price]
    offs.sort(key=lambda o: (_is_old(o), o.price))
    return offs[:limit] if limit > 0 else offs


def nothing_answered(res: Result) -> bool:
    return not res.offers and all(
        v.startswith(("skipped", "blocked", "error")) for v in res.status.values()
    )


def no_provider_hint() -> str:
    lines = ["gb shop: no provider could answer. Enable one:"]
    for n, (_fn, _ok, how) in PROVIDERS.items():
        lines.append(f"  {n:<11} {how}")
    lines.append("  Or use the real browser (see skills/shopping-site-access).")
    return "\n".join(lines)


def cmd_shop(args) -> int:
    if getattr(args, "shop_cmd", None) == "providers":
        for n, (_fn, enabled, how) in PROVIDERS.items():
            print(f"{n:<11} {'enabled' if enabled() else 'off    '}  {how}")
        return 0
    query = " ".join(args.query).strip()
    if not query:
        print("gb shop: empty query", file=sys.stderr)
        return 2
    sites = [x.strip() for x in args.sites.split(",") if x.strip()] if args.sites else None
    res = run(query, sites, not args.no_cache)
    offs = filter_offers(res, query, amazon=args.amazon, stale=args.stale,
                         max_price=args.max_price, limit=args.limit)
    code = EXIT_NO_PROVIDER if nothing_answered(res) else 0
    if args.json:
        print(json.dumps({"query": query, "offers": [asdict(o) for o in offs],
                          "providers": res.status}, indent=1, ensure_ascii=False))
    else:
        for o in offs:
            print(o.line())
        print("providers: " + "; ".join(f"{k}={v}" for k, v in res.status.items()))
        if any(o.src == "bing" for o in offs):
            print("note: bing rows have no per-offer link; page: https://www.bing.com/shop?q="
                  + urllib.parse.quote_plus(query))
    if code:
        print(no_provider_hint(), file=sys.stderr)
    return code
