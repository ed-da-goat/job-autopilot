# job-autopilot

Job Autopilot is a program for college students who are looking for internships or first jobs. It runs on your own computer. It collects job postings from company job boards, picks the ones that fit you, and fills in the application forms with your answers and your resume. It can leave each form for you to submit, or, if you turn that on, submit it for you. It only fills forms on three application systems: Greenhouse, Lever and Ashby. You do not need an AI tool to use it.

- [Install](#install)
- [Your first 15 minutes](#your-first-15-minutes)
- [What it will and will not do](#what-it-will-and-will-not-do)
- [Your files, updating, stopping, uninstalling](#your-files-updating-stopping-uninstalling)
- [If something goes wrong](#if-something-goes-wrong)
- [Optional: AI add-on](#optional-ai-add-on)
- [For developers](#for-developers)

## Install

It is free and needs no account. The line below installs this app and what it runs on: Python, and [uv](https://docs.astral.sh/uv/), a small tool that installs Python programs. If you want to read the script before running it, it is short: [Mac](install.sh), [Windows](install.ps1). Your resume and answers are saved in a folder on your own computer.

You need a Mac or a Windows computer, an internet connection and [Google Chrome](https://www.google.com/chrome/). Install Chrome first if you do not have it. You do not need admin rights.

### Mac

1. Hold Command and press the space bar. Type `Terminal` and press Return.
2. Copy this line, paste it into the window and press Return.

```bash
curl -LsSf https://raw.githubusercontent.com/ed-da-goat/job-autopilot/main/install.sh | sh
```

### Windows

1. Press the Windows key. Type `PowerShell` and press Enter.
2. Copy this line, paste it into the window and press Enter.

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://raw.githubusercontent.com/ed-da-goat/job-autopilot/main/install.ps1 | iex"
```

### What happens next

Some text scrolls by while it installs. Then you see `Installed. Opening Job Autopilot` and your web browser opens the app. The app is a page that runs on your own computer, at <http://127.0.0.1:8787>.

Keep the terminal window open while you use the app. To open the app another day, open a terminal the same way, type `jobhunt ui` and press Enter.

## Your first 15 minutes

Searching for jobs and practicing can take longer than the rest.

### 1. Fill in the setup page

The app opens on **Setup**. There are four steps.

1. **About you**: your name, contact details, school, graduation date, work authorization and earliest start date. GPA and LinkedIn are optional. Click **Save about you**.
2. **Your resume**: choose a PDF or Word (.docx) file, up to 5 MB. Click **Upload resume**. Employers get your resume as you uploaded it (a Word file is turned into a PDF).
3. **What you're looking for**: choose a **Field**. Tick **Internship**, **New-grad full-time** or both. Under **Where you would work**, type a city and state and click **Add place**. Add no places to search anywhere in the U.S. **Open to remote** starts ticked; untick it if you do not want remote jobs. Click **Save what you're looking for**.
4. **Find jobs**: click **Find jobs** and wait.

### 2. Do practice runs

Click **Autopilot** on the left. Under **Practice runs**, click **Run practice applications**. Chrome opens by itself and fills in real application forms. Nothing is sent. Leave that Chrome window alone while it works.

You need 10 practice runs before you can turn on sending. A run counts when it reached a filled form you can look over; a sign-in page, a CAPTCHA or a closed posting does not. At least one of the 10 must be filled completely. Practice counts at most one job per company, and at most four from each of the three application systems.

If you end up with fewer than 10, go to **Setup**, add more places, click **Save what you're looking for**, then click **Look again**. Then go back and practice again.

### 3. Check its work

Under **Check its work**, click **See the filled form**. It shows a picture of the filled form. Read every answer on every one.

### 4. Answer the questions it could not

Look at **Questions holding up applications**. Type or choose an answer and click **Save**. You answer once, and later forms that ask the same thing are filled in for you. Answer truthfully, because these go to employers. You cannot save while a run is going.

Some things are never saved as answers, such as essays and legal statements. Those applications show up under **Needs you**. Click **Open the posting** and finish them yourself.

### 5. Turn on sending

Under **Turn on auto-send**, pick one:

- **Fill them and let me press Send** (start with this one). The tool fills each form and leaves it open in Chrome. You read it and click the form's own Submit button.
- **Send applications for me**. The tool clicks Submit itself. If a form needs something it cannot answer from what you gave it, it does not send that form.

Tick **I looked at my practice runs and every answer is true about me**, then click **Turn on auto-send**. To switch from one choice to the other later, click **Turn off** first.

Turning it on does not send anything yet. Applications go out only during a run. To start a run now, open a second terminal window, type this and press Enter:

```bash
jobhunt autoapply run
```

Or set up the daily run below.

If you chose to press Send yourself, stay at your computer. It fills up to 10 forms, one per tab, then waits for you to submit them. Then it fills the next batch.

If you do nothing for an hour, it closes those tabs and moves on to the next batch, until it reaches your daily limit or runs out of jobs. It will not open a closed form again, so you would have to apply to that job by hand.

### 6. Optional: run it every day

Under **Run every day**, tick the **Run every day** box, choose a **Time** and click **Save schedule**. Your computer must be on, awake and logged in at that time. Chrome opens by itself. If sending is turned off, nothing is sent. If you chose to press Send yourself, pick a time when you will be at your computer.

The daily run does not search for new jobs. Every few days, go to **Setup** and click **Look again**.

## What it will and will not do

### It will not

- Send anything before you have done 10 practice runs and turned sending on.
- Apply anywhere except forms on Greenhouse, Lever and Ashby. It does not apply through LinkedIn or Indeed.
- Create an account or type a password. A form behind a sign-in is left for you.
- Solve or get around a CAPTCHA, an "are you human" check or an emailed code. Those are yours to do.
- Make up an answer to a required question. The application waits for you under **Needs you**.
- Send AI-written text by itself. With **Send applications for me**, the resume it uploads is always your own file.
- Apply to the same posting twice.
- With **Send applications for me**, answer a question about citizenship or export control, or one that says what its own "Yes" or "No" means. Those wait for you.

### What it fills in that you might not expect

- Gender, race, veteran and disability questions: if one is required, it picks the "decline to answer" choice. If it is optional, it leaves it blank. If there is no way to decline, the application waits for you.
- Required "I agree" boxes, such as a privacy notice, a promise that your answers are true, or sometimes an arbitration agreement. With **Fill them and let me press Send**, it ticks the box and you read it before you submit. With **Send applications for me**, that form is not sent.

### Limits

You can change the first two under **Limits**, then click **Save limits**.

- **Applications per day**: 25 unless you change it. You can set 1 to 100.
- **Applications per company each month**: 3 unless you lower it. This counts the last 30 days.
- A form it fills and hands to you counts toward both, even if you never submit it.
- A run stops early if 5 errors happen in a row, or 15 forms in a row cannot be finished.

### What to expect

In a live test on 15 real forms, it could send about 1 in 7 entirely on its own once the common questions were answered. The rest waited for the student. Expect to finish many applications yourself.

You are responsible for everything sent in your name.

## Your files, updating, stopping, uninstalling

### Where your files are

Everything is in a folder called `JobAutopilot` inside your home folder (on Windows, `C:\Users\yourname\JobAutopilot`). It holds your resume, your answers, the job list and pictures of filled forms.

These files stay on your computer. What goes out:

- The applications you or the tool submit, and what is typed into forms.
- Requests to job boards. They include your email address, so a site can contact you about them.
- If you use the AI add-on, your resume details, your facts file and job questions go to the AI you chose.

### Update

Type `jobhunt update`. On Windows it does not update by itself. It prints a line: close the app, then paste that line into PowerShell.

### Stop it

- To stop sending: on the **Autopilot** page, under **Turn on auto-send**, click **Turn off**. Or type `jobhunt autoapply disarm`. A run that is already going stops after the application it is working on.
- To stop the daily run: untick **Run every day** and click **Save schedule**. Or type `jobhunt schedule off`.
- To close the app: click the terminal window, hold Control and press C. This does not turn off the daily run.

### Uninstall

Do these in order. The first line turns off the daily run. If you skip it, your computer keeps trying to run a program that is gone.

```bash
jobhunt schedule off
```

```bash
uv tool uninstall job-hunt
```

Then delete the `JobAutopilot` folder if you want your information gone too.

## If something goes wrong

Type `jobhunt doctor`. It checks your setup and says what is missing.

| Problem | What to do |
| --- | --- |
| The install says `Install stopped:` | Read the rest of that line. Check your internet connection and paste the install line again. |
| A new window says `jobhunt` is not found (or "not recognized") | Close every terminal window and open a new one. If it still happens, paste the install line again. It opens the app when it finishes. |
| `Google Chrome was not found` | Install Chrome from [google.com/chrome](https://www.google.com/chrome/), then try again. |
| An error says the address or port is already in use | The app is probably already running in another window: open <http://127.0.0.1:8787>. Or type `jobhunt ui --port 8788`. |
| Your Word resume is not accepted | Save it as a PDF and upload the PDF. |
| It says something is already running | Wait for it to finish. |
| Practice stops short of 10 | Add more places on **Setup**, click **Save what you're looking for**, then **Look again**. |

## Optional: AI add-on

Skip this if you like. Everything above works without AI.

With AI, the tool can draft answers to written questions and cover letters. It does this only with **Fill them and let me press Send**, so you can read and fix each draft before you submit it. If Claude Code is already installed on your computer, the tool will try to use it unless you set `backend = "none"`.

1. Open `data/search-preferences.local.toml` in your `JobAutopilot` folder with a text editor. Add these two lines at the very end, with the tool you have:

   ```toml
   [ai]
   backend = "claude"
   ```

   | `backend` | What you need |
   | --- | --- |
   | `"claude"` | Claude Code, signed in to a Claude subscription |
   | `"codex"` | The Codex CLI, signed in with ChatGPT |
   | `"copilot"` | The GitHub Copilot CLI (not yet tried on a real install) |
   | `"openai_compatible"` | Any OpenAI-style service, including Ollama on your own computer. Also add `base_url = "..."` and `model = "..."`. If it needs a key, put `JOBHUNT_AI_KEY=yourkey` in `data/ai.local.env`. |
   | `"none"` | No AI |

2. Check that it works:

   ```bash
   jobhunt ai check
   ```

3. Let it read your resume. Drafts need this step.

   ```bash
   jobhunt resume structure
   ```

Drafts use only your resume and `data/facts.local.md`. Add true facts about yourself to that file to give them more to work with.

## For developers

A local-first job-search engine that harvests postings from public ATS APIs, scores them against your profile, and fills Greenhouse, Lever and Ashby applications under hard caps.

![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-3776AB?logo=python&logoColor=white)
[![tests](https://github.com/ed-da-goat/job-autopilot/actions/workflows/test.yml/badge.svg)](https://github.com/ed-da-goat/job-autopilot/actions/workflows/test.yml)
![Local-first](https://img.shields.io/badge/local--first-your%20data%20stays%20on%20disk-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-lightgrey)

![Demo: the Today queue, a posting's evidence and workspace, the pipeline board and analytics](docs/demo.gif)

### Numbers from the author's own run

As of 2026-11-06, one real search produced:

| Postings harvested | Postings scored | Sources |
| ---: | ---: | ---: |
| 579,162 | 146,138 | 22 |

### How it works

```mermaid
flowchart LR
    S["Sources<br/>22 public job sources"] --> H["Harvest<br/>1 req/s per host, honest User-Agent"]
    H --> D["Dedupe"]
    D --> R["Score<br/>deterministic rubric (jobhunt/rubric.json), no LLM"]
    R --> E["Eligibility gate<br/>data/search-preferences.local.toml"]
    E --> F{"Funnel"}
    F --> A["Auto-apply lane<br/>Greenhouse, Lever, Ashby"]
    F --> B["Assisted lane<br/>every other ATS"]
    A --> A1["Fill from your answers"] --> A2["Gate checks"] --> A3["handoff: you click Submit<br/>click: it clicks Submit once"]
    B --> B1["Pre-fill in a visible browser"] --> B2["You review and submit"]
```

**Auto-apply lane.** Greenhouse, Lever and Ashby only. It uploads your resume PDF (with `submit = "handoff"`, an AI-tailored one if you turn that on; auto-send always uploads your own resume file, byte for byte), fills the form from your stored answers, and runs a submit gate that blocks on sign-in walls, CAPTCHAs, human checks and required fields it cannot answer. Until armed it is dry: it fills and gates but sends nothing. Once armed it follows `submit` in `[autoapply]`:

- `"handoff"` (default): leaves each filled form open in a visible browser tab. You click Submit.
- `"click"`: clicks Submit once and never retries. It also refuses any form holding a value that does not trace to something you gave (`jobhunt/apply_assist/provenance.py`). It always uploads your own resume file, never an AI-tailored one.

**Assisted lane.** Every other ATS. `jobhunt apply` and `jobhunt apply-queue` pre-fill the hosted form in a visible browser, and you review and submit.

### Screenshots

| Pipeline | Posting detail | Analytics |
| :---: | :---: | :---: |
| ![Pipeline](docs/screenshots/pipeline.png) | ![Posting](docs/screenshots/posting.png) | ![Analytics](docs/screenshots/analytics.png) |

### Try the demo from a checkout

```bash
git clone https://github.com/ed-da-goat/job-autopilot.git && cd job-autopilot
uv sync
make demo
```

Then open <http://127.0.0.1:8787>. The demo runs on a synthetic database (`data/demo.db`) with a **DEMO DATA** badge. It needs no profile, no API keys, no network and no LLM, and it never touches your real database.

Prerequisites for a checkout:

- [uv](https://docs.astral.sh/uv/) (Python 3.12+ is installed for you)
- Node and npm: `make demo` builds the web UI on first run
- For real applications: Google Chrome
- Only for AI resume tailoring: an AI tool. The PDF is made with LibreOffice or Microsoft Word if you have one, otherwise with Chrome.

`jobhunt doctor` checks the setup.

### Installed program

An installed `jobhunt` keeps its files in `$JOBHUNT_HOME` if set, otherwise `~/JobAutopilot`. The templates ship inside the package. `jobhunt ui` opens the web UI and `jobhunt demo` serves synthetic data; neither needs `make`. In a git checkout, the checkout is the home folder.

To build and install a wheel yourself: `make ui-build`, then `uv build --wheel`, then `uv tool install <wheel>`. The install scripts take `JOBAUTOPILOT_WHEEL` (a file path or URL to install instead of the latest release) and `JOBAUTOPILOT_NO_START=1`.

### Set up a checkout from the terminal

1. **Run the setup wizard.**

   ```bash
   uv run python -m jobhunt init     # copies the templates, asks 9 questions, runs the doctor
   uv run python -m jobhunt doctor   # re-check any time
   ```

   `init` copies every template to its gitignored local name and writes your answers into them. It never overwrites an existing file without `--force`; `--non-interactive` takes every answer as a flag.

   Everything below lives in `data/search-preferences.local.toml`. The fields that matter: `candidate_name` and `contact_email` (output file names and the HTTP User-Agent), `target_roles`, `allowed_countries` and `allow_us_remote`, `max_eligible_years` and `review_years_max`, `blocked_title_terms` and `review_title_terms` (titles dropped or sent to a review queue), and the `[[city_tiers]]` location ranking.

   Not in software? Set two top-level keys: `field` (`jobhunt fields` lists them) and `seeking` (`["internship"]`, `["new_grad"]` or both). A field swaps in that major's job titles, skill words, job-feed queries, a field-neutral scoring rubric (`jobhunt/rubric.general.json`) and a starter company list (`data/seed_companies.general.md`). With `seeking = ["internship"]` only internship and co-op titles pass; unset, internships are dropped.

   The `[lane]` table decides which postings auto-apply works on. The default preset, `target_roles`, takes titles matching your `target_roles` (or `include_title_terms`), drops `exclude_title_terms`, keeps configured cities and US-remote roles, and can require JD keywords (`require_jd_terms`) or a `min_score`. `preset = "finance_ai"` switches to the author's original finance x AI routing.

   The `[standing_answers]` table holds answers auto-apply may give for you: earliest start, salary, travel, current employer, school and similar. An unset answer is not guessed. Every value must be true of you.

   `[autoapply]` sets `submit`, `daily_cap` (default 25) and `per_company_30d` (default 3). The config file caps both numbers at 100; the web page limits the per-company number to 3.

2. **Replace the example persona with you.**

   - `PROFILE.md`: your positioning and work history.
   - `data/facts.local.md`: the only facts, besides the master resume, that drafted essay answers may use.
   - `data/answers.local.md`: your standard form answers. After editing, reload them with `uv run python -m jobhunt apply-profile import --overwrite`.
   - `data/resume.local.docx`: your resume, in the same layout as `examples/resume.example.docx`. Set `JOBHUNT_RESUME_TEMPLATE` to point somewhere else.
   - `data/apply_packs/finai/master.rm.json`: the structured master resume used for tailoring and drafts; start from `examples/master.example.rm.json`, or run `jobhunt resume structure`.
   - Optional: copy `data/rubric.local.example.json` to `data/rubric.local.json` to re-weight scoring.

3. **Build your database and run the pipeline.**

   ```bash
   make seed       # import companies
   make harvest    # sweep the sources (polite: 1 request/s per host)
   make score      # score active postings
   make counts     # row counts per source
   make ui         # the web UI at http://127.0.0.1:8787
   ```

   Grow the company list with `jobhunt seed-expand` and `jobhunt discover`.

4. **Run the daily routine.** `make daily` does the full sweep: harvest, rescore, suggest, digest, notify. `make daily-dry` skips the harvest. `make report` prints funnel counts and next actions due, and `jobhunt digest --print` shows today's digest.

5. **Apply by hand with pre-filled forms.** `make apply-queue` pre-fills the top of the queue in one visible browser, one tab per posting.

### Auto-apply from the terminal

1. **Dry runs first.** `jobhunt autoapply run` is dry until armed: it fills, gates and screenshots, and records the result. Arming is refused until 10 dry runs count: each reached a filled form you can review, at most 4 per ATS and 1 per company, and at least one filled completely. Live mode is honored only while those records are there.
2. **Review them.** Read the daily digest under `data/autoapply/` and check `jobhunt autoapply status`. Anything the gate blocked is listed with the reason.
3. **Arm.** Set `submit = "click"` under `[autoapply]` first if you want it to click Submit.

   ```bash
   uv run python -m jobhunt autoapply arm --approved "reviewed 10 dry runs, go"
   ```

   The `--approved` text is stored with the arm time. `jobhunt autoapply disarm` returns to dry mode. In click mode, a file at `data/autoapply/KILL` also stops a run before its next posting.
4. **Schedule it.** `jobhunt schedule on --time 19:00` runs `autoapply run` daily (launchd, Windows Task Scheduler or cron). `jobhunt schedule status` and `jobhunt schedule off` do what they say. It does not harvest. On macOS, `scripts/install-launchd.sh` also has `daily` and `watch` jobs; it writes the plists and prints the `launchctl` commands without running them.

### Guardrails

- Public endpoints only: ATS APIs, RSS feeds, and listing pages that allow crawling in `robots.txt`. Nothing is scraped behind a login. The submit gate blocks any page showing a password field or a "create an account" wall.
- It never creates accounts and never enters passwords.
- It never solves or evades CAPTCHAs. A CAPTCHA, reCAPTCHA frame or emailed verification code is a human check.
- Auto-apply runs only on Greenhouse, Lever and Ashby. It does not drive LinkedIn or Indeed; job-alert emails are parsed only if you set up the optional Gmail ingester.
- A required demographic question gets its decline option, an optional one is left blank, and one with no decline option is left to you.
- Required legal acknowledgment boxes are ticked by the auto-apply lane. In click mode a form with one ticked this way is not submitted.
- Hard caps per day and per company. A form counts when it is filled and handed off, or clicked. Blocked postings are not retried for 7 days. 5 failures or 15 blocks in a row stops a run.
- Personal data stays on disk in gitignored files: `PROFILE.md`, `data/*.local.*`, `data/autoapply/`, `data/apply_packs/`, `data/*.db`, and your resume.

### LLM use

Harvest, scoring, dedupe, the funnel, the UI and auto-apply with your own PDF need no LLM. Auto-apply's optional tailoring and drafting, and `jobhunt resume structure`, go through `jobhunt/connectors/ai.py`, with the backend set in `[ai]` (see [Optional: AI add-on](#optional-ai-add-on)). A priced endpoint also needs `SPEND_OK=1`.

Some older drafting commands, such as `jobhunt resume tailor`, go through `jobhunt/connectors/openrouter.py`:

- `JOBHUNT_LLM_BACKEND=claude_cli` runs the `claude` CLI on your own subscription.
- Otherwise OpenRouter, which is metered and needs `SPEND_OK=1` plus `OPENROUTER_API_KEY`, with a daily cap of $1.00 and a per-run cap of $0.25 (`jobhunt/spend.py`).
- `make ui-local` points the same client at a local Ollama at `http://localhost:11434/v1`.

### Project layout

```text
jobhunt/              CLI (cli.py), harvest, scoring, funnel, eligibility
  sources/            22 source adapters (greenhouse, lever, ashby, workday, ...)
  connectors/         ai (backend switch), claude_cli, openrouter
  apply_assist/       form detection, field solver, fill, submit gate and guard
  autoapply.py        the Greenhouse/Lever/Ashby lane
  schedule.py         the daily run on macOS, Windows and Linux
  rubric.json         scoring weights
  web/                FastAPI app and React frontend (web/frontend)
data/                 templates and seed list; your local files are gitignored
launchd/, scripts/    macOS schedule templates and installer
tests/                pytest suite
install.sh, install.ps1  the one-line installers
daily.py, watch.py    scheduled entry points for a checkout
```

### Testing

```bash
make test       # Python tests, network-free (CI runs them on every push)
make ui-test    # frontend tests (vitest)
```

### Known limits

- The shipped scoring rubric and the seed company list (`data/seed_companies.md`) come from the author's fintech and applied-AI search, so with no `field` set a pure software search scores lower out of the box. Scores only rank the queue.
- The apply lanes drive Google Chrome through Playwright, so Chrome must be installed.
- Handoff mode needs you at the machine: the forms wait in browser tabs for your click.
- The scheduled run does not search for new postings.

### Responsible use

Apply to roles you would actually take. The caps exist to protect you and the employers on the other end. You are responsible for every answer submitted in your name, so keep `[standing_answers]` and `facts.local.md` true.

### License

[MIT](LICENSE)
