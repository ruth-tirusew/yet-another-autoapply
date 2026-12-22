"""Records a silent screen capture of Job Crawler's web app for the AY Automate application.

Add your voiceover afterwards (see video-script.md). The recording drives the real UI against the real
local database and a real local LLM (Ollama). It never clicks Apply, so nothing is submitted anywhere.

Env:
  DEMO_EMAIL, DEMO_PASSWORD  login for the web app (required)
  BASE_URL                   default http://127.0.0.1:8088
  JOB_ID                     a scored job to run the live match on (default: first scored job in the list)
  SKIP_MATCH                 set to 1 to not click Re-run match (dry runs; the match rewrites that job's score)
  SPEED                      pause multiplier, default 1 (use 0.3 for a dry run)
"""
import os
import sys
import time
from pathlib import Path

from playwright.sync_api import TimeoutError as PWTimeout
from playwright.sync_api import sync_playwright

BASE = os.environ.get("BASE_URL", "http://127.0.0.1:8088").rstrip("/")
SPEED = float(os.environ.get("SPEED", "1"))
SIZE = {"width": 1600, "height": 900}
OUT = Path(__file__).parent / "out"
OUT.mkdir(exist_ok=True)

t0 = time.time()


def hold(s):
    time.sleep(s * SPEED)


def chapter(name):
    print(f"[{time.time() - t0:5.0f}s] {name}", flush=True)


def glide(page, locator, steps=30):
    try:
        locator.first.scroll_into_view_if_needed(timeout=3000)
        box = locator.first.bounding_box()
        if box:
            page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, steps=steps)
    except PWTimeout:
        print("  ! could not find element to point at", flush=True)


def slow_scroll(page, px, seconds):
    steps = max(1, int(seconds * 10 * SPEED))
    for _ in range(steps):
        page.mouse.wheel(0, px / steps)
        time.sleep(0.1)


CURSOR_JS = """
addEventListener('DOMContentLoaded', () => {
  const d = document.createElement('div');
  d.style.cssText = 'position:fixed;z-index:2147483647;width:22px;height:22px;margin:-11px 0 0 -11px;border-radius:50%;background:rgba(250,204,21,.8);border:2px solid #92400e;pointer-events:none;left:-50px;top:-50px';
  document.documentElement.appendChild(d);
  addEventListener('mousemove', e => { d.style.left = e.clientX + 'px'; d.style.top = e.clientY + 'px'; }, true);
});
"""


def launch(p):
    try:
        return p.chromium.launch()
    except Exception:
        # Fall back to any Chromium already installed by Playwright (build numbers can differ from the venv's).
        base = Path.home() / ".cache" / "ms-playwright"
        for d in sorted(base.glob("chromium-*"), reverse=True):
            exe = d / "chrome-linux64" / "chrome"
            if exe.exists():
                return p.chromium.launch(executable_path=str(exe))
        raise


def main():
    email, pw = os.environ.get("DEMO_EMAIL"), os.environ.get("DEMO_PASSWORD")
    if not (email and pw):
        sys.exit("Set DEMO_EMAIL and DEMO_PASSWORD.")

    with sync_playwright() as p:
        browser = launch(p)
        ctx = browser.new_context(viewport=SIZE, record_video_dir=str(OUT / "raw"), record_video_size=SIZE)
        ctx.add_init_script(CURSOR_JS)
        page = ctx.new_page()

        chapter("login")
        page.goto(f"{BASE}/login")
        page.fill("input[name=email]", email)
        page.fill("input[name=password]", pw)
        page.click("button[type=submit]")
        page.wait_for_load_state("networkidle")

        chapter("1 dashboard: the funnel")
        page.goto(f"{BASE}/")
        hold(6)
        slow_scroll(page, 500, 6)

        chapter("2 sources: crawl across ATS boards")
        page.goto(f"{BASE}/sources")
        hold(7)

        chapter("3 pipeline: stages and live logs")
        page.goto(f"{BASE}/pipeline")
        hold(8)

        chapter("4 jobs: scored queue")
        page.goto(f"{BASE}/jobs?status=scored")
        hold(5)
        job_id = os.environ.get("JOB_ID")
        if job_id:
            page.goto(f"{BASE}/job/{job_id}")
        else:
            link = page.locator("a[href^='/job/']").first
            glide(page, link)
            hold(1)
            link.click()
        page.wait_for_load_state("networkidle")

        chapter("5 job detail: requirement-by-requirement evidence")
        hold(5)
        slow_scroll(page, 700, 12)

        chapter("6 live agent: re-run match on local LLM")
        btn = page.get_by_role("button", name="Re-run match").first
        if btn.count() == 0:
            btn = page.get_by_role("button", name="Score", exact=False).first
        glide(page, btn)
        hold(1.5)
        if os.environ.get('SKIP_MATCH'):
            print('  (SKIP_MATCH set: not clicking)', flush=True)
        else:
            btn.click()
        t_match = time.time()
        try:
            if os.environ.get('SKIP_MATCH'):
                raise PWTimeout('skipped')  # local 8B model: allow a few minutes; the page redirects itself when scoring finishes
            page.wait_for_function(
                "() => document.querySelector('#job-score-status')?.textContent.includes('Scoring job with LLM')",
                timeout=15_000,
            )
            page.wait_for_function(
                "() => !document.querySelector('#job-score-status')?.textContent.includes('Scoring job with LLM')",
                timeout=900_000,
            )
        except PWTimeout:
            print("  ! match did not finish in time", flush=True)
        page.wait_for_load_state("networkidle")
        status = page.locator("#job-score-status").first
        if status.count() and "failed" in status.inner_text().lower():
            print(f"  ! scoring failed: {status.inner_text()[:200]!r}", flush=True)
        print(f"  match took {time.time() - t_match:.0f}s", flush=True)
        hold(6)
        slow_scroll(page, 600, 8)

        chapter("7 tailored CV + cover letter (generated earlier)")
        gen = page.get_by_text("Generate", exact=False).first
        glide(page, gen)
        hold(8)

        chapter("8 applications tracker (apply is human-gated)")
        page.goto(f"{BASE}/applications")
        hold(8)

        chapter("9 settings: model + auto-apply guard rails")
        page.goto(f"{BASE}/settings")
        hold(8)

        chapter("end")
        hold(2)
        video = page.video
        page.close()
        ctx.close()
        video_path = Path(video.path())
        browser.close()
        final = OUT / "job_crawler_demo.webm"
        video_path.replace(final)
        print(f"Saved {final}")


if __name__ == "__main__":
    main()
