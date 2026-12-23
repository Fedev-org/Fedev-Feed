"""Growth Wire: fill in past months.

For one calendar month it runs every news search in config.json over that month,
reads PIB releases from that month (optional), groups headlines about the same event,
tags each story with a sector and a type by keyword, and writes the month to
site/data/archive/YYYY-MM.json. These stories are headline tier: no AI summary.

  python backfill.py month 2021-12 [--pib] [--workers 3]
  python backfill.py stats 2021-12          # size and counts for one month file

Standard library only. Gentle on Google: 3 workers, pauses, backs off on 429.
"""
import sys, os, re, json, time, hashlib, argparse, threading
from datetime import datetime, timedelta, date
from concurrent.futures import ThreadPoolExecutor
import collector, gov
from collector import IST, fetch, gnews_url, parse, noisy, norm, gid, build_queries

HERE = os.path.dirname(os.path.abspath(__file__))
ARCH = os.path.join(HERE, "site", "data", "archive")

INDIA = re.compile(r"\b(india|indian|indians|bharat|crore|lakh|rs\.?|inr|₹|gst|rbi|sebi|niti|pib|dgft|cbic|bis|meity|dpiit|msme|pli|"
                   r"centre|union cabinet|lok sabha|rajya sabha|modi|sitharaman|goyal|"
                   r"andhra|arunachal|assam|bihar|chhattisgarh|goa|gujarat|haryana|himachal|jharkhand|karnataka|kerala|madhya pradesh|"
                   r"maharashtra|manipur|meghalaya|mizoram|nagaland|odisha|punjab|rajasthan|sikkim|tamil nadu|telangana|tripura|"
                   r"uttar pradesh|uttarakhand|west bengal|delhi|jammu|kashmir|ladakh|puducherry|"
                   r"mumbai|bengaluru|bangalore|chennai|hyderabad|kolkata|pune|ahmedabad|noida|gurugram|gurgaon|surat|tiruppur|"
                   r"coimbatore|ludhiana|kanpur|lucknow|jaipur|indore|nagpur|visakhapatnam|sriperumbudur|hosur|dholera|sanand|yeida)\b", re.I)
INDIAN_SITE = re.compile(r"\.in\b|economictimes|business-standard|livemint|thehindu|financialexpress|moneycontrol|indianexpress|"
                         r"hindustantimes|timesofindia|ndtv|news18|deccanherald|newindianexpress|theprint|scroll\.in|cnbctv18|"
                         r"businesstoday|outlookindia|indiatoday|zeebiz|thequint|fibre2fashion|apparelresources|etmanufacturing|"
                         r"electronicsb2b|bigmint|swarajyamag|firstpost|dnaindia|tribuneindia|telegraphindia|freepressjournal|"
                         r"thestatesman|millenniumpost|bizzbuzz|telanganatoday|siasat|thehansindia|orissapost|sambadenglish", re.I)
REG = re.compile(r"\b(notif\w*|rules?|polic(y|ies)|scheme|guidelines?|amend\w*|bill|act|order|cabinet|ministry|duty|duties|tax|gst|"
                 r"qco|quality control|ban|norms?|regulat\w*|circular|approv\w*|reform\w*|incentive|subsidy|budget|law|labour code|"
                 r"tariff|anti-dumping|safeguard|fdi rules|press note)\b", re.I)
INV = re.compile(r"\b(crore|invest\w*|plant|factory|factories|mou|expan\w*|billion|million|capacity|set up|sets up|facility|"
                 r"unit|greenfield|park|commission\w*|inaugurat\w*|acqui\w*|funding|capex)\b|\$\s?\d", re.I)

def month_bounds(ym):
    y, m = map(int, ym.split("-"))
    a = date(y, m, 1)
    b = date(y + (m == 12), m % 12 + 1, 1)
    return a, b

def windows(a, b):
    """7-day slices: Google News returns at most 100 items per search."""
    out, d = [], a
    while d < b:
        e = min(d + timedelta(days=7), b)
        out.append(f"after:{(d - timedelta(days=1)).isoformat()} before:{e.isoformat()}")
        d = e
    return out

def topics_map(cfg):
    m = {}
    for t in cfg.get("topics", []):
        for a in t["areas"]:
            m[a] = t["id"]
    return m

def relevant(it):
    if it.get("area") == "gov":
        return True
    return bool(INDIA.search(it["title"])) or bool(INDIAN_SITE.search(it.get("site", "") + " " + it.get("name", "")))

def category(title):
    r, i = bool(REG.search(title)), bool(INV.search(title))
    if r and not (i and re.search(r"crore|billion|million|plant|factory|mou", title, re.I)):
        return "Regulation"
    if i:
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

def pib_month(a, b, log, workers=8):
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
        lo, hi = 1500000, 2400000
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
    log.append(f"pib kept {len(out)}")
    return out

def cmd_month(args):
    t0 = time.time()
    cfg = json.load(open(collector.CONFIG, encoding="utf-8"))
    a, b = month_bounds(args.month)
    wins = windows(a, b)
    jobs = [(aid, q, w) for aid, q in build_queries(cfg) for w in wins]
    results, failed, lock, strikes = [], [], threading.Lock(), [0]
    def run(job):
        aid, q, w = job
        for attempt in range(3):
            try:
                its = parse(fetch(gnews_url(q, w), tries=2))
                with lock:
                    for it in its:
                        it["area"] = aid; it["query"] = q
                        results.append(it)
                break
            except Exception as e:
                if getattr(e, "code", None) == 429:
                    time.sleep(60 * (attempt + 1)); continue
                with lock:
                    failed.append({"query": q, "window": w, "error": str(e)[:100]})
                break
        time.sleep(0.8)
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        list(ex.map(run, jobs))
    log = [f"searches {len(jobs)}, failed {len(failed)}, raw {len(results)}"]
    if args.pib:
        results += pib_month(a, b, log)

    # keep: inside the month, not noise, about India
    kept, by_link, drop = [], {}, {"date": 0, "noise": 0, "not_india": 0}
    for it in results:
        p = it.get("pub")
        if not p or not (a <= p.date() < b):
            drop["date"] += 1; continue
        if it["area"] != "gov" and noisy(it):
            drop["noise"] += 1; continue
        if not relevant(it):
            drop["not_india"] += 1; continue
        k = gid(it["glink"])
        if k in by_link:
            by_link[k]["areas"].add(it["area"])
        else:
            by_link[k] = dict(it, areas={it["area"]}, tok=set(norm(it["title"])))
    arts = list(by_link.values())
    clusters = cluster(arts)

    t2 = topics_map(cfg)
    items = []
    for c in clusters:
        c.sort(key=lambda x: (x["area"] != "gov", x["pub"]))
        lead = c[0]
        names, srcs = set(), []
        for x in c:
            if x["name"] and x["name"] not in names:
                names.add(x["name"]); srcs.append({"name": x["name"], "url": x["glink"]})
        areas = sorted(set().union(*[x["areas"] for x in c]) - {"gov"})
        n = len(srcs)
        items.append({
            "id": hashlib.sha1(lead["glink"].encode()).hexdigest()[:16],
            "title": lead["title"],
            "category": category(lead["title"]),
            "areas": areas,
            "topics": sorted({t2[x] for x in areas if x in t2}),
            "importance": 1 if n >= 6 else 2 if n >= 3 else 3,
            "published": min(x["pub"] for x in c).date().isoformat(),
            "publishedAt": min(x["pub"] for x in c).isoformat(),
            "sources": srcs[:8],
            "url": srcs[0]["url"] if srcs else lead["glink"],
            "source": srcs[0]["name"] if srcs else "",
            "tier": "headline",
        })
    items.sort(key=lambda i: i["publishedAt"], reverse=True)
    os.makedirs(ARCH, exist_ok=True)
    path = os.path.join(ARCH, args.month + ".json")
    try:  # keep stories already in the month file (for example ones with AI summaries)
        old = {i["id"]: i for i in json.load(open(path, encoding="utf-8"))["items"]}
    except FileNotFoundError:
        old = {}
    for i in items:
        old.setdefault(i["id"], i)
    allm = sorted(old.values(), key=lambda i: i.get("publishedAt", ""), reverse=True)
    json.dump({"month": args.month, "items": allm}, open(path, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    rep = {"month": args.month, "log": log, "dropped": drop, "articles": len(arts), "stories": len(items),
           "by_category": {k: sum(i["category"] == k for i in items) for k in ("Investment", "Regulation", "Development")},
           "official": sum(1 for i in items if i["source"].startswith("PIB")),
           "with_sector": sum(1 for i in items if i["topics"]),
           "bytes": os.path.getsize(path), "minutes": round((time.time() - t0) / 60, 1), "failed_sample": failed[:5]}
    os.makedirs(os.path.join(HERE, "runs", "backfill"), exist_ok=True)
    json.dump(rep, open(os.path.join(HERE, "runs", "backfill", args.month + ".report.json"), "w"), indent=1)
    print(json.dumps(rep, indent=1))

def cmd_stats(args):
    d = json.load(open(os.path.join(ARCH, args.month + ".json"), encoding="utf-8"))["items"]
    print(json.dumps({"stories": len(d), "bytes": os.path.getsize(os.path.join(ARCH, args.month + ".json")),
                      "importance": {k: sum(i.get("importance") == k for i in d) for k in (1, 2, 3)}}))

if __name__ == "__main__":
    p = argparse.ArgumentParser(); sp = p.add_subparsers(dest="cmd", required=True)
    m = sp.add_parser("month"); m.add_argument("month"); m.add_argument("--pib", action="store_true"); m.add_argument("--workers", type=int, default=3)
    s = sp.add_parser("stats"); s.add_argument("month")
    args = p.parse_args()
    {"month": cmd_month, "stats": cmd_stats}[args.cmd](args)
