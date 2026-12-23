"""Growth Wire: fill in past months.

For each calendar month it runs every news search in config.json over that month and,
at the same time, reads that month's PIB releases. It groups headlines about the same event,
keeps the ones about Indian industry, investment and policy (keyword rules, no Claude),
tags sector and type by keyword, and writes site/data/archive/YYYY-MM.json.
These stories are headline tier: no AI summary.

  python backfill.py month 2021-12 [--pib]                  # one month
  python backfill.py run --months "2026-11 2026-10" [--pib] [--until 2026-11-22] [--index]
        # several months, newest first; skips months already done; pauses around the
        # scheduled collection runs (7 am, 1 pm, 5 pm) so they are not slowed by Google
  python backfill.py refilter 2021-12                       # apply the current keep rules to a month file
  python backfill.py stats 2021-12
  python backfill.py index                                  # rebuild index.json and top.json

--arch DIR writes the month files somewhere else (used by the GitHub Actions run).
Standard library only. Gentle on Google: 3 workers, pauses, backs off on 429.
"""
import sys, os, re, json, time, hashlib, argparse, threading
from datetime import datetime, timedelta, date
from concurrent.futures import ThreadPoolExecutor
import collector, gov
from collector import IST, fetch, gnews_url, parse, noisy, norm, gid, build_queries

HERE = os.path.dirname(os.path.abspath(__file__))
ARCH = os.path.join(HERE, "site", "data", "archive")

STATES = ["andhra pradesh", "arunachal", "assam", "bihar", "chhattisgarh", "goa", "gujarat", "haryana", "himachal", "jharkhand",
          "karnataka", "kerala", "madhya pradesh", "maharashtra", "manipur", "meghalaya", "mizoram", "nagaland", "odisha", "punjab",
          "rajasthan", "sikkim", "tamil nadu", "telangana", "tripura", "uttar pradesh", "uttarakhand", "west bengal", "delhi",
          "jammu", "kashmir", "ladakh", "puducherry"]
INDIA = re.compile(r"\b(india|indian|indians|bharat|crore|lakh|rs\.?|inr|₹|gst|rbi|sebi|niti|pib|dgft|cbic|bis|meity|dpiit|msme|pli|"
                   r"centre|union cabinet|lok sabha|rajya sabha|modi|sitharaman|goyal|" + "|".join(STATES) + r"|"
                   r"mumbai|bengaluru|bangalore|chennai|hyderabad|kolkata|pune|ahmedabad|noida|gurugram|gurgaon|surat|tiruppur|"
                   r"coimbatore|ludhiana|kanpur|lucknow|jaipur|indore|nagpur|visakhapatnam|sriperumbudur|hosur|dholera|sanand|yeida)\b", re.I)
INDIAN_SITE = re.compile(r"\.in\b|economictimes|business-standard|livemint|thehindu|financialexpress|moneycontrol|indianexpress|"
                         r"hindustantimes|timesofindia|ndtv|news18|deccanherald|newindianexpress|theprint|scroll\.in|cnbctv18|"
                         r"businesstoday|outlookindia|indiatoday|zeebiz|thequint|fibre2fashion|apparelresources|etmanufacturing|"
                         r"electronicsb2b|bigmint|swarajyamag|firstpost|dnaindia|tribuneindia|telegraphindia|freepressjournal|"
                         r"thestatesman|millenniumpost|bizzbuzz|telanganatoday|siasat|thehansindia|orissapost|sambadenglish", re.I)
REG = re.compile(r"\b(notif\w*|rules?|polic(y|ies)|scheme|guidelines?|amend\w*|bill|act|order|cabinet|ministry|duty|duties|tax|gst|"
                 r"qco|quality control|ban|norms?|regulat\w*|circular|approv\w*|reform\w*|incentive|subsidy|budget|law|labour codes?|"
                 r"tariff|anti-dumping|safeguard|press note)\b", re.I)
INV = re.compile(r"\b(crore|invest\w*|plant|factory|factories|mou|expan\w*|billion|million|capacity|set up|sets up|facility|"
                 r"greenfield|commission\w*|acqui\w*|capex|manufactur\w*|unit)\b|\$\s?\d", re.I)
ECON = re.compile(r"\b(export\w*|import\w*|trade|industr\w*|manufactur\w*|msme|startup|jobs?|employment|labou?r|wages?|workers?|"
                  r"skill\w*|cluster|park|corridor|sez|logistics|infrastructure|economy|economic|gdp|growth|output|production|"
                  r"supply chain|semiconductor|electronic\w*|textile\w*|apparel|garment|footwear|leather|toys?|gems?|jewel\w*|"
                  r"machinery|steel|auto|component\w*|pharma\w*|medical devices?|solar|renewable|battery|ev|housing|urban|"
                  r"ease of doing business|compliance|fdi|ppp|tender|procurement)\b", re.I)
# events with no economic content: ceremonies, greetings, accidents, crime, sport, entertainment
JUNK = re.compile(r"\b(greets?|greetings|condol\w*|anniversary|jayanti|birth|tribute|homage|wishes|felicitat\w*|congratulat\w*|"
                  r"obituary|passes away|dies|died|death|killed|crash|accident|murder|arrest\w*|rape|police|court martial|"
                  r"cricket|football|hockey|olympic|racing|match|tournament|film|movie|actor|actress|box office|bollywood|"
                  r"horoscope|weather|cyclone|rainfall|covid|omicron|vaccin\w*|lockdown|election rally|poll campaign|"
                  r"navy day|army day|air force day|diwas|divas|yoga day|swachh|quiz|painting|essay competition)\b", re.I)
PIB_KEEP = re.compile(r"commerce|finance|labour|msme|micro, small|textiles|electronics|information technology|heavy industries|steel|"
                      r"mines|coal|power|renewable|petroleum|road transport|shipping|ports|housing|skill|corporate affairs|"
                      r"chemicals|fertili|food processing|tourism|environment|cabinet|prime minister|niti|science|civil aviation|"
                      r"communications|telecom|consumer affairs|law|railways|jal shakti|economic|statistics|industry|dpiit", re.I)
PIB_DROP = re.compile(r"social justice|minority|tribal|home affairs|defence|external affairs|ayush|culture|information & broadcasting|information and broadcasting|youth affairs|parliamentary|vice president|president's secretariat|election commission|panchayati", re.I)
# sectors read from the headline (same groups as the page)
TOPIC_RX = [
    ("tech", r"electronic|semiconductor|\bchips?\b|mobile phone|smartphone|laptop|robot|data cent|\bai\b|artificial intelligence|display fab|osat|meity|foxconn|dixon|tata electronics"),
    ("consumer", r"textile|apparel|garment|cotton|yarn|fabric|footwear|leather|shoe|sports goods|\btoys?\b|\bgems?\b|jewel|diamond|consumer goods|handloom|handicraft"),
    ("machinery", r"machiner|capital goods|machine tool|engineering goods|heavy industr|equipment|\bsteel\b|auto component"),
    ("jobs", r"\bjobs?\b|labou?r|wage|workers?\b|employment|women|hostel|housing|epfo|esic|\bskill"),
    ("trade", r"export|import|\btrade\b|tariff|\bfta\b|customs|dgft|\bmsme|anti-dumping"),
    ("rules", r"reform|dereg|compliance|\bqco|quality control|\bgst\b|\btax|environment|clearance|ease of doing"),
    ("industry", r"industrial policy|\bfdi\b|cluster|industrial park|\bpli\b|manufacturing|economy|\bgdp\b|dpiit|investment|\bsez\b|corridor"),
    ("cities", r"\bcit(y|ies)\b|urban|smart city|metro rail|tourism|\bhealth"),
    ("emerging", r"furniture|medical device|defen[cs]e (manufactur|production|corridor|export)|aerospace|solar|renewable|fabricated metal|battery|\bev\b"),
]

def month_bounds(ym, until=None):
    y, m = map(int, ym.split("-"))
    a = date(y, m, 1)
    b = date(y + (m == 12), m % 12 + 1, 1)
    if until:
        b = min(b, date.fromisoformat(until))
    return a, b

def windows(a, b):
    """7-day slices: Google News returns at most 100 items per search."""
    out, d = [], a
    while d < b:
        e = min(d + timedelta(days=7), b)
        out.append(f"after:{(d - timedelta(days=1)).isoformat()} before:{e.isoformat()}")
        d = e
    return out

def relevant_india(it):
    if it.get("area") == "gov":
        return True
    return bool(INDIA.search(it["title"])) or bool(INDIAN_SITE.search(it.get("site", "") + " " + it.get("name", "")))

def topics_for(title):
    t = title.lower()
    out = [k for k, rx in TOPIC_RX if re.search(rx, t)]
    if any(s in t for s in STATES):
        out.append("states")
    return sorted(set(out))

def keep(title, source, topics):
    """Keyword rules standing in for Claude's judgement on old headlines."""
    if JUNK.search(title):
        return False
    econ = bool(REG.search(title) or INV.search(title) or ECON.search(title))
    if source.startswith("PIB"):
        if PIB_DROP.search(source):
            return False
        return bool(PIB_KEEP.search(source)) and (econ or bool(topics))
    return bool(topics) and econ

def category(title):
    r, i = bool(REG.search(title)), bool(INV.search(title))
    if r and not (i and re.search(r"crore|billion|million|plant|factory|mou", title, re.I)):
        return "Regulation"
    if i and re.search(r"crore|invest|plant|factory|mou|billion|million|capacity|expan|greenfield|capex|\$\s?\d", title, re.I):
        return "Investment"
    return "Development"

def cluster(arts):
    """Same event, different outlets: token overlap, with an inverted index so big months stay fast."""
    index, clusters = {}, []
    for a in sorted(arts, key=lambda x: x["pub"]):
        best = None
        if len(a["tok"]) >= 4:
            cand = {}
            for t in a["tok"]:
                for ci in index.get(t, ()):
                    cand[ci] = cand.get(ci, 0) + 1
            for ci, _ in sorted(cand.items(), key=lambda kv: -kv[1])[:20]:
                for b in clusters[ci]:
                    if len(b["tok"]) < 4:
                        continue
                    inter = len(a["tok"] & b["tok"]); uni = len(a["tok"] | b["tok"])
                    if inter / uni >= 0.5 or (inter >= 6 and inter / min(len(a["tok"]), len(b["tok"])) >= 0.8):
                        best = ci; break
                if best is not None:
                    break
        if best is None:
            clusters.append([a]); best = len(clusters) - 1
        else:
            clusters[best].append(a)
        for t in a["tok"]:
            s = index.setdefault(t, [])
            if not s or s[-1] != best:
                s.append(best)
    return clusters

def pib_month(a, b, log, workers=12):
    """PIB release ids are sequential: find the first and last id of the month, then read every English release."""
    def pub_of(prid):
        for k in range(12):
            try:
                r = gov.pib_one(prid + k)
            except Exception:
                r = None
            if r and r.get("pub"):
                return r["pub"].date()
        return None
    def first_on_or_after(day):
        lo, hi = 1500000, 2600000
        for _ in range(26):
            if hi - lo < 15:
                break
            mid = (lo + hi) // 2
            d = pub_of(mid)
            if d is None or d >= day:
                hi = mid
            else:
                lo = mid
        return hi
    lo, hi = first_on_or_after(a), first_on_or_after(b)
    log.append(f"pib ids {lo}-{hi}")
    out, lock = [], threading.Lock()
    def one(i):
        try:
            r = gov.pib_one(i)
        except Exception:
            return
        if r and r.get("pub") and a <= r["pub"].date() < b and gov.is_english(r["title"]):
            with lock:
                out.append({"title": r["title"], "glink": f"https://pib.gov.in/PressReleasePage.aspx?PRID={i}",
                            "name": "PIB: " + (r["ministry"] or "Government of India"), "site": "pib.gov.in",
                            "pub": r["pub"], "area": "gov", "query": "official source"})
    with ThreadPoolExecutor(max_workers=workers) as ex:
        list(ex.map(one, range(lo - 30, hi + 30)))
    log.append(f"pib found {len(out)}")
    return out

BUSY = [(6, 50, 7, 50), (12, 50, 13, 50), (16, 50, 17, 50)]  # scheduled collection runs (local time)
def wait_if_busy(enabled):
    while enabled:
        n = datetime.now(); m = n.hour * 60 + n.minute
        if not any(h1 * 60 + m1 <= m < h2 * 60 + m2 for h1, m1, h2, m2 in BUSY):
            return
        time.sleep(60)

def write_atomic(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)

def make_items(clusters):
    items, dropped = [], 0
    for c in clusters:
        c.sort(key=lambda x: (x["area"] != "gov", x["pub"]))
        lead = c[0]
        names, srcs = set(), []
        for x in c:
            if x["name"] and x["name"] not in names:
                names.add(x["name"]); srcs.append({"name": x["name"], "url": x["glink"]})
        topics = topics_for(lead["title"])
        if not keep(lead["title"], srcs[0]["name"] if srcs else "", topics):
            dropped += 1; continue
        n = len(srcs)
        first = min(x["pub"] for x in c)
        items.append({
            "id": hashlib.sha1(lead["glink"].encode()).hexdigest()[:16],
            "title": lead["title"], "category": category(lead["title"]),
            "areas": [], "topics": topics,
            "importance": 1 if n >= 6 else 2 if n >= 3 else 3,
            "published": first.date().isoformat(), "publishedAt": first.isoformat(),
            "sources": srcs[:8], "url": srcs[0]["url"] if srcs else lead["glink"],
            "source": srcs[0]["name"] if srcs else "", "tier": "headline",
        })
    return items, dropped

def do_month(ym, args):
    t0 = time.time()
    cfg = json.load(open(collector.CONFIG, encoding="utf-8"))
    a, b = month_bounds(ym, args.until)
    jobs = [(aid, q, w) for aid, q in build_queries(cfg) for w in windows(a, b)]
    results, failed, lock = [], [], threading.Lock()
    log = []
    pib_box = []
    pt = None
    if args.pib:  # PIB in parallel with the news searches: different sites, no shared limit
        pt = threading.Thread(target=lambda: pib_box.extend(pib_month(a, b, log)))
        pt.start()
    def run(job):
        aid, q, w = job
        wait_if_busy(args.pause)
        for attempt in range(4):
            try:
                its = parse(fetch(gnews_url(q, w), tries=2))
                with lock:
                    for it in its:
                        it["area"] = aid; it["query"] = q
                        results.append(it)
                break
            except Exception as e:
                if getattr(e, "code", None) in (429, 503):
                    time.sleep(90 * (attempt + 1)); continue
                with lock:
                    failed.append({"query": q, "window": w, "error": str(e)[:100]})
                break
        time.sleep(0.7)
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        list(ex.map(run, jobs))
    log.insert(0, f"searches {len(jobs)}, failed {len(failed)}, raw {len(results)}")
    if pt:
        pt.join()
        results += pib_box

    by_link, drop = {}, {"date": 0, "noise": 0, "not_india": 0}
    for it in results:
        p = it.get("pub")
        if not p or not (a <= p.date() < b):
            drop["date"] += 1; continue
        if it["area"] != "gov" and noisy(it):
            drop["noise"] += 1; continue
        if not relevant_india(it):
            drop["not_india"] += 1; continue
        k = gid(it["glink"])
        if k not in by_link:
            by_link[k] = dict(it, tok=set(norm(it["title"])))
    items, drop["off_topic"] = make_items(cluster(list(by_link.values())))
    items.sort(key=lambda i: i["publishedAt"], reverse=True)
    os.makedirs(args.arch, exist_ok=True)
    path = os.path.join(args.arch, ym + ".json")
    try:  # keep stories already in the month file that are not headline tier (they carry summaries)
        old = {i["id"]: i for i in json.load(open(path, encoding="utf-8"))["items"] if i.get("tier") != "headline"}
    except (FileNotFoundError, ValueError):
        old = {}
    for i in items:
        old.setdefault(i["id"], i)
    allm = sorted(old.values(), key=lambda i: i.get("publishedAt", ""), reverse=True)
    write_atomic(path, {"month": ym, "done": True, "items": allm})
    rep = {"month": ym, "log": log, "dropped": drop, "stories": len(items),
           "by_category": {k: sum(i["category"] == k for i in items) for k in ("Investment", "Regulation", "Development")},
           "official": sum(1 for i in items if i["source"].startswith("PIB")),
           "bytes": os.path.getsize(path), "minutes": round((time.time() - t0) / 60, 1), "failed": len(failed)}
    os.makedirs(os.path.join(HERE, "runs", "backfill"), exist_ok=True)
    json.dump(rep, open(os.path.join(HERE, "runs", "backfill", ym + ".report.json"), "w"), indent=1)
    print(json.dumps(rep), flush=True)
    if args.index:
        collector.archive_months(args.arch, [], {})

def is_done(ym, arch):
    try:
        return json.load(open(os.path.join(arch, ym + ".json"), encoding="utf-8")).get("done") is True
    except (FileNotFoundError, ValueError):
        return False

def cmd_month(args):
    do_month(args.month, args)

def cmd_run(args):
    months = sorted(args.months.split(), reverse=True)
    for ym in months:
        if is_done(ym, args.arch) and not args.force:
            print(json.dumps({"month": ym, "skipped": "already done"}), flush=True); continue
        try:
            do_month(ym, args)
        except Exception as e:
            print(json.dumps({"month": ym, "error": str(e)[:300]}), flush=True)
    print(json.dumps({"finished": months}), flush=True)

def cmd_refilter(args):
    path = os.path.join(args.arch, args.month + ".json")
    d = json.load(open(path, encoding="utf-8"))
    before, out = len(d["items"]), []
    for i in d["items"]:
        if i.get("tier") == "headline":
            t = topics_for(i["title"])
            if not keep(i["title"], i.get("source", ""), t):
                continue
            i["topics"], i["areas"], i["category"] = t, [], category(i["title"])
        out.append(i)
    d["items"], d["done"] = out, True
    write_atomic(path, d)
    print(json.dumps({"month": args.month, "before": before, "after": len(out)}))
    if args.index:
        collector.archive_months(args.arch, [], {})

def cmd_index(args):
    """Rebuild index.json and top.json from the month files in --arch."""
    collector.archive_months(args.arch, [], {})
    print(open(os.path.join(args.arch, "index.json"), encoding="utf-8").read())

def cmd_stats(args):
    p = os.path.join(args.arch, args.month + ".json")
    d = json.load(open(p, encoding="utf-8"))["items"]
    print(json.dumps({"stories": len(d), "bytes": os.path.getsize(p),
                      "importance": {k: sum(i.get("importance") == k for i in d) for k in (1, 2, 3)}}))

if __name__ == "__main__":
    p = argparse.ArgumentParser(); sp = p.add_subparsers(dest="cmd", required=True)
    def common(x):
        x.add_argument("--arch", default=ARCH); x.add_argument("--pib", action="store_true"); x.add_argument("--workers", type=int, default=3)
        x.add_argument("--until", default=None, help="stop before this date (YYYY-MM-DD), so the backfill does not overlap the live feed")
        x.add_argument("--index", action="store_true", help="rebuild index.json and top.json after each month")
        x.add_argument("--pause", action="store_true", help="wait out the scheduled collection runs")
    m = sp.add_parser("month"); m.add_argument("month"); common(m)
    r = sp.add_parser("run"); r.add_argument("--months", required=True); r.add_argument("--force", action="store_true"); common(r)
    f = sp.add_parser("refilter"); f.add_argument("month"); f.add_argument("--arch", default=ARCH); f.add_argument("--index", action="store_true")
    ix = sp.add_parser("index"); ix.add_argument("--arch", default=ARCH)
    s = sp.add_parser("stats"); s.add_argument("month"); s.add_argument("--arch", default=ARCH)
    args = p.parse_args()
    {"month": cmd_month, "run": cmd_run, "refilter": cmd_refilter, "index": cmd_index, "stats": cmd_stats}[args.cmd](args)
