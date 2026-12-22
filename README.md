# FED Sector Watch

A news feed for FED staff. It collects industry, investment and policy news, plus official notices from Indian government websites, groups reports of the same event into one story, and publishes them on a searchable page. A weekly email digest is drafted from the same stories.

## Just want to read the feed?

You do not need anything in this repository. Open the website: **https://fedev-org.github.io/Fedev-Feed/**. No sign-in is needed.

One shared feed is enough for most teams. Set up your own copy only if you want different topics, because each copy uses its own Claude allowance.

## How it works

1. **Collect.** `collector.py` runs about 370 Google News searches, and `gov.py` reads government sites directly (PIB, DGFT, BIS, RBI, several ministries, NITI Aayog and others). This step is plain Python and does not use Claude.
2. **Sort.** Claude reads the headlines and keeps the relevant ones, following `triage_rules.md`.
3. **Summarise.** Claude writes a short summary and a "Why it matters" line.
4. **Publish.** The stories are stored in a Claude artifact database. After each run they are written to `site/data/latest.json` and pushed to this repository, and GitHub Pages republishes the website automatically (`.github/workflows/pages.yml`).
5. **Email.** Every Monday, a digest is saved as an Outlook draft for someone to check and send.

## What is in here

| File | What it does |
|---|---|
| `config.json` | Topics, keywords and the organisations to watch. **Edit this to change what the feed covers.** |
| `triage_rules.md` | What to keep, what to drop and how to label it |
| `collector.py` | Searches the news, groups stories and prepares them for the page |
| `gov.py` | Reads the government websites |
| `sharepoint.py` | Spots new files on the FED SharePoint and records new cues |
| `site/` | The website: the page, its logos, its data files (`data/`) and its database settings (`capabilities.json`) |
| `.github/workflows/pages.yml` | Publishes `site/` to GitHub Pages whenever it changes |
| `tasks/daily-collection.md` | Instructions for the scheduled collection |
| `tasks/weekly-email.md` | Instructions for the weekly email draft |

## SharePoint cues

Each run, `sharepoint.py` checks the FED SharePoint library (synced to the PC by OneDrive) for new files. It reads names only, never contents, and skips Admin and personal folders. If new files show a theme no cue covers, Claude adds up to 2 news searches for it.

- Cues are saved in `sharepoint_cues.json`. It stays on the PC, not in this public repository.
- Limits: 2 new cues per run, 20 in total.
- See them: `python sharepoint.py list`. Remove one: `python sharepoint.py remove <id>`.
- The first run only records the files already there.

## Try the collector on its own

You need Python 3.9 or later. There is nothing else to install. In this folder, run the command below with a recent date and time:

```powershell
python collector.py collect --since 2026-12-21T05:00:00+05:30 --out candidates.json
```

It takes about 5 to 8 minutes and writes the stories it found to `candidates.json`. To turn them into easy-to-read lists:

```powershell
python collector.py headlines candidates.json --outdir runs/lists
```

## Set up your own copy

You need the Claude desktop app with artifacts and scheduled tasks. The weekly email also needs the Microsoft 365 connector.

1. **Download this repository** to a folder that will stay where it is.
2. **Edit `config.json`** for your topics. If you add or rename an area, update the area list in `triage_rules.md` and the topic groups in `config.json` and `site/index.html` to match.
3. **Create the story database.** The stories live in a Claude artifact's database (readers never need to open it). Open the folder in Claude Code and ask: "Publish the site folder as a new artifact, using the settings in site/capabilities.json, and save config.json to its database as config/areas. Give me the page link and slug."
4. **Create the collection task.** Clone this repository to a folder outside OneDrive so the task can push the website's data file. Copy `tasks/daily-collection.md`, fill in the placeholders that start with `<YOUR` or `<FULL PATH`, and ask Claude to schedule it. Leave the other angle brackets as they are. FED's runs at 5 am, 1 pm and 7 pm.
5. **Create the email task** the same way from `tasks/weekly-email.md`. FED's runs on Mondays at 8 am. It only creates drafts and never sends.
6. **Share the page** from its Share button. Readers need Contributor access or higher to subscribe to the email.

## Good to know

- Scheduled tasks run only while the computer is awake and the Claude app is open. A missed run catches up later, going back up to 7 days.
- `seen.json` and `runs/` are created on your computer as it works. They are deliberately kept out of this repository. `site/data/` is kept here because the website reads it. Deleting `seen.json` makes the collector forget which stories it has already handled.
- The feed cannot catch everything. CBIC, the Gazette of India and the state investment agencies cannot be read directly, so they are covered only through news searches. Paywalled and regional-language coverage is thin.
- Many story links open through Google News.
- Google's terms describe its news feeds as being for personal, non-commercial use. Check that your use is acceptable before sharing more widely.
- Changes made here do not update the live FED page or its scheduled tasks. Those run from the page owner's own folder.
