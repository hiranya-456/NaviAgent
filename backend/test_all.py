import os, time
from dotenv import load_dotenv
from google import genai

load_dotenv()
client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))

skip = ["tts", "image", "live", "audio", "native", "transcribe", "embedding", "veo", "robotics"]
names = [m.name.replace("models/", "") for m in client.models.list()
         if "flash" in m.name and not any(s in m.name for s in skip)]

for n in names:
    try:
        t = time.time()
        client.models.generate_content(model=n, contents="Say hi")
        print("WORKS ", n, round(time.time() - t, 1), "s")
    except Exception as e:
        print("FAILED", n, str(e)[:70])