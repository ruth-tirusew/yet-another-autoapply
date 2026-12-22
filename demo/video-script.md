# Demo video script: Job Crawler (for AY Automate, AI Engineer)

Target: about 4 minutes, voice narration over the screen recording (AY Automate skips silent videos).
Their bar: "An AI agent running in a real app wins." So the live match run is the centerpiece. Spend the time there.

**Record**

    DEMO_EMAIL=... DEMO_PASSWORD=... ./demo/run.sh      # -> demo/out/job_crawler_demo.webm
    SPEED=0.3 ./demo/run.sh                             # fast dry run first

Record the voice as a separate take, then lay it over the video. The script prints a `[ 42s] chapter` line per
section so you can line up the words. Upload to Loom or YouTube (unlisted) and paste the link in the form.

Before recording: pick a *scored* job that has not been applied to (set `JOB_ID`), make sure `ollama serve` is up,
and blur or avoid the Settings tab fields that show keys or the IMAP password.

---

## 0:00 What it is and why (chapters: login, 1)

**Say:** "I'm Ruth. This is Job Crawler, an agent system I built because applying to remote jobs is a pipeline
problem: find, filter, judge, tailor, apply. I got tired of doing it by hand, so I automated it end to end, with a human
approving the last step."

**Screen:** dashboard funnel. Point at the counts: new, scored, applied.

"It's running on my real data right now: thousands of postings crawled and judged, and ten applications actually
submitted through it." (Check the dashboard counts before recording and say the real ones.)

## 0:35 Ingest (chapter 2)

**Say:** "Postings come from twenty-plus sources: Greenhouse, Ashby, Lever, Workable, SmartRecruiters, RSS and JSON
APIs. Each source is an adapter behind one registry. Crawl once into a shared catalog, deduplicated by URL hash, then
each user gets their own queue. So the expensive crawl is shared and the matching is per person."

**Screen:** Sources page.

## 1:00 Pipeline (chapter 3)

**Say:** "The pipeline is staged: crawl, enrich with full descriptions, embed, sync, recheck eligibility, vector
prefilter, then LLM match. The cheap stages run first so the expensive model only sees jobs that can win. Location is
parsed properly, so 'Remote, US only' is dropped before it costs anything."

**Screen:** Pipeline page, stage list and log panel.

## 1:35 The agent, live (chapters 4 to 6) — the centerpiece

**Say:** "Here's a scored job. A naive version asks an LLM for a score from zero to a hundred, which is vibes. Mine
doesn't. Stage one extracts the posting's requirements. Stage two retrieves evidence from my resume for each requirement.
Stage three judges each requirement separately and has to cite the resume text. Then the score is computed
deterministically from those verdicts. The model never gets to invent the number."

**Screen:** job detail, scroll the requirement list: verdict, evidence, gaps, strengths.

**Say:** "Now I'll run it live. This is a local Qwen3 8B model on Ollama, so no data leaves my machine."

**Screen:** click Re-run match. Let it run; talk through the wait: "Every verdict is checked, if a citation doesn't
exist in my resume the verdict is rejected." When it lands, point at the updated score and the changed evidence.

## 2:50 Materials (chapter 7)

**Say:** "For strong matches it generates a tailored CV and a cover letter from the same evidence, rendered to
PDF through templates. It only reorders and rephrases what's true in my profile."

## 3:15 Apply, with guard rails (chapters 8 and 9)

**Say:** "Apply is a Playwright adapter for Greenhouse and Lever. It fills the form, uploads the CV, answers custom
screening questions, and handles the email one-time-code step by reading my inbox over IMAP. But it's gated: a job has
to be approved by me first, failures are retried from the tracker, and every state change is logged as an event.
Auto-apply is off by default."

**Screen:** Applications tracker, then Settings > auto-apply (blur secrets).

## 3:45 Close

**Say:** "Stack: Python, FastAPI and HTMX, SQLite, Playwright, Ollama with Groq and Gemini as options, encrypted per-user
keys, Docker compose to run it. What I'd bring to AY Automate is the same pattern for a client: a real workflow, an agent
that's grounded and checkable, and a human in the loop where it matters. Thanks for watching."
