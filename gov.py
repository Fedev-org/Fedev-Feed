"""Direct government-source checks for FED Sector Watch.

collect(since, seen) -> list of items {title, url, agency, site, pub (datetime|None), text}
`seen` is the shared seen.json dict; this module keeps its own keys in it:
  seen["pib_last"]   last PIB release id checked
  seen["gov_links"]  {url: first-seen ISO}
  seen["gov_base"]   set of page URLs already baselined (undated links only reported after baseline)
"""
import re, json, html, time, threading, urllib.request, urllib.parse
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from concurrent.futures import ThreadPoolExecutor

IST = timezone(timedelta(hours=5, minutes=30))
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"}

# Ministries on the shared government WordPress platform (digifootprint). Content API: /cms/wp-json/wp/v2/<type>
WP_SITES = {
    "https://www.labour.gov.in": "Ministry of Labour and Employment",
    "https://www.meity.gov.in": "Ministry of Electronics and IT",
    "https://www.dpiit.gov.in": "DPIIT",
    "https://msme.gov.in": "Ministry of MSME",
    "https://mohua.gov.in": "Ministry of Housing and Urban Affairs",
    "https://tourism.gov.in": "Ministry of Tourism",
    "https://www.texmin.gov.in": "Ministry of Textiles",
    "https://msde.gov.in": "Ministry of Skill Development",
    "https://mnre.gov.in": "Ministry of New and Renewable Energy",
    "https://legislative.gov.in": "Legislative Department",
    "https://dst.gov.in": "Department of Science and Technology",
}
WP_TYPES = ["whats_new", "documents", "central_documents", "posts", "schemes_and_services"]

RSS = {
    "https://www.rbi.org.in/pressreleases_rss.xml": "Reserve Bank of India",
    "https://www.rbi.org.in/notifications_rss.xml": "Reserve Bank of India",
}

# Listing pages read for dated rows (and, after the first run, any new links)
PAGES = {
    "https://www.dgft.gov.in/CP/?opt=notification": "DGFT notifications",
    "https://www.dgft.gov.in/CP/?opt=public-notice": "DGFT public notices",
    "https://www.dgft.gov.in/CP/?opt=trade-notice": "DGFT trade notices",
    "https://www.dgft.gov.in/CP/?opt=circular": "DGFT circulars",
    "https://www.bis.gov.in/qco/": "BIS Quality Control Orders",
    "https://www.niti.gov.in/reports": "NITI Aayog",
    "https://www.dgtr.gov.in/": "DGTR (trade remedies)",
    "https://gstcouncil.gov.in/": "GST Council",
    "https://prsindia.org/billtrack": "PRS Bill Track",
    "https://dea.gov.in/": "Department of Economic Affairs",
    "https://ism.gov.in/": "India Semiconductor Mission",
    "https://heavyindustries.gov.in/": "Ministry of Heavy Industries",
    "https://yas.gov.in/": "Ministry of Youth Affairs and Sports",
    "https://moef.gov.in/": "MoEFCC",
    "https://www.nmc.org.in/": "National Medical Commission",
    "https://www.investindia.gov.in/": "Invest India",
}

# PIB ministries that never matter for FED's areas (everything else is kept for review)
PIB_SKIP = ["Ministry of Ayush", "Ministry of Culture", "Ministry of Home Affairs", "President's Secretariat",
            "Vice President's Secretariat", "Election Commission", "Ministry of Information & Broadcasting",
            "Department of Space", "Ministry of Earth Sciences", "Ministry of Tribal Affairs",
            "Ministry of Social Justice", "Ministry of Minority Affairs", "Ministry of Panchayati Raj",
            "Ministry of Parliamentary Affairs", "Ministry of Cooperation", "Ministry of Fisheries"]

MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}

def get(url, data=None, timeout=30):
    for i in range(3):
        try:
            r = urllib.request.urlopen(urllib.request.Request(url, data=data, headers=UA), timeout=timeout)
            return r.read().decode("utf-8", "replace")
        except Exception:
            if i == 2:
                raise
            time.sleep(3 * (i + 1))

def clean(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()

def find_date(text):
    t = text.lower()
    for m in re.finditer(r"\b(\d{1,2})[./-](\d{1,2})[./-](20\d\d)\b", t):
        d, mo, y = map(int, m.groups())
        try: return datetime(y, mo, d, tzinfo=IST)
        except ValueError: pass
    for m in re.finditer(r"\b(20\d\d)-(\d{2})-(\d{2})\b", t):
        y, mo, d = map(int, m.groups())
        try: return datetime(y, mo, d, tzinfo=IST)
        except ValueError: pass
    for m in re.finditer(r"\b(\d{1,2})(?:st|nd|rd|th)?[ -]([a-z]{3})[a-z]*[ ,-]+(20\d\d)\b", t):
        d, mo, y = int(m.group(1)), MONTHS.get(m.group(2)), int(m.group(3))
        if mo:
            try: return datetime(y, mo, d, tzinfo=IST)
            except ValueError: pass
    for m in re.finditer(r"\b([a-z]{3})[a-z]* (\d{1,2}),? (20\d\d)\b", t):
        mo, d, y = MONTHS.get(m.group(1)), int(m.group(2)), int(m.group(3))
        if mo:
            try: return datetime(y, mo, d, tzinfo=IST)
            except ValueError: pass
    return None

# ---------- PIB ----------
def pib_one(prid):
    h = get(f"https://pib.gov.in/PressReleasePage.aspx?PRID={prid}")
    title = clean((re.search(r'id="Titleh2">(.*?)</h1>', h, re.S) or [None, ""])[1])
    if not title:
        return None
    sub = clean((re.search(r'id="ltrSubtitle">(.*?)</span>', h, re.S) or [None, ""])[1])
    mins = clean((re.search(r'id="MinistryName"[^>]*>(.*?)</div>', h, re.S) or [None, ""])[1])
    when = clean((re.search(r'id="PrDateTime"[^>]*>(.*?)</div>', h, re.S) or [None, ""])[1])
    m = re.search(r"(\d{1,2}) ([A-Z]{3}) (20\d\d) (\d{1,2}):(\d{2})(AM|PM)", when)
    pub = None
    if m:
        d, mo, y, hh, mm, ap = m.groups(); hh = int(hh) % 12 + (12 if ap == "PM" else 0)
        pub = datetime(int(y), MONTHS[mo.lower()], int(d), hh, int(mm), tzinfo=IST)
    body = h[h.find('id="PrDateTime"'):]
    paras = [clean(p) for p in re.findall(r"<p[^>]*>(.*?)</p>", body, re.S)]
    text = " ".join(p for p in paras if len(p) > 40)[:900]
    return {"prid": prid, "title": title, "sub": sub, "ministry": mins, "pub": pub, "text": text}

def is_english(s):
    return s and sum(c.isascii() for c in s) / len(s) > 0.9

def pib(since, seen, log):
    """Walk release ids forward from the last one checked (or back to `since` on the first run)."""
    items, lock = [], threading.Lock()
    # newest id: read today's English list
    top = 0
    try:
        h = get("https://pib.gov.in/allRel.aspx?reg=3&lang=1")
        ids = [int(x) for x in re.findall(r"PRID=(\d+)", h)]
        top = max(ids) if ids else 0
    except Exception as e:
        log.append(f"pib allRel: {e}")
    start = seen.get("pib_last")
    if not start or start < 1000000:
        # find the id at `since` by stepping back from the top
        probe = top or 2352800; step = 400
        while True:
            r = None
            for k in range(8):  # skip ids that are empty or non-dated
                try: r = pib_one(probe - k)
                except Exception: r = None
                if r and r["pub"]: break
            if r and r["pub"] and r["pub"] < since:
                break
            probe -= step
            if top and top - probe > 60000:
                break
        start = probe
    hi = max(top, start) + 300  # releases in other regions/languages can run ahead of the English list
    results = {}
    def one(i):
        try: results[i] = pib_one(i)
        except Exception: results[i] = "err"
        time.sleep(0.15)
    with ThreadPoolExecutor(max_workers=6) as ex:
        list(ex.map(one, range(start + 1, hi + 1)))
    last = start
    for i in sorted(results):
        r = results[i]
        if r and r != "err":
            last = max(last, i)
            if not is_english(r["title"]) or (r["pub"] and r["pub"] < since):
                continue
            if any(s.lower() in r["ministry"].lower() for s in PIB_SKIP):
                continue
            items.append({"title": r["title"], "url": f"https://pib.gov.in/PressReleasePage.aspx?PRID={i}",
                          "agency": "PIB: " + (r["ministry"] or "Government of India"), "site": "pib.gov.in", "pub": r["pub"],
                          "text": (r["sub"] + " " + r["text"]).strip()})
    seen["pib_last"] = last
    log.append(f"pib ids {start + 1}-{hi}, last found {last}, kept {len(items)}")
    return items

# ---------- WordPress ministries ----------
def wp(since, seen, log):
    items, lock = [], threading.Lock()
    after = since.astimezone(IST).strftime("%Y-%m-%dT%H:%M:%S")
    def one(job):
        base, typ = job
        url = f"{base}/cms/wp-json/wp/v2/{typ}?per_page=100&after={after}&_fields=id,date,title,link,acf,slug"
        try:
            data = json.loads(get(url))
        except Exception as e:
            return
        if not isinstance(data, list):
            return
        for p in data:
            title = clean(p.get("title", {}).get("rendered", ""))
            acf = p.get("acf") or {}
            link = ""
            files = acf.get("file") if isinstance(acf, dict) else None
            if isinstance(files, list):
                for f in files:
                    if isinstance(f, dict):
                        for k in ("url", "link", "file", "external_link"):
                            v = f.get(k)
                            if isinstance(v, dict): v = v.get("url")
                            if isinstance(v, str) and v.startswith("http"):
                                link = v; break
                    if link: break
            if not link:
                link = f"{base}/{typ.replace('_', '-')}/{p.get('slug', '')}" if typ != "posts" else base
            try: pub = datetime.fromisoformat(p["date"]).replace(tzinfo=IST)
            except Exception: pub = None
            with lock:
                items.append({"title": title, "url": link.replace("cms-", "").replace(" ", "%20"), "agency": WP_SITES[base],
                              "site": urllib.parse.urlparse(base).netloc, "pub": pub, "text": ""})
    jobs = [(b, t) for b in WP_SITES for t in WP_TYPES]
    with ThreadPoolExecutor(max_workers=6) as ex:
        list(ex.map(one, jobs))
    log.append(f"wordpress ministries: {len(items)} items")
    return items

# ---------- RSS ----------
def rss(since, seen, log):
    items = []
    for url, agency in RSS.items():
        try: x = get(url)
        except Exception as e:
            log.append(f"rss {url}: {e}"); continue
        for raw in re.findall(r"<item>(.*?)</item>", x, re.S):
            t = clean(re.sub(r"<!\[CDATA\[|\]\]>", "", (re.search(r"<title>(.*?)</title>", raw, re.S) or [None, ""])[1]))
            l = clean((re.search(r"<link>(.*?)</link>", raw, re.S) or [None, ""])[1])
            try: pub = parsedate_to_datetime(clean((re.search(r"<pubDate>(.*?)</pubDate>", raw, re.S) or [None, ""])[1])).astimezone(IST)
            except Exception: pub = None
            if pub and pub < since: continue
            items.append({"title": t, "url": l.replace("http://", "https://"), "agency": agency, "site": urllib.parse.urlparse(url).netloc, "pub": pub, "text": ""})
    log.append(f"rss: {len(items)} items")
    return items

# ---------- listing pages ----------
NAV = re.compile(r"^(home|about|contact|login|sitemap|feedback|faq|help|screen reader|skip to|search|read more|view all|more|download|click here|rti|tenders?|careers?|photo gallery|video gallery)\b", re.I)

def page(url, agency, since, seen, log):
    items = []
    try:
        h = get(url)
    except Exception as e:
        log.append(f"page {agency}: {e}"); return items
    h = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", h, flags=re.S | re.I)
    blocks = re.findall(r"<tr[^>]*>(.*?)</tr>", h, re.S) + re.findall(r"<li[^>]*>(.*?)</li>", h, re.S) + re.findall(r"<div class=\"[^\"]*(?:item|card|views-row|news|update)[^\"]*\"[^>]*>(.*?)</div>", h, re.S)
    base_known = url in seen.setdefault("gov_base", [])
    links = seen.setdefault("gov_links", {})
    now = datetime.now(IST).isoformat()
    found = 0
    for b in blocks:
        hrefs = [x for x in re.findall(r'href="([^"#][^"]*)"', b) if not x.startswith(("javascript", "mailto"))]
        if not hrefs: continue
        text = clean(b)
        if len(text) < 30 or len(text) > 600 or NAV.match(text): continue
        link = urllib.parse.urljoin(url, html.unescape(hrefs[0])).replace(" ", "%20")
        if re.search(r"\.(css|js|png|jpg|svg)(\?|$)", link): continue
        d = find_date(text)
        if d and d.date() > datetime.now(IST).date():  # a validity date in the title ("till 31.03.2027"), not the issue date
            past = [x for x in (find_date(m) for m in re.findall(r"\b\d{1,2}[./-]\d{1,2}[./-]20\d\d\b", text)) if x and x.date() <= datetime.now(IST).date()]
            d = past[-1] if past else None
        new_link = link not in links
        links.setdefault(link, now)
        if d and d.date() < since.date():
            continue
        if not d and not (base_known and new_link):
            continue  # undated: only report links that appear after the first check
        if "dgft.gov.in" in url:  # row = serial, number, year, subject, date, upload time, "Download"
            title = re.sub(r"\s*\d{1,2}/\d{1,2}/20\d\d(\s.*)?$", "", re.sub(r"\s*\d{1,2}/\d{1,2}/20\d\d\s+\d{1,2}/\d{1,2}/20\d\d.*$", "", text))
            title = re.sub(r"^\d+\s+\d+/20\d\d-\d\d\s+20\d\d(-\d\d)?\s+", "", title)
            title = re.sub(r"[\s,–-]*\b(reg|regarding)\.?$", "", title).strip() or text
        else:
            title = re.sub(r"\b\d{1,2}[./-]\d{1,2}[./-]20\d\d\b.*$", "", text).strip() or text
        items.append({"title": title[:300], "url": link, "agency": agency, "site": urllib.parse.urlparse(url).netloc, "pub": d, "text": text[:400]})
        found += 1
    if not base_known:
        seen["gov_base"].append(url)
    return items

def pages(since, seen, log):
    out, lock = [], threading.Lock()
    def one(kv):
        r = page(kv[0], kv[1], since, seen, log)
        with lock: out.extend(r)
    with ThreadPoolExecutor(max_workers=6) as ex:
        list(ex.map(one, PAGES.items()))
    log.append(f"listing pages: {len(out)} items")
    return out

def collect(since, seen):
    log = []
    items = []
    for fn in (wp, rss, pages, pib):
        try:
            items += fn(since, seen, log)
        except Exception as e:
            log.append(f"{fn.__name__} failed: {e}")
    # de-duplicate by url
    uniq = {}
    for it in items:
        uniq.setdefault(it["url"], it)
    return list(uniq.values()), log
