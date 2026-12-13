
import os
from dotenv import load_dotenv
from openai import OpenAI

# Step 1: Load the API key from the .env file
load_dotenv()

api_key = os.getenv("OPENROUTER_API_KEY")

if not api_key:
    raise SystemExit("Error: API key not found in the .env file.")

# Step 2: Connect to OpenRouter
client = OpenAI(
    base_url="https://openrouter.ai/api/v1",
    api_key=api_key,
    timeout=60.0
)

print("Connecting to DeepSeek...")

# Step 3: Send our first request to the AI model
response = client.chat.completions.create(
    model="deepseek/deepseek-v4.1-flash-1017",
    messages=[
        {
            "role": "user",
            "content": (
                "Hello DeepSeek! I am developing my first "
                "multi-agent AI system for a university project "
                "at the University of St. Gallen. "
                "Please introduce yourself briefly in English."
            )
        }
    ],
    max_tokens=1024
)

# Step 4: Display the model's response
print("\nDeepSeek Response:")
print(response.choices[0].message.content)
print("Finish reason:", response.choices[0].finish_reason)
