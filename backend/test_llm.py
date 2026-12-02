import os, time
from dotenv import load_dotenv
from google import genai

load_dotenv()
model = os.getenv("GEMINI_MODEL")
print("Using model:", model)
client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))
t = time.time()
r = client.models.generate_content(model=model, contents="Say hello in 3 words")
print(r.text)
print("Took", round(time.time() - t, 1), "seconds")