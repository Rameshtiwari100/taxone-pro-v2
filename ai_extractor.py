import base64
import json
import re
import requests
import pandas as pd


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


def _extract_json_from_text(text):
    text = str(text or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        return json.loads(text[start:end + 1])
    raise ValueError("AI response mein valid JSON nahi mila.")


def extract_tax_data_with_ai(uploaded_files, api_key, model_name="gemini-2.5-flash"):
    """Sends uploaded PDF/Excel/CSV files to Gemini REST API and returns structured tax JSON."""
    if not api_key or not api_key.strip():
        return None, "Kripya Sidebar mein valid Gemini API Key daalein."
    if not uploaded_files:
        return None, "Kripya kam se kam 1 file (AIS / TIS / 26AS / Bank Statement) upload karein."

    parts = [{"text": EXTRACTION_PROMPT}]

    for uf in uploaded_files:
        fname = uf.name.lower()
        raw_bytes = uf.getvalue()

        if fname.endswith(".pdf"):
            b64 = base64.b64encode(raw_bytes).decode("utf-8")
            parts.append({"text": f"\n--- Attached PDF File: {uf.name} ---"})
            parts.append({
                "inline_data": {
                    "mime_type": "application/pdf",
                    "data": b64
                }
            })
        elif fname.endswith((".png", ".jpg", ".jpeg")):
            mime = "image/png" if fname.endswith(".png") else "image/jpeg"
            b64 = base64.b64encode(raw_bytes).decode("utf-8")
            parts.append({"text": f"\n--- Attached Image File: {uf.name} ---"})
            parts.append({
                "inline_data": {
                    "mime_type": mime,
                    "data": b64
                }
            })
        elif fname.endswith((".xlsx", ".xls", ".csv")):
            try:
                if fname.endswith(".csv"):
                    df = pd.read_csv(uf)
                else:
                    df = pd.read_excel(uf)
                csv_preview = df.head(500).to_csv(index=False)
                parts.append({"text": f"\n--- Attached Spreadsheet: {uf.name} (Top 500 rows) ---\n{csv_preview}"})
            except Exception as e:
                parts.append({"text": f"\n[Could not parse {uf.name}: {e}]"})

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={api_key.strip()}"
    payload = {
        "contents": [{"parts": parts}],
        "generationConfig": {
            "temperature": 0.1,
            "responseMimeType": "application/json"
        }
    }

    try:
        resp = requests.post(url, json=payload, timeout=120)
        if resp.status_code != 200:
            return None, f"Gemini API Error ({resp.status_code}): {resp.text[:300]}"
        res_json = resp.json()
        cand = res_json.get("candidates", [])
        if not cand:
            return None, "AI ne koi response return nahi kiya."
        text_out = cand[0].get("content", {}).get("parts", [{}])[0].get("text", "")
        parsed = _extract_json_from_text(text_out)
        return parsed, None
    except Exception as e:
        return None, f"AI Extraction Error: {e}"
