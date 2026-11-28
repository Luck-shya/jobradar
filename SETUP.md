# JobRadar setup ($0/month)

```
jobradar/
├─ .github/workflows/scraper.yml   every 3 h: scrape → feed → deploy app
├─ backend/job_agent.py            headless scraper (no notifications)
├─ backend/config.json             default filters (the app can override them)
├─ backend/requirements.txt
├─ config/                         settings.json appears here when you sync from the app
└─ mobile_app/                     the PWA (deployed to GitHub Pages)
   ├─ index.html  manifest.json  sw.js  app.css
   ├─ icons/
   └─ data/jobs.json               placeholder; the real feed is built each run
```

Dedupe state and the latest feed live on a branch called `data` that the workflow force-pushes as a
single commit. `main` never gets bot commits, so it doesn't conflict with settings you sync from the app,
and history doesn't grow.

## 1. Create the repository (5 min)

1. On github.com, create a **public** repo called `jobradar`. Free GitHub Pages needs a public repo.
   Public means anyone can see your code, the job feed and your keyword settings. Your vault and secrets
   are not in the repo.
2. Upload everything in this folder, keeping the structure. The simplest way is to drag the folder
   contents onto *Add file → Upload files*. Make sure `.github/workflows/scraper.yml` is included.
   Some file pickers hide folders that start with a dot.

## 2. Turn on Pages and permissions

1. **Settings → Pages → Build and deployment → Source: GitHub Actions**
2. **Settings → Actions → General → Workflow permissions → Read and write permissions → Save**

## 3. First run

**Actions → JobRadar scraper → Run workflow.** It takes about 3 minutes. The first run fills the feed
and marks everything as seen. The run's summary page shows a
table of each source's health.

Your app is then live at `https://<your-username>.github.io/jobradar/`.

## 4. Install on Android

1. Open that URL in **Chrome** on your phone.
2. Tap the **Install app** button in the header, or use Chrome menu **⋮ → Install app** (or *Add to Home screen*).
3. JobRadar opens full screen from its own icon, like an APK.

## 5. Fill the vault

**Vault tab → Edit**, or **Import…** your old `profile.json`. Then **set a passphrase**
(10+ characters) and **Export backup**. Without the backup, a forgotten passphrase means the data is gone.

## 6. Optional: change backend settings from the phone

1. Create a fine-grained token at github.com → Settings → Developer settings →
   **Fine-grained tokens → Generate new token**:
   - Repository access: **Only select repositories → jobradar**
   - Permissions: **Contents: Read and write**, **Actions: Read and write**
   - Expiration: 90 days
2. App → **Settings → Sync to backend**: paste the token, then use **Sync filters & sources** or **Run scraper now**.

Without a token, filter changes in the app still apply on your phone, but they can only hide jobs.
They can't add jobs the scraper never collected.

## 7. Resume tailoring (v2.1)

1. **Resume tab:** replace the sample with your real resume in Markdown (`## Section`, `- bullet`,
   `Label: a, b, c` for skills). Lines starting with `REPLACE:` are sample text. The resume is saved inside
   the vault, so it's encrypted if you set a passphrase.
2. On any job, tap **Tailor resume**. You get:
   - **Keyword match:** job keywords found in your resume, and the ones missing from it.
   - **Eligibility:** degree, branch, marks cut-offs, experience, GATE, age and batch, checked against your vault.
   - **Tailored summary:** built only from your vault facts. You can edit it.
   - **Your most relevant bullets**, and a **tailored resume** with bullets and skills reordered for this job.
     It never adds anything you didn't write.
3. **Job descriptions:** the scraper now saves full descriptions for new LinkedIn matches and the eligibility
   section of govt notices that have a detail page. News items only have a headline, so tap
   **Paste from clipboard** after copying the description from the job page.
4. **AI rewriting (optional):**
   - Free: **Copy AI prompt** and paste it into the Claude, ChatGPT or Gemini app.
   - With your own API key (Resume tab → AI rewriting): **Generate with AI** runs inside the app.
     Your email and phone are replaced with placeholders before sending (on by default). Provider usage may be billed.

## 8. Autofill userscript

Chrome on Android can't run extensions or userscripts, so autofill runs on **desktop Chrome** or **Firefox for Android**:

1. Install **Tampermonkey** in that browser.
2. Open `https://luck-shya.github.io/jobradar/jobradar_autofill.user.js` and click **Install**.
   Tampermonkey will update it from this URL automatically.
3. Open `https://luck-shya.github.io/jobradar/` in **that same browser**. On your phone, use Vault → **Export backup**
   to save a backup file. In the desktop app, use Vault → **Import…** to load it, then unlock.
4. Vault tab → **Send vault to autofill**. You should see "Autofill script saved N fields (encrypted)".
5. On an application page, a purple **JR** button appears when it recognises fields. Tap it, unlock with your
   passphrase, then **Fill this page**. Filled fields get a purple outline, and **Undo** restores them.

What it will and won't do:
- It fills only empty fields unless you choose **Fill + overwrite**. It **never submits** a form.
- It never fills captcha, OTP, password, Aadhaar, PAN or bank fields.
- It maps fields by label text, so check every field before submitting, especially on govt portals.
- **Workday:** text fields work. Its custom dropdowns are not native selects, so pick those by hand.
- **Naukri:** "Apply" mostly uses your Naukri profile, so there is little to fill.
- **Plain-HTTP govt sites:** the browser blocks decryption there. Unlock once on any HTTPS page with
  "Remember for 15 min" ticked, then reload the HTTP page.
- **Auto-fill per site** (panel checkbox): fills empty fields as the page loads, but only while the vault is unlocked.

## 9. v2.2: PDF resumes, priority feed, full job details

**Upload your resume PDF:** Resume tab → **Choose a PDF**. Text is extracted on the phone with pdf.js 6.5.438, which is
served from `mobile_app/vendor/pdfjs/` (no CDN). Check the preview (`## ` headings, `- ` bullets), then tap
**Encrypt & save**. Only the text is kept, in the vault. Scanned (image-only) PDFs have no text layer and won't work.

**Priority feed:**
- Private jobs: SDE roles only (Settings → Filters → *Private: SDE role keywords*).
- Govt defence jobs (DRDO, HAL, BEL, BDL, shipyards, Army/Navy/Air Force technical entries) are ★ high priority.
  Other govt jobs show as *Low priority* and are sorted last.

**Full job details:** each run now deep-fetches the job page or official notice PDF. Up to 18 jobs per run, including
older jobs without details. When a link is blocked or empty (most Google News links), and the job still lacks its
deadline, eligibility or vacancy count, it looks the notice up with **Brave Search**:
- **Optional secret `BRAVE_SEARCH_API_KEY`.** Get a key from Brave's Search API dashboard and check the
  current free-tier terms there. Without the secret the lookup is skipped; the run never fails because of it.
- At most 6 lookups per run, about 1 per second. A quota/rate-limit (HTTP 402/429) or bad-key (401/403)
  response switches search off for the rest of that run. The run summary shows "Search fallback: …".
- A search result is only used if it names the same organisation and most of the headline's words.

**Notifications:** removed in 2.2.1. The app is the only place jobs appear. You can delete the secrets
`VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`, `VAPID_SUBJECT`, `WEB_PUSH_SUBSCRIPTIONS`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`.

## 10. v2.3: cleaner feed, resume → vault, defence officer entries

**Feed:** filter pills are *All · Private SDE · Govt Tech · Defence Officers · Saved · Applied*. Hidden jobs are behind
"Show hidden (n)" at the end of the list. Search is the magnifier icon in the header. Each card shows compact chips
(`SDE • Remote`, `Govt • High Fit`, `Defence • Officer entry`, `Deadline: 12 Dec · 5d`, `B.Tech ✓`, `GATE`, `Age 20–26`).
`Deadline: ?` means no last date was found, **not** that applications are open. Copy link / Hide / Notice are under **⋯**.

**Defence Officers tab:** AFCAT (incl. NCC/GATE entries), CDS, TGC, SSC Tech, Territorial Army, INET / SSC Executive,
Naval Architect, Coast Guard Assistant Commandant and UPSC CAPF AC. Keywords: Settings → Filters → *Defence officer entries*.
Non-graduate entries (Agniveer, Navik, Yantrik, Airmen, NDA, 10+2 entries) are excluded. DRDO, ADA, DGQA, MES and the
DPSUs (BEL, HAL, BDL, BEML, Mazagon Dock…) are civilian jobs, so they appear under **Govt Tech** as `Govt • High Fit`.

**Resume → Vault:** after a PDF upload (or Resume tab → **Extract details → Vault**) you get a review list: name, email,
phone, LinkedIn/GitHub, city, degree, branch, college/university, years, CGPA, Class 10/12 marks and board, skills,
certifications, current role and total experience. Empty or sample vault values are ticked; values you already filled are
not. Tap **Sync N fields to Vault**. With a passphrase set the vault is saved AES-256-GCM encrypted; without one it is
stored in plain text, and the app says so.

**Rate limits:** the scraper waits 3–7 s (random) between sources, retries HTTP 429 with exponential backoff (honours
`Retry-After`, max 3 retries), and the ISRO page falls back to a Google News query when it is rate-limited or blocked.

**Company career boards (2.3.5):** LinkedIn often blocks GitHub's servers (HTTP 429/999), so private SDE jobs
also come from public Greenhouse and Lever job boards, which are built for programmatic reads. Only India-located
postings that pass the SDE title rules and the experience limit are kept. Edit the list in
`backend/config.json → ats_boards` (`"board-token": "Display name"`; the token is in the careers URL,
e.g. `boards.greenhouse.io/<token>` or `jobs.lever.co/<token>`). A wrong token is skipped with a warning.

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| LinkedIn shows "failed (HTTP 999/429)" | LinkedIn blocks cloud servers often. Expected; other sources still work. |
| Runs arrive late or get skipped | GitHub delays scheduled jobs under load. That's normal for a 3-hour schedule. |
| Schedule stopped after ~60 days | GitHub disables schedules in repos with no activity. Re-enable it on the Actions tab. |
| "Save state" step fails with 403 | Step 2.2 (Read and write permissions) is missing. |
| App doesn't update after you change files | Bump `VERSION` in `mobile_app/sw.js`, then tap **Reload** on the banner. |
| No feed in the app | Check that the first workflow run succeeded and Pages source = GitHub Actions. |
| "Tailor resume" only has the headline | The job came from a news feed or an old run. Paste the description from the job page. |
| "Generate with AI" says Network/CORS error | That provider blocks browser calls. Use **Copy AI prompt**, or another provider. |
| JR button never appears | Tampermonkey is off for that site, or the page has fewer than 2 recognised fields. Use the Tampermonkey menu → *JobRadar: open panel*. |

Local test without GitHub: `python backend/job_agent.py --dry-run -v` scrapes and prints every
keep/skip decision, and writes nothing.
