import base64
import io
import json
import re
import urllib.request
from datetime import datetime

import pandas as pd
import pdfplumber
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

AI_PROVIDERS = {
    "Google Gemini (AI Studio)": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "default_model": "gemini-helium",
        "env_key": "GEMINI_API_KEY",
    },
    "OpenAI (ChatGPT)": {
        "base_url": "https://api.openai.com/v1",
        "default_model": "gpt-4o-mini",
        "env_key": "OPENAI_API_KEY",
    },
    "OpenRouter (All-in-One)": {
        "base_url": "https://openrouter.ai/api/v1",
        "default_model": "google/gemini-2.0-flash-exp:free",
        "env_key": "OPENROUTER_API_KEY",
    },
    "Groq (Fast Free)": {
        "base_url": "https://api.groq.com/openai/v1",
        "default_model": "llama-3.3-70b-versatile",
        "env_key": "GROQ_API_KEY",
    },
    "DeepSeek": {
        "base_url": "https://api.deepseek.com/v1",
        "default_model": "deepseek-chat",
        "env_key": "DEEPSEEK_API_KEY",
    },
    "Z.AI (GLM)": {
        "base_url": "https://api.z.ai/api/paas/v4",
        "default_model": "glm-4.5-flash",
        "env_key": "ZAI_API_KEY",
    },
    "Custom / Local LM": {
        "base_url": "http://localhost:1234/v1",
        "default_model": "",
        "env_key": "CUSTOM_AI_API_KEY",
    },
}


def norm_text(val) -> str:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return ""
    return re.sub(r"\s+", " ", str(val)).strip()


def parse_num(val) -> float:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return 0.0
    s = str(val).replace(",", "").strip()
    if s in ("", "-", "—"):
        return 0.0
    m = re.search(r"-?\d+(?:\.\d+)?", s)
    return float(m.group(0)) if m else 0.0


def parse_date_str(val) -> str:
    s = norm_text(val)
    if not s:
        return ""
    for fmt in ("%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%Y-%m-%d", "%d-%b-%Y", "%d-%b-%y", "%d/%m/%y"):
        try:
            return datetime.strptime(s[:11].strip(), fmt).strftime("%Y-%m-%d")
        except Exception:
            continue
    return s


def read_any_file(filename: str, raw_bytes: bytes, sheet_name=None) -> pd.DataFrame:
    name = filename.lower()
    if name.endswith(".csv"):
        return pd.read_csv(io.BytesIO(raw_bytes))
    if name.endswith((".xlsx", ".xls")):
        xls = pd.ExcelFile(io.BytesIO(raw_bytes))
        target = sheet_name if (sheet_name and sheet_name in xls.sheet_names) else None
        if not target:
            for pr in ["b2b", "purchase", "ledger", "stock", "payment", "sheet1"]:
                target = next((s for s in xls.sheet_names if pr in s.lower()), None)
                if target:
                    break
        target = target or xls.sheet_names[0]
        raw = pd.read_excel(xls, sheet_name=target, header=None)
        if raw.empty:
            return raw
        kws = ["gstin", "invoice", "taxable", "party", "particular", "date", "amount", "debit", "credit", "item", "rate", "qty"]
        best_r, best_s = 0, 0
        for i in range(min(15, len(raw))):
            txt = " ".join(norm_text(x).lower() for x in raw.iloc[i].tolist())
            sc = sum(1 for k in kws if k in txt)
            if sc > best_s:
                best_s, best_r = sc, i
        if best_s >= 2:
            headers = [norm_text(x) or f"col_{idx+1}" for idx, x in enumerate(raw.iloc[best_r].tolist())]
            seen, uniq = {}, []
            for h in headers:
                c = seen.get(h, 0)
                uniq.append(f"{h}_{c}" if c else h)
                seen[h] = c + 1
            df = raw.iloc[best_r + 1:].copy()
            df.columns = uniq
            return df.dropna(how="all").reset_index(drop=True)
        return pd.read_excel(xls, sheet_name=target)

    rows = []
    with pdfplumber.open(io.BytesIO(raw_bytes)) as pdf:
        for page in pdf.pages:
            tables = page.extract_tables() or []
            has_nl = any(isinstance(c, str) and "\n" in c.strip() for t in tables for r in t for c in r if c)
            if tables and not has_nl:
                for t in tables:
                    for r in t:
                        cl = [norm_text(c) for c in r]
                        if any(cl):
                            rows.append(cl)
            else:
                for ln in (page.extract_text() or "").splitlines():
                    ln = norm_text(ln)
                    if ln:
                        parts = [p.strip() for p in re.split(r"\s{2,}|\t|\s\|\s", ln) if p.strip()]
                        rows.append(parts if len(parts) > 1 else [ln])
    if not rows:
        return pd.DataFrame()
    w = max(len(r) for r in rows)
    padded = [r + [""] * (w - len(r)) for r in rows]
    hdr = [h if h else f"col_{i+1}" for i, h in enumerate(padded[0])]
    return pd.DataFrame(padded[1:], columns=hdr)


def style_excel(writer: pd.ExcelWriter):
    fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
    font = Font(color="FFFFFF", bold=True)
    thin = Side(border_style="thin", color="D9D9D9")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    for ws in writer.book.worksheets:
        ws.freeze_panes = "A2"
        if ws.max_row >= 1 and ws.max_column >= 1:
            ws.auto_filter.ref = f"A1:{get_column_letter(ws.max_column)}{ws.max_row}"
        for col in range(1, ws.max_column + 1):
            c = ws.cell(row=1, column=col)
            c.fill, c.font, c.border = fill, font, border
            c.alignment = Alignment(horizontal="center", vertical="center")
            mlen = len(str(c.value or ""))
            for r in range(2, min(ws.max_row + 1, 250)):
                cell = ws.cell(row=r, column=col)
                cell.border = border
                if cell.value is not None:
                    mlen = max(mlen, len(str(cell.value)))
            ws.column_dimensions[get_column_letter(col)].width = min(max(mlen + 3, 12), 42)


def fetch_models(base_url: str, api_key: str) -> list[str]:
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}/models",
        headers={"Authorization": f"Bearer {api_key.strip()}" if api_key.strip() else "", "Content-Type": "application/json"},
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    items = body.get("data", []) if isinstance(body, dict) else (body if isinstance(body, list) else [])
    bad = ("embed", "imagen", "veo", "tts", "audio", "whisper", "moderation", "aqa", "vision-preview")
    clean = []
    for x in items:
        mid = (x.get("id", "") if isinstance(x, dict) else str(x)).strip().removeprefix("models/")
        if mid and not any(b in mid.lower() for b in bad):
            clean.append(mid)
    return sorted(set(clean))


def call_ai_chat(messages: list[dict], ai_cfg: dict, temperature: float = 0.1) -> str:
    base_url = ai_cfg.get("base_url", "").rstrip("/")
    api_key = ai_cfg.get("api_key", "").strip()
    primary = ai_cfg.get("model_id", "").strip().removeprefix("models/")
    if not primary:
        raise ValueError("Sidebar mein pehle Model chunein.")
    if not api_key and "localhost" not in base_url:
        raise ValueError("Sidebar mein API Key daalein.")

    try_models = [primary]
    try:
        for m in fetch_models(base_url, api_key):
            if m not in try_models and any(k in m.lower() for k in ("flash", "pro", "helium", "gpt", "llama", "deepseek", "glm")):
                try_models.append(m)
    except Exception:
        pass

    headers = {"Content-Type": "application/json", "HTTP-Referer": "https://localhost", "X-Title": "TaxOne Pro"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    last_err = None
    for mid in try_models[:5]:
        try:
            payload = json.dumps({"model": mid, "messages": messages, "temperature": temperature}).encode("utf-8")
            req = urllib.request.Request(f"{base_url}/chat/completions", data=payload, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=90) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            return data["choices"][0]["message"]["content"] or ""
        except Exception as exc:
            last_err = exc
            if any(code in str(exc) for code in ("404", "503", "429")):
                continue
            raise
    raise RuntimeError(f"Koi bhi available model respond nahi kar raha. Last error: {last_err}")


def call_ai_vision(prompt: str, img_bytes: bytes, mime_type: str, ai_cfg: dict) -> str:
    b64 = base64.b64encode(img_bytes).decode("utf-8")
    messages = [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": f"data:{mime_type};base64,{b64}"}},
            ],
        }
    ]
    return call_ai_chat(messages, ai_cfg, temperature=0.0)
