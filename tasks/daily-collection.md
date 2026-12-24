You are updating "Growth Wire", a public news website (GitHub Pages, https://fedev-org.github.io/Growth-Wire/) for staff of FED (Foundation for Economic Development, an Indian economic policy think tank). It must capture EVERY relevant news story and official government notice in FED's areas, however small, citing every major outlet per story. Be efficient: scripts do the fetching; you only judge relevance and write short summaries. Do NOT use WebSearch. Work without asking questions. Never send email or messages. Never edit the page itself (index.html): change only database documents and the data files named in step 7. Stories are stored in a claude.ai artifact database; readers see them through the website.

FIXED LOCATIONS
- Folder (call it HOME): <FULL PATH TO YOUR FOLDER>  (collector.py, gov.py, sharepoint.py, archive.py, backfill.py, config.json, archive_index.json, sharepoint_cues.json, seen.json, runs\, site\). It is normally this session's working folder. Use absolute paths and ALWAYS wrap them in double quotes (the path contains spaces). Python: "python". Keep only what is needed there.
- Artifact slug: <YOUR ARTIFACT SLUG>. Load tools with ToolSearch if deferred: "select:mcp__claude-artifacts__db_get,mcp__claude-artifacts__db_query,mcp__claude-artifacts__db_write,mcp__claude-artifacts__db_write_files".
- Website repository clone (call it REPO): <FULL PATH TO YOUR CLONE OF THE REPOSITORY>  (a git clone of https://github.com/Fedev-org/Growth-Wire, outside OneDrive).
- Article archive clone (call it ARCHIVE): <FULL PATH TO YOUR CLONE OF THE ARCHIVE REPOSITORY>  (a git clone of the PRIVATE repo https://github.com/Fedev-org/Growth-Wire-Archive). Full article copies go here, never into REPO.
- config.json: areas (backend tags: id, name, keywords), topics (reader groups of area ids).

1. WINDOW
- db_get "meta/status" (note version). since = lastRun minus 30 minutes; if missing use now minus 2 days; never more than 7 days back.
- RUN = "HOME\runs\<YYYYMMDD-HHMM>".
- db_query "items" where publishedAt >= since minus 5 days, orderBy "-publishedAt", limit 1000, as_file true. These are EXISTING stories (id, version, title, sources).

1b. SHAREPOINT CUES (a few seconds)
- python "HOME\sharepoint.py" scan --out "RUN\sharepoint.json". It lists files added to the FED SharePoint since the last run (names only, grouped by folder) and the current cues.
- If newFiles is 0, go to the last bullet. Otherwise read the folder and file names. Add a cue only for a clear sector, product or policy theme the team is now working on that no current cue covers (for example, a new folder of toy cluster notes when no cue covers toys). No cues for states, admin, meetings, people or one-off documents. At most 2.
- Each cue: id (short, lowercase, letters and hyphens), name (2 to 4 words), keywords (1 to 3 public news searches, such as "toy manufacturing India"). Never put file names, people, clients or internal project names in a cue: what it finds is published.
- Write "RUN\new_cues.json" as a list ([] if none), then: python "HOME\sharepoint.py" done "RUN\sharepoint.json" "RUN\new_cues.json". It prints what was added or refused.

2. COLLECT (one command, about 5 to 8 minutes; run it in the background and wait if your shell has a shorter timeout)
  python "HOME\collector.py" collect --since <ISO +05:30> --out "RUN\candidates.json"
  It runs about 370 Google News searches and reads government sites directly (every new PIB release, DGFT notices, BIS QCOs, RBI, DPIIT, MeitY, Labour, Textiles, MSME, MoHUA, Tourism, NITI, DGTR, GST Council, PRS and others), drops obvious noise, and groups articles about the same event into stories with all their outlets. Items from government sites have search_areas "gov".
  Then: python "HOME\collector.py" headlines "RUN\candidates.json" --outdir "RUN\chunks" --chunk 500

3. TRIAGE (recall first)
- Rules and the area list are in "HOME\triage_rules.md". If there are 600 stories or fewer, triage them yourself. Otherwise give each chunk file to a general-purpose subagent (model "haiku", up to 6 in parallel) with the rules file path, the chunk path and an output path "RUN\decisions_<chunk>.json".
- Merge entries across chunks that are the same event. Compare with EXISTING titles: the same event as an existing story becomes an update {id, version, cids} instead of a new story.
- Write "RUN\decisions.json" (new stories only).

4. BUILD
  python "HOME\collector.py" build "RUN\candidates.json" "RUN\decisions.json" --out "RUN\stories.json" --max-sources 8 --resolve-budget 150

5. WRITE-UPS (no web searches: use the headlines and official_text in stories.json)
- Write "RUN\writeups.json" as {"<id>": {"title", "summary", "why", "geo", "amount", "entities"}} for every story. For more than 80 stories, split across subagents (up to 6, default model) in batches of about 40, each writing its own file, then merge.
  title: clear neutral headline, sentence case, under 120 characters. summary: 1 to 2 factual sentences from the headlines and official text only. why: one specific sentence on why it matters for FED's work (labour-intensive jobs, input costs and tariffs, export competitiveness, ease of doing business, state investment), or "" for routine items. geo, amount ("Rs 1,200 crore" as reported), entities. Never invent facts, figures or URLs. The page may be public, so include nothing internal to FED. Set "drop": true for anything that turns out irrelevant.
- python "HOME\collector.py" docs "RUN\stories.json" "RUN\writeups.json" --outdir "RUN\docs"

6. UPLOAD
- New stories: db_write_files with op "set", path "items/<file name without .json>", file_path each file in RUN\docs, up to 50 files per call, one call at a time, 2 seconds apart. If attaching files is refused, use db_write with the same documents inline, 40 ops per call.
- Updates: for each {id, version, cids}, db_write op "update" with ifVersion, setting sources = existing sources plus the new outlets from candidates.json (name and link, de-duplicated, max 12) and importance 1 if it now has 5+ outlets.
- python "HOME\collector.py" mark "RUN\candidates.json"   (this also saves the government-site progress; always run it after uploading)
- Write "meta/status" (op "set" if missing, else "update" with ifVersion): {lastRun: now ISO +05:30, lastRunDate, lastAdded, lastUpdated, since, storiesReviewed, govItems}.

7. UPDATE THE WEBSITE (it cannot read the database, only the files in site\data)
- db_query "items" again with the same filter as in step 1, as_file true (follow nextCursor if there is one). Note the saved file path(s).
- python "HOME\collector.py" sitefile "<saved file>" ["<second file>"] --last-run <the lastRun you just wrote>
  It merges those stories into "HOME\site\data\latest.json" (the last 31 days) and moves older stories into "HOME\site\data\archive\YYYY-MM.json". It prints before, now and moved_to_archive. If now plus moved_to_archive is much smaller than before, stop and report it; do not upload.
- Article copies are NOT made here any more: the GitHub workflow "Keep article copies" (.github/workflows/archive.yml) does them every 6 hours and publishes site/data/copies. Do not run archive.py run from this task.
  It turns Google News links into publisher links, saves each new article's text to ARCHIVE and pushes it, asks the Wayback Machine for a public copy, and adds these links to the site files. Note its JSON. If it fails or stops early (for example "google-429"), carry on: the next run picks up where it left off.
- Publish it: git -C "REPO" pull --rebase --quiet, then copy the whole folder "HOME\site\data" over "REPO\site\data" (in Bash: cp -r "HOME/site/data/." "REPO/site/data/"), then git -C "REPO" add site/data and git -C "REPO" commit -m "Update feed <lastRun>" (skip the rest if there is nothing to commit), then git -C "REPO" push. If the push is rejected, pull --rebase and push once more. GitHub rebuilds the website within a few minutes. Never change, add or delete any other file in REPO.

8. REPORT
Short summary: window, stories reviewed, government items, kept, new vs updated, whether the website was updated, SharePoint files seen and cues added (id, name, keywords), failures. Delete RUN\chunks and RUN\docs after a successful upload; delete run folders older than 7 days.