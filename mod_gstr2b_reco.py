import io
import re
from datetime import datetime

import pandas as pd
import streamlit as st

from ai_core import norm_text, parse_date_str, parse_num, read_any_file, style_excel


def _prep_gst(df: pd.DataFrame) -> pd.DataFrame:
    cl = {c: str(c).lower().strip() for c in df.columns}
    pick = lambda ks: next((c for c, lc in cl.items() if any(k in lc for k in ks)), None)

    c_party = pick(["trade/legal", "particulars", "party", "supplier", "name"])
    c_gstin = pick(["gstin/uin", "gstin of supplier", "gstin"])
    c_date = pick(["invoice date", "date", "dt"])
    c_bill = pick(["invoice number", "voucher no", "bill no", "inv", "vch", "ref"])
    c_tax = pick(["taxable value", "taxable", "value"])
    c_igst = pick(["integrated tax", "igst"])
    c_cgst = pick(["central tax", "cgst"])
    c_sgst = pick(["state/ut tax", "sgst"])

    o = pd.DataFrame(index=df.index)
    o["Party"] = df[c_party].fillna("").astype(str).map(norm_text) if c_party else ""
    o["GSTIN"] = df[c_gstin].fillna("").astype(str).map(norm_text).str.upper() if c_gstin else ""
    o["Date"] = df[c_date].fillna("").astype(str).map(parse_date_str) if c_date else ""
    o["Bill_No"] = df[c_bill].fillna("").astype(str).map(norm_text) if c_bill else ""
    o["Taxable"] = df[c_tax].map(parse_num).round(2) if c_tax else 0.0
    o["IGST"] = df[c_igst].map(parse_num).round(2) if c_igst else 0.0
    o["CGST"] = df[c_cgst].map(parse_num).round(2) if c_cgst else 0.0
    o["SGST"] = df[c_sgst].map(parse_num).round(2) if c_sgst else 0.0
    o["bill_key"] = o["Bill_No"].map(lambda x: re.sub(r"[^A-Z0-9]", "", x.upper()).lstrip("0"))
    o["match_key"] = [f"{g}|{b}" if (g and b) else (b if b else f"{p.upper()}|{t}") for g, b, p, t in zip(o["GSTIN"], o["bill_key"], o["Party"], o["Taxable"])]
    return o[(o["Party"].ne("")) | (o["Bill_No"].ne(""))].copy()


def render_gstr2b_tab():
    st.subheader("2) GSTR-2B vs Books Reconciliation")
    st.caption("तीसरी Side-by-Side शीट: Party → Date → Bill वाइज सॉर्ट + लाइव Excel फ़ॉर्मूले + OK मार्क")

    c1, c2 = st.columns(2)
    f_2b = c1.file_uploader("GSTR-2B Sheet", type=["xlsx", "xls", "csv"], key="g2b_f1")
    f_bk = c2.file_uploader("Books Purchase Sheet", type=["xlsx", "xls", "csv"], key="g2b_f2")

    if f_2b and f_bk and st.button("⚡ Generate 3rd Reco Sheet", type="primary", use_container_width=True):
        raw_2b = read_any_file(f_2b.name, f_2b.getvalue())
        raw_bk = read_any_file(f_bk.name, f_bk.getvalue())
        g2b, gbk = _prep_gst(raw_2b), _prep_gst(raw_bk)

        agg = {"Party": "first", "GSTIN": "first", "Date": "first", "Bill_No": "first", "Taxable": "sum", "IGST": "sum", "CGST": "sum", "SGST": "sum"}
        m = pd.merge(g2b.groupby("match_key", as_index=False).agg(agg), gbk.groupby("match_key", as_index=False).agg(agg), on="match_key", how="outer", suffixes=("_2B", "_Books"))

        m["Sort_Party"] = m["Party_2B"].fillna(m["Party_Books"]).fillna("")
        m["Sort_Date"] = m["Date_2B"].fillna(m["Date_Books"]).fillna("")
        m["Sort_Bill"] = m["Bill_No_2B"].fillna(m["Bill_No_Books"]).fillna("")
        m = m.sort_values(by=["Sort_Party", "Sort_Date", "Sort_Bill"]).reset_index(drop=True)

        rows = []
        for _, r in m.iterrows():
            t2, i2, c2v, s2 = [float(r[f"{k}_2B"]) if pd.notna(r.get(f"{k}_2B")) else 0.0 for k in ["Taxable", "IGST", "CGST", "SGST"]]
            tb, ib, cbv, sb = [float(r[f"{k}_Books"]) if pd.notna(r.get(f"{k}_Books")) else 0.0 for k in ["Taxable", "IGST", "CGST", "SGST"]]
            dt = round(tb - t2, 2)
            di, dc, ds = round(ib - i2, 2), round(cbv - c2v, 2), round(sb - s2, 2)
            h2, hb = pd.notna(r.get("Bill_No_2B")), pd.notna(r.get("Bill_No_Books"))
            status = "Only in 2B" if (h2 and not hb) else ("Only in Books" if (hb and not h2) else ("OK" if max(abs(dt), abs(di), abs(dc), abs(ds)) < 0.5 else "Mismatch"))
            rows.append({
                "2B_Party": r.get("Party_2B", "") if h2 else "", "2B_Date": r.get("Date_2B", "") if h2 else "", "2B_Bill_No": r.get("Bill_No_2B", "") if h2 else "",
                "2B_Taxable": t2, "2B_IGST": i2, "2B_CGST": c2v, "2B_SGST": s2,
                "Books_Party": r.get("Party_Books", "") if hb else "", "Books_Date": r.get("Date_Books", "") if hb else "", "Books_Bill_No": r.get("Bill_No_Books", "") if hb else "",
                "Books_Taxable": tb, "Books_IGST": ib, "Books_CGST": cbv, "Books_SGST": sb,
                "Diff_Taxable": dt, "Diff_IGST": di, "Diff_CGST": dc, "Diff_SGST": ds, "Status": status,
            })

        reco_df = pd.DataFrame(rows)
        ok_cnt = int((reco_df["Status"] == "OK").sum()) if not reco_df.empty else 0
        st.success(f"OK: **{ok_cnt}** | Mismatch/Missing: **{len(reco_df) - ok_cnt}**")
        st.dataframe(reco_df, use_container_width=True)

        buf = io.BytesIO()
        with pd.ExcelWriter(buf, engine="openpyxl") as w:
            reco_df.to_excel(w, sheet_name="2B_vs_Books_Reco", index=False)
            raw_2b.to_excel(w, sheet_name="GSTR_2B_Raw", index=False)
            raw_bk.to_excel(w, sheet_name="Books_Raw", index=False)
            style_excel(w)
            ws = w.sheets["2B_vs_Books_Reco"]
            for idx in range(2, len(reco_df) + 2):
                ws[f"O{idx}"] = f"=ROUND(K{idx}-D{idx},2)"
                ws[f"P{idx}"] = f"=ROUND(L{idx}-E{idx},2)"
                ws[f"Q{idx}"] = f"=ROUND(M{idx}-F{idx},2)"
                ws[f"R{idx}"] = f"=ROUND(N{idx}-G{idx},2)"
                ws[f"S{idx}"] = f'=IF(AND(ABS(O{idx})<0.5,ABS(P{idx})<0.5,ABS(Q{idx})<0.5,ABS(R{idx})<0.5,C{idx}<>"",J{idx}<>""),"OK","Check Diff")'
        out_name = f"GSTR2B_vs_Books_Reco_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
        st.download_button(f"📥 Download Excel ({out_name})", buf.getvalue(), out_name, use_container_width=True)
