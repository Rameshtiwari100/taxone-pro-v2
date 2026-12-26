import json
import re
import urllib.request
import pandas as pd

AI_PROVIDERS = {
    "Google Gemini (AI Studio)": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "default_model": "gemini-3.5-flash-lite",
        "env_key": "GEMINI_API_KEY",
    },
    "OpenAI (ChatGPT)": {
        "base_url": "https://api.openai.com/v1",
        "default_model": "gpt-4o-mini",
        "env_key": "OPENAI_API_KEY",
    },
    "Z.AI (GLM)": {
        "base_url": "https://api.z.ai/api/paas/v4",
        "default_model": "glm-5.3-flash",
        "env_key": "ZAI_API_KEY",
    },
    "OpenRouter (All-in-One)": {
        "base_url": "https://openrouter.ai/api/v1",
        "default_model": "google/gemini-2.0-flash-exp:free",
        "env_key": "OPENROUTER_API_KEY",
    },
    "Groq (Fast Free Tier)": {
        "base_url": "https://api.groq.com/openai/v1",
        "default_model": "llama-3.3-70b-versatile",
        "env_key": "GROQ_API_KEY",
    },
    "DeepSeek": {
        "base_url": "https://api.deepseek.com/v1",
        "default_model": "deepseek-chat",
        "env_key": "DEEPSEEK_API_KEY",
    },
    "Custom / Local LM (Any OpenAI-Compatible)": {
        "base_url": "http://localhost:1234/v1",
        "default_model": "",
        "env_key": "CUSTOM_AI_API_KEY",
    },
}


def strip_json_fences(text: str) -> str:
    return re.sub(r"^```(?:json)?\s*|\s*```$", "", (text or "").strip(), flags=re.S).strip()


def call_openai_compatible_chat(
    messages: list[dict],
    base_url: str,
    api_key: str,
    model_id: str,
    temperature: float = 0.2,
    timeout: int = 90,
) -> str:
    if not model_id:
        raise ValueError("कोई Model ID चुना नहीं है।")
    url = f"{base_url.rstrip('/')}/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "HTTP-Referer": "https://localhost",
        "X-Title": "TaxOne Pro v2",
    }
    if api_key.strip():
        headers["Authorization"] = f"Bearer {api_key.strip()}"
    payload_dict = {"model": model_id, "messages": messages, "temperature": temperature}
    req = urllib.request.Request(
        url, data=json.dumps(payload_dict).encode("utf-8"), headers=headers, method="POST"
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    return body["choices"][0]["message"]["content"] or ""


def extract_markdown_tables(answer_text: str) -> list[pd.DataFrame]:
    tables = []
    for blk in re.findall(r"(?:\|[^\n]+\|\n)+", answer_text):
        lines = [ln.strip() for ln in blk.strip().splitlines() if ln.strip().startswith("|")]
        if len(lines) >= 3:
            rows = [
                [c.strip() for c in ln.strip("|").split("|")]
                for ln in lines
                if not all(re.fullmatch(r":?-+:?", c.strip().replace(" ", "")) for c in ln.strip("|").split("|"))
            ]
            if len(rows) >= 2:
                w = max(len(r) for r in rows)
                padded = [r + [""] * (w - len(r)) for r in rows]
                tables.append(pd.DataFrame(padded[1:], columns=padded[0]))
    return tables


def call_universal_assistant(
    uploaded_files: list,
    parsed_summaries: list[str],
    user_prompt: str,
    selected_firm: str,
    rules: dict,
    ai_cfg: dict,
) -> tuple[str, list[pd.DataFrame], str]:
    api_key = ai_cfg.get("api_key", "")
    base_url = ai_cfg.get("base_url", "")
    model_id = ai_cfg.get("model_id", "")
    provider = ai_cfg.get("provider", "AI")

    if not api_key.strip() and "localhost" not in base_url:
        raise RuntimeError(
            f"इस सवाल के लिए साइडबार में **{provider} API Key** डालें "
            "(PDF/Excel कन्वर्ट करने के लिए AI की ज़रूरत नहीं है)।"
        )
    system_ctx = (
        "You are TaxOne Pro v2, an expert Indian Accounting, GST, and Reconciliation Assistant. "
        "Respond in the user's language with clean Markdown tables.\n"
        f"Firm: {selected_firm}\nNotes: {rules.get('notes', '')}\n"
    )
    user_parts = [
        f"[Data from {uf.name}]\n{parsed_summaries[i][:100000]}"
        for i, uf in enumerate(uploaded_files)
        if i < len(parsed_summaries) and parsed_summaries[i]
    ]
    user_parts.append(f"User Instruction: {user_prompt}")
    ans_text = call_openai_compatible_chat(
        messages=[{"role": "system", "content": system_ctx}, {"role": "user", "content": "\n\n".join(user_parts)}],
        base_url=base_url,
        api_key=api_key,
        model_id=model_id,
        temperature=0.2,
    )
    return ans_text or "No response.", extract_markdown_tables(ans_text), f"{provider} / {model_id}"

