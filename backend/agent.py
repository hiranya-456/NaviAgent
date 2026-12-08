import asyncio, base64, json, os, re
import time
from datetime import date
from urllib.parse import urlparse, quote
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

# Words on a page that mean we are blocked
BLOCKED = re.compile(
    r"captcha|access denied|robot check|unusual traffic|verify you are (a )?human|enter the characters you see",
    re.I)

# Fields the agent must never type into (it has no passwords, cards or OTPs)
PRIVATE_FIELD = re.compile(r"password|card|cvv|cvc|otp|expiry|\bpin\b|upi", re.I)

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

# Flight requests
FLIGHT_WORDS = re.compile(r"\bflights?\b|\bairfare\b|\bairlines?\b|\bair ticket", re.I)

def is_flight_task(task):
    return bool(FLIGHT_WORDS.search(task))

def flights_url(task):
    # Google Flights understands a plain-English search in the q= parameter.
    # Ask for a one-way trip unless the user wants a round trip.
    q = task if re.search(r"round|return", task, re.I) else task + " one way"
    return "https://www.google.com/travel/flights?q=" + quote(q)


def host_of(url):
    return urlparse(url).netloc.lower().replace("www.", "")


def plan_sites(task):
    """Find every website named in the prompt, in the order the user wrote them.
    Returns a list of (host, url). Falls back to DuckDuckGo if none are named."""
    found = []  # (position, url)
    for m in re.finditer(r"https?://[^\s\"']+", task):
        found.append((m.start(), m.group(0)))
    for m in re.finditer(r"\b((?:[a-z0-9-]+\.)+(?:com|in|co\.in|org|net))\b", task.lower()):
        found.append((m.start(), "https://" + m.group(1)))
    hosts_so_far = " ".join(host_of(u) for _, u in found)
    low = task.lower()
    for name, url in KNOWN_SITES.items():
        i = low.find(name)
        if i != -1 and name.replace(" ", "") not in hosts_so_far:
            found.append((i, url))
    found.sort(key=lambda x: x[0])
    plan, seen = [], set()
    for _, url in found:
        h = host_of(url)
        if h and h not in seen:
            seen.add(h)
            plan.append((h, url))
    if not plan and is_flight_task(task):
        return [("google.com", flights_url(task))]
    return plan or [(host_of(DEFAULT_START), DEFAULT_START)]


def pick_start_url(task):
    return plan_sites(task)[0][1]


def parse_price(s):
    m = re.search(r"\d[\d,]*(?:\.\d+)?", str(s))
    return float(m.group().replace(",", "")) if m else None


def build_comparison(saved):
    """Sort saved items by price (lowest first). Returns (table_text, cheapest_item_or_None)."""
    priced = [(parse_price(s["price"]), s) for s in saved]
    priced = [(p, s) for p, s in priced if p is not None]
    if not priced:
        return "", None
    priced.sort(key=lambda x: x[0])
    lines = ["Comparison (lowest price first):"]
    for i, (_, s) in enumerate(priced, 1):
        lines.append(f'{i}. {s["site"]} | {s["product"]} | {s["price"]} | {s["link"]}')
    return "\n".join(lines), priced[0][1]


SYSTEM = """You are NaviAgent, an AI that controls a web browser to complete the user's task.
Each turn you get: a screenshot, the current URL, a plan of websites to visit, the items already SAVED,
a numbered list of interactive elements, and page text.
Reply with exactly ONE JSON object, no extra text. Allowed actions:
{"thought": "...", "action": "goto", "url": "https://..."}
{"thought": "...", "action": "click", "id": 12}
{"thought": "...", "action": "type", "id": 5, "text": "hello", "enter": true}
{"thought": "...", "action": "scroll"}
{"thought": "...", "action": "press", "key": "Enter"}
{"thought": "...", "action": "save", "site": "amazon.in", "product": "product name", "price": "Rs 499", "link": "https://..."}
{"thought": "...", "action": "extract", "data": "information you found on the page"}
{"thought": "...", "action": "ask_human", "question": "..."}
{"thought": "...", "action": "wait"}
{"thought": "...", "action": "handoff", "message": "what the user must finish by hand"}
{"thought": "...", "action": "done", "result": "final answer for the user"}
Rules:
- Use element ids only from the list. Use 'enter': true when typing into a search box.
- The browser is already open on the first website of the plan. Do not go back to a search engine
  if the right website is already open.
- Work through the PLAN in order. On each site: search for the product, then 'save' the number of items the
  user asked for (default 3), using the product name, price and link (use the href from the element list).
  Save each item once. Prefer normal results over ones marked 'Sponsored'.
- When a site is finished, use 'goto' with the next site's URL from the plan. Do not finish while
  sites in the plan are still NOT visited, unless they are blocked.
- Share your steps fairly between the sites. Look at STEP and the limit so you do not run out of steps.
- If PAGE WARNING says the site is blocking you (captcha, access denied), skip that site and say so
  in your final answer.
- In the final 'done' result: list what you found on each site and clearly name the best choice and why
  (price, rating, matching what the user asked). Only compare items that are similar.
- Never enter passwords, card numbers or OTPs. If login or payment is needed, use 'ask_human'.
- Use 'done' as soon as the task is complete. Do not repeat the same failed action."""

FLIGHT_RULES = """
FLIGHT TASKS (extra rules):
- TODAY is given in the prompt. Turn words like 'tomorrow' or 'next Friday' into real dates.
- Use ONE-WAY unless the user asks for a round trip. Check the trip type on the page (it must say One way)
  and fix it if it says Round trip.
- If a page only says 'Loading' or is a redirect page, use 'wait' and look again. Only use 'handoff' when
  the page shows passenger details or a payment form, or after 3 waits if it never gets there.
- If the origin, destination or date is missing from the request, use 'ask_human' to ask for it.
- Search flights, then 'save' the 3 best options. In 'product' write: airline, departure-arrival times, stops.
  In 'price' write the fare. In 'link' use the current page URL.
- Pick the best option (cheapest unless the user asked for fastest or another preference) and say why.
- Then use 'ask_human' with a clear question like: "Best option: IndiGo 06:00-08:10 nonstop, Rs 5,400.
  Continue to the booking page? I will stop before payment and you finish it yourself."
- If the answer is NO, use 'done' with the list of options.
- If the answer is YES, select that flight and continue ONLY until you reach the passenger details or payment page.
  Do not type any passenger, contact, card, UPI or OTP details. Then use 'handoff' with a short message.
- Never click Pay, Confirm booking or similar final buttons.
"""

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


async def decide(task, shot, url, elements, text, history, saved, plan_text, warning, step_info):
    el_lines = "\n".join(
        f'[{e["id"]}] <{e["tag"]}> {e["type"]} "{e["text"]}"' + (f' href={e["href"]}' if e.get("href") else "")
        for e in elements
    )
    hist = "\n".join(history[-8:]) or "none"
    saved_lines = "\n".join(
        f'{i+1}. {s["site"]} | {s["product"]} | {s["price"]} | {s["link"]}' for i, s in enumerate(saved)
    ) or "nothing saved yet"
    prompt = (f"TASK: {task}\nTODAY: {date.today().isoformat()}\n{step_info}\nCURRENT URL: {url}\n\nPLAN (websites to visit):\n{plan_text}\n\n"
              f"SAVED ITEMS SO FAR:\n{saved_lines}\n\n"
              + (f"PAGE WARNING: {warning}\n\n" if warning else "")
              + f"INTERACTIVE ELEMENTS:\n{el_lines}\n\n"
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
                        system_instruction=SYSTEM + (FLIGHT_RULES if is_flight_task(task) else ""),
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
    elif t == "wait":
        await page.wait_for_timeout(4000)
    try:
        await page.wait_for_load_state("domcontentloaded", timeout=5000)
    except Exception:
        pass
    await page.wait_for_timeout(1500)


async def perceive(page):
    """Read the page (elements, text, screenshot). Retries if the page is still navigating/redirecting."""
    last = None
    for _ in range(4):
        try:
            try:
                await page.wait_for_load_state("domcontentloaded", timeout=8000)
            except Exception:
                pass
            await page.wait_for_timeout(1200)
            elements = await page.evaluate(JS_EXTRACT)
            text = (await page.inner_text("body"))[:2500]
            shot = await page.screenshot()
            return elements, text, shot
        except Exception as e:
            last = e
            await page.wait_for_timeout(2000)
    raise last


async def run_agent(task, emit, confirm, stop, max_steps=45):
    """emit(event) sends updates to the UI. confirm(question) asks the human. stop is an asyncio.Event."""
    async with async_playwright() as p:
        # Optional: set BROWSER_CHANNEL=chrome in .env to use your installed Google Chrome
        channel = os.getenv("BROWSER_CHANNEL") or None
        browser = await p.chromium.launch(headless=False, channel=channel)
        context = await browser.new_context(viewport={"width": 1280, "height": 800})
        page = await context.new_page()
        new_pages = []  # tabs opened by the website (e.g. an airline booking page)
        context.on("page", lambda p: new_pages.append(p))

        # Plan: every website named in the prompt, in order
        plan = plan_sites(task)
        if is_flight_task(task):
            max_steps = max(max_steps, 60)
        start_url = plan[0][1]
        await emit({"type": "log", "step": 0, "level": "info",
                    "message": "plan: Sites to visit: " + ", ".join(h for h, _ in plan)})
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
        saved = []          # items found so far (site, product, price, link)
        visited = set()     # hosts the browser has been on
        nudges = 0          # how many times we sent the agent back to unvisited sites
        booking_asked = False     # flights: have we asked the human about continuing?
        booking_approved = False  # flights: did the human say yes?
        booking_nudges = 0
        try:
            for step in range(1, max_steps + 1):
                if stop.is_set():
                    await emit({"type": "stopped"}); return

                # Follow the website if it opened a new tab
                if new_pages:
                    page = new_pages[-1]
                    new_pages.clear()
                    try:
                        await page.wait_for_load_state("domcontentloaded", timeout=10000)
                    except Exception:
                        pass
                    await page.bring_to_front()
                    await emit({"type": "log", "step": step, "level": "info",
                                "message": "plan: The site opened a new tab, switched to it"})
                elif page.is_closed() and context.pages:
                    page = context.pages[-1]

                # 1. PERCEIVE
                visited.add(host_of(page.url))
                try:
                    elements, text, shot = await perceive(page)
                except Exception as e:
                    errors += 1
                    await emit({"type": "log", "step": step, "level": "error",
                                "message": f"Could not read the page: {str(e)[:80]}"})
                    if errors >= 3:
                        await emit({"type": "error", "message": "Could not read the page. Stopping."}); return
                    continue
                await emit({"type": "screenshot", "step": step,
                            "image": base64.b64encode(shot).decode()})

                def is_visited(h):
                    return any(h in v or v in h for v in visited if v)

                pending = [(h, u) for h, u in plan if not is_visited(h)]
                plan_text = "\n".join(
                    f'{i+1}. {h} ' + ("(visited)" if is_visited(h) else f"(NOT visited yet, open with goto {u})")
                    for i, (h, u) in enumerate(plan))
                warning = ""
                if BLOCKED.search(text):
                    warning = "This page looks like a captcha or 'access denied'. The site may be blocking the agent."
                step_info = f"STEP: {step} of {max_steps}"

                # 2. DECIDE
                try:
                    a = await decide(task, shot, page.url, elements, text, history, saved,
                                     plan_text, warning, step_info)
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
                    # Do not finish while planned sites are unvisited (max 2 reminders)
                    if pending and nudges < 2 and not warning:
                        nudges += 1
                        names = ", ".join(h for h, _ in pending)
                        history.append(f"Step {step}: you tried to finish but these sites are NOT visited yet: "
                                       f"{names}. Use goto to open the next one.")
                        await emit({"type": "log", "step": step, "level": "info",
                                    "message": f"plan: Not finished, still need to visit {names}"})
                        continue
                    # Flights: always ask before finishing, then push on to the booking page
                    if is_flight_task(task) and saved:
                        if not booking_asked:
                            booking_asked = True
                            best = build_comparison(saved)[1] or saved[0]
                            ok = await confirm(
                                f'Best option: {best["product"]} at {best["price"]}. '
                                "Continue to the booking page? I will stop before payment so you can finish it yourself.")
                            if ok:
                                booking_approved = True
                                history.append(
                                    f'Step {step}: the human APPROVED. Now select this flight ({best["product"]}, '
                                    f'{best["price"]}), continue ONLY until the passenger details or payment page, '
                                    "then use 'handoff'. Do not use 'done'.")
                                await emit({"type": "log", "step": step, "level": "info",
                                            "message": "plan: You approved. Moving to the booking page..."})
                                continue
                            history.append(f"Step {step}: the human said NO to booking.")
                        elif booking_approved and booking_nudges < 3:
                            booking_nudges += 1
                            history.append(
                                f"Step {step}: the human approved booking. Do NOT finish yet. Select the flight and "
                                "continue until the passenger details or payment page, then use 'handoff'.")
                            await emit({"type": "log", "step": step, "level": "info",
                                        "message": "plan: Still need to reach the booking page"})
                            continue

                    result = a.get("result", "")
                    table, cheapest = build_comparison(saved)
                    if table:
                        await emit({"type": "log", "step": step, "level": "data", "message": table})
                        if cheapest:
                            result = (result + "\n\n" if result else "") + (
                                f'Lowest price found: {cheapest["product"]} on {cheapest["site"]} '
                                f'at {cheapest["price"]}.')
                    elif saved and not result:
                        result = "Saved items:\n" + "\n".join(
                            f'{s["site"]} | {s["product"]} | {s["price"]} | {s["link"]}' for s in saved)
                    await emit({"type": "done", "result": result}); return

                # Save an item
                if a.get("action") == "save":
                    site = a.get("site") or host_of(page.url)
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
                    if is_flight_task(task) and saved:
                        booking_asked = True
                        booking_approved = ok
                    continue

                # Safety: never type into password, card, OTP or UPI fields
                if a.get("action") == "type":
                    el = next((e for e in elements if e["id"] == a.get("id")), None)
                    if el and (el["type"] == "password" or PRIVATE_FIELD.search(el["text"])):
                        history.append(f"Step {step}: BLOCKED typing into a private field ({el['text']}). "
                                       "Use 'handoff' so the human enters it.")
                        await emit({"type": "log", "step": step, "level": "error",
                                    "message": "Blocked: the agent never types passwords, cards or OTPs."})
                        continue

                # Hand the browser to the human (e.g. payment page)
                if a.get("action") == "handoff":
                    msg = a.get("message") or "Please complete the rest yourself."
                    try:
                        await page.wait_for_load_state("networkidle", timeout=8000)
                    except Exception:
                        pass
                    stuck = ""
                    try:
                        body = await page.inner_text("body")
                        if re.search(r"\bloading\b", body[:600], re.I):
                            stuck = ("\n\nNote: the page was still showing 'Loading' when I handed over. "
                                     "Try refreshing it (F5), or open the page link below in your normal browser.")
                    except Exception:
                        pass
                    await emit({"type": "done", "result": msg + stuck + "\n\nPage link: " + page.url +
                                "\n\nThe browser stays open for you to finish "
                                "(up to 15 minutes, or until you close its window)."})
                    deadline = time.time() + 900
                    while time.time() < deadline and not stop.is_set() and not page.is_closed():
                        await asyncio.sleep(1)
                    return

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

            # Out of steps: still give the user what was found
            table, cheapest = build_comparison(saved)
            if table:
                await emit({"type": "log", "step": max_steps, "level": "data", "message": table})
            await emit({"type": "error", "message": "Reached the step limit. Partial results are shown above."})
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
