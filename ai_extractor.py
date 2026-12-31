import base64
import io
import json
import re
import pandas as pd
import requests

EXTRACTION_PROMPT = """
You are an expert Indian Income Tax & Accounting assistant.
Analyze all attached documents (AIS, TIS, Form 26AS, Bank Statements, or Broker Tax P&L).
Extract accurate figures for Income Tax Return preparation and return ONLY a valid JSON object (no markdown, no explanation outside JSON) with this exact structure:

{
  "profile": {
    "name": "",
    "pan": "",
    "dob": "",
    "mobile": "",
    "email": "",
    "address": "",
    "bank_details": ""
  },
  "income": {
    "gross_salary": 0,
    "bank_total_credits": 0,
    "non_business_credits": 0,
    "net_business_bank_receipts": 0,
    "savings_int": 0,
    "fd_int": 0,
    "dividend": 0,
    "stcg_111a": 0,
    "ltcg_112a": 0
  },
  "deductions": {
    "ded_80c": 0,
    "ded_80d": 0
  },
  "taxes": {
    "tds_paid": 0,
    "advance_tax": 0,
    "self_asst_tax": 0
  },
  "recommended_itr": "ITR-4 (Sugam)",
  "reconciliation_notes": [
    "Short bullet note about key findings (e.g., LIC/Health Insurance spotted, MF purchase vs sale, GST paid, interest mismatch between TIS and Bank)"
  ]
}

Rules:
1. Do NOT extract or output Aadhaar numbers anywhere.
2. DOB format should be DD/MM/YYYY if available.
3. For bank_details, give format: "BANK NAME, A/C NO, IFSC".
4. In Bank Statement, compute bank_total_credits from summary/total credit. Estimate non_business_credits (self-transfers, refunds, reversals, family transfers, loans) separately so net_business_bank_receipts = bank_total_credits - non_business_credits.
5. Check bank debits for LIC / Max Life / PPF (put in ded_80c) and Star Health / Mediclaim (put in ded_80d).
6. For savings_int, take the higher/reconciled figure between TIS and Bank Statement and mention any difference in reconciliation_notes.
7. All numeric values must be plain numbers (no commas, no currency symbols). Use 0 if not found.
"""

PROVIDER_CONFIG = {
    "Google Gemini (AI Studio)": {
        "models": ["gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.0-flash"],
        "url": "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
    },
    "OpenAI (ChatGPT)": {
        "models": ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini"],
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
            "deepseek/deepseek-chat",
        ],
        "url": "https://openrouter.ai/api/v1/chat/completions",
    },
}


def parse_manual_ai_json(text):
    cleaned = str(text or "").strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        return json.loads(cleaned[start : end + 1])
    raise ValueError("AI response mein valid JSON nahi mila.")


def _extract_pdf_text_fallback(raw_bytes):
    try:
        import pypdf

        reader = pypdf.PdfReader(io.BytesIO(raw_bytes))
        return "\n".join(page.extract_text() or "" for page in reader.pages)
    except Exception:
        return ""


def _extract_with_gemini(uploaded_files, api_key, model_name):
    parts = [{"text": EXTRACTION_PROMPT}]
    for uf in uploaded_files:
        fname = uf.name.lower()
        raw_bytes = uf.getvalue()
        if fname.endswith(".pdf"):
            b64 = base64.b64encode(raw_bytes).decode("utf-8")
            parts.append({"text": f"\n--- Attached PDF File: {uf.name} ---"})
            parts.append({"inline_data": {"mime_type": "application/pdf", "data": b64}})
        elif fname.endswith((".png", ".jpg", ".jpeg")):
            mime = "image/png" if fname.endswith(".png") else "image/jpeg"
            b64 = base64.b64encode(raw_bytes).decode("utf-8")
            parts.append({"text": f"\n--- Attached Image File: {uf.name} ---"})
            parts.append({"inline_data": {"mime_type": mime, "data": b64}})
        elif fname.endswith((".xlsx", ".xls", ".csv")):
            try:
                df = pd.read_csv(uf) if fname.endswith(".csv") else pd.read_excel(uf)
                parts.append({"text": f"\n--- Spreadsheet: {uf.name} ---\n{df.head(500).to_csv(index=False)}"})
            except Exception as e:
                parts.append({"text": f"\n[Could not parse {uf.name}: {e}]"})

    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model_name}:generateContent?key={api_key.strip()}"
    )
    payload = {
        "contents": [{"parts": parts}],
        "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
    }
    resp = requests.post(url, json=payload, timeout=120)
    if resp.status_code != 200:
        return None, f"Gemini API Error ({resp.status_code}): {resp.text[:300]}"
    cand = resp.json().get("candidates", [])
    if not cand:
        return None, "Gemini ne koi response return nahi kiya."
    text_out = cand[0].get("content", {}).get("parts", [{}])[0].get("text", "")
    return parse_manual_ai_json(text_out), None


def _extract_with_openai_compatible(uploaded_files, api_key, model_name, endpoint_url):
    combined_text = [EXTRACTION_PROMPT, "\n\n=== ATTACHED DOCUMENTS DATA ==="]
    for uf in uploaded_files:
        fname = uf.name.lower()
        raw_bytes = uf.getvalue()
        if fname.endswith(".pdf"):
            pdf_txt = _extract_pdf_text_fallback(raw_bytes)
            if not pdf_txt.strip():
                return None, (
                    f"{uf.name} se text extract nahi ho paya. "
                    "PDF ke liye ya toh 'Google Gemini' chunein, ya requirements.txt mein 'pypdf' add karein."
                )
            combined_text.append(f"\n--- PDF: {uf.name} ---\n{pdf_txt[:35000]}")
        elif fname.endswith((".xlsx", ".xls", ".csv")):
            try:
                df = pd.read_csv(uf) if fname.endswith(".csv") else pd.read_excel(uf)
                combined_text.append(f"\n--- Spreadsheet: {uf.name} ---\n{df.head(500).to_csv(index=False)}")
            except Exception as e:
                combined_text.append(f"\n[Could not parse {uf.name}: {e}]")

    headers = {"Authorization": f"Bearer {api_key.strip()}", "Content-Type": "application/json"}
    payload = {
        "model": model_name,
        "temperature": 0.1,
        "messages": [
            {"role": "system", "content": "Return ONLY a valid JSON object without markdown."},
            {"role": "user", "content": "\n".join(combined_text)},
        ],
    }
    resp = requests.post(endpoint_url, headers=headers, json=payload, timeout=120)
    if resp.status_code != 200:
        return None, f"API Error ({resp.status_code}): {resp.text[:300]}"
    choices = resp.json().get("choices", [])
    if not choices:
        return None, "AI ne koi response nahi diya."
    text_out = choices[0].get("message", {}).get("content", "")
    return parse_manual_ai_json(text_out), None


def extract_tax_data_with_ai(uploaded_files, provider, api_key, model_name, custom_url=""):
    if not api_key or not api_key.strip():
        return None, f"Kripya Sidebar mein {provider} ki valid API Key daalein."
    if not uploaded_files:
        return None, "Kripya kam se kam 1 file (AIS / TIS / 26AS / Bank Statement) upload karein."
    try:
        if provider == "Google Gemini (AI Studio)":
            return _extract_with_gemini(uploaded_files, api_key, model_name)
        endpoint = custom_url.strip() if custom_url.strip() else PROVIDER_CONFIG[provider]["url"]
        return _extract_with_openai_compatible(uploaded_files, api_key, model_name, endpoint)
    except Exception as e:
        return None, f"AI Extraction Error: {e}"
