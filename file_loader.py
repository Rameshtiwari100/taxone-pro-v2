import base64
import io
import json
import re
from datetime import datetime
from pathlib import Path

import pandas as pd
import pdfplumber
import streamlit as st
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from ai_runner import call_openai_compatible_chat, strip_json_fences


def safe_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", (name or "My_Firm").strip()).strip("_") or "My_Firm"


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
        for pr in ["b2b", "b2ba", "b2b-cdnr", "cdnr", "purchase", "ledger", "bank", "statement", "sheet1"]:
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
    best_row, best_score = 0, 0
    for r_idx in range(min(15, len(raw))):
        row_text = " ".join(norm_text(x).lower() for x in raw.iloc[r_idx].tolist())
        score = sum(1 for kw in header_keywords if kw in row_text)
        if score > best_score:
            best_score, best_row = score, r_idx

    if best_score >= 2 and best_row + 1 < len(raw):
        next_text = " ".join(norm_text(x).lower() for x in raw.iloc[best_row + 1].tolist())
        next_score = sum(
            1 for kw in ["invoice number", "invoice date", "invoice value", "integrated tax", "central tax", "state/ut tax", "cess"]
            if kw in next_text
        )
        if next_score >= 2:
            headers = [
                norm_text(raw.iat[best_row + 1, c]) or norm_text(raw.iat[best_row, c]) or f"col_{c + 1}"
                for c in range(raw.shape[1])
            ]
            data_df = raw.iloc[best_row + 2:].copy()
        else:
            headers = [norm_text(x) or f"col_{i + 1}" for i, x in enumerate(raw.iloc[best_row].tolist())]
            data_df = raw.iloc[best_row + 1:].copy()
    else:
        return pd.read_excel(xls, sheet_name=chosen_sheet), f"excel-local [sheet: {chosen_sheet}]"

    seen, uniq_headers = {}, []
    for h in headers:
        cnt = seen.get(h, 0)
        uniq_headers.append(f"{h}_{cnt}" if cnt > 0 else h)
        seen[h] = cnt + 1
    data_df.columns = uniq_headers
    return data_df.dropna(how="all").reset_index(drop=True), f"excel-local [sheet: {chosen_sheet}]"


def parse_gstr2b_json(raw_bytes: bytes) -> pd.DataFrame:
    data = json.loads(raw_bytes.decode("utf-8", errors="ignore"))
    rows = []
    b2b = data.get("data", {}).get("docdata", {}).get("b2b", []) if isinstance(data, dict) else []
    if b2b:
        for sup in b2b:
            gstin, party = sup.get("ctin", ""), sup.get("trdnm", "") or sup.get("ctin", "")
            for inv in sup.get("inv", []):
                taxable = igst = cgst = sgst = cess = 0.0
                for it in inv.get("items", []):
                    det = it.get("itm_det", it) if isinstance(it, dict) else {}
                    taxable += parse_num(det.get("txval", 0))
                    igst += parse_num(det.get("igst", 0))
                    cgst += parse_num(det.get("cgst", 0))
                    sgst += parse_num(det.get("sgst", 0))
                    cess += parse_num(det.get("cess", 0))
                val = parse_num(inv.get("val", 0))
                rows.append({
                    "date": inv.get("dt", ""),
                    "ref_no": inv.get("inum", ""),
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
                texts.append(pytesseract.image_to_string(page.to_image(resolution=200).original))
    else:
        texts.append(pytesseract.image_to_string(Image.open(io.BytesIO(file_bytes))))
    rows = [
        [p.strip() for p in re.split(r"\s{2,}|\t|\s\|\s", norm_text(ln)) if p.strip()]
        for blk in texts
        for ln in blk.splitlines()
        if norm_text(ln)
    ]
    if not rows:
        raise ValueError("Tesseract extracted no readable text.")
    w = max(len(r) for r in rows)
    return pd.DataFrame([r + [""] * (w - len(r)) for r in rows], columns=[f"col_{i+1}" for i in range(w)])


def ocr_with_universal_ai(file_bytes: bytes, mime_type: str, ai_cfg: dict) -> pd.DataFrame:
    provider = ai_cfg.get("provider", "")
    api_key = ai_cfg.get("api_key", "")
    base_url = ai_cfg.get("base_url", "")
    model_id = ai_cfg.get("model_id", "")

    prompt = (
        "Extract ALL transaction rows from this document as a JSON array of objects with keys: "
        "date, ref_no, party, debit, credit, amount, gstin. Return ONLY valid JSON."
    )
    b64 = base64.b64encode(file_bytes).decode("utf-8")
    data_url = f"data:{mime_type};base64,{b64}"
    if provider == "Google Gemini (AI Studio)":
        from google import genai
        from google.genai import types
        client = genai.Client(api_key=api_key.strip())
        resp = client.models.generate_content(
            model=model_id,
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
            base_url=base_url,
            api_key=api_key,
            model_id=model_id,
            temperature=0.1,
        )
        rows = json.loads(strip_json_fences(raw_out))
    if not isinstance(rows, list):
        raise ValueError("AI OCR did not return a JSON list.")
    return pd.DataFrame(rows)


def ocr_fallback_chain(file_bytes: bytes, mime_type: str, is_pdf: bool, ai_cfg: dict) -> tuple[pd.DataFrame, str]:
    errors = []
    if ai_cfg.get("use_tesseract", True):
        try:
            df = ocr_with_local_tesseract(file_bytes, is_pdf=is_pdf)
            if len(df) >= 2:
                return df, "local-tesseract-ocr (0 AI tokens)"
        except Exception as exc:
            errors.append(f"Tesseract: {exc}")
    if ai_cfg.get("api_key", "").strip() or "localhost" in ai_cfg.get("base_url", ""):
        try:
            return (
                ocr_with_universal_ai(file_bytes, mime_type, ai_cfg),
                f"ai-ocr ({ai_cfg.get('provider')} / {ai_cfg.get('model_id')})",
            )
        except Exception as exc:
            errors.append(f"{ai_cfg.get('provider')}: {exc}")
    raise RuntimeError(
        "Scanned/photo file पढ़ी नहीं जा सकी। "
        + (" | ".join(errors) if errors else "कृपया साइडबार में AI Key डालें।")
    )


def load_bytes_file(filename: str, raw_bytes: bytes, prompt_text: str = "", ai_cfg: dict = None) -> tuple[pd.DataFrame, str]:
    ai_cfg = ai_cfg or {}
    name = filename.lower()
    if name.endswith(".json"):
        return parse_gstr2b_json(raw_bytes), "json-local (0 AI)"
    if name.endswith(".csv"):
        return pd.read_csv(io.BytesIO(raw_bytes)), "csv-local (0 AI)"
    if name.endswith((".xlsx", ".xls")):
        return smart_read_excel(raw_bytes, prompt_text)
    if name.endswith((".png", ".jpg", ".jpeg", ".webp")):
        mime = "image/png" if name.endswith(".png") else ("image/webp" if name.endswith(".webp") else "image/jpeg")
        return ocr_fallback_chain(raw_bytes, mime_type=mime, is_pdf=False, ai_cfg=ai_cfg)

    rows = []
    with pdfplumber.open(io.BytesIO(raw_bytes)) as pdf:
        for page in pdf.pages:
            tables = page.extract_tables() or []
            # If SAP/ERP PDF puts many lines inside one table cell (\n), use line-by-line text instead
            has_multiline_cells = any(
                isinstance(c, str) and "\n" in c.strip()
                for tbl in tables for r in tbl for c in r if c
            )
            if tables and not has_multiline_cells:
                for tbl in tables:
                    for r in tbl:
                        cleaned = [norm_text(c) for c in r]
                        if any(cleaned):
                            rows.append(cleaned)
            else:
                text = page.extract_text(layout=False) or ""
                for line in text.splitlines():
                    line = norm_text(line)
                    if line:
                        parts = [x.strip() for x in re.split(r"\s{2,}|\t|\s\|\s", line) if x.strip()]
                        rows.append(parts if len(parts) > 1 else [line])

    if len(rows) >= 2:
        w = max(len(r) for r in rows)
        padded = [r + [""] * (w - len(r)) for r in rows]
        header = [h if h else f"col_{i+1}" for i, h in enumerate(padded[0])]
        seen, uniq_header = {}, []
        for h in header:
            cnt = seen.get(h, 0)
            uniq_header.append(f"{h}_{cnt}" if cnt > 0 else h)
            seen[h] = cnt + 1
        return pd.DataFrame(padded[1:], columns=uniq_header), "pdf-text-local (0 AI)"

    return ocr_fallback_chain(raw_bytes, mime_type="application/pdf", is_pdf=True, ai_cfg=ai_cfg)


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
            cell.fill, cell.font, cell.border = header_fill, header_font, border
            cell.alignment = Alignment(horizontal="center", vertical="center")
            max_len = len(str(cell.value or ""))
            for row_idx in range(2, min(ws.max_row + 1, 200)):
                val = ws.cell(row=row_idx, column=col_idx).value
                if val is not None:
                    max_len = max(max_len, len(str(val)))
                    ws.cell(row=row_idx, column=col_idx).border = border
            ws.column_dimensions[get_column_letter(col_idx)].width = min(max(max_len + 3, 12), 45)


def export_all_files_to_excel_zero_ai(files_list: list, prompt_text: str, selected_firm: str, ai_cfg: dict = None):
    p = (prompt_text or "").lower()
    merge_words = [
        "merge", "combine", "ek sath", "ek saath", "eksath",
        "jod", "mila", "single sheet", "one sheet", "ek sheet",
        "all in one", "एक साथ", "जोड़", "मिला"
    ]
    should_merge = any(w in p for w in merge_words)

    buf = io.BytesIO()
    used_readers = []
    preview_dfs = []
    all_dfs = []

    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        for i, uf in enumerate(files_list, 1):
            df_out, eng = load_bytes_file(uf.name, uf.getvalue(), prompt_text, ai_cfg=ai_cfg)
            used_readers.append(f"{uf.name} → `{eng}`")

            if should_merge:
                df_copy = df_out.copy()
                df_copy.insert(0, "Source_File", uf.name)
                all_dfs.append(df_copy)
            else:
                base_name = re.sub(r'[\\/*?:\[\]]', "_", Path(uf.name).stem)[:27]
                sheet_name = f"{i}_{base_name}"[:31]
                df_out.to_excel(writer, sheet_name=sheet_name, index=False)
                preview_dfs.append((sheet_name, df_out))

        if should_merge and all_dfs:
            combined_df = pd.concat(all_dfs, ignore_index=True, sort=False)
            combined_df.to_excel(writer, sheet_name="Combined_Data", index=False)
            preview_dfs.append(("Combined_Data", combined_df))

        style_workbook(writer)

    mode_label = "एक ही शीट (Combined_Data) में जोड़ दी गई हैं" if should_merge else "अलग-अलग शीट में बदल दी गई हैं"
    st.success(f"{len(files_list)} फ़ाइलें {mode_label}! (**0 AI tokens / ₹0 खर्च**)")
    st.caption("Readers used: " + " | ".join(used_readers))

    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    out_name = f"{safe_name(selected_firm)}_{'Combined' if should_merge else 'All_Files'}_{stamp}.xlsx"
    st.download_button(
        f"📥 Download Excel ({out_name})",
        data=buf.getvalue(),
        file_name=out_name,
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        use_container_width=True,
    )
    for sname, df_p in preview_dfs:
        with st.expander(f"Preview: {sname} ({len(df_p)} rows)"):
            st.dataframe(df_p.head(50), use_container_width=True)

