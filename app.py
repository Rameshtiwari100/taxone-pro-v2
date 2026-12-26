import base64
import io
import json
import os
import re
import urllib.request
from datetime import datetime
from pathlib import Path

import pandas as pd
import pdfplumber
import streamlit as st
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

st.set_page_config(
    page_title="TaxOne Pro v2 — Folder AI Accountant & Universal AI",
    page_icon="📊",
    layout="wide",
)

# ---------------------------------------------------------------------------
# Universal AI Provider Presets (OpenAI-Compatible Endpoints)
# ---------------------------------------------------------------------------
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

# ---------------------------------------------------------------------------
# Folder / Memory Helpers (Per-Firm rules.json)
# ---------------------------------------------------------------------------
SUBFOLDERS = ["01_Books", "02_GSTR_2B", "03_Bank", "04_Challans", "05_Output"]
SUPPORTED_EXTS = {".pdf", ".xlsx", ".xls", ".csv", ".json", ".png", ".jpg", ".jpeg", ".webp"}


def safe_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", (name or "My_Firm").strip()).strip("_") or "My_Firm"


def ensure_firm_folders(vault_root: Path, firm_name: str) -> Path:
    firm_dir = vault_root / "Firms" / safe_name(firm_name)
    for sf in SUBFOLDERS:
        (firm_dir / sf).mkdir(parents=True, exist_ok=True)
    rules_path = firm_dir / "rules.json"
    if not rules_path.exists():
        default_rules = {
            "firm_name": firm_name,
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "cutoff_date": "",
            "notes": "",
            "split_payment_merge": True,
            "party_aliases": {},
            "custom_rules": [],
        }
        rules_path.write_text(json.dumps(default_rules, indent=2, ensure_ascii=False), encoding="utf-8")
    return firm_dir


def load_firm_rules(firm_dir: Path) -> dict:
    rules_path = firm_dir / "rules.json"
    if rules_path.exists():
        try:
            return json.loads(rules_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {
        "firm_name": firm_dir.name,
        "updated_at": "",
        "cutoff_date": "",
        "notes": "",
        "split_payment_merge": True,
        "party_aliases": {},
        "custom_rules": [],
    }


def save_firm_rules(firm_dir: Path, rules: dict) -> None:
    rules["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    (firm_dir / "rules.json").write_text(
        json.dumps(rules, indent=2, ensure_ascii=False), encoding="utf-8"
    )


def list_files_in_subfolder(folder: Path) -> list[Path]:
    if not folder.exists():
        return []
    files = [
        p for p in folder.iterdir()
        if p.is_file() and p.suffix.lower() in SUPPORTED_EXTS
    ]
    return sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)


# ---------------------------------------------------------------------------
# Sidebar: Vault Path, Firm Selection & Universal AI Selector
# ---------------------------------------------------------------------------
st.sidebar.header("1) Vault Folder & Firm")
vault_path_str = st.sidebar.text_input(
    "Vault Root Folder Path",
    value=os.getenv("TAXONE_VAULT_PATH", str(Path.cwd() / "TaxOne_Pro_v4_Vault")),
    help="Local folder or Google Drive for Desktop synced path.",
)
vault_root = Path(vault_path_str).expanduser()

default_firms = [
    "Saurabh Traders",
    "Milan Saree Apparels",
    "Shiv Shakti Service Station",
    "Sarvodaya Enterprises",
    "Custom / New Firm...",
]

existing_firms_dir = vault_root / "Firms"
if existing_firms_dir.exists():
    for d in sorted(existing_firms_dir.iterdir()):
        if d.is_dir() and d.name not in [safe_name(f) for f in default_firms]:
            default_firms.insert(-1, d.name)

selected_firm = st.sidebar.selectbox("Active Firm", default_firms)
if selected_firm == "Custom / New Firm...":
    selected_firm = st.sidebar.text_input("Enter New Firm Name", value="New_Firm").strip() or "New_Firm"

firm_dir = ensure_firm_folders(vault_root, selected_firm)
firm_rules = load_firm_rules(firm_dir)
st.sidebar.caption(f"Folder: `{firm_dir}`")

st.sidebar.divider()
st.sidebar.header("2) Universal AI & Model Selector")
st.sidebar.caption(
    "Pehle Python / Local OCR (0 AI tokens) try hota hai. "
    "Na hone par hi neeche chuna hua AI use hota hai."
)

provider_name = st.sidebar.selectbox("AI Provider Chunein", list(AI_PROVIDERS.keys()), index=0)
provider_cfg = AI_PROVIDERS[provider_name]

default_key = os.getenv(provider_cfg["env_key"], "")
try:
    if not default_key and provider_cfg["env_key"] in st.secrets:
        default_key = st.secrets[provider_cfg["env_key"]]
except Exception:
    pass

ai_api_key = st.sidebar.text_input(
    f"{provider_name} API Key",
    value=default_key,
    type="password",
)

ai_base_url = st.sidebar.text_input(
    "Base URL (auto-filled; Custom ke liye badlein)",
    value=provider_cfg["base_url"],
).strip().rstrip("/")

models_state_key = f"models_list_{provider_name}"
if models_state_key not in st.session_state:
    st.session_state[models_state_key] = (
        [provider_cfg["default_model"]] if provider_cfg["default_model"] else []
    )

if st.sidebar.button("🔄 Load Available Models", use_container_width=True):
    if not ai_api_key.strip() and "localhost" not in ai_base_url:
        st.sidebar.warning("Pehle upar API Key daalein.")
    else:
        try:
            loaded = []
            # If Google Gemini, native SDK list works cleanly as fallback too
            if provider_name == "Google Gemini (AI Studio)":
                try:
                    from google import genai
                    client = genai.Client(api_key=ai_api_key.strip())
                    for m in client.models.list():
                        mname = getattr(m, "name", "")
                        if mname.startswith("models/"):
                            mname = mname.replace("models/", "", 1)
                        if mname:
                            loaded.append(mname)
                except Exception:
                    pass

            if not loaded:
                req = urllib.request.Request(
                    f"{ai_base_url}/models",
                    headers={
                        "Authorization": f"Bearer {ai_api_key.strip()}" if ai_api_key.strip() else "",
                        "Content-Type": "application/json",
                    },
                    method="GET",
                )
                with urllib.request.urlopen(req, timeout=20) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                data_list = body.get("data", []) if isinstance(body, dict) else (body if isinstance(body, list) else [])
                for item in data_list:
                    mid = item.get("id", "") if isinstance(item, dict) else str(item)
                    if mid:
                        loaded.append(mid)

            if loaded:
                st.session_state[models_state_key] = sorted(set(loaded))
                st.sidebar.success(f"{len(st.session_state[models_state_key])} models loaded!")
            else:
                st.sidebar.warning("Koi model list nahi mili. Neeche 'Custom Model ID' mein naam likhein.")
        except Exception as exc:
            st.sidebar.error(f"Models load nahi hue: {exc}")

model_options = list(st.session_state[models_state_key]) + ["Custom (neeche likhein)..."]
selected_model_opt = st.sidebar.selectbox("Model Chunein (Light / Flash / Pro)", model_options, index=0)

if selected_model_opt == "Custom (neeche likhein)...":
    active_model_id = st.sidebar.text_input(
        "Custom Model ID",
        value=provider_cfg["default_model"],
        placeholder="e.g. gpt-4o-mini / gemini-3.5-flash-lite / glm-5.3",
    ).strip()
else:
    active_model_id = selected_model_opt.strip()

use_local_tesseract = st.sidebar.checkbox(
    "Use Local Tesseract OCR fallback (offline, if installed)",
    value=True,
)


# ---------------------------------------------------------------------------
# Universal OpenAI-Compatible API Helper
# ---------------------------------------------------------------------------
def call_openai_compatible_chat(
    messages: list[dict],
    base_url: str,
    api_key: str,
    model_id: str,
    temperature: float = 0.2,
    timeout: int = 90,
) -> str:
    if not model_id:
        raise ValueError("Koi Model ID chuna nahi hai. Sidebar se model select karein ya 'Custom Model ID' likhein.")
    url = f"{base_url.rstrip('/')}/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "HTTP-Referer": "https://localhost",
        "X-Title": "TaxOne Pro v2",
    }
    if api_key.strip():
        headers["Authorization"] = f"Bearer {api_key.strip()}"

    payload_dict = {
        "model": model_id,
        "messages": messages,
    }
    # Some providers (e.g., Z.AI OpenAI compat) accept temperature in (0, 1]
    if temperature is not None:
        payload_dict["temperature"] = temperature

    req = urllib.request.Request(
        url,
        data=json.dumps(payload_dict).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    return body["choices"][0]["message"]["content"] or ""


def strip_json_fences(text: str) -> str:
    text = (text or "").strip()
    return re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.S).strip()


# ---------------------------------------------------------------------------
# Parsing, Auto Sheet Detection & OCR Helpers
# ---------------------------------------------------------------------------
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


def smart_read_excel(raw_bytes: bytes, prompt_text: str = "") -> tuple[pd.DataFrame, str]:
    xls = pd.ExcelFile(io.BytesIO(raw_bytes))
    sheets = xls.sheet_names
    p = (prompt_text or "").lower()

    chosen_sheet = None
    for s in sorted(sheets, key=len, reverse=True):
        if s.lower() in p and len(s) >= 2:
            chosen_sheet = s
            break

    if not chosen_sheet:
        priority_names = ["b2b", "b2ba", "b2b-cdnr", "cdnr", "purchase", "ledger", "bank", "statement", "sheet1"]
        for pr in priority_names:
            for s in sheets:
                if s.strip().lower() == pr:
                    chosen_sheet = s
                    break
            if chosen_sheet:
                break

    if not chosen_sheet:
        skip_words = {"read me", "readme", "instructions", "instruction", "guide", "help", "cover"}
        for s in sheets:
            if not any(sw in s.lower() for sw in skip_words):
                chosen_sheet = s
                break

    if not chosen_sheet:
        chosen_sheet = sheets[0]

    raw = pd.read_excel(xls, sheet_name=chosen_sheet, header=None)
    if raw.empty:
        return raw, f"excel-local [sheet: {chosen_sheet}]"

    header_keywords = [
        "gstin", "trade/legal", "invoice", "taxable", "integrated tax",
        "central tax", "state/ut tax", "party", "particulars", "date", "amount", "debit", "credit"
    ]
    best_row = 0
    best_score = 0
    for r_idx in range(min(15, len(raw))):
        row_text = " ".join(norm_text(x).lower() for x in raw.iloc[r_idx].tolist())
        score = sum(1 for kw in header_keywords if kw in row_text)
        if score > best_score:
            best_score = score
            best_row = r_idx

    if best_score >= 2 and best_row + 1 < len(raw):
        next_text = " ".join(norm_text(x).lower() for x in raw.iloc[best_row + 1].tolist())
        next_score = sum(
            1 for kw in [
                "invoice number", "invoice date", "invoice value",
                "integrated tax", "central tax", "state/ut tax", "cess"
            ]
            if kw in next_text
        )
        if next_score >= 2:
            headers = []
            for c_idx in range(raw.shape[1]):
                h1 = norm_text(raw.iat[best_row, c_idx])
                h2 = norm_text(raw.iat[best_row + 1, c_idx])
                name = h2 if h2 else (h1 if h1 else f"col_{c_idx + 1}")
                headers.append(name)
            data_df = raw.iloc[best_row + 2:].copy()
        else:
            headers = [norm_text(x) or f"col_{i + 1}" for i, x in enumerate(raw.iloc[best_row].tolist())]
            data_df = raw.iloc[best_row + 1:].copy()
    else:
        return pd.read_excel(xls, sheet_name=chosen_sheet), f"excel-local [sheet: {chosen_sheet}]"

    seen = {}
    uniq_headers = []
    for h in headers:
        cnt = seen.get(h, 0)
        uniq_headers.append(f"{h}_{cnt}" if cnt > 0 else h)
        seen[h] = cnt + 1

    data_df.columns = uniq_headers
    data_df = data_df.dropna(how="all").reset_index(drop=True)
    return data_df, f"excel-local [sheet: {chosen_sheet}]"


def parse_gstr2b_json(raw_bytes: bytes) -> pd.DataFrame:
    data = json.loads(raw_bytes.decode("utf-8", errors="ignore"))
    rows = []
    b2b = (
        data.get("data", {}).get("docdata", {}).get("b2b", [])
        if isinstance(data, dict)
        else []
    )
    if b2b:
        for sup in b2b:
            gstin = sup.get("ctin", "")
            party = sup.get("trdnm", "") or gstin
            for inv in sup.get("inv", []):
                inum = inv.get("inum", "")
                idt = inv.get("dt", "")
                val = parse_num(inv.get("val", 0))
                taxable = 0.0
                igst = cgst = sgst = cess = 0.0
                for it in inv.get("items", []):
                    det = it.get("itm_det", it) if isinstance(it, dict) else {}
                    taxable += parse_num(det.get("txval", 0))
                    igst += parse_num(det.get("igst", 0))
                    cgst += parse_num(det.get("cgst", 0))
                    sgst += parse_num(det.get("sgst", 0))
                    cess += parse_num(det.get("cess", 0))
                rows.append({
                    "date": idt,
                    "ref_no": inum,
                    "party": party,
                    "gstin": gstin,
                    "taxable": round(taxable, 2),
                    "igst": round(igst, 2),
                    "cgst": round(cgst, 2),
                    "sgst": round(sgst, 2),
                    "cess": round(cess, 2),
                    "amount": round(val if val else taxable + igst + cgst + sgst + cess, 2),
                })
        return pd.DataFrame(rows)
    if isinstance(data, list):
        return pd.DataFrame(data)
    if isinstance(data, dict):
        return pd.json_normalize(data)
    return pd.DataFrame()


def ocr_with_local_tesseract(file_bytes: bytes, is_pdf: bool) -> pd.DataFrame:
    import pytesseract
    from PIL import Image

    texts = []
    if is_pdf:
        with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
            for page in pdf.pages:
                img = page.to_image(resolution=200).original
                texts.append(pytesseract.image_to_string(img))
    else:
        img = Image.open(io.BytesIO(file_bytes))
        texts.append(pytesseract.image_to_string(img))

    rows = []
    for block in texts:
        for line in block.splitlines():
            line = norm_text(line)
            if line:
                parts = [p.strip() for p in re.split(r"\s{2,}|\t|\s\|\s", line) if p.strip()]
                rows.append(parts)
    if not rows:
        raise ValueError("Tesseract extracted no readable text.")
    w = max(len(r) for r in rows)
    padded = [r + [""] * (w - len(r)) for r in rows]
    return pd.DataFrame(padded, columns=[f"col_{i+1}" for i in range(w)])


def ocr_with_universal_ai(file_bytes: bytes, mime_type: str) -> pd.DataFrame:
    prompt = (
        "Extract ALL transaction rows from this accounting document (ledger, invoice, "
        "challan, GSTR-2B, or bank statement) as a JSON array of objects with keys: "
        "date, ref_no, party, debit, credit, amount, gstin. "
        "Use empty string if missing. Return ONLY valid JSON."
    )
    b64 = base64.b64encode(file_bytes).decode("utf-8")
    data_url = f"data:{mime_type};base64,{b64}"

    if provider_name == "Google Gemini (AI Studio)":
        from google import genai
        from google.genai import types
        client = genai.Client(api_key=ai_api_key.strip())
        resp = client.models.generate_content(
            model=active_model_id,
            contents=[types.Part.from_bytes(data=file_bytes, mime_type=mime_type), prompt],
        )
        rows = json.loads(strip_json_fences(resp.text))
    else:
        content = [{"type": "text", "text": prompt}]
        if mime_type.startswith("image/"):
            content.append({"type": "image_url", "image_url": {"url": data_url}})
        else:
            content.append({"type": "file", "file": {"filename": "doc.pdf", "file_data": data_url}})
        raw_out = call_openai_compatible_chat(
            messages=[{"role": "user", "content": content}],
            base_url=ai_base_url,
            api_key=ai_api_key,
            model_id=active_model_id,
            temperature=0.1,
        )
        rows = json.loads(strip_json_fences(raw_out))

    if not isinstance(rows, list):
        raise ValueError("AI OCR did not return a JSON list.")
    return pd.DataFrame(rows)


def ocr_fallback_chain(file_bytes: bytes, mime_type: str, is_pdf: bool) -> tuple[pd.DataFrame, str]:
    errors = []
    if use_local_tesseract:
        try:
            df = ocr_with_local_tesseract(file_bytes, is_pdf=is_pdf)
            if len(df) >= 2:
                return df, "local-tesseract-ocr (0 AI tokens)"
        except Exception as exc:
            errors.append(f"Tesseract: {exc}")

    if ai_api_key.strip() or "localhost" in ai_base_url:
        try:
            return ocr_with_universal_ai(file_bytes, mime_type), f"ai-ocr ({provider_name} / {active_model_id})"
        except Exception as exc:
            errors.append(f"{provider_name}: {exc}")

    msg = "Scanned/photo file detected, lekin Local OCR aur AI dono fail ho gaye.\n"
    msg += "\n".join(errors) if errors else "Sidebar mein API Key daalein aur Model chunein."
    raise RuntimeError(msg)


def load_bytes_file(filename: str, raw_bytes: bytes, prompt_text: str = "") -> tuple[pd.DataFrame, str]:
    name = filename.lower()
    if name.endswith(".json"):
        return parse_gstr2b_json(raw_bytes), "json-local (0 AI)"
    if name.endswith(".csv"):
        return pd.read_csv(io.BytesIO(raw_bytes)), "csv-local (0 AI)"
    if name.endswith((".xlsx", ".xls")):
        return smart_read_excel(raw_bytes, prompt_text)
    if name.endswith((".png", ".jpg", ".jpeg", ".webp")):
        mime = "image/png" if name.endswith(".png") else ("image/webp" if name.endswith(".webp") else "image/jpeg")
        return ocr_fallback_chain(raw_bytes, mime_type=mime, is_pdf=False)

    rows = []
    with pdfplumber.open(io.BytesIO(raw_bytes)) as pdf:
        for page in pdf.pages:
            tables = page.extract_tables() or []
            if tables:
                for tbl in tables:
                    for r in tbl:
                        cleaned = [norm_text(c) for c in r]
                        if any(cleaned):
                            rows.append(cleaned)
            else:
                text = page.extract_text() or ""
                for line in text.splitlines():
                    line = norm_text(line)
                    if line:
                        parts = [x.strip() for x in re.split(r"\s{2,}|\t|\s\|\s", line) if x.strip()]
                        rows.append(parts)

    if len(rows) >= 2:
        w = max(len(r) for r in rows)
        padded = [r + [""] * (w - len(r)) for r in rows]
        header = [h if h else f"col_{i+1}" for i, h in enumerate(padded[0])]
        seen = {}
        uniq_header = []
        for h in header:
            cnt = seen.get(h, 0)
            uniq_header.append(f"{h}_{cnt}" if cnt > 0 else h)
            seen[h] = cnt + 1
        return pd.DataFrame(padded[1:], columns=uniq_header), "pdf-text-local (0 AI)"

    return ocr_fallback_chain(raw_bytes, mime_type="application/pdf", is_pdf=True)


def extract_markdown_tables(answer_text: str) -> list[pd.DataFrame]:
    tables = []
    md_blocks = re.findall(r"(?:\|[^\n]+\|\n)+", answer_text)
    for blk in md_blocks:
        lines = [ln.strip() for ln in blk.strip().splitlines() if ln.strip().startswith("|")]
        if len(lines) >= 3:
            rows = []
            for ln in lines:
                cells = [c.strip() for c in ln.strip("|").split("|")]
                if all(re.fullmatch(r":?-+:?", c.replace(" ", "")) for c in cells):
                    continue
                rows.append(cells)
            if len(rows) >= 2:
                width = max(len(r) for r in rows)
                padded = [r + [""] * (width - len(r)) for r in rows]
                tables.append(pd.DataFrame(padded[1:], columns=padded[0]))
    return tables


def call_universal_assistant(
    uploaded_files: list,
    parsed_summaries: list[str],
    user_prompt: str,
    rules: dict,
) -> tuple[str, list[pd.DataFrame], str]:
    if not ai_api_key.strip() and "localhost" not in ai_base_url:
        raise RuntimeError(f"Sidebar mein apni **{provider_name} API Key** daalein.")

    system_ctx = (
        "You are TaxOne Pro v2, an expert Indian Accounting, GST, TDS, and Reconciliation AI Assistant.\n"
        "Your job is to understand any accounting file(s) and execute the user's instruction accurately in one shot.\n\n"
        "CORE RULES:\n"
        "1. MULTI-SHEET EXCEL & HEADER DETECTION:\n"
        "   - Never assume the first sheet contains the data. Ignore 'Read me' or instruction sheets.\n"
        "   - If the user mentions a sheet or section (e.g., B2B, B2BA, CDNR, Bank, Purchase), target that exact sheet.\n"
        "   - For GSTR-2B Excel files, skip title rows and use the real headers (GSTIN, Trade/Legal name, Invoice No, Date, Value, Taxable, IGST, CGST, SGST, Cess).\n"
        "2. AUTOMATIC TASK DETECTION:\n"
        "   - Single File: Group by Party Name for 'party wise', 'summary', 'list', or 'total', sum numeric columns, count invoices, and add a GRAND TOTAL row.\n"
        "   - Two or More Files: Reconcile by Invoice/Ref No + Party + Date + Amount and separate into Party Summary, Matched, Mismatch, Only in A, Only in B.\n"
        "3. OUTPUT FORMAT:\n"
        "   - Respond in the user's language (Hindi/Hinglish/English).\n"
        "   - Always provide clean Markdown tables so they can be downloaded as Excel.\n"
        "   - Never invent numbers; state clearly if any sheet or column is missing.\n\n"
        f"Active Firm: {selected_firm}\n"
        f"Firm Notes: {rules.get('notes', '')}\n"
        f"Firm Custom Rules: {rules.get('custom_rules', [])}\n"
    )

    user_parts = []
    for idx, uf in enumerate(uploaded_files):
        local_text = parsed_summaries[idx] if idx < len(parsed_summaries) else ""
        if local_text:
            user_parts.append(f"[Python/OCR Extracted Data from {uf.name}]\n{local_text[:100000]}")
    user_parts.append(f"User Instruction: {user_prompt}")

    ans_text = call_openai_compatible_chat(
        messages=[
            {"role": "system", "content": system_ctx},
            {"role": "user", "content": "\n\n".join(user_parts)},
        ],
        base_url=ai_base_url,
        api_key=ai_api_key,
        model_id=active_model_id,
        temperature=0.2,
    )
    return ans_text or "No response received.", extract_markdown_tables(ans_text), f"{provider_name} / {active_model_id}"


def run_single_file_python_summary(filename: str, raw_bytes: bytes, prompt_text: str, rules: dict) -> bool:
    p = (prompt_text or "").lower()
    summary_words = ["summary", "sampary", "samary", "party", "paty", "wise", "total", "group", "list", "gst", "tax", "b2b", "2b"]
    if not any(w in p for w in summary_words):
        return False

    df_raw, mode = load_bytes_file(filename, raw_bytes, prompt_text)
    if df_raw is None or df_raw.empty:
        return False

    std = standardize(df_raw, rules)
    if std["party"].eq("").all():
        return False

    valid_mask = std["party"].ne("")
    df_valid = df_raw[valid_mask].copy()
    party_series = std.loc[valid_mask, "party"]

    numeric_cols = {}
    for col in df_valid.columns:
        lc = str(col).lower()
        if any(k in lc for k in ["taxable", "integrated tax", "central tax", "state/ut tax", "igst", "cgst", "sgst", "cess", "invoice value", "total", "amount", "debit", "credit"]):
            if not lc.endswith("_1") and not lc.endswith("_2"):
                vals = df_valid[col].map(parse_num)
                if vals.abs().sum() > 0:
                    numeric_cols[str(col)] = vals

    if numeric_cols:
        work = pd.DataFrame(numeric_cols)
        work.insert(0, "Party", party_series.values)
        work.insert(1, "Entries", 1)
        party_summary = work.groupby("Party", as_index=False).sum().round(2)
        sort_col = party_summary.columns[-1]
        party_summary = party_summary.sort_values(by=sort_col, ascending=False)
    else:
        tmp = pd.DataFrame({"Party": party_series.values, "Amount": std.loc[valid_mask, "amount"].values})
        party_summary = (
            tmp.groupby("Party", as_index=False)
            .agg(Entries=("Amount", "count"), Total_Amount=("Amount", "sum"))
            .round(2)
            .sort_values(by="Total_Amount", ascending=False)
        )

    st.success(f"Python Local Summary ready! Reader: `{mode}` (**0 AI tokens used**) | Parties: **{len(party_summary)}**")
    st.dataframe(party_summary, use_container_width=True)

    total_row = {"Party": "GRAND TOTAL"}
    for c in party_summary.columns[1:]:
        total_row[c] = round(float(party_summary[c].sum()), 2)
    excel_df = pd.concat([party_summary, pd.DataFrame([total_row])], ignore_index=True)

    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        excel_df.to_excel(writer, sheet_name="Party_Wise_Summary", index=False)
        df_raw.to_excel(writer, sheet_name="Raw_Data", index=False)
        style_workbook(writer)

    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    out_name = f"{safe_name(selected_firm)}_Party_Summary_{stamp}.xlsx"
    st.download_button(
        f"📥 Download Excel ({out_name})",
        data=buf.getvalue(),
        file_name=out_name,
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        use_container_width=True,
    )
    return True


def detect_mode(cmd: str, df_a: pd.DataFrame, df_b: pd.DataFrame) -> str:
    c = (cmd or "").lower().strip()
    if any(k in c for k in ["bank", "stmt", "statement", "passbook"]):
        return "Bank Reconciliation"
    if any(k in c for k in ["2b", "gstr", "purchase", "itc", "tax"]):
        return "GSTR-2B vs Books"
    if any(k in c for k in ["challan", "dc", "delivery"]):
        return "Challan Reconciliation"
    if any(k in c for k in ["ledger", "party", "bill"]):
        return "Party Ledger Reconciliation"

    cols = " ".join(str(x) for x in list(df_a.columns) + list(df_b.columns)).lower()
    if "gstin" in cols or "gstr" in cols or "igst" in cols:
        return "GSTR-2B vs Books"
    if any(k in cols for k in ["withdrawal", "deposit", "utr", "chq", "cheque", "balance"]):
        return "Bank Reconciliation"
    if "challan" in cols:
        return "Challan Reconciliation"
    return "Party Ledger Reconciliation"


def is_reco_intent(prompt: str, num_files: int) -> bool:
    if num_files != 2:
        return False
    p = (prompt or "").lower()
    if not p.strip():
        return True
    reco_words = ["match", "reco", "reconcile", "compare", "diff", "mismatch", "milao", "milan", "check"]
    return any(w in p for w in reco_words)


def standardize(df: pd.DataFrame, rules: dict) -> pd.DataFrame:
    df = df.copy()
    cols_lower = {c: str(c).lower().strip() for c in df.columns}

    def pick_col(keys):
        for c, lc in cols_lower.items():
            if any(k in lc for k in keys):
                return c
        return None

    c_date = pick_col(["invoice date", "date", "dt"])
    c_ref = pick_col(["invoice number", "inv", "bill", "vch", "voucher", "challan", "ref", "doc"])
    c_party = pick_col(["trade/legal", "trade name", "legal name", "party", "supplier", "customer", "particular", "name", "gstin", "desc"])
    c_dr = pick_col(["debit", "dr", "withdrawal", "taxable"])
    c_cr = pick_col(["credit", "cr", "deposit"])
    c_amt = pick_col(["invoice value", "gross total", "amount", "amt", "total", "value", "net"])

    out = pd.DataFrame(index=df.index)
    out["date"] = df[c_date].fillna("").astype(str).map(norm_text) if c_date else ""
    out["ref_no"] = (
        df[c_ref].fillna("").astype(str).map(lambda x: re.sub(r"[^A-Za-z0-9/-]", "", norm_text(x)).upper())
        if c_ref
        else ""
    )
    out["party"] = df[c_party].fillna("").astype(str).map(norm_text) if c_party else ""

    aliases = {norm_text(k).lower(): norm_text(v) for k, v in (rules.get("party_aliases") or {}).items()}
    if aliases:
        out["party"] = out["party"].map(lambda p: aliases.get(p.lower(), p))

    if c_dr or c_cr:
        dr = df[c_dr].map(parse_num) if c_dr else pd.Series(0.0, index=df.index)
        cr = df[c_cr].map(parse_num) if c_cr else pd.Series(0.0, index=df.index)
        out["amount"] = (dr - cr).round(2)
    elif c_amt:
        out["amount"] = df[c_amt].map(parse_num).round(2)
    else:
        num_df = df.apply(lambda col: col.map(parse_num))
        out["amount"] = num_df.max(axis=1).round(2)

    if out["ref_no"].eq("").all():
        blob = df.fillna("").astype(str).apply(lambda row: " ".join(str(x) for x in row), axis=1)
        out["ref_no"] = blob.map(
            lambda s: (
                re.search(r"\b[A-Z]{0,4}[-/]?\d{2,}\b", s.upper()).group(0)
                if re.search(r"\b[A-Z]{0,4}[-/]?\d{2,}\b", s.upper())
                else ""
            )
        )

    cutoff_str = (rules.get("cutoff_date") or "").strip()
    if cutoff_str:
        cutoff_dt = pd.to_datetime(cutoff_str, errors="coerce", dayfirst=True)
        if pd.notna(cutoff_dt):
            parsed_dates = pd.to_datetime(out["date"], errors="coerce", dayfirst=True)
            keep_mask = parsed_dates.isna() | (parsed_dates <= cutoff_dt)
            out = out[keep_mask].copy()

    out["match_key"] = [
        f"{p}|{r}" if (p and r) else (r if r else f"{d}|{a}")
        for p, r, d, a in zip(out["party"], out["ref_no"], out["date"], out["amount"])
    ]
    return out


def style_workbook(writer: pd.ExcelWriter):
    wb = writer.book
    header_fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True)
    thin = Side(border_style="thin", color="D9D9D9")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    for ws in wb.worksheets:
        ws.freeze_panes = "A2"
        if ws.max_row >= 1 and ws.max_column >= 1:
            ws.auto_filter.ref = f"A1:{get_column_letter(ws.max_column)}{ws.max_row}"
        for col_idx in range(1, ws.max_column + 1):
            cell = ws.cell(row=1, column=col_idx)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center")
            cell.border = border

            max_len = len(str(cell.value or ""))
            for row_idx in range(2, min(ws.max_row + 1, 200)):
                val = ws.cell(row=row_idx, column=col_idx).value
                if val is not None:
                    max_len = max(max_len, len(str(val)))
                    ws.cell(row=row_idx, column=col_idx).border = border
            ws.column_dimensions[get_column_letter(col_idx)].width = min(max(max_len + 3, 12), 45)


def run_reconciliation(
    name_a: str,
    bytes_a: bytes,
    name_b: str,
    bytes_b: bytes,
    quick_cmd: str,
    save_to_output_folder: bool = True,
):
    df_a_raw, mode_a = load_bytes_file(name_a, bytes_a, quick_cmd)
    df_b_raw, mode_b = load_bytes_file(name_b, bytes_b, quick_cmd)
    reco_mode = detect_mode(quick_cmd, df_a_raw, df_b_raw)

    a = standardize(df_a_raw, firm_rules)
    b = standardize(df_b_raw, firm_rules)

    a_grp = a.groupby("match_key", as_index=False).agg(
        party=("party", "first"), ref_no=("ref_no", "first"), amt_a=("amount", "sum")
    )
    b_grp = b.groupby("match_key", as_index=False).agg(
        party=("party", "first"), ref_no=("ref_no", "first"), amt_b=("amount", "sum")
    )

    m = pd.merge(a_grp, b_grp, on="match_key", how="outer", suffixes=("_a", "_b"))
    m["party"] = m["party_a"].fillna(m["party_b"]).fillna("")
    m["ref_no"] = m["ref_no_a"].fillna(m["ref_no_b"]).fillna("")
    m["amt_a"] = m["amt_a"].fillna(0.0).round(2)
    m["amt_b"] = m["amt_b"].fillna(0.0).round(2)
    m["diff"] = (m["amt_a"] - m["amt_b"]).round(2)

    matched = m[(m["amt_a"] != 0) & (m["amt_b"] != 0) & (m["diff"].abs() < 0.01)]
    mismatch = m[(m["amt_a"] != 0) & (m["amt_b"] != 0) & (m["diff"].abs() >= 0.01)]
    only_a = m[(m["amt_a"] != 0) & (m["amt_b"] == 0)]
    only_b = m[(m["amt_b"] != 0) & (m["amt_a"] == 0)]

    party_sum = (
        m.groupby("party", as_index=False)[["amt_a", "amt_b", "diff"]]
        .sum()
        .round(2)
        .sort_values(by="diff", ascending=False)
    )

    dates_all = [d for d in list(a["date"]) + list(b["date"]) if d]
    date_range = f"{min(dates_all)} to {max(dates_all)}" if dates_all else "Not detected"
    net_diff = round(float(a["amount"].sum() - b["amount"].sum()), 2)

    summary = pd.DataFrame([
        {"Item": "Firm", "Value": selected_firm},
        {"Item": "Auto-Detected Mode", "Value": reco_mode},
        {"Item": "File A Reader", "Value": f"{name_a} ({mode_a})"},
        {"Item": "File B Reader", "Value": f"{name_b} ({mode_b})"},
        {"Item": "Date Range", "Value": date_range},
        {"Item": "Applied Cutoff Date", "Value": firm_rules.get("cutoff_date") or "None"},
        {"Item": "Applied Custom Rules", "Value": len(firm_rules.get("custom_rules", []))},
        {"Item": "Basis", "Value": "Python First (0 AI if local) + Firm rules.json"},
        {"Item": "Total A", "Value": round(float(a["amount"].sum()), 2)},
        {"Item": "Total B", "Value": round(float(b["amount"].sum()), 2)},
        {"Item": "Net Diff (A - B)", "Value": net_diff},
        {"Item": "Matched Rows", "Value": len(matched)},
        {"Item": "Mismatch Rows", "Value": len(mismatch)},
        {"Item": "Only in A", "Value": len(only_a)},
        {"Item": "Only in B", "Value": len(only_b)},
    ])

    st.success(
        f"Auto Mode: **{reco_mode}** | A: `{mode_a}` | B: `{mode_b}` | Net Diff: **{net_diff:,.2f}**"
    )

    tab1, tab2, tab3, tab4, tab5 = st.tabs([
        "Party Summary", "Mismatch", "Only in A", "Only in B", "Matched"
    ])
    with tab1:
        st.dataframe(party_sum, use_container_width=True)
    with tab2:
        st.dataframe(mismatch, use_container_width=True)
    with tab3:
        st.dataframe(only_a, use_container_width=True)
    with tab4:
        st.dataframe(only_b, use_container_width=True)
    with tab5:
        st.dataframe(matched, use_container_width=True)

    out_buf = io.BytesIO()
    with pd.ExcelWriter(out_buf, engine="openpyxl") as writer:
        summary.to_excel(writer, sheet_name="Summary", index=False)
        party_sum.to_excel(writer, sheet_name="Party_Summary", index=False)
        mismatch.to_excel(writer, sheet_name="Mismatch", index=False)
        only_a.to_excel(writer, sheet_name="Only_in_A", index=False)
        only_b.to_excel(writer, sheet_name="Only_in_B", index=False)
        matched.to_excel(writer, sheet_name="Matched", index=False)
        df_a_raw.to_excel(writer, sheet_name="File_A_Raw", index=False)
        df_b_raw.to_excel(writer, sheet_name="File_B_Raw", index=False)
        style_workbook(writer)

    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    out_name = f"{safe_name(selected_firm)}_{reco_mode.replace(' ', '_')}_{stamp}.xlsx"
    out_bytes = out_buf.getvalue()

    if save_to_output_folder:
        out_path = firm_dir / "05_Output" / out_name
        out_path.write_bytes(out_bytes)
        st.info(f"Saved automatically to: `{out_path}`")

    st.download_button(
        f"Download {out_name}",
        data=out_bytes,
        file_name=out_name,
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        use_container_width=True,
    )


# ---------------------------------------------------------------------------
# Main UI Tabs
# ---------------------------------------------------------------------------
st.title("TaxOne Pro v2 — Folder AI Accountant")
st.caption(
    f"Active Firm: **{selected_firm}** | "
    f"AI: **{provider_name}** (`{active_model_id or 'select model'}`) | "
    "Pehle Python/Local OCR (0 AI) → Na ho tabhi AI Fallback"
)

main_tab_ai, main_tab_folder, main_tab_upload, main_tab_memory = st.tabs([
    "💬 Smart Assistant (Auto Python/OCR + AI)",
    "📁 Auto Folder Scan & Run",
    "⬆️ Quick Reco (2 Files)",
    "🧠 Firm Memory (rules.json)",
])

with main_tab_ai:
    st.subheader("Smart Assistant — Pehle Python/OCR, Phir Universal AI")
    st.caption(
        "1 file par Party-wise Summary / Total (0 AI tokens) aur 2 files par Auto Reconciliation — "
        "dono pehle Python se chalenge."
    )

    ai_files = st.file_uploader(
        "Files upload karein (PDF, Excel, CSV, JSON, Photo) — 1 ya zyada",
        type=["pdf", "xlsx", "xls", "csv", "json", "png", "jpg", "jpeg", "webp"],
        accept_multiple_files=True,
        key="ai_files",
    )

    ai_prompt = st.text_area(
        "Kya karna hai? (Hindi ya English mein likhein — 2 files ke liye khali bhi chhod sakte hain)",
        placeholder=(
            "Example:\n"
            "- isme b2b ki detail ko party wise karo aur total likho\n"
            "- 3 file ko excel me bana do\n"
            "- Dono files match karo aur mismatch nikalo"
        ),
        height=120,
        key="ai_prompt",
    )

    if st.button("🚀 Run (Auto Python/OCR → AI)", type="primary", use_container_width=True):
        files_list = ai_files or []
        prompt_text = ai_prompt.strip()

        if len(files_list) == 1:
            handled_locally = False
            with st.spinner("Pehle Python se file analyze ki ja rahi hai (0 AI tokens)..."):
                try:
                    handled_locally = run_single_file_python_summary(
                        files_list[0].name,
                        files_list[0].getvalue(),
                        prompt_text,
                        firm_rules,
                    )
                except Exception as py_exc:
                    st.warning(f"Local Python analysis nahi ho paya ({py_exc}). Ab AI try kar raha hai...")

            if not handled_locally:
                if not prompt_text:
                    st.warning("Neeche box mein likhein ki kya karna hai.")
                else:
                    with st.spinner(f"{provider_name} ({active_model_id}) aapki file padh raha hai..."):
                        try:
                            parsed_texts = []
                            try:
                                df_local, eng = load_bytes_file(files_list[0].name, files_list[0].getvalue(), prompt_text)
                                parsed_texts.append(df_local.to_csv(index=False))
                                st.caption(f"Reader used: {files_list[0].name} → `{eng}`")
                            except Exception:
                                parsed_texts.append("")
                                st.caption(f"Reader used: {files_list[0].name} → `direct-to-ai`")

                            ans_text, extracted_tables, used_ai = call_universal_assistant(
                                files_list, parsed_texts, prompt_text, firm_rules
                            )
                            st.caption(f"AI used: `{used_ai}`")
                            st.markdown("### Jawab / Result")
                            st.markdown(ans_text)

                            if extracted_tables:
                                buf = io.BytesIO()
                                with pd.ExcelWriter(buf, engine="openpyxl") as writer:
                                    for idx, df_t in enumerate(extracted_tables, 1):
                                        df_t.to_excel(writer, sheet_name=f"Table_{idx}", index=False)
                                    style_workbook(writer)
                                stamp = datetime.now().strftime("%Y%m%d_%H%M")
                                out_name = f"{safe_name(selected_firm)}_AI_Result_{stamp}.xlsx"
                                st.download_button(
                                    f"📥 Download Excel ({out_name})",
                                    data=buf.getvalue(),
                                    file_name=out_name,
                                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                    use_container_width=True,
                                )
                        except Exception as exc:
                            st.error(f"AI Error: {exc}")

        elif len(files_list) == 2 and is_reco_intent(prompt_text, len(files_list)):
            with st.spinner("Auto-detecting both files & running Python/OCR first (0 AI tokens if possible)..."):
                try:
                    run_reconciliation(
                        files_list[0].name,
                        files_list[0].getvalue(),
                        files_list[1].name,
                        files_list[1].getvalue(),
                        prompt_text,
                    )
                except Exception as py_exc:
                    st.warning(f"Local Python matching nahi ho payi ({py_exc}). Ab AI try kar raha hai...")
                    try:
                        ans_text, extracted_tables, used_ai = call_universal_assistant(
                            files_list, ["", ""], prompt_text or "Compare both files and list mismatches.", firm_rules
                        )
                        st.caption(f"AI used: `{used_ai}`")
                        st.markdown(ans_text)
                        if extracted_tables:
                            buf = io.BytesIO()
                            with pd.ExcelWriter(buf, engine="openpyxl") as writer:
                                for idx, df_t in enumerate(extracted_tables, 1):
                                    df_t.to_excel(writer, sheet_name=f"Table_{idx}", index=False)
                                style_workbook(writer)
                            stamp = datetime.now().strftime("%Y%m%d_%H%M")
                            st.download_button(
                                "📥 Download AI Excel Result",
                                data=buf.getvalue(),
                                file_name=f"{safe_name(selected_firm)}_AI_Reco_{stamp}.xlsx",
                                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                use_container_width=True,
                            )
                    except Exception as ai_exc:
                        st.error(f"AI Error: {ai_exc}")

        else:
            if not prompt_text:
                st.warning("Neeche box mein likhein ki kya karna hai.")
            else:
                with st.spinner("Pehle Python/Local OCR se file padhi ja rahi hai, phir AI jawab dega..."):
                    try:
                        parsed_texts = []
                        engines_used = []
                        for uf in files_list:
                            try:
                                df_local, eng = load_bytes_file(uf.name, uf.getvalue(), prompt_text)
                                parsed_texts.append(df_local.to_csv(index=False))
                                engines_used.append(f"{uf.name} → `{eng}`")
                            except Exception:
                                parsed_texts.append("")
                                engines_used.append(f"{uf.name} → `direct-to-ai`")

                        if engines_used:
                            st.caption("Readers used: " + " | ".join(engines_used))

                        ans_text, extracted_tables, used_ai = call_universal_assistant(
                            files_list, parsed_texts, prompt_text, firm_rules
                        )
                        st.caption(f"AI used: `{used_ai}`")
                        st.markdown("### Jawab / Result")
                        st.markdown(ans_text)

                        if extracted_tables:
                            buf = io.BytesIO()
                            with pd.ExcelWriter(buf, engine="openpyxl") as writer:
                                for idx, df_t in enumerate(extracted_tables, 1):
                                    df_t.to_excel(writer, sheet_name=f"Table_{idx}", index=False)
                                style_workbook(writer)
                            stamp = datetime.now().strftime("%Y%m%d_%H%M")
                            out_name = f"{safe_name(selected_firm)}_AI_Result_{stamp}.xlsx"
                            st.download_button(
                                f"📥 Download Excel ({out_name})",
                                data=buf.getvalue(),
                                file_name=out_name,
                                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                use_container_width=True,
                            )
                    except Exception as exc:
                        st.error(f"Error: {exc}")

with main_tab_folder:
    st.subheader("Folder Auto-Scanner")
    st.caption(f"Place files inside `{firm_dir}` subfolders and click Run.")

    f_books = list_files_in_subfolder(firm_dir / "01_Books")
    f_2b = list_files_in_subfolder(firm_dir / "02_GSTR_2B")
    f_bank = list_files_in_subfolder(firm_dir / "03_Bank")
    f_challans = list_files_in_subfolder(firm_dir / "04_Challans")

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("01_Books", len(f_books))
    c2.metric("02_GSTR_2B", len(f_2b))
    c3.metric("03_Bank", len(f_bank))
    c4.metric("04_Challans", len(f_challans))

    all_folder_files = f_books + f_2b + f_bank + f_challans
    if len(all_folder_files) >= 2:
        labels = [f"{p.parent.name}/{p.name}" for p in all_folder_files]
        col_a, col_b, col_m = st.columns([2, 2, 1])
        with col_a:
            idx_a = st.selectbox("Folder File A", range(len(all_folder_files)), format_func=lambda i: labels[i], index=0)
        with col_b:
            idx_b = st.selectbox("Folder File B", range(len(all_folder_files)), format_func=lambda i: labels[i], index=1)
        with col_m:
            folder_cmd = st.text_input("Mode (optional)", placeholder="auto / 2b / bank", key="folder_cmd")

        if st.button("Scan Folder & Run Reconciliation", type="primary", use_container_width=True):
            with st.spinner("Reading folder files and applying firm rules.json..."):
                try:
                    pa, pb = all_folder_files[idx_a], all_folder_files[idx_b]
                    run_reconciliation(pa.name, pa.read_bytes(), pb.name, pb.read_bytes(), folder_cmd)
                except Exception as exc:
                    st.error(str(exc))
    else:
        st.info(
            "Kam se kam 2 files is firm ke subfolders (`01_Books`, `02_GSTR_2B`, `03_Bank`, `04_Challans`) "
            "mein daal dein, ya 'Smart Assistant' tab use karein."
        )

with main_tab_upload:
    st.subheader("Direct Upload (Quick Reco)")
    u1, u2, u3 = st.columns([2, 2, 1])
    with u1:
        file_a = st.file_uploader(
            "File A (Books / Ledger / Challan / Bank)",
            type=["pdf", "xlsx", "xls", "csv", "json", "png", "jpg", "jpeg", "webp"],
        )
    with u2:
        file_b = st.file_uploader(
            "File B (2B / Party / Challan / Bank)",
            type=["pdf", "xlsx", "xls", "csv", "json", "png", "jpg", "jpeg", "webp"],
        )
    with u3:
        upload_cmd = st.text_input("Mode (optional)", placeholder="bank / 2b / challan", key="upload_cmd")

    if file_a and file_b:
        if st.button("Run Direct Reconciliation", type="primary", use_container_width=True):
            with st.spinner("Reconciling with firm rules.json..."):
                try:
                    run_reconciliation(file_a.name, file_a.getvalue(), file_b.name, file_b.getvalue(), upload_cmd)
                except Exception as exc:
                    st.error(str(exc))

with main_tab_memory:
    st.subheader(f"Remembered Rules for {selected_firm}")
    st.caption(f"Stored permanently in `{firm_dir / 'rules.json'}` — ek baar save karein, har baar apply hoga.")

    cutoff_val = st.text_input(
        "Cutoff Date (optional, e.g. 2026-06-30 or 30-06-2026)",
        value=firm_rules.get("cutoff_date", ""),
        help="Entries after this date will be ignored automatically.",
    )
    split_val = st.checkbox(
        "Merge Split Payments (group by Party/Ref before comparing)",
        value=bool(firm_rules.get("split_payment_merge", True)),
    )
    notes_val = st.text_area(
        "General Firm Notes / Instructions",
        value=firm_rules.get("notes", ""),
        height=100,
    )

    aliases_text_default = "\n".join(
        f"{k} => {v}" for k, v in (firm_rules.get("party_aliases") or {}).items()
    )
    aliases_text = st.text_area(
        "Party Name Aliases (one per line: `Old Name => Exact Tally Name`)",
        value=aliases_text_default,
        height=100,
    )

    new_rule = st.text_input("Add New Custom Rule (optional)", placeholder="e.g. Ignore cash rounding below Rs 2")

    if st.button("Save Firm Memory (rules.json)", type="primary"):
        parsed_aliases = {}
        for line in aliases_text.splitlines():
            if "=>" in line:
                k, v = line.split("=>", 1)
                if k.strip() and v.strip():
                    parsed_aliases[k.strip()] = v.strip()

        custom_rules = list(firm_rules.get("custom_rules", []))
        if new_rule.strip():
            custom_rules.append(new_rule.strip())

        updated = {
            "firm_name": selected_firm,
            "cutoff_date": cutoff_val.strip(),
            "split_payment_merge": split_val,
            "notes": notes_val.strip(),
            "party_aliases": parsed_aliases,
            "custom_rules": custom_rules,
        }
        save_firm_rules(firm_dir, updated)
        st.success(f"Rules saved to `{firm_dir / 'rules.json'}`!")
        st.rerun()

    if firm_rules.get("custom_rules"):
        st.write("**Saved Custom Rules:**")
        for i, r in enumerate(firm_rules["custom_rules"], 1):
            st.write(f"{i}. {r}")
