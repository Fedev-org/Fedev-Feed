"""Watch the FED SharePoint library (synced to this PC by OneDrive) for new files,
so the daily task can add cues (news searches) for themes the team has started working on.

Reads file and folder NAMES only, never file contents. Cues are kept in
sharepoint_cues.json beside this script. That file and the scan state stay on
this computer and are not pushed to the public repository.

  python sharepoint.py scan --out scan.json        # list files not seen before (the first run only records what is there)
  python sharepoint.py done scan.json [cues.json]  # add the chosen cues, remember the scan
  python sharepoint.py list                        # show current SharePoint cues
  python sharepoint.py remove <id>                 # drop a cue
"""
import argparse, json, os, re, sys
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, "config.json")
CUES = os.path.join(HERE, "sharepoint_cues.json")
STATE = os.path.join(HERE, ".sharepoint_state.json")
IST = timezone(timedelta(hours=5, minutes=30))

# Folders never read (matched against any part of the path, case ignored)
SKIP = ["00. admin", "11. personal folders", "growth wire", "fed feed", "05. python code", "interview", "fundraising",
        "payroll", "finance", "recruit", "salary", "contracts"]
EXT = {".docx", ".doc", ".pptx", ".ppt", ".xlsx", ".xls", ".pdf"}
MAX_NEW_PER_RUN, MAX_TOTAL = 2, 20


def jload(path, default):
    try:
        return json.load(open(path, encoding="utf-8"))
    except FileNotFoundError:
        return default


def jsave(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def default_root():
    # this folder lives at <library>\02. Non-State specific\Growth Wire
    return os.path.dirname(os.path.dirname(HERE))


def all_cues():
    cfg = jload(CONFIG, {})
    out = [{"id": a["id"], "name": a["name"], "from": "config"} for a in cfg.get("areas", []) + cfg.get("emerging", [])]
    return out + [{"id": c["id"], "name": c["name"], "keywords": c["keywords"], "from": "sharepoint"} for c in jload(CUES, [])]


def cmd_scan(args):
    root = args.root or default_root()
    if not os.path.isdir(root):
        sys.exit(f"Library folder not found: {root}. Pass --root.")
    known = set(jload(STATE, {}).get("known", []))
    first = not known
    now = datetime.now(IST)
    current, groups, n = [], {}, 0
    for d, dirs, files in os.walk(root):
        rel = os.path.relpath(d, root)
        if any(s in rel.lower() for s in SKIP):
            dirs[:] = []
            continue
        for f in files:
            if f.startswith(("~$", ".")) or os.path.splitext(f)[1].lower() not in EXT or "[autosaved]" in f.lower():
                continue
            path = os.path.join(rel, f)
            current.append(path)
            if not first and path not in known:
                n += 1
                groups.setdefault("." if rel == "." else rel.replace("\\", " / "), []).append(os.path.splitext(f)[0])
    listed, kept = 0, {}
    for k in sorted(groups):
        if listed >= args.max:
            break
        kept[k] = sorted(groups[k])[: max(1, args.max - listed)]
        listed += len(kept[k])
    # the new list of known files is saved only when "done" runs
    jsave(STATE + ".pending", {"scanAt": now.isoformat(timespec="seconds"), "known": sorted(known.union(current))})
    out = {"scanAt": now.isoformat(timespec="seconds"), "firstRun": first, "newFiles": n, "listed": listed,
           "folders": kept, "currentCues": all_cues()}
    jsave(args.out, out)
    print(json.dumps({"firstRun": first, "filesWatched": len(current), "newFiles": n, "listed": listed, "folders": len(kept)}))


def cmd_done(args):
    scan = jload(args.scan, None)
    if not scan:
        sys.exit("Scan file missing.")
    new = jload(args.cues, []) if args.cues else []
    cues = jload(CUES, [])
    taken = {c["id"] for c in all_cues()}
    added, refused = [], []
    for c in new if isinstance(new, list) else []:
        cid, name, kws = str(c.get("id", "")).strip(), str(c.get("name", "")).strip(), c.get("keywords") or []
        why = None
        if not re.fullmatch(r"[a-z][a-z0-9-]{1,30}", cid): why = "bad id"
        elif cid in taken: why = "id already used"
        elif not (2 <= len(name) <= 40): why = "name must be 2 to 40 characters"
        elif not (isinstance(kws, list) and 1 <= len(kws) <= 3 and all(isinstance(k, str) and 3 <= len(k.strip()) <= 60 for k in kws)): why = "1 to 3 keywords, each 3 to 60 characters"
        elif len(added) >= MAX_NEW_PER_RUN: why = f"only {MAX_NEW_PER_RUN} new cues per run"
        elif len(cues) >= MAX_TOTAL: why = f"limit of {MAX_TOTAL} SharePoint cues reached"
        if why:
            refused.append({"id": cid, "reason": why})
            continue
        cue = {"id": cid, "name": name, "keywords": [k.strip() for k in kws], "added": scan["scanAt"][:10]}
        cues.append(cue); added.append(cue); taken.add(cid)
    jsave(CUES, cues)
    pending = jload(STATE + ".pending", None)
    if pending and pending.get("scanAt") == scan["scanAt"]:
        jsave(STATE, pending)
        os.remove(STATE + ".pending")
    print(json.dumps({"added": added, "refused": refused, "total": len(cues)}, ensure_ascii=False))


def cmd_list(args):
    print(json.dumps(jload(CUES, []), ensure_ascii=False, indent=1))


def cmd_remove(args):
    cues = jload(CUES, [])
    left = [c for c in cues if c["id"] != args.id]
    jsave(CUES, left)
    print(json.dumps({"removed": len(cues) - len(left), "total": len(left)}))


if __name__ == "__main__":
    p = argparse.ArgumentParser(); sp = p.add_subparsers(dest="cmd", required=True)
    a = sp.add_parser("scan"); a.add_argument("--out", required=True); a.add_argument("--root"); a.add_argument("--max", type=int, default=400)
    b = sp.add_parser("done"); b.add_argument("scan"); b.add_argument("cues", nargs="?")
    sp.add_parser("list")
    c = sp.add_parser("remove"); c.add_argument("id")
    args = p.parse_args()
    {"scan": cmd_scan, "done": cmd_done, "list": cmd_list, "remove": cmd_remove}[args.cmd](args)
