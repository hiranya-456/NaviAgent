import asyncio, base64, json, os, re
from urllib.parse import urlparse
from dotenv import load_dotenv
from google import genai
from google.genai import types
from playwright.async_api import async_playwright

load_dotenv()
client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))
MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash")
MODELS = [m.strip() for m in os.getenv("GEMINI_MODELS", MODEL).split(",")]

# Words that make us ask the human before clicking
SENSITIVE = re.compile(r"submit|pay|buy|purchase|order|confirm|delete|checkout|book", re.I)

# Site names the user may type in a prompt -> where the agent should start
KNOWN_SITES = {
    "amazon": "https://www.amazon.in",
    "flipkart": "https://www.flipkart.com",
    "myntra": "https://www.myntra.com",
    "ajio": "https://www.ajio.com",
    "nykaa": "https://www.nykaa.com",
    "makemytrip": "https://www.makemytrip.com",
    "goibibo": "https://www.goibibo.com",
    "cleartrip": "https://www.cleartrip.com",
    "google flights": "https://www.google.com/travel/flights",
}
DEFAULT_START = "https://duckduckgo.com"


def pick_start_url(task):
    """Look in the prompt for a link, a domain (amazon.in) or a known site name."""
    m = re.search(r"https?://[^\s\"']+", task)
    if m:
        return m.group(0)
    low = task.lower()
    best = None  # (position in text, url)
    for name, url in KNOWN_SITES.items():
        i = low.find(name)
        if i != -1 and (best is None or i < best[0]):
            best = (i, url)
    d = re.search(r"\b((?:[a-z0-9-]+\.)+(?:com|in|co\.in|org|net))\b", low)
    if d and (best is None or d.start() < best[0]):
        return "https://" + d.group(1)
    return best[1] if best else DEFAULT_START


SYSTEM = """You are NaviAgent, an AI that controls a web browser to complete the user's task.
Each turn you get: a screenshot, the current URL, a numbered list of interactive elements, page text,
and the list of items you have already SAVED.
Reply with exactly ONE JSON object, no extra text. Allowed actions:
{"thought": "...", "action": "goto", "url": "https://..."}
{"thought": "...", "action": "click", "id": 12}
{"thought": "...", "action": "type", "id": 5, "text": "hello", "enter": true}
{"thought": "...", "action": "scroll"}
{"thought": "...", "action": "press", "key": "Enter"}
{"thought": "...", "action": "save", "site": "amazon.in", "product": "product name", "price": "Rs 499", "link": "https://..."}
{"thought": "...", "action": "extract", "data": "information you found on the page"}
{"thought": "...", "action": "ask_human", "question": "..."}
{"thought": "...", "action": "done", "result": "final answer for the user"}
Rules:
- Use element ids only from the list. Use 'enter': true when typing into a search box.
- The browser is already open on a start page chosen from the user's request. Do not go back to a search engine
  if the right website is already open.
- When you find a product, flight or other item the user asked for, use 'save' with its site, name, price and link
  (use the href shown in the element list when you have it). Save each item once.
- If the user names several websites, visit each one, save the requested items, then use 'done'.
- In the final 'done' result, compare the saved items and clearly say which one is the best choice and why.
- Never enter passwords, card numbers or OTPs. If login or payment is needed, use 'ask_human'.
- If a page shows a captcha or 'access denied', say so with 'ask_human' or skip that site.
- Use 'done' as soon as the task is complete. Do not repeat the same failed action."""

# JavaScript that finds clickable/typeable elements and gives each a number
JS_EXTRACT = """
() => {
  document.querySelectorAll('[data-navi-id]').forEach(e => e.removeAttribute('data-navi-id'));
  const sel = 'a, button, input, textarea, select, [role="button"]';
  const out = []; let id = 0;
  for (const el of document.querySelectorAll(sel)) {
    const r = el.getBoundingClientRect();
    const s = getComputedStyle(el);
    if (r.width < 5 || r.height < 5 || s.visibility === 'hidden' || s.display === 'none') continue;
    if (r.bottom < 0 || r.top > window.innerHeight) continue;
    el.setAttribute('data-navi-id', id);
    out.push({
      id, tag: el.tagName.toLowerCase(), type: el.type || '',
      href: el.tagName === 'A' ? (el.href || '').slice(0, 120) : '',
      text: (el.innerText || el.value || el.getAttribute('aria-label') || el.placeholder || el.name || '').trim().slice(0, 60)
    });
    id++;
    if (id >= 60) break;
  }
  return out;
}
"""


async def decide(task, shot, url, elements, text, history, saved):
    el_lines = "\n".join(
        f'[{e["id"]}] <{e["tag"]}> {e["type"]} "{e["text"]}"' + (f' href={e["href"]}' if e.get("href") else "")
        for e in elements
    )
    hist = "\n".join(history[-8:]) or "none"
    saved_lines = "\n".join(
        f'{i+1}. {s["site"]} | {s["product"]} | {s["price"]} | {s["link"]}' for i, s in enumerate(saved)
    ) or "nothing saved yet"
    prompt = (f"TASK: {task}\nCURRENT URL: {url}\n\nSAVED ITEMS SO FAR:\n{saved_lines}\n\n"
              f"INTERACTIVE ELEMENTS:\n{el_lines}\n\n"
              f"PAGE TEXT (trimmed):\n{text}\n\nPREVIOUS STEPS:\n{hist}\n\nReply with ONE JSON action.")

    resp = None
    for attempt in range(6):
        model_name = MODELS[attempt % len(MODELS)]
        try:
            print(f"   trying model: {model_name}")
            resp = await asyncio.wait_for(
                client.aio.models.generate_content(
                    model=model_name,
                    contents=[types.Part.from_bytes(data=shot, mime_type="image/png"), prompt],
                    config=types.GenerateContentConfig(
                        system_instruction=SYSTEM,
                        response_mime_type="application/json",
                        temperature=0.2),
                ),
                timeout=45,
            )
            break
        except Exception as e:
            print(f"   {model_name} failed: {str(e)[:60]}")
            if attempt == 5:
                raise
            await asyncio.sleep(2)

    data = json.loads(resp.text)
    return data[0] if isinstance(data, list) else data


async def act(page, a):
    t = a.get("action")
    if t == "goto":
        await page.goto(a["url"], wait_until="domcontentloaded")
    elif t == "click":
        await page.locator(f'[data-navi-id="{a["id"]}"]').first.click(timeout=5000)
    elif t == "type":
        loc = page.locator(f'[data-navi-id="{a["id"]}"]').first
        await loc.fill(a["text"], timeout=5000)
        if a.get("enter"):
            await loc.press("Enter")
    elif t == "scroll":
        await page.mouse.wheel(0, 700)
    elif t == "press":
        await page.keyboard.press(a["key"])
    try:
        await page.wait_for_load_state("domcontentloaded", timeout=5000)
    except Exception:
        pass
    await page.wait_for_timeout(1500)


async def run_agent(task, emit, confirm, stop, max_steps=30):
    """emit(event) sends updates to the UI. confirm(question) asks the human. stop is an asyncio.Event."""
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        page = await browser.new_page(viewport={"width": 1280, "height": 800})

        # STEP 1: start on the site named in the prompt (or DuckDuckGo if none)
        start_url = pick_start_url(task)
        try:
            await page.goto(start_url, wait_until="domcontentloaded", timeout=30000)
            await emit({"type": "log", "step": 0, "level": "info", "message": f"goto: Opened start page {start_url}"})
        except Exception as e:
            await emit({"type": "log", "step": 0, "level": "error", "message": f"Could not open {start_url}: {str(e)[:80]}"})
            try:
                await page.goto(DEFAULT_START, wait_until="domcontentloaded", timeout=30000)
            except Exception:
                pass

        history, errors = [], 0
        saved = []  # STEP 2: items the agent has found (site, product, price, link)
        try:
            for step in range(1, max_steps + 1):
                if stop.is_set():
                    await emit({"type": "stopped"}); return

                # 1. PERCEIVE
                elements = await page.evaluate(JS_EXTRACT)
                text = (await page.inner_text("body"))[:2500]
                shot = await page.screenshot()
                await emit({"type": "screenshot", "step": step,
                            "image": base64.b64encode(shot).decode()})

                # 2. DECIDE
                try:
                    a = await decide(task, shot, page.url, elements, text, history, saved)
                except Exception as e:
                    errors += 1
                    await emit({"type": "log", "step": step, "level": "error", "message": f"LLM error: {e}"})
                    if errors >= 3:
                        await emit({"type": "error", "message": "Too many errors. Stopping."}); return
                    continue

                await emit({"type": "log", "step": step, "level": "info",
                            "message": f'{a.get("action")}: {a.get("thought", "")}'})

                # Finished?
                if a.get("action") == "done":
                    result = a.get("result", "")
                    if saved and not result:
                        result = "Saved items:\n" + "\n".join(
                            f'{s["site"]} | {s["product"]} | {s["price"]} | {s["link"]}' for s in saved)
                    await emit({"type": "done", "result": result}); return

                # STEP 2: save an item
                if a.get("action") == "save":
                    site = a.get("site") or urlparse(page.url).netloc.replace("www.", "")
                    item = {
                        "site": str(site),
                        "product": str(a.get("product", "unknown")),
                        "price": str(a.get("price", "unknown")),
                        "link": str(a.get("link") or page.url),
                    }
                    saved.append(item)
                    history.append(f'Step {step}: saved -> {item["site"]} | {item["product"]} | {item["price"]}')
                    await emit({"type": "log", "step": step, "level": "data",
                                "message": f'{item["site"]} | {item["product"]} | {item["price"]} | {item["link"]}'})
                    errors = 0
                    continue

                if a.get("action") == "extract":
                    history.append(f'Step {step}: extracted -> {a.get("data")}')
                    await emit({"type": "log", "step": step, "level": "data", "message": str(a.get("data"))})
                    continue

                if a.get("action") == "ask_human":
                    ok = await confirm(a.get("question", "Continue?"))
                    history.append(f"Step {step}: asked human, answer={'yes' if ok else 'no'}")
                    continue

                # Human-in-the-loop for sensitive clicks
                if a.get("action") == "click":
                    el = next((e for e in elements if e["id"] == a.get("id")), None)
                    if el and SENSITIVE.search(el["text"]):
                        ok = await confirm(f'The agent wants to click "{el["text"]}". Allow?')
                        if not ok:
                            history.append(f"Step {step}: human DENIED click on {el['text']}")
                            continue

                # 3. ACT (with error recovery)
                try:
                    await act(page, a)
                    errors = 0
                    history.append(f"Step {step}: {a.get('action')} OK ({a.get('thought', '')})")
                except Exception as e:
                    errors += 1
                    history.append(f"Step {step}: {a.get('action')} FAILED: {str(e)[:100]}")
                    await emit({"type": "log", "step": step, "level": "error", "message": f"Action failed: {str(e)[:100]}"})
                    if errors >= 3:
                        await emit({"type": "error", "message": "3 failures in a row. Stopping."}); return

            await emit({"type": "error", "message": "Reached the step limit."})
        finally:
            await browser.close()


# ---- Command-line test ----
if __name__ == "__main__":
    async def emit(ev):
        if ev["type"] != "screenshot":
            print(ev)
    async def confirm(q):
        return input(q + " (y/n): ").lower() == "y"
    task = input("Task: ")
    asyncio.run(run_agent(task, emit, confirm, asyncio.Event()))