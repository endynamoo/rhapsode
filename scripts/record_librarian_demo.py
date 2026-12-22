"""Record docs/demo/librarian.gif: drive the Librarian panel headless, save numbered frames.

Run Rhapsode first on a scratch library (MURMUR_HOME) holding one indexed book, with the
Librarian on and a cloud provider set up, on port 8796:
    MURMUR_HOME=<scratch> MURMUR_PORT=8796 MURMUR_FIRST_RUN=0 python -m murmur
then: python scripts/record_librarian_demo.py <frames folder>. Each question is a paid model
call (about $0.20 for the three scenes with Claude Opus 5.5). frames.json holds each frame's
hold time; the GIF is assembled from it with Pillow (640 x 640 crop of the panel, 96 colours).
"""
import json, sys, time
from pathlib import Path
from playwright.sync_api import sync_playwright

OUT = Path(sys.argv[1]); OUT.mkdir(exist_ok=True)
B = "http://127.0.0.1:8796"
frames = []

def shot(page, hold, name):
    path = OUT / f"{len(frames):03d}-{name}.png"
    page.screenshot(path=str(path))
    frames.append({"file": path.name, "hold": hold})
    print("frame", path.name, flush=True)

def ask(page, text):
    box = page.locator("#librarianInput")
    box.fill("")
    for i in range(0, len(text), 6):            # type in chunks: a few frames of typing
        box.type(text[i:i + 6], delay=0)
        if i % 24 == 0:
            shot(page, 0.12, "typing")
    shot(page, 0.6, "typed")
    page.click("#librarianAsk")
    time.sleep(0.4)
    shot(page, 1.0, "thinking")

def settle(page, selector):
    """Wait for the outcome; True if it came, False if the panel showed an error."""
    deadline = time.time() + 180
    while time.time() < deadline:
        if page.locator(selector).first.is_visible():
            time.sleep(0.6)
            return True
        state = (page.text_content("#librarianState") or "").strip()
        if state and not state.endswith("\u2026"):
            print("ERROR in panel:", state[:200], flush=True)
            return False
        time.sleep(0.5)
    raise TimeoutError(selector)


def ask_until(page, text, selector):
    for attempt in range(2):
        mark = len(frames)
        ask(page, text)
        if settle(page, selector):
            return
        del frames[mark:]            # drop the failed take's frames
    raise RuntimeError("the question failed twice")

with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page(viewport={"width": 1280, "height": 800}, device_scale_factor=1)
    page.goto(B + "/", wait_until="load")
    page.wait_for_selector(".lib-item")
    page.add_style_tag(content="#firstRun,#translateSetup,#engineSetup{display:none!important}")
    time.sleep(1)
    shot(page, 1.2, "library")
    page.click("#librarianBtn")
    page.wait_for_selector("#librarianModal:not([hidden])")
    time.sleep(0.5)
    shot(page, 1.0, "panel")

    # Scene 1: a cited answer
    ask_until(page, "What happens to the Time Traveller's machine after his first evening among the Eloi?",
              "#librarianResult:not([hidden])")
    shot(page, 4.5, "answer")
    page.locator("#librarianSources").scroll_into_view_if_needed()
    time.sleep(0.3)
    shot(page, 3.0, "sources")

    # Scene 2: a note waits for approval
    ask_until(page, "Save a note on the passage where he finds the machine gone: it was dragged into the sphinx's pedestal.",
              "#librarianApproval:not([hidden]), #librarianResult:not([hidden])")
    if page.locator("#librarianApproval").is_visible():
        page.locator("#librarianApproval").scroll_into_view_if_needed()
        shot(page, 4.0, "approval-note")
        page.click("#librarianApproval .btn-primary")
        time.sleep(0.4)
        shot(page, 0.8, "saving")
        settle(page, "#librarianResult:not([hidden])")
    shot(page, 3.0, "note-saved")

    # Scene 3: a translation, approved, then reviewed
    ask_until(page, "Translate the line where he finds the machine gone into Spanish.",
              "#librarianApproval:not([hidden]), #librarianResult:not([hidden])")
    if page.locator("#librarianApproval").is_visible():
        page.locator("#librarianApproval").scroll_into_view_if_needed()
        shot(page, 4.5, "approval-translate")
        page.click("#librarianApproval .btn-primary")
        time.sleep(0.4)
        shot(page, 0.8, "translating")
        settle(page, "#librarianResult:not([hidden])")
    shot(page, 3.0, "translated")
    review = page.locator(".librarian-review").first
    if review.count():
        review.scroll_into_view_if_needed()
        time.sleep(0.3)
        shot(page, 5.0, "review")
    page.locator("details.librarian-activity summary").click()
    page.locator("#librarianSteps").scroll_into_view_if_needed()
    time.sleep(0.3)
    shot(page, 4.0, "steps")
    browser.close()

(OUT / "frames.json").write_text(json.dumps(frames, indent=1))
print("frames:", len(frames))
