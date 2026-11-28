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

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| LinkedIn shows "failed (HTTP 999/429)" | LinkedIn blocks cloud servers often. Expected; other sources still work. |
| Runs arrive late or get skipped | GitHub delays scheduled jobs under load. That's normal for a 3-hour schedule. |
| Schedule stopped after ~60 days | GitHub disables schedules in repos with no activity. Re-enable it on the Actions tab. |
| "Save state" step fails with 403 | Step 2.2 (Read and write permissions) is missing. |
| App doesn't update after you change files | Bump `VERSION` in `mobile_app/sw.js`, then tap **Reload** on the banner. |
| No feed in the app | Check that the first workflow run succeeded and Pages source = GitHub Actions. |

Local test without GitHub: `python backend/job_agent.py --dry-run -v` scrapes and prints every
keep/skip decision, and writes nothing.
