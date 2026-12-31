PROVIDER_CONFIG = {
    "Google Gemini (AI Studio)": {
        "models": [
            "gemini-3.5-flash-lite",
            "gemini-2.5-flash",
            "gemini-2.5-pro",
        ],
        "url": "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
    },
    "OpenAI (ChatGPT)": {
        "models": ["gpt-4o-mini", "gpt-4.1-mini", "gpt-4o", "o3-mini"],
        "url": "https://api.openai.com/v1/chat/completions",
    },
    "Groq (Free & Fast)": {
        "models": ["llama-3.3-70b-versatile", "llama-3.1-8b-instant"],
        "url": "https://api.groq.com/openai/v1/chat/completions",
    },
    "OpenRouter (All-in-One)": {
        "models": [
            "google/gemini-2.5-flash",
            "openai/gpt-4o-mini",
            "anthropic/claude-3.5-sonnet",
            "anthropic/claude-3.7-sonnet",
            "deepseek/deepseek-chat",
            "deepseek/deepseek-r1",
        ],
        "url": "https://openrouter.ai/api/v1/chat/completions",
    },
}
