# JobRadar

[![JobRadar scraper](https://github.com/Luck-shya/jobradar/actions/workflows/scraper.yml/badge.svg)](https://github.com/Luck-shya/jobradar/actions/workflows/scraper.yml)

A personal job radar for a B.Tech CSE graduate. It collects fresher-level **private SDE** roles and **Indian government tech / defence officer** openings into a single feed, then helps you track, tailor and prepare for applications, entirely from your phone.

**Live app:** https://luck-shya.github.io/jobradar/ (installable PWA, works offline)

It runs for **$0/month**: a GitHub Actions cron scrapes every 3 hours and GitHub Pages hosts the app. There is no server and no database, and your personal data never leaves your device.

---

## What it does

### Feed
- **One feed, three tracks:** Private SDE · Govt Tech (DRDO, ISRO, NIC, DPSUs, bank IT, PSU GET…) · Defence Officers (AFCAT, CDS, TGC, SSC Tech, INET, Territorial Army, Coast Guard AC, CAPF AC).
- **Fresher filters:** senior/lead/staff titles, "N+ years" listings above your limit, non-CS disciplines, results/admit-card/answer-key notices and non-graduate entries (Agniveer, NDA, Airmen…) are dropped.
- **Freshness pill** (⏱ 24h / 3d / 7d / 14d / 30d), based on the *posting* date rather than when the scraper found the job. Undated listings are never hidden silently.
- **Deadline cues:** "Closes today", "Closes tomorrow", "3d left". Closed listings move to a separate *Closed listings* view.
- **Duplicate merge:** the same role from several portals shows once, with "also on Naukri, foundit".

### Tracking
- Save / Applied / Hide, each with a 5-second **Undo**.
- A per-job **tracker**: last date, a private note (portal, registration no., OA/SSB date) and a "next date".
- Saved and applied jobs **stay listed after the scraper drops them** from the feed.

### Your profile, on-device
- **Form Vault:** your personal, academic and exam details for copy-paste or autofill. AES-256-GCM encrypted with your passphrase.
- **Resume PDF import:** parsed on the phone with pdf.js. Extracted fields sync into the vault after you review them.
- **Resume profiles:** e.g. *SDE / Tech* and *Govt / Defence*, each set as the default for a sector.
- **Fit score** (0–100) per job, computed on the phone against that sector's profile. Weights: skills 60, eligibility 25, preferences 15. Experience/degree gaps cap the score.
- **Tailor resume:** keyword match, eligibility checks (degree, branch, marks, age, GATE, batch), reordered bullets and a fact-check that flags anything not in your resume or vault. It never adds skills you didn't write.
- **Prep:** key topics from the JD, practice questions and a sector-specific strategy (SDE, govt technical, SSB).
- **Apply guide** for govt portals, with one-tap copy of vault values.
- **Encrypted backup** of the vault, notes, resume profiles and application records.

### Optional
- **Autofill userscript** (`jobradar_autofill.user.js`, Tampermonkey on desktop Chrome / Firefox for Android). It fills recognised fields, never submits, and never touches captcha/OTP/password/Aadhaar/PAN/bank fields.
- **AI rewriting** with your own API key, or *Copy AI prompt* for any chat app. Email and phone are redacted by default.

---

## How it works

```
 GitHub Actions (cron 23 */3 * * *)
 ┌─────────────────────────────────────────────────────────────┐
 │ backend/job_agent.py                                        │
 │  sources ─► filter (role, seniority, discipline) ─► dedupe  │
 │          ─► deep-fetch details (≤18/run) ─► jobs.json + jd  │
 │  state (seen.json, feed) ─► orphan `data` branch (1 commit) │
 └───────────────┬─────────────────────────────────────────────┘
                 │ deploy (with retry)
                 ▼
 GitHub Pages: mobile_app/ (PWA + data/jobs.json, data/jd.json)
                 │
                 ▼
 Your phone: feed, filters, fit score, vault, tracker
             (everything personal stays in this browser's storage)
```

- `main` never receives bot commits. Scraper state lives on a separate `data` branch that is force-pushed as a single commit, so history doesn't grow and app-side settings syncs don't conflict.
- The service worker loads pages and the feed network-first and other assets cache-first. Bump `VERSION` in `mobile_app/sw.js` to ship an update; the app then shows a *Reload* banner.

---

## Sources

| Track | Sources |
|---|---|
| Private SDE | Greenhouse / Lever public job boards (configurable list) · Instahyre public API · Naukri, Hirist, foundit via Google News RSS · LinkedIn guest search |
| Govt tech | ISRO careers page · Google News queries for DRDO, NIC, UPSC, SSC, bank IT officers, state PSCs, PSU GET |
| Defence officers | Google News queries for IAF (AFCAT), Army (TGC / SSC Tech / TA), Navy (INET / SSC), Coast Guard / CAPF AC |

Rate-limit behaviour:
- A random 3–7 s pause between sources.
- Exponential backoff on HTTP 429 that honours `Retry-After`, with a total sleep budget per run.
- Blocked direct sources (403/429/5xx/timeouts) fall back to a Google News query.
- The run summary page shows each source's health.

---

## Privacy model

| Data | Where it lives | Leaves the device? |
|---|---|---|
| Job feed, job descriptions | Public repo / GitHub Pages | Public by design |
| Filter settings you sync from the app | `config/settings.json` in the repo | Yes (public) and optional |
| Vault, resume profiles, notes, AI key | Browser `localStorage`, AES-256-GCM (PBKDF2-SHA256, 310k iterations) when a passphrase is set | No |
| Saved / applied / last dates | Browser `localStorage` (no personal data) | No, except inside your encrypted backup file |
| Fit scores | Computed on the phone | No |
| AI rewriting | Sent to the provider *you* configure, only when you tap it | Only then |

> The repo must be **public** for free GitHub Pages, so anyone can see the code, the feed and your keyword settings. Never commit personal data. Without a vault passphrase, vault data sits unencrypted in the browser; the app warns you about this.

---

## Quick start

Full step-by-step guide: **[SETUP.md](SETUP.md)**. The short version:

1. Fork or upload this repo as a **public** repo named `jobradar`.
2. **Settings → Pages → Source: GitHub Actions.**
3. **Settings → Actions → General → Workflow permissions → Read and write.**
4. **Actions → JobRadar scraper → Run workflow** (takes about 3 minutes).
5. Open `https://<your-username>.github.io/jobradar/` in Chrome on Android → **Install app**.
6. Vault tab → import your resume PDF → set a passphrase → **Export backup**.

Optional secret: `BRAVE_SEARCH_API_KEY` enables a search fallback for govt notices whose links are blocked. Without it, that step is skipped.

### Run the scraper locally

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r backend/requirements.txt
python backend/job_agent.py --dry-run -v    # scrape and print every keep/skip decision; writes nothing
```

Other flags: `--seed` (store current listings as already seen), `--no-auto-seed`.

---

## Configuration

`backend/config.json` holds the defaults. The app can override them by committing `config/settings.json` (Settings → Sync to backend, using a fine-grained token scoped to this repo only).

| Key | What it controls |
|---|---|
| `max_experience_years` | Drop listings asking for more experience (default 2) |
| `max_post_age_days` | Portal listings expire after this many days (default 21) |
| `sources_enabled` | Turn individual sources on or off |
| `ats_boards` | Greenhouse / Lever board tokens → company names |
| `private_role_keywords`, `role_keywords` | Titles that count as a match |
| `officer_entry_keywords` | What counts as a defence officer entry |
| `exclude_title_keywords`, `non_target_post_keywords` | Seniority, notices and non-target posts to drop |
| `my_branch_aliases`, `other_disciplines` | Keep CS/IT posts, drop other-branch posts |
| `priority_keywords` | Govt organisations marked high priority |

---

## Project structure

```
jobradar/
├─ .github/workflows/scraper.yml   cron → scrape → save state → build CSS → deploy Pages
├─ backend/
│  ├─ job_agent.py                 scraper, filters, dedupe, deep-fetch, feed writer
│  ├─ config.json                  default filters and sources
│  └─ requirements.txt             requests, beautifulsoup4, feedparser, pypdf, trafilatura
├─ config/                         settings.json appears here when you sync from the app
├─ mobile_app/                     the PWA (single index.html, Tailwind, no build step needed)
│  ├─ index.html  sw.js  manifest.json  app.css
│  ├─ jobradar_autofill.user.js    optional Tampermonkey autofill
│  ├─ vendor/pdfjs/                pdf.js 6.5.438, served locally (no CDN)
│  └─ data/jobs.json               placeholder; the real feed is built each run
└─ SETUP.md                        detailed setup and troubleshooting
```

---

## Known limitations

- **LinkedIn often blocks GitHub's servers** (HTTP 429/999). Company job boards and Indian portals cover private roles when it does.
- **Most listings carry no last date** in the source data. Use the tracker to set one from the official notice.
- **News-based items have only a headline** until a detail page or notice is fetched. Paste the JD into *Tailor* for a real match.
- **Some portal results have no posting date.** They stay visible under "Any time" and appear behind a "Show them" toggle in narrower windows.
- **Scheduled runs can be delayed** by GitHub under load, and schedules pause after about 60 days with no repo activity.
- **The fit score is a heuristic** for sorting, not a prediction. Always check eligibility in the official notice.

---

## Disclaimer

JobRadar is an unofficial personal tool. It is not affiliated with any government body, the armed forces, or any job portal or company listed. It reads public pages, RSS feeds and public APIs at a low rate.
- **LinkedIn:** the LinkedIn source uses its public guest search without logging in, and LinkedIn's User Agreement prohibits automated access. Set `"linkedin": false` in `sources_enabled` if you'd rather not use it; the company job boards and Indian portals still cover private roles.
- **Other sources:** respect each site's terms of use if you change the sources. **The official notification is always the source of truth** for eligibility, dates and how to apply.

## Credits

- [pdf.js](https://github.com/mozilla/pdf.js) by Mozilla, Apache-2.0 (`mobile_app/vendor/pdfjs/LICENSE.txt`)
- [Tailwind CSS](https://tailwindcss.com) for styling

## License

No license has been chosen yet, so all rights are reserved by default. Add a `LICENSE` file if you want others to reuse the code.
