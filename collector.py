"""Growth Wire collector.

Pulls Google News search feeds for every keyword and watch-list name in
config.json, keeps only items newer than a cut-off, drops ones already seen,
and groups headlines about the same story (from different outlets) together.

Commands
  python collector.py collect --since 2026-12-21T05:00:00+05:30 --out candidates.json
  python collector.py mark candidates.json          # remember these as seen
  python collector.py resolve links.json out.json   # Google News links -> publisher URLs
  python collector.py ids urls.json                 # url -> 16-char document id
  python collector.py headlines candidates.json --outdir runs/x   # triage sheets, 350 stories each
  python collector.py build candidates.json decisions.json --out stories.json
      decisions.json: [{"cids":[..], "category":..., "areas":[..], "importance":1-3}, ...]
      output: stories with ranked sources (publisher URLs resolved) and document ids
  python collector.py sitefile dump1.txt [dump2.txt ...] --last-run <ISO>   # add saved database items to site/data/latest.json
      This file is what people who are not signed in to Claude see.

Standard library only.
"""
import sys, os, re, json, time, hashlib, html, argparse, threading
import urllib.request, urllib.parse
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from concurrent.futures import ThreadPoolExecutor
import gov

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, "config.json")
SEEN = os.path.join(HERE, "seen.json")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"}
IST = timezone(timedelta(hours=5, minutes=30))
ACTION = "(investment OR plant OR factory OR crore OR MoU OR expansion OR notification OR rules OR scheme OR approves OR policy OR guidelines)"
STOP = set("a an the of in on for to and or with by at from as is are be will its it this that new india indian india's says said over after into amid up via".split())

def fetch(url, data=None, headers=None, tries=4, quick429=False):
    h = dict(UA, **(headers or {}))
    for i in range(tries):
        try:
            req = urllib.request.Request(url, data=data, headers=h)
            return urllib.request.urlopen(req, timeout=25).read().decode("utf-8", "replace")
        except Exception as e:
            code = getattr(e, "code", None)
            if i == tries - 1 or (quick429 and code == 429):
                raise
            time.sleep((8 if code in (429, 503) else 2) * (i + 1))

def gnews_url(q, window):
    q = f"{q} {window}"
    return "https://news.google.com/rss/search?" + urllib.parse.urlencode({"q": q, "hl": "en-IN", "gl": "IN", "ceid": "IN:en"})

NOISE_SRC = re.compile(r"openpr|einpresswire|globenewswire|prnewswire|newswire|researchandmarkets|research and markets|marketsandmarkets|imarc|marketresearch|market research|tradingview|marketscreener|marketbeat|stocktitan|zacks|simply wall|yahoo finance|investing\.com|scanx", re.I)
NOISE_TITLE = re.compile(r"share price|stock price|shares (rise|fall|jump|surge|slip|drop|gain|decline|rally|tank)|target price|\bsensex\b|\bnifty\b|stocks to (buy|watch)|buy or sell|market size|market report|cagr|forecast 20\d\d|q[1-4] results|quarterly results|dividend|ipo gmp|horoscope|\bcricket\b|box office", re.I)
def noisy(it):
    return bool(NOISE_SRC.search(it.get("name", "") + " " + it.get("site", ""))) or bool(NOISE_TITLE.search(it.get("title", "")))

def slices(since, now):
    """Google News returns at most 100 items per search, so long windows are cut into 7-day slices."""
    if (now - since).days <= 6:
        return [f"when:{max(1, (now - since).days + 1)}d"]
    out, a = [], since.date()
    while a <= now.date():
        b = min(a + timedelta(days=7), now.date() + timedelta(days=1))
        out.append(f"after:{(a - timedelta(days=1)).isoformat()} before:{b.isoformat()}")
        a = b
    return out

def build_queries(cfg):
    out = []  # (area_id, query)
    for a in cfg["areas"] + cfg.get("emerging", []):
        for k in a.get("keywords", []):
            out.append((a["id"], k if "india" in k.lower() else k + " India"))
        for w in a.get("watch", []):
            out.append((a["id"], f'"{w}" {ACTION}' if len(w.split()) <= 3 else f"{w} {ACTION}"))
        kws = a.get("keywords", [])[:6]
        if kws:
            ors = " OR ".join(f"({k})" for k in kws)
            out.append((a["id"], f"site:pib.gov.in {ors}"))
            out.append((a["id"], f"site:gov.in {ors}"))
    seen, uniq = set(), []
    for aid, q in out:
        if (aid, q) not in seen:
            seen.add((aid, q)); uniq.append((aid, q))
    return uniq

def parse(xml):
    items = []
    for raw in re.findall(r"<item>(.*?)</item>", xml, re.S):
        g = lambda t: (re.search(rf"<{t}[^>]*>(.*?)</{t}>", raw, re.S) or [None, ""])[1]
        src = re.search(r'<source url="([^"]*)">(.*?)</source>', raw, re.S)
        title = html.unescape(g("title")).strip()
        name = html.unescape(src.group(2)).strip() if src else ""
        if name and title.endswith(" - " + name):
            title = title[: -len(name) - 3].strip()
        try:
            pub = parsedate_to_datetime(g("pubDate")).astimezone(IST)
        except Exception:
            pub = None
        link = html.unescape(g("link")).strip()
        items.append({"title": title, "glink": link, "name": name, "site": src.group(1) if src else "", "pub": pub})
    return items

def norm(t):
    t = re.sub(r"[^a-z0-9 ]", " ", t.lower())
    return [w for w in t.split() if w not in STOP and len(w) > 1]

def gid(link):
    m = re.search(r"/articles/([^?]+)", link)
    return m.group(1) if m else link

def load_seen():
    try:
        return json.load(open(SEEN, encoding="utf-8"))
    except Exception:
        return {"links": {}, "titles": {}}

def cmd_collect(args):
    cfg = json.load(open(CONFIG, encoding="utf-8"))
    # cues added by sharepoint.py from new files on the FED SharePoint (kept on this PC only)
    try:
        cfg.setdefault("emerging", []).extend(json.load(open(os.path.join(HERE, "sharepoint_cues.json"), encoding="utf-8")))
    except FileNotFoundError:
        pass
    since = datetime.fromisoformat(args.since).astimezone(IST)
    now = datetime.now(IST)
    windows = slices(since, now)
    queries = [(aid, q, w) for aid, q in build_queries(cfg) for w in windows]
    seen = load_seen()
    results, failed, lock = [], [], threading.Lock()

    def run(job):
        aid, q, w = job
        try:
            xml = fetch(gnews_url(q, w))
            its = parse(xml)
            with lock:
                for it in its:
                    it["area"] = aid; it["query"] = q
                    results.append(it)
        except Exception as e:
            with lock:
                failed.append({"query": q, "error": str(e)[:120]})
        time.sleep(0.4)

    with ThreadPoolExecutor(max_workers=4) as ex:
        list(ex.map(run, queries))

    # government sources, read directly
    gov_seen = {k: seen.get(k) for k in ("pib_last", "gov_links", "gov_base") if seen.get(k) is not None}
    gov_items, gov_log = ([], ["skipped"]) if args.no_gov else gov.collect(since, gov_seen)
    for g in gov_items:
        results.append({"title": g["title"], "glink": g["url"], "name": g["agency"], "site": g["site"], "pub": g["pub"],
                        "text": g.get("text", ""), "area": "gov", "query": "official source"})
    # filter by date, noise and seen
    cut = since - timedelta(hours=2)
    fresh, dropped = [], 0
    for it in results:
        if it["area"] != "gov" and noisy(it):
            dropped += 1; continue
        if it["pub"] and it["pub"] < cut:
            continue
        if gid(it["glink"]) in seen["links"] or " ".join(norm(it["title"])) in seen["titles"]:
            continue
        fresh.append(it)

    # group: same link first, then similar titles
    by_link = {}
    for it in fresh:
        k = gid(it["glink"])
        if k in by_link:
            by_link[k]["areas"].add(it["area"]); by_link[k]["queries"].add(it["query"])
        else:
            by_link[k] = dict(it, areas={it["area"]}, queries={it["query"]})
    arts = list(by_link.values())
    for a in arts:
        a["tok"] = set(norm(a["title"]))
    clusters = []
    for a in sorted(arts, key=lambda x: x["pub"] or now):
        best = None
        for c in clusters:
            for b in c["members"]:
                inter = len(a["tok"] & b["tok"]); uni = len(a["tok"] | b["tok"]) or 1
                if min(len(a["tok"]), len(b["tok"])) < 4:
                    continue
                if inter / uni >= 0.5 or (inter >= 6 and inter / min(len(a["tok"]), len(b["tok"])) >= 0.8):
                    best = c; break
            if best: break
        if best:
            best["members"].append(a)
        else:
            clusters.append({"members": [a]})

    out = []
    for i, c in enumerate(clusters):
        m = c["members"]
        areas = sorted(set().union(*[x["areas"] for x in m]))
        out.append({
            "cid": i,
            "title": m[0]["title"],
            "first_pub": min((x["pub"] for x in m if x["pub"]), default=now).isoformat(),
            "areas_hit": areas,
            "sources": [{"name": x["name"], "site": x["site"], "title": x["title"], "glink": x["glink"],
                          "pub": x["pub"].isoformat() if x["pub"] else "", "text": x.get("text", "")} for x in m],
        })
    out.sort(key=lambda c: (-len(c["sources"]), c["first_pub"]))
    json.dump({"since": since.isoformat(), "generated": now.isoformat(), "queries": len(queries),
               "failed": failed, "raw": len(results), "fresh": len(fresh), "noise_dropped": dropped,
               "gov_items": len(gov_items), "gov_log": gov_log, "gov_state": gov_seen, "clusters": out},
              open(args.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(json.dumps({"queries": len(queries), "failed": len(failed), "raw": len(results), "gov_items": len(gov_items), "noise_dropped": dropped,
                      "fresh_articles": len(arts), "stories": len(out), "out": args.out}))

def cmd_mark(args):
    data = json.load(open(args.file, encoding="utf-8"))
    seen = load_seen(); now = datetime.now(IST).isoformat()
    seen.update(data.get("gov_state") or {})
    for c in data["clusters"]:
        for s in c["sources"]:
            seen["links"][gid(s["glink"])] = now
            seen["titles"][" ".join(norm(s["title"]))] = now
    cut = (datetime.now(IST) - timedelta(days=30)).isoformat()
    for k in ("links", "titles"):
        seen[k] = {a: b for a, b in seen[k].items() if b >= cut}
    json.dump(seen, open(SEEN, "w", encoding="utf-8"))
    print(json.dumps({"seen_links": len(seen["links"]), "seen_titles": len(seen["titles"])}))

def decode(link):
    aid = gid(link)
    page = fetch("https://news.google.com/articles/" + aid, quick429=True)
    sg = re.search(r'data-n-a-sg="([^"]+)"', page); ts = re.search(r'data-n-a-ts="([^"]+)"', page)
    if not (sg and ts):
        return None
    req = [["Fbv4je", json.dumps(["garturlreq", [["X", "X", ["X", "X"], None, None, 1, 1, "US:en", None, 1, None, None, None, None, None, 0, 1], "X", "X", 1, [1, 1, 1], 1, 1, None, 0, 0, None, 0], aid, int(ts.group(1)), sg.group(1)])]]
    body = ("f.req=" + urllib.parse.quote(json.dumps([req]))).encode()
    r = fetch("https://news.google.com/_/DotsSplashUi/data/batchexecute", data=body,
              headers={"Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"})
    m = re.search(r'\[\\"garturlres\\",\\"(.*?)\\"', r)
    return m.group(1).encode().decode("unicode_escape") if m else None

def resolve_all(links, budget=400):
    """Sequential and gentle: Google rate-limits this endpoint. Stops after repeated 429s."""
    res, strikes = {}, 0
    links = [l for l in links if "news.google.com" in l]
    for l in links[:budget]:
        if strikes >= 3:
            res[l] = None; continue
        for attempt in range(2):
            try:
                res[l] = decode(l); strikes = 0; break
            except Exception as e:
                res[l] = None
                if getattr(e, "code", None) == 429:
                    strikes += 1; time.sleep(45)
                else:
                    break
        time.sleep(1.2)
    for l in links[budget:]:
        res[l] = None
    return res

def cmd_resolve(args):
    links = json.load(open(args.infile, encoding="utf-8"))
    res = resolve_all(links)
    json.dump(res, open(args.outfile, "w", encoding="utf-8"), indent=1)
    print(json.dumps({"resolved": sum(1 for v in res.values() if v), "failed": sum(1 for v in res.values() if not v)}))


PRIORITY = ["pib.gov.in", "gov.in", "nic.in", "economictimes", "business-standard", "livemint", "thehindubusinessline",
            "financialexpress", "reuters", "moneycontrol", "thehindu", "indianexpress", "hindustantimes", "timesofindia",
            "ndtvprofit", "cnbctv18", "bloomberg", "ft.com", "theprint", "scroll.in", "deccanherald", "newindianexpress"]
def rank(site):
    for i, p in enumerate(PRIORITY):
        if p in (site or ""):
            return i
    return len(PRIORITY)

def cmd_headlines(args):
    data = json.load(open(args.file, encoding="utf-8"))
    os.makedirs(args.outdir, exist_ok=True)
    rows = []
    for c in data["clusters"]:
        outs = ", ".join(dict.fromkeys(s["name"] for s in c["sources"] if s["name"]))
        outs = outs[:120]
        rows.append(f'{c["cid"]}\t{c["first_pub"][:10]}\t{len(c["sources"])}\t{outs}\t{c["title"]}\t{",".join(c["areas_hit"][:5])}')
    files = []
    for i in range(0, len(rows), args.chunk):
        fn = os.path.join(args.outdir, f"chunk_{i // args.chunk:02d}.tsv")
        open(fn, "w", encoding="utf-8").write("cid\tdate\tn_sources\toutlets\ttitle\tsearch_areas\n" + "\n".join(rows[i:i + args.chunk]))
        files.append(fn)
    print(json.dumps({"stories": len(rows), "chunks": files}))

def cmd_build(args):
    data = json.load(open(args.file, encoding="utf-8"))
    by = {c["cid"]: c for c in data["clusters"]}
    decisions = json.load(open(args.decisions, encoding="utf-8"))
    stories, links = [], set()
    for d in decisions:
        srcs, names = [], set()
        pubs = []
        for cid in d["cids"]:
            c = by.get(cid)
            if not c: continue
            pubs.append(c["first_pub"])
            for s in c["sources"]:
                key = (s["name"] or s["site"]).lower()
                if key in names: continue
                names.add(key); srcs.append(s)
        if not srcs: continue
        srcs.sort(key=lambda s: (rank(s["site"]), s["pub"] or "9"))
        srcs = srcs[: args.max_sources]
        for s in srcs: links.add(s["glink"])
        texts = [s.get("text", "") for s in srcs if s.get("text")]
        stories.append(dict(d, first_pub=min(pubs), headlines=[s["title"] for s in srcs], official_text=" ".join(texts)[:1200], _srcs=srcs))
    res = resolve_all(sorted(links), budget=args.resolve_budget)
    out = []
    for st in stories:
        sources = [{"name": s["name"] or s["site"], "url": res.get(s["glink"]) or s["glink"]} for s in st.pop("_srcs")]
        primary = sources[0]["url"]
        key = " ".join(norm(st["headlines"][0])) + "|" + st["first_pub"][:10]
        st.update(id=hashlib.sha1(key.encode()).hexdigest()[:16], sources=sources, url=primary, source=sources[0]["name"],
                  published=st["first_pub"][:10], publishedAt=st["first_pub"])
        out.append(st)
    json.dump(out, open(args.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(json.dumps({"stories": len(out), "links": len(links), "resolved": sum(1 for v in res.values() if v)}))

def cmd_docs(args):
    """stories.json + writeups.json ({id: {title, summary, why, geo, amount, entities, extra_sources}}) -> one JSON file per document."""
    cfg = json.load(open(CONFIG, encoding="utf-8"))
    a2t = {a: t["id"] for t in cfg["topics"] for a in t["areas"]}
    stories = json.load(open(args.stories, encoding="utf-8"))
    wr = json.load(open(args.writeups, encoding="utf-8"))
    os.makedirs(args.outdir, exist_ok=True)
    now = datetime.now(IST).isoformat(timespec="seconds")
    n = 0
    for st in stories:
        w = wr.get(st["id"])
        if not w or w.get("drop"):
            continue
        srcs, names = [], set()
        for s in st["sources"] + (w.get("extra_sources") or []):
            k = (s.get("name") or "").lower()
            if not k or k in names or not str(s.get("url", "")).startswith("http"):
                continue
            names.add(k); srcs.append({"name": s["name"], "url": s["url"]})
        srcs = srcs[:10]
        areas = [a for a in st.get("areas", []) if a in a2t or a == "gov"] or st.get("areas", [])
        doc = {"title": w.get("title") or st["headlines"][0], "summary": w.get("summary", ""), "why": w.get("why", ""),
               "category": w.get("category") or st.get("category", "Development"), "areas": areas,
               "topics": sorted({a2t[a] for a in areas if a in a2t}), "importance": int(w.get("importance") or st.get("importance") or 3),
               "published": st["published"], "publishedAt": st["publishedAt"], "sources": srcs,
               "url": srcs[0]["url"] if srcs else st["url"], "source": srcs[0]["name"] if srcs else st["source"],
               "geo": w.get("geo", ""), "amount": w.get("amount", ""), "entities": w.get("entities", []), "added": now}
        json.dump(doc, open(os.path.join(args.outdir, st["id"] + ".json"), "w", encoding="utf-8"), ensure_ascii=False)
        n += 1
    print(json.dumps({"docs": n, "outdir": args.outdir}))

PUBLIC_FIELDS = ("tier", "title", "summary", "why", "category", "areas", "topics", "importance", "published", "publishedAt",
                 "sources", "url", "source", "geo", "amount", "entities", "added")

def archive_info():
    """Publisher links, Wayback copies and saved-copy paths written by archive.py (kept beside this script)."""
    try:
        return json.load(open(os.path.join(HERE, "archive_index.json"), encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}

def with_archive(i, info):
    a = info.get(i["id"])
    if a:
        if a.get("u"): i["orig"] = a["u"]
        if a.get("wb"): i["wb"] = a["wb"]
        if a.get("p"): i["saved"] = a["p"]
    return i

def cmd_sitefile(args):
    """Merge database dumps (one JSON object per line: id, data) into the files the page reads.
    latest.json holds the last --days days. Older stories move to data/archive/YYYY-MM.json,
    which the page loads only when someone picks a longer time range."""
    try:
        have = {i["id"]: i for i in json.load(open(args.out, encoding="utf-8"))["items"]}
    except FileNotFoundError:
        have = {}
    before = len(have)
    for path in args.files:
        for line in open(path, encoding="utf-8"):
            if not line.lstrip().startswith("{"):
                continue
            row = json.loads(line)
            d = row.get("data")
            if row.get("id") and isinstance(d, dict) and d.get("title") and d.get("sources"):
                have[row["id"]] = dict({"id": row["id"]}, **{k: d[k] for k in PUBLIC_FIELDS if d.get(k)})
    info = archive_info()
    for i in have.values():
        with_archive(i, info)
    cut = (datetime.now(IST) - timedelta(days=args.days)).strftime("%Y-%m-%d")
    items = sorted((i for i in have.values() if i.get("published", "") >= cut), key=lambda i: i.get("publishedAt", ""), reverse=True)
    old = [i for i in have.values() if i.get("published", "") < cut]
    data = os.path.dirname(args.out)
    moved = archive_months(os.path.join(data, "archive"), old, info)
    os.makedirs(data, exist_ok=True)
    tmp = args.out + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"lastRun": args.last_run, "since": cut, "items": items}, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, args.out)
    print(json.dumps({"before": before, "now": len(items), "moved_to_archive": moved, "bytes": os.path.getsize(args.out)}))

TOP_FIELDS = ("id", "title", "category", "topics", "importance", "published", "publishedAt", "sources", "url", "source", "geo", "amount", "summary", "orig", "wb", "saved", "tier")

def archive_months(arch, old, info):
    """Add stories to their month files, then rebuild index.json (months and counts) and top.json (the most covered stories of every month)."""
    os.makedirs(arch, exist_ok=True)
    by = {}
    for i in old:
        by.setdefault(i.get("published", "")[:7], []).append(i)
    for ym, add in by.items():
        if not re.fullmatch(r"\d{4}-\d{2}", ym):
            continue
        path = os.path.join(arch, ym + ".json")
        try:
            have = {i["id"]: i for i in json.load(open(path, encoding="utf-8"))["items"]}
        except FileNotFoundError:
            have = {}
        for i in add:
            have[i["id"]] = i  # the newer copy wins: it may carry a summary
        write_month(path, ym, have.values())
    # refresh archive links in every month file and rebuild the index
    months, top = {}, []
    for f in sorted(os.listdir(arch)):
        m = re.fullmatch(r"(\d{4}-\d{2})\.json", f)
        if not m:
            continue
        path = os.path.join(arch, f)
        its = json.load(open(path, encoding="utf-8"))["items"]
        changed = False
        for i in its:
            a = info.get(i["id"])
            if a and (a.get("wb") != i.get("wb") or a.get("u") != i.get("orig") or a.get("p") != i.get("saved")):
                with_archive(i, info); changed = True
        if changed:
            write_month(path, m.group(1), its)
        months[m.group(1)] = len(its)
        ranked = sorted(its, key=lambda i: (i.get("importance") or 3, -len(i.get("sources") or [])))
        top += [{k: i[k] for k in TOP_FIELDS if i.get(k)} for i in ranked[:40] if (i.get("importance") or 3) <= 2]
    json.dump({"months": months, "stories": sum(months.values())}, open(os.path.join(arch, "index.json"), "w", encoding="utf-8"), separators=(",", ":"))
    top.sort(key=lambda i: i.get("publishedAt", ""), reverse=True)
    json.dump({"items": top}, open(os.path.join(arch, "top.json"), "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    return len(old)

def write_month(path, ym, its):
    its = sorted(its, key=lambda i: i.get("publishedAt", ""), reverse=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"month": ym, "items": its}, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)

def cmd_ids(args):
    urls = json.load(open(args.file, encoding="utf-8"))
    print(json.dumps({u: hashlib.sha1(u.encode()).hexdigest()[:16] for u in urls}, indent=1))

if __name__ == "__main__":
    p = argparse.ArgumentParser(); sp = p.add_subparsers(dest="cmd", required=True)
    a = sp.add_parser("collect"); a.add_argument("--since", required=True); a.add_argument("--out", required=True); a.add_argument("--no-gov", action="store_true")
    b = sp.add_parser("mark"); b.add_argument("file")
    c = sp.add_parser("resolve"); c.add_argument("infile"); c.add_argument("outfile")
    d = sp.add_parser("ids"); d.add_argument("file")
    g = sp.add_parser("docs"); g.add_argument("stories"); g.add_argument("writeups"); g.add_argument("--outdir", required=True)
    e = sp.add_parser("headlines"); e.add_argument("file"); e.add_argument("--outdir", required=True); e.add_argument("--chunk", type=int, default=350)
    f = sp.add_parser("build"); f.add_argument("file"); f.add_argument("decisions"); f.add_argument("--out", required=True); f.add_argument("--max-sources", type=int, default=8); f.add_argument("--resolve-budget", type=int, default=400)
    h = sp.add_parser("sitefile"); h.add_argument("files", nargs="+"); h.add_argument("--last-run", required=True); h.add_argument("--out", default=os.path.join(HERE, "site", "data", "latest.json")); h.add_argument("--days", type=int, default=31)
    args = p.parse_args()
    {"collect": cmd_collect, "mark": cmd_mark, "resolve": cmd_resolve, "ids": cmd_ids, "headlines": cmd_headlines, "build": cmd_build, "docs": cmd_docs, "sitefile": cmd_sitefile}[args.cmd](args)
