import difflib
import io
import json
import re
from datetime import datetime

import pandas as pd
import streamlit as st

from ai_core import call_ai_chat, call_ai_vision, norm_text, parse_num, read_any_file, style_excel


def _norm_item(text: str) -> str:
    """नाम और ग्राम/किलो/लीटर पैटर्न को एक जैसा बनाता है ताकि सटीक मैच हो।"""
    s = (text or "").lower()
    s = re.sub(r"\b(\d+)\s*(gms?|grams?|gr)\b", r"\1g", s)
    s = re.sub(r"\b(\d+)\s*(kgs?|kilos?)\b", r"\1kg", s)
    s = re.sub(r"\b(\d+)\s*(mls?)\b", r"\1ml", s)
    s = re.sub(r"\b(\d+)\s*(ltrs?|litres?|liters?)\b", r"\1l", s)
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _match_stock_item(bill_item: str, stock_list: list[str]) -> dict:
    """Python से स्टॉक मैचिंग + टॉप 4 सजेशन + हिंदी डिस्क्रिप्शन।"""
    b_norm = _norm_item(bill_item)
    b_tokens = set(b_norm.split())
    b_weights = set(re.findall(r"\b\d+(?:g|kg|ml|l|pcs|tab|cap)\b", b_norm))

    scored = []
    for st_name in stock_list:
        s_norm = _norm_item(st_name)
        if not s_norm:
            continue
        seq_score = difflib.SequenceMatcher(None, b_norm, s_norm).ratio()
        s_tokens = set(s_norm.split())
        tok_score = len(b_tokens & s_tokens) / max(len(b_tokens | s_tokens), 1)
        s_weights = set(re.findall(r"\b\d+(?:g|kg|ml|l|pcs|tab|cap)\b", s_norm))
        w_bonus = 0.15 if (b_weights and b_weights == s_weights) else (-0.15 if (b_weights and s_weights and b_weights != s_weights) else 0.0)
        final_score = round(min(1.0, max(0.0, (seq_score * 0.55) + (tok_score * 0.45) + w_bonus)), 3)
        if final_score >= 0.42:
            scored.append((final_score, st_name))

    scored.sort(key=lambda x: x[0], reverse=True)
    top_matches = scored[:4]

    if not top_matches:
        return {
            "Status": "New Item (Create)",
            "Final_Stock_Item": bill_item,
            "Suggestions": "-",
            "Description": f"बिल में '{bill_item}' पाया गया, स्टॉक में कोई मिलता-जुलता आइटम नहीं मिला। नया आइटम क्रिएट करें।",
        }

    best_score, best_name = top_matches[0]
    sug_list = [f"{nm} ({int(sc*100)}%)" for sc, nm in top_matches]
    sug_str = " | ".join(sug_list)

    if best_score >= 0.85 and (len(top_matches) == 1 or (best_score - top_matches[1][0]) >= 0.12):
        return {
            "Status": "Auto Matched",
            "Final_Stock_Item": best_name,
            "Suggestions": sug_str,
            "Description": f"बिल में '{bill_item}' पाया गया और स्टॉक में '{best_name}' से सीधा मैच हो गया।",
        }
    else:
        return {
            "Status": "Check Suggestion",
            "Final_Stock_Item": best_name,
            "Suggestions": sug_str,
            "Description": f"बिल में '{bill_item}' पाया गया और स्टॉक में ये मिलते-जुलते आइटम मिले: {', '.join(nm for _, nm in top_matches)} — इनमें से कौन-सा रखना है चुनें।",
        }


def render_purchase_ocr_tab(ai_cfg: dict):
    st.subheader("6) Purchase Bill OCR → Stock Mapping & Excel")
    st.caption("AI फ़ोटो/PDF से बिल पढ़ेगा → Python स्टॉक से पैटर्न/ग्राम मैच करके सजेशन व कैलकुलेशन करेगा")

    c1, c2 = st.columns(2)
    f_bill = c1.file_uploader("1. Purchase Bill अपलोड करें (Photo / PDF)", type=["jpg", "jpeg", "png", "webp", "pdf"], key="po_bill")
    f_stk = c2.file_uploader("2. Available Stock Sheet (Tally / Marg Excel)", type=["xlsx", "xls", "csv"], key="po_stk")

    if f_bill and f_stk and st.button("📸 Scan Bill & Map Stock", type="primary", use_container_width=True):
        df_stk = read_any_file(f_stk.name, f_stk.getvalue())
        sl = {c: str(c).lower() for c in df_stk.columns}
        item_col = next((c for c, l in sl.items() if any(k in l for k in ["item", "product", "particular", "name", "stock"])), df_stk.columns[0])
        stock_list = sorted({norm_text(x) for x in df_stk[item_col].dropna().tolist() if norm_text(x)})

        ocr_prompt = (
            "Extract all line items from this Indian GST Purchase Bill. "
            "Return ONLY a valid JSON object with keys: "
            "`party_name`, `invoice_no`, `invoice_date`, and `items` (list of objects with keys: "
            "`bill_item`, `hsn`, `qty`, `rate`, `disc_pct`, `gst_pct`). "
            "Keep numbers numeric. No markdown explanation."
        )

        with st.spinner("AI बिल पढ़ रहा है (OCR) और Python स्टॉक से मैच कर रहा है..."):
            try:
                if f_bill.name.lower().endswith(".pdf"):
                    pdf_df = read_any_file(f_bill.name, f_bill.getvalue())
                    raw_txt = pdf_df.to_csv(index=False)[:15000]
                    ai_res = call_ai_chat([{"role": "user", "content": ocr_prompt + "\n\nBill Text:\n" + raw_txt}], ai_cfg, temperature=0.0)
                else:
                    mime = f_bill.type or "image/jpeg"
                    ai_res = call_ai_vision(ocr_prompt, f_bill.getvalue(), mime, ai_cfg)

                m = re.search(r"\{.*\}", ai_res, flags=re.S)
                parsed = json.loads(m.group(0) if m else ai_res)
                items = parsed.get("items", [])
                if not items:
                    st.error("बिल से आइटम नहीं निकल सके। साफ़ फ़ोटो या दूसरा Vision मॉडल (जैसे Gemini Flash / GPT-4o-mini) चुनें।")
                    return

                rows = []
                for it in items:
                    b_item = norm_text(it.get("bill_item", ""))
                    qty = parse_num(it.get("qty", 0))
                    rate = parse_num(it.get("rate", 0))
                    disc_p = parse_num(it.get("disc_pct", 0))
                    gst_p = parse_num(it.get("gst_pct", 0))

                    # Python Exact Calculations
                    gross = round(qty * rate, 2)
                    disc_amt = round(gross * (disc_p / 100.0), 2)
                    taxable = round(gross - disc_amt, 2)
                    gst_amt = round(taxable * (gst_p / 100.0), 2)
                    total = round(taxable + gst_amt, 2)

                    match_info = _match_stock_item(b_item, stock_list)
                    rows.append({
                        "Party_Name": parsed.get("party_name", ""),
                        "Invoice_No": parsed.get("invoice_no", ""),
                        "Invoice_Date": parsed.get("invoice_date", ""),
                        "Bill_Item_Name": b_item,
                        "Final_Stock_Item": match_info["Final_Stock_Item"],
                        "Match_Status": match_info["Status"],
                        "Stock_Suggestions": match_info["Suggestions"],
                        "Description": match_info["Description"],
                        "HSN": norm_text(it.get("hsn", "")),
                        "Qty": qty,
                        "Rate": rate,
                        "Disc_%": disc_p,
                        "Taxable_Value": taxable,
                        "GST_%": gst_p,
                        "GST_Amount": gst_amt,
                        "Total_Amount": total,
                    })

                st.session_state["po_mapped_df"] = pd.DataFrame(rows)
                st.success(f"कुल **{len(rows)}** आइटम पढ़े और स्टॉक से मैप किए गए! नीचे आप किसी भी आइटम का नाम एडिट/कन्फर्म कर सकते हैं।")
            except Exception as exc:
                st.error(f"OCR / Mapping Error: {exc}")

    if "po_mapped_df" in st.session_state and not st.session_state["po_mapped_df"].empty:
        st.markdown("### मैपिंग चेक और एडिट करें (Final_Stock_Item कॉलम में बदलाव कर सकते हैं)")
        edited_df = st.data_editor(st.session_state["po_mapped_df"], use_container_width=True, num_rows="dynamic")

        # Prepare clean Import-Ready sheet + Full Mapping Log sheet
        import_cols = ["Party_Name", "Invoice_No", "Invoice_Date", "Final_Stock_Item", "HSN", "Qty", "Rate", "Disc_%", "Taxable_Value", "GST_%", "GST_Amount", "Total_Amount"]
        import_df = edited_df[import_cols].rename(columns={"Final_Stock_Item": "Item_Name"})

        buf = io.BytesIO()
        with pd.ExcelWriter(buf, engine="openpyxl") as w:
            import_df.to_excel(w, sheet_name="Purchase_Import_Ready", index=False)
            edited_df.to_excel(w, sheet_name="Mapping_&_Suggestions", index=False)
            style_excel(w)

        out_name = f"Purchase_Mapped_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
        st.download_button(f"📥 Download Purchase Excel ({out_name})", buf.getvalue(), out_name, use_container_width=True)
