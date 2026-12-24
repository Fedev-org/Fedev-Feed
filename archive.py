"""Growth Wire: keep a copy of every article.

For each story on the site that has no saved copy yet (newest first) it:
  1. turns the Google News link into the publisher's own link,
  2. downloads the article and keeps its text (government PDFs are kept whole)
     in the private repo Fedev-org/Growth-Wire-Archive, under articles/YYYY/MM/<id>.md,
  3. asks the Internet Archive (Wayback Machine) for a public snapshot,
  4. records all three in archive_index.json, which the site files pick up:
     "orig" (publisher link), "wb" (Wayback copy) and "saved" (path in the private repo).

  python archive.py run --repo C:/Users/FED/Growth-Wire-Archive [--minutes 8] [--wayback 40] [--no-push]
  python archive.py run --repo ARCHIVE --state ARCHIVE/state/shard-2.json --shard 2/6 --no-site   (GitHub servers)
  python archive.py copies --states "ARCHIVE/state/*.json" --out site/data/copies   (site files: links + opening lines)
  python archive.py status

Standard library only. Gentle: one request at a time, pauses between sites.
"""
import os, re, sys, json, time, html, glob, zlib, argparse, subprocess, urllib.request, urllib.parse
from datetime import datetime
import collector
from collector import IST, HERE

INDEX = os.path.join(HERE, "archive_index.json")
DATA = os.path.join(HERE, "site", "data")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36",
      "Accept-Language": "en-IN,en;q=0.9"}
MAX_TRIES = 3
GAP = 1.2          # seconds between Google link lookups (more on GitHub servers)
last_lookup = 0.0

def load_index():
    try:
        return json.load(open(INDEX, encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}

def save_index(ix):
    tmp = INDEX + ".tmp"
    json.dump(ix, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, INDEX)

def stories():
    """Every story the site holds: the last month, then the month files, newest first."""
    out = []
    try:
        out += json.load(open(os.path.join(DATA, "latest.json"), encoding="utf-8"))["items"]
    except FileNotFoundError:
        pass
    arch = os.path.join(DATA, "archive")
    if os.path.isdir(arch):
        for f in sorted(os.listdir(arch), reverse=True):
            if re.fullmatch(r"\d{4}-\d{2}\.json", f):
                out += json.load(open(os.path.join(arch, f), encoding="utf-8"))["items"]
    return out

def get(url, timeout=30, binary=False):
    r = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout)
    ctype = r.headers.get("Content-Type", "")
    body = r.read(25_000_000)
    if binary or "pdf" in ctype:
        return r.geturl(), ctype, body
    for cs in (r.headers.get_content_charset(), "utf-8"):
        try:
            return r.geturl(), ctype, body.decode(cs or "utf-8")
        except (UnicodeDecodeError, LookupError):
            pass
    return r.geturl(), ctype, body.decode("cp1252", "replace")

COMMENT = re.compile(r"<!--.*?-->", re.S)
DROP = re.compile(r"<(script|style|noscript|svg|nav|header|footer|aside|form|iframe|figure)[^>]*>.*?</\1>", re.S | re.I)
def extract(page):
    """Article text: paragraphs inside <article> when there is one, otherwise the page's longer paragraphs."""
    page = DROP.sub(" ", COMMENT.sub(" ", page))
    m = re.search(r"<article[^>]*>(.*?)</article>", page, re.S | re.I)
    body = m.group(1) if m and len(m.group(1)) > 1500 else page
    paras = []
    for p in re.findall(r"<(?:p|li|h2|h3)[^>]*>(.*?)</(?:p|li|h2|h3)>", body, re.S | re.I):
        t = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", p))).strip()
        if len(t) > 40 and not re.search(r"cookie|subscribe to|sign up for|all rights reserved|follow us on|download the app", t, re.I):
            if not paras or paras[-1] != t:
                paras.append(t)
    return "\n\n".join(paras)

BYLINE = re.compile(r"^(by |updated|published|last updated|written by|edited by|read more|also read|advertisement|image:|photo:|file photo)", re.I)
JUNK = re.compile(r"subscri|premium|unlock|sign in|log ?in|newsletter|download (the|our)|click here|cookie|advertis|what (are|is) |follow us|whatsapp|telegram|copyright|all rights|\bmenu\b|desktop mode|republish|trusted source| \| ", re.I)
STOP = set("the a an and or of to in on for with by from at as is are was were be has have its it this that india indian govt government new rs crore says said will".split())
def excerpt(text, title="", limit=300):
    """The article's opening sentences, for stories that have no Growth Wire summary.
    Only a paragraph that reads like the story (shares words with the headline) is used, so site boilerplate is skipped."""
    tw = {w for w in re.findall(r"[a-z0-9]+", title.lower()) if len(w) > 3 and w not in STOP}
    for n, para in enumerate((text or "").split("\n\n")):
        if n > 12:
            break
        t = para.strip()
        if len(t) < 100 or len(t.split()) < 15 or BYLINE.search(t) or JUNK.search(t) or t.startswith("Full document saved"):
            continue
        pw = set(re.findall(r"[a-z0-9]+", t.lower()))
        if tw and len(tw & pw) < min(2, len(tw)):
            continue
        if len(t) <= limit:
            return t
        cut = t[:limit]
        end = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
        return (cut[:end + 1] if end > 120 else cut[:cut.rfind(" ")] + "...").strip()
    return ""

def snapshot(url):
    """The Wayback Machine's existing copy of a page, or ''."""
    try:
        q = "https://archive.org/wayback/available?" + urllib.parse.urlencode({"url": url})
        d = json.loads(urllib.request.urlopen(urllib.request.Request(q, headers=UA), timeout=20).read())
        snap = d.get("archived_snapshots", {}).get("closest", {})
        if snap.get("available") and snap.get("url"):
            return snap["url"].replace("http://", "https://", 1)
    except Exception:
        pass
    return ""

def request_save(url):
    """Ask the Wayback Machine to take a copy. It keeps working after we hang up; a later run collects the link."""
    try:
        urllib.request.urlopen(urllib.request.Request("https://web.archive.org/save/" + url, headers=UA), timeout=6).read(1)
    except Exception:
        pass

def wayback(url, rec):
    wb = snapshot(url)
    if not wb and not rec.get("wq"):
        request_save(url); rec["wq"] = datetime.now(IST).isoformat(timespec="seconds")
    return wb

def md(i, url, text, wb):
    head = [f"# {i.get('title', '')}", "",
            f"- Published: {i.get('publishedAt') or i.get('published', '')}",
            f"- Source: {i.get('source') or (i.get('sources') or [{}])[0].get('name', '')}",
            f"- Original link: {url}",
            f"- Saved: {datetime.now(IST).isoformat(timespec='seconds')}"]
    if wb:
        head.append(f"- Wayback copy: {wb}")
    if i.get("summary"):
        head += ["", f"> Growth Wire summary: {i['summary']}"]
    return "\n".join(head) + "\n\n---\n\n" + (text or "_The page could not be read (paywall, login or script-only page). Use the Wayback copy._") + "\n"

def one(i, repo, ix, use_wb):
    rec = ix.get(i["id"], {})
    rec["n"] = rec.get("n", 0) + 1
    url = rec.get("u") or i.get("url") or (i.get("sources") or [{}])[0].get("url", "")
    if "news.google.com" in url:
        global last_lookup
        time.sleep(max(0.0, last_lookup + GAP - time.time()))
        last_lookup = time.time()
        try:
            url = collector.decode(url) or ""
        except Exception as e:
            if getattr(e, "code", None) == 429:
                raise
            url = ""
        time.sleep(1.2)
    url = re.sub(r"\\+u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), url or "")
    if not url:
        rec["s"] = "no-link"; ix[i["id"]] = rec; return "no-link"
    rec["u"] = url
    pub = (i.get("published") or datetime.now(IST).strftime("%Y-%m-%d"))
    rel = f"articles/{pub[:4]}/{pub[5:7]}/{i['id']}"
    rec["m"] = pub[:7]
    status, text = "ok", ""
    try:
        final, ctype, body = get(url)
        if "pdf" in ctype:
            os.makedirs(os.path.dirname(os.path.join(repo, rel)), exist_ok=True)
            open(os.path.join(repo, rel + ".pdf"), "wb").write(body)
            text = f"Full document saved beside this file: {i['id']}.pdf"
        else:
            text = extract(body)
            if len(text) < 400:
                status = "thin"
            x = excerpt(text, i.get("title", ""))
            if x:
                rec["x"] = x
    except Exception as e:
        status = "fetch-failed"
    wb = rec.get("wb", "")
    if use_wb and not wb:
        wb = wayback(url, rec)
        if wb:
            rec["wb"] = wb
    if status != "fetch-failed" or wb:
        path = os.path.join(repo, rel + ".md")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "w", encoding="utf-8").write(md(i, url, text, wb))
        rec["p"] = rel + ".md"
    rec["s"] = status
    rec["t"] = datetime.now(IST).isoformat(timespec="seconds")
    ix[i["id"]] = rec
    return status

def refresh_site(ix):
    """Put the new links into latest.json and the month files."""
    p = os.path.join(DATA, "latest.json")
    try:
        d = json.load(open(p, encoding="utf-8"))
    except FileNotFoundError:
        return
    for i in d["items"]:
        collector.with_archive(i, ix)
    tmp = p + ".tmp"
    json.dump(d, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, p)
    collector.archive_months(os.path.join(DATA, "archive"), [], ix)

def git(repo, *a):
    return subprocess.run(["git", "-C", repo, *a], capture_output=True, text=True)

def in_shard(sid, shard):
    if not shard:
        return True
    k, n = (int(x) for x in shard.split("/"))
    return zlib.crc32(sid.encode()) % n == k - 1

def cmd_run(args):
    global INDEX
    if args.state:
        INDEX = args.state
        os.makedirs(os.path.dirname(os.path.abspath(INDEX)), exist_ok=True)
    t0 = time.time()
    ix = load_index()
    todo = [i for i in stories() if i.get("id") and in_shard(i["id"], args.shard) and (i["id"] not in ix or (not ix[i["id"]].get("p") and ix[i["id"]].get("n", 0) < MAX_TRIES))]
    todo.sort(key=lambda i: i.get("publishedAt") or i.get("published", ""), reverse=True)
    # stories with a direct link need no Google lookup, so do them first
    goo = lambda i: "news.google.com" in ((ix.get(i["id"], {}).get("u")) or i.get("url") or (i.get("sources") or [{}])[0].get("url", ""))
    todo.sort(key=goo)
    global GAP
    GAP = args.gap
    waits = 0
    counts, wb_left, stop = {}, args.wayback, ""
    for i in todo:
        if time.time() - t0 > args.minutes * 60:
            stop = "time"; break
        try:
            s = one(i, args.repo, ix, wb_left > 0)
        except Exception as e:
            if getattr(e, "code", None) == 429:
                pause = 900 if waits < 2 else 1800
                if args.wait_429 and time.time() - t0 + pause < (args.minutes - 5) * 60:
                    waits += 1
                    print(json.dumps({"google_429_wait_min": pause // 60, "at": round((time.time() - t0) / 60, 1), "done": counts}), flush=True)
                    save_index(ix)
                    if args.push_every:
                        push(args.repo, counts)
                    time.sleep(pause); continue   # Google asked us to slow down: wait, then go on
                stop = "google-429"; break
            s = "error"
        if wb_left > 0:
            wb_left -= 1
        counts[s] = counts.get(s, 0) + 1
        if sum(counts.values()) % 25 == 0:
            print(json.dumps({"progress": counts, "minutes": round((time.time() - t0) / 60, 1)}), flush=True)
        if sum(counts.values()) % 20 == 0:
            save_index(ix)
        if args.push_every and sum(counts.values()) % args.push_every == 0:
            push(args.repo, counts)
    save_index(ix)
    # collect Wayback copies requested on earlier runs
    got = 0
    for k, v in list(ix.items()):
        if got >= args.wayback or time.time() - t0 > (args.minutes + 2) * 60:
            break
        if v.get("u") and not v.get("wb") and v.get("wq") and v["wq"] < datetime.now(IST).isoformat(timespec="seconds")[:13]:
            wb = snapshot(v["u"])
            if wb:
                v["wb"] = wb; got += 1
    save_index(ix)
    if not args.no_site:
        refresh_site(ix)
    pushed = ""
    if not args.no_push and counts:
        pushed = push(args.repo, counts)
    left = len(todo) - sum(counts.values())
    print(json.dumps({"done": counts, "wayback_collected": got, "left": left, "stopped": stop or "finished", "git": pushed,
                      "with_copy": sum(1 for v in ix.values() if v.get("p")), "with_wayback": sum(1 for v in ix.values() if v.get("wb")),
                      "minutes": round((time.time() - t0) / 60, 1)}))

def push(repo, counts):
    git(repo, "add", "-A")
    c = git(repo, "commit", "-q", "-m", f"Archive {sum(counts.values())} articles {datetime.now(IST).strftime('%Y-%m-%d %H:%M')}")
    if c.returncode != 0:
        return "nothing new"
    for _ in range(5):
        git(repo, "pull", "--rebase", "-q")
        p = git(repo, "push", "-q")
        if p.returncode == 0:
            return "pushed"
        time.sleep(5)
    return "push failed: " + p.stderr[-200:]

def cmd_copies(args):
    """Per-month site files: id -> o (publisher link), w (Wayback), s (path in the private repo), x (opening lines)."""
    ix = {}
    for f in sorted(glob.glob(args.states)):
        try:
            ix.update(json.load(open(f, encoding="utf-8")))
        except ValueError:
            pass
    months = {}
    for sid, v in ix.items():
        e = {}
        if v.get("u") and len(v["u"]) < 400:
            e["o"] = v["u"]
        if v.get("wb"):
            e["w"] = v["wb"]
        if v.get("p"):
            e["s"] = v["p"]
        if v.get("x"):
            e["x"] = v["x"]
        m = v.get("m") or (v.get("p") or "")[9:16].replace("/", "-")
        if e and re.fullmatch(r"\d{4}-\d{2}", m or ""):
            months.setdefault(m, {})[sid] = e
    os.makedirs(args.out, exist_ok=True)
    for m, d in months.items():
        tmp = os.path.join(args.out, m + ".json.tmp")
        json.dump(d, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        os.replace(tmp, os.path.join(args.out, m + ".json"))
    json.dump(sorted(months), open(os.path.join(args.out, "index.json"), "w"), separators=(",", ":"))
    print(json.dumps({"tried": len(ix), "months": len(months), "entries": sum(len(d) for d in months.values()),
                      "with_copy": sum(1 for v in ix.values() if v.get("p")), "with_lines": sum(1 for v in ix.values() if v.get("x")),
                      "with_wayback": sum(1 for v in ix.values() if v.get("wb"))}))

def cmd_status(args):
    ix = load_index()
    all_ids = {i["id"] for i in stories() if i.get("id")}
    st = {}
    for v in ix.values():
        st[v.get("s", "?")] = st.get(v.get("s", "?"), 0) + 1
    print(json.dumps({"stories": len(all_ids), "tried": len(ix), "with_copy": sum(1 for v in ix.values() if v.get("p")),
                      "with_wayback": sum(1 for v in ix.values() if v.get("wb")), "status": st,
                      "not_yet": len(all_ids - set(ix))}))

if __name__ == "__main__":
    p = argparse.ArgumentParser(); sp = p.add_subparsers(dest="cmd", required=True)
    r = sp.add_parser("run"); r.add_argument("--repo", required=True); r.add_argument("--minutes", type=float, default=8)
    r.add_argument("--wayback", type=int, default=40); r.add_argument("--no-push", action="store_true")
    r.add_argument("--state", default=""); r.add_argument("--shard", default=""); r.add_argument("--no-site", action="store_true")
    r.add_argument("--push-every", type=int, default=0); r.add_argument("--wait-429", action="store_true")
    r.add_argument("--gap", type=float, default=1.2)
    c = sp.add_parser("copies"); c.add_argument("--states", required=True); c.add_argument("--out", required=True)
    sp.add_parser("status")
    args = p.parse_args()
    {"run": cmd_run, "status": cmd_status, "copies": cmd_copies}[args.cmd](args)
