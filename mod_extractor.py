import io
import re
from datetime import datetime
from pathlib import Path

import pandas as pd
import pdfplumber
import streamlit as st

from ai_core import read_any_file, style_excel


def _extract_pdf_columns(raw_bytes: bytes) -> pd.DataFrame:
    """PDF के डेटा को अलग-अलग कॉलम में एक्सट्रैक्ट करता है।"""
    all_rows = []
    with pdfplumber.open(io.BytesIO(raw_bytes)) as pdf:
        for page in pdf.pages:
            tbl = page.extract_table({
                "vertical_strategy": "text",
                "horizontal_strategy": "text",
                "snap_tolerance": 3,
                "join_tolerance": 3,
                "intersection_tolerance": 3,
            })
            if not tbl:
                tbl = page.extract_table()
            if tbl:
                for r in tbl:
                    cleaned = [re.sub(r"\s+", " ", (c or "")).strip() for c in r]
                    if any(cleaned):
                        all_rows.append(cleaned)
    if not all_rows:
        return pd.DataFrame()

    max_w = max(len(r) for r in all_rows)
    padded = [r + [""] * (max_w - len(r)) for r in all_rows]
    df = pd.DataFrame(padded)
    df = df.loc[:, df.apply(lambda col: col.astype(str).str.strip().ne("").any())]

    kws = ["date", "dt", "particular", "debit", "credit", "balance", "invoice", "voucher", "doc", "gst", "amount"]
    best_r, best_s = 0, 0
    for i in range(min(12, len(df))):
        txt = " ".join(df.iloc[i].astype(str).str.lower())
        sc = sum(1 for k in kws if k in txt)
        if sc > best_s:
            best_s, best_r = sc, i

    if best_s >= 3:
        hdr = [c if c else f"Col_{idx+1}" for idx, c in enumerate(df.iloc[best_r].tolist())]
        seen, uniq = {}, []
        for h in hdr:
            cnt = seen.get(h, 0)
            uniq.append(f"{h}_{cnt}" if cnt else h)
            seen[h] = cnt + 1
        df = df.iloc[best_r + 1:].reset_index(drop=True)
        df.columns = uniq
    else:
        df.columns = [f"Col_{i+1}" for i in range(df.shape[1])]
    return df


def _df_to_pdf_bytes(df: pd.DataFrame, title: str) -> bytes:
    from fpdf import FPDF
    pdf = FPDF(orientation="L", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=10)
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 11)
    pdf.cell(0, 8, title[:80], ln=True)
    pdf.set_font("Helvetica", size=7)
    cols = list(df.columns)[:12]
    col_w = 275 / max(len(cols), 1)
    for c in cols:
        pdf.cell(col_w, 6, str(c)[:18], border=1)
    pdf.ln()
    for _, row in df.head(400).iterrows():
        for c in cols:
            txt = str(row[c]).encode("latin-1", "replace").decode("latin-1")[:18]
            pdf.cell(col_w, 5, txt, border=1)
        pdf.ln()
    return bytes(pdf.output())


def render_extractor_tab():
    st.subheader("4) PDF ↔ Excel Format Extractor")
    mode = st.radio("क्या करना है?", ["PDF → Excel", "Excel → PDF"], horizontal=True)

    if mode == "PDF → Excel":
        files = st.file_uploader("PDF फ़ाइलें अपलोड करें (1 या ज़्यादा)", type=["pdf"], accept_multiple_files=True, key="ex_pdf")
        out_style = st.radio("Excel आउटपुट फ़ॉर्मेट:", ["Single Sheet (सब एक साथ)", "Separate Tabs (हर फ़ाइल अलग शीट)"], horizontal=True)
        if files and st.button("📄 Convert PDF → Excel", type="primary", use_container_width=True):
            buf = io.BytesIO()
            dfs = []
            preview_df = None
            with pd.ExcelWriter(buf, engine="openpyxl") as w:
                for i, uf in enumerate(files, 1):
                    df = _extract_pdf_columns(uf.getvalue())
                    if df.empty:
                        df = read_any_file(uf.name, uf.getvalue())
                    if preview_df is None:
                        preview_df = df
                    if out_style.startswith("Single"):
                        df.insert(0, "Source_File", uf.name)
                        dfs.append(df)
                    else:
                        sname = re.sub(r'[\\/*?:\[\]]', "_", f"{i}_{Path(uf.name).stem}")[:31]
                        df.to_excel(w, sheet_name=sname, index=False)
                if dfs:
                    combined = pd.concat(dfs, ignore_index=True)
                    combined.to_excel(w, sheet_name="Combined_Data", index=False)
                    preview_df = combined
                style_excel(w)
            out_name = f"Extracted_PDFs_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
            st.success("PDF से कॉलम-वाइज Excel तैयार हो गया!")
            if preview_df is not None:
                st.dataframe(preview_df.head(50), use_container_width=True)
            st.download_button(f"📥 Download Excel ({out_name})", buf.getvalue(), out_name, use_container_width=True)
    else:
        f_xl = st.file_uploader("Excel फ़ाइल अपलोड करें", type=["xlsx", "xls", "csv"], key="ex_xl")
        if f_xl and st.button("📑 Convert Excel → PDF", type="primary", use_container_width=True):
            df = read_any_file(f_xl.name, f_xl.getvalue())
            pdf_bytes = _df_to_pdf_bytes(df, Path(f_xl.name).stem)
            out_name = f"{Path(f_xl.name).stem}.pdf"
            st.success("Excel से PDF तैयार हो गया!")
            st.download_button(f"📥 Download PDF ({out_name})", pdf_bytes, out_name, mime="application/pdf", use_container_width=True)
