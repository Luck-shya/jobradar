# JobRadar setup ($0/month)

```
jobradar/
├─ .github/workflows/scraper.yml   every 3 h: scrape → feed → notify → deploy app
├─ backend/job_agent.py            headless scraper + Web Push/Telegram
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

## 3. Web Push keys (one time)

On any computer with Python, or in a GitHub Codespace on the repo:

```bash
pip install pywebpush requests beautifulsoup4 feedparser
python backend/job_agent.py --gen-vapid
```

Add the three printed values under **Settings → Secrets and variables → Actions → New repository secret**:

| Secret | Value |
|---|---|
| `VAPID_PUBLIC_KEY` | printed public key |
| `VAPID_PRIVATE_KEY` | printed private key (never share) |
| `VAPID_SUBJECT` | `mailto:your-email@example.com` |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | optional fallback (same values as the Python version) |

Optional **variables** on the same page, under the *Variables* tab:
`NOTIFY_MODE` = `auto` (default), `push`, `telegram`, `both` or `none`.

## 4. First run

**Actions → JobRadar scraper → Run workflow.** It takes about 3 minutes. The first run fills the feed
and sends no notifications, so you don't get alerts for old listings. The run's summary page shows a
table of each source's health.

Your app is then live at `https://<your-username>.github.io/jobradar/`.

## 5. Install on Android

1. Open that URL in **Chrome** on your phone.
2. Tap the **Install app** button in the header, or use Chrome menu **⋮ → Install app** (or *Add to Home screen*).
3. JobRadar opens full screen from its own icon, like an APK.

## 6. Turn on push notifications

1. In the app: **Settings → Notifications → Enable on this phone → Allow**.
2. Tap **Copy subscription**.
3. On GitHub, create the secret `WEB_PUSH_SUBSCRIPTIONS` and paste the copied value.
4. Run the workflow once more. From now on, each run with new matches sends one summary notification.
5. On Xiaomi, Oppo, Vivo and Samsung phones, set **Settings → Apps → Chrome → Battery → Unrestricted**,
   or notifications may arrive late.

You need to redo steps 1–3 if you reinstall the app, clear Chrome's site data, or the run log says
"subscription expired".

## 7. Fill the vault

**Vault tab → Edit**, or **Import…** your old `profile.json`. Then **set a passphrase**
(10+ characters) and **Export backup**. Without the backup, a forgotten passphrase means the data is gone.

## 8. Optional: change backend settings from the phone

1. Create a fine-grained token at github.com → Settings → Developer settings →
   **Fine-grained tokens → Generate new token**:
   - Repository access: **Only select repositories → jobradar**
   - Permissions: **Contents: Read and write**, **Actions: Read and write**
   - Expiration: 90 days
2. App → **Settings → Sync to backend**: paste the token, then use **Sync filters & sources** or **Run scraper now**.

Without a token, filter changes in the app still apply on your phone, but they can only hide jobs.
They can't add jobs the scraper never collected.

## 9. Resume tailoring (v2.1)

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

## 10. Autofill userscript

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

## 11. v2.2: PDF resumes, priority feed, full job details

**Upload your resume PDF:** Resume tab → **Choose a PDF**. Text is extracted on the phone with pdf.js 6.5.438, which is
served from `mobile_app/vendor/pdfjs/` (no CDN). Check the preview (`## ` headings, `- ` bullets), then tap
**Encrypt & save**. Only the text is kept, in the vault. Scanned (image-only) PDFs have no text layer and won't work.

**Priority feed:**
- Private jobs: SDE roles only (Settings → Filters → *Private: SDE role keywords*).
- Govt defence jobs (DRDO, HAL, BEL, BDL, shipyards, Army/Navy/Air Force technical entries) are ★ high priority.
  Other govt jobs show as *Low priority*, are sorted last and **don't trigger push alerts**. Turn alerts on for them
  in Settings if you want.

**Full job details:** each run now deep-fetches the job page or official notice PDF. Up to 18 jobs per run, including
older jobs without details. When a link is blocked or empty (most Google News links), and the job still lacks its
deadline, eligibility or vacancy count, it looks the notice up with **Brave Search**:
- **Optional secret `BRAVE_SEARCH_API_KEY`.** Get a key from Brave's Search API dashboard and check the
  current free-tier terms there. Without the secret the lookup is skipped; the run never fails because of it.
- At most 6 lookups per run, about 1 per second. A quota/rate-limit (HTTP 402/429) or bad-key (401/403)
  response switches search off for the rest of that run. The run summary shows "Search fallback: …".
- A search result is only used if it names the same organisation and most of the headline's words.

**Push alerts for ★ jobs:** after adding `WEB_PUSH_SUBSCRIPTIONS`, go to Actions → JobRadar scraper →
**Run workflow**, tick **test_notify**, and run it. A test notification should reach your phone, and the run summary
says "Notification test: Web Push: sent to 1/1 device(s)". Every later run summary has a "Notifications: …" line.

**Tailoring:**
- The ATS score is a transparent estimate, not what Workday or Taleo compute.
- The keyword checklist lets you confirm a gap you really have ("I have this"). It is then added to your
  Skills line for every job.
- Every draft, including AI output, is fact-checked against your resume and vault. Numbers are checked with
  their context ("4 years", "12 engineers"), along with employers, degrees and skills.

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
