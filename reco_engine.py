import io
import re
from datetime import datetime

import pandas as pd
import streamlit as st

from file_loader import load_bytes_file, norm_text, parse_num, safe_name, style_workbook


def detect_mode(cmd: str, df_a: pd.DataFrame, df_b: pd.DataFrame) -> str:
    c = (cmd or "").lower().strip()
    if any(k in c for k in ["bank", "stmt", "statement", "passbook"]):
        return "Bank Reconciliation"
    if any(k in c for k in ["2b", "gstr", "purchase", "itc", "tax"]):
        return "GSTR-2B vs Books"
    if any(k in c for k in ["challan", "dc", "delivery"]):
        return "Challan Reconciliation"
    cols = " ".join(str(x) for x in list(df_a.columns) + list(df_b.columns)).lower()
    if "gstin of supplier" in cols or "gstr" in cols:
        return "GSTR-2B vs Books"
    if any(k in cols for k in ["withdrawal", "deposit", "utr", "chq", "cheque"]):
        return "Bank Reconciliation"
    return "Party Ledger Reconciliation"


def is_reco_intent(prompt: str, num_files: int) -> bool:
    if num_files != 2:
        return False
    p = (prompt or "").lower().strip()
    if not p:
        return True
    return any(w in p for w in ["match", "reco", "reconcile", "compare", "diff", "mismatch", "milao", "milan", "check", "2b"])


def is_summary_intent(prompt: str) -> bool:
    p = (prompt or "").lower()
    return any(w in p for w in ["summary", "sampary", "samary", "party", "paty", "wise", "total", "group", "b2b", "2b", "gst"])


def standardize(df: pd.DataFrame, rules: dict) -> pd.DataFrame:
    df = df.copy()
    cl = {c: str(c).lower().strip() for c in df.columns}
    pick = lambda keys: next((c for c, lc in cl.items() if any(k in lc for k in keys)), None)
    c_date = pick(["invoice date", "date", "dt"])
    c_ref = pick(["invoice number", "inv", "bill", "vch", "voucher", "challan", "ref", "doc"])
    c_party = pick(["trade/legal", "trade name", "legal name", "party", "supplier", "customer", "particular", "name", "gstin", "desc"])
    c_dr, c_cr = pick(["debit", "dr", "withdrawal", "taxable"]), pick(["credit", "cr", "deposit"])
    c_amt = pick(["invoice value", "gross total", "amount", "amt", "total", "value", "net"])

    out = pd.DataFrame(index=df.index)
    out["date"] = df[c_date].fillna("").astype(str).map(norm_text) if c_date else ""
    out["ref_no"] = df[c_ref].fillna("").astype(str).map(lambda x: re.sub(r"[^A-Za-z0-9/-]", "", norm_text(x)).upper()) if c_ref else ""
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
        out["amount"] = df.apply(lambda col: col.map(parse_num)).max(axis=1).round(2)
    return out


def run_single_file_python_summary(filename: str, raw_bytes: bytes, prompt_text: str, selected_firm: str, rules: dict, ai_cfg: dict = None) -> bool:
    df_raw, mode = load_bytes_file(filename, raw_bytes, prompt_text, ai_cfg=ai_cfg)
    if df_raw is None or df_raw.empty:
        return False
    std = standardize(df_raw, rules)
    if std["party"].eq("").all():
        return False
    valid = std["party"].ne("")
    df_v, parties = df_raw[valid].copy(), std.loc[valid, "party"]
    num_cols = {}
    for col in df_v.columns:
        lc = str(col).lower()
        if any(k in lc for k in ["taxable", "integrated tax", "central tax", "state/ut tax", "igst", "cgst", "sgst", "cess", "invoice value", "total", "amount", "debit", "credit"]):
            if not lc.endswith(("_1", "_2")):
                vals = df_v[col].map(parse_num)
                if vals.abs().sum() > 0:
                    num_cols[str(col)] = vals
    if num_cols:
        work = pd.DataFrame(num_cols)
        work.insert(0, "Party", parties.values)
        work.insert(1, "Entries", 1)
        summary = work.groupby("Party", as_index=False).sum().round(2).sort_values(by=work.columns[-1], ascending=False)
    else:
        summary = pd.DataFrame({"Party": parties.values, "Amount": std.loc[valid, "amount"].values}).groupby("Party", as_index=False).agg(Entries=("Amount", "count"), Total_Amount=("Amount", "sum")).round(2).sort_values(by="Total_Amount", ascending=False)
    st.success(f"Python Summary ready! Reader: `{mode}` (**0 AI**) | Parties: **{len(summary)}**")
    st.dataframe(summary, use_container_width=True)
    tot = {"Party": "GRAND TOTAL", **{c: round(float(summary[c].sum()), 2) for c in summary.columns[1:]}}
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        pd.concat([summary, pd.DataFrame([tot])], ignore_index=True).to_excel(writer, sheet_name="Party_Wise_Summary", index=False)
        df_raw.to_excel(writer, sheet_name="Raw_Data", index=False)
        style_workbook(writer)
    out_name = f"{safe_name(selected_firm)}_Party_Summary_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    st.download_button(f"📥 Download Excel ({out_name})", data=buf.getvalue(), file_name=out_name, mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", use_container_width=True)
    return True


def run_reconciliation(name_a: str, bytes_a: bytes, name_b: str, bytes_b: bytes, quick_cmd: str, selected_firm: str, ai_cfg: dict = None):
    df_a_raw, _ = load_bytes_file(name_a, bytes_a, quick_cmd, ai_cfg=ai_cfg)
    df_b_raw, _ = load_bytes_file(name_b, bytes_b, quick_cmd, ai_cfg=ai_cfg)
    reco_mode = detect_mode(quick_cmd, df_a_raw, df_b_raw)
    cols_a = " ".join(str(c).lower() for c in df_a_raw.columns)
    cols_b = " ".join(str(c).lower() for c in df_b_raw.columns)
    is_2b = any(k in (name_a + name_b).lower() for k in ["gstr", "2b"]) or "gstin of supplier" in (cols_a + cols_b) or reco_mode == "GSTR-2B vs Books"

    if is_2b:
        if any(k in name_b.lower() for k in ["gstr", "2b"]) or ("gstin of supplier" in cols_b and "gstin of supplier" not in cols_a):
            df_2b, df_bk = df_b_raw, df_a_raw
        else:
            df_2b, df_bk = df_a_raw, df_b_raw

        def get_gst(df):
            cl = {c: str(c).lower().strip() for c in df.columns}
            pick = lambda keys: next((c for c, lc in cl.items() if any(k in lc for k in keys) and not lc.endswith(("_1", "_2"))), None)
            o = pd.DataFrame(index=df.index)
            for k, ks in [("gstin", ["gstin/uin", "gstin of supplier", "gstin"]), ("party", ["trade/legal", "particulars", "party", "supplier", "name"]), ("inv_no", ["invoice number", "voucher no", "inv", "bill no", "vch", "ref"]), ("date", ["invoice date", "date", "dt"])]:
                c = pick(ks)
                o[k] = df[c].fillna("").astype(str).map(norm_text) if c else ""
            o["gstin"] = o["gstin"].str.upper()
            o["inv_key"] = o["inv_no"].map(lambda x: re.sub(r"[^A-Z0-9]", "", x.upper()))
            for k, ks in [("inv_val", ["invoice value", "gross total"]), ("taxable", ["taxable value", "taxable", "value"]), ("igst", ["integrated tax", "igst"]), ("cgst", ["central tax", "cgst"]), ("sgst", ["state/ut tax", "sgst"])]:
                c = pick(ks)
                o[k] = df[c].map(parse_num).round(2) if c else 0.0
            o["match_key"] = [f"{g}|{k}" if (g and k) else (k if k else f"{p}|{t}") for g, k, p, t in zip(o["gstin"], o["inv_key"], o["party"].str.upper(), o["taxable"])]
            return o[(o["party"].ne("")) | (o["gstin"].ne("")) | (o["inv_no"].ne(""))].copy()

        agg = {"gstin": "first", "party": "first", "inv_no": "first", "date": "first", "inv_val": "sum", "taxable": "sum", "igst": "sum", "cgst": "sum", "sgst": "sum"}
        m = pd.merge(get_gst(df_2b).groupby("match_key", as_index=False).agg(agg), get_gst(df_bk).groupby("match_key", as_index=False).agg(agg), on="match_key", how="outer", suffixes=("_2b", "_bk"))
        rows = []
        for _, r in m.iterrows():
            h2, hb = pd.notna(r.get("gstin_2b")) or pd.notna(r.get("inv_no_2b")), pd.notna(r.get("gstin_bk")) or pd.notna(r.get("inv_no_bk"))
            t2, i2, c2, s2 = [float(r[f"{k}_2b"]) if pd.notna(r.get(f"{k}_2b")) else 0.0 for k in ["taxable", "igst", "cgst", "sgst"]]
            tb, ib, cb, sb = [float(r[f"{k}_bk"]) if pd.notna(r.get(f"{k}_bk")) else 0.0 for k in ["taxable", "igst", "cgst", "sgst"]]
            dv, di, dc, ds = round(tb - t2, 2), round(ib - i2, 2), round(cb - c2, 2), round(sb - s2, 2)
            st_txt = "bill not in books (Only 2B)" if (h2 and not hb) else ("bill not uplod (Only Books)" if (hb and not h2) else ("Matched" if max(abs(dv), abs(di), abs(dc), abs(ds)) < 0.01 else f"Diff (Val:{dv:+.2f}, IGST:{di:+.2f}, CGST:{dc:+.2f}, SGST:{ds:+.2f})"))
            rows.append({"2B_GSTIN": r.get("gstin_2b", "") if h2 else "", "2B_Party": r.get("party_2b", "") if h2 else "", "2B_Invoice_No": r.get("inv_no_2b", "") if h2 else "", "2B_Date": r.get("date_2b", "") if h2 else "", "2B_Invoice_Value": round(float(r["inv_val_2b"]), 2) if (h2 and pd.notna(r.get("inv_val_2b"))) else 0.0, "2B_Taxable": round(t2, 2), "2B_IGST": round(i2, 2), "2B_CGST": round(c2, 2), "2B_SGST": round(s2, 2), "Status / Remark": st_txt, "Books_Date": r.get("date_bk", "") if hb else "", "Books_Particulars": r.get("party_bk", "") if hb else "", "Books_Voucher_No": r.get("inv_no_bk", "") if hb else "", "Books_GSTIN": r.get("gstin_bk", "") if hb else "", "Books_Taxable": round(tb, 2), "Books_IGST": round(ib, 2), "Books_CGST": round(cb, 2), "Books_SGST": round(sb, 2), "Diff_Value": dv, "Diff_IGST": di, "Diff_CGST": dc, "Diff_SGST": ds})
        rdf = pd.DataFrame(rows)
        mc = int((rdf["Status / Remark"] == "Matched").sum()) if not rdf.empty else 0
        st.success(f"Auto Mode: **GSTR-2B vs Books** | Matched: **{mc}** | Diff/Missing: **{len(rdf) - mc}** (**0 AI**)")
        st.dataframe(rdf, use_container_width=True)
        buf = io.BytesIO()
        with pd.ExcelWriter(buf, engine="openpyxl") as writer:
            rdf.to_excel(writer, sheet_name="2B_vs_Books_Reco", index=False)
            df_2b.to_excel(writer, sheet_name="GSTR_2B_Raw", index=False)
            df_bk.to_excel(writer, sheet_name="Books_Raw", index=False)
            style_workbook(writer)
            ws = writer.sheets["2B_vs_Books_Reco"]
            for idx in range(2, len(rdf) + 2):
                ws[f"S{idx}"], ws[f"T{idx}"], ws[f"U{idx}"], ws[f"V{idx}"] = f"=ROUND(O{idx}-F{idx},2)", f"=ROUND(P{idx}-G{idx},2)", f"=ROUND(Q{idx}-H{idx},2)", f"=ROUND(R{idx}-I{idx},2)"
        out_name = f"{safe_name(selected_firm)}_2B_vs_Books_Reco_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
        st.download_button(f"📥 Download Excel ({out_name})", data=buf.getvalue(), file_name=out_name, mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", use_container_width=True)
        return

    # MODE 2: Party Ledger / Challan / Bill / Credit Note Reconciliation
    def parse_ledger(df):
        skips = ["opening balance", "closing balance", "transaction totals", "control totals", "page no", "run date", "posting dt", "document type", "delivery plant", "customer id", "ledger account", "phone :", "e-mail"]
        d_pat = re.compile(r"\b\d{1,2}[-/\.]\d{1,2}[-/\.]\d{2,4}\b|\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2}\b", re.I)
        i_pat = re.compile(r"\b[A-Z]{2}\d{8,14}\b|\b92\d{7,10}\b")
        a_pat = re.compile(r"\b\d{1,3}(?:,\d{2,3})*\.\d{2}\b|\b\d+\.\d{2}\b")
        res = []
        for _, row in df.iterrows():
            blob = " ".join(norm_text(x) for x in row.tolist() if norm_text(x))
            low = blob.lower()
            if not blob or any(s in low for s in skips):
                continue
            amts = [parse_num(m.group(0)) for m in a_pat.finditer(blob) if parse_num(m.group(0)) > 0]
            if not amts:
                continue
            tx = (amts[-2] if len(amts) == 2 else amts[0]) if (len(amts) >= 2 and (low.endswith(("cr", "dr")) or "balance" in low or amts[-1] > amts[0])) else amts[0]
            dm, invs = d_pat.search(blob), i_pat.findall(blob.upper())
            et = "Payment" if any(w in low for w in ["payment", "chq", "cheque", "neft", "rtgs", "dz", "ag."]) else ("Credit Note" if any(w in low for w in ["credit note", "cn ", "92016"]) else "Invoice")
            res.append({"date": dm.group(0) if dm else "", "doc_no": invs[-1] if invs else "", "type": et, "part": blob[:90], "amt": round(tx, 2)})
        return pd.DataFrame(res)

    la, lb = parse_ledger(df_a_raw), parse_ledger(df_b_raw)
    if la.empty and lb.empty:
        st.warning("Dono files mein readable transaction rows nahi mili.")
        return

    la_u, lb_u, m_rows, miss_rows = set(), set(), [], []
    ca, cb = f"{name_a} (INR)", f"{name_b} (INR)"

    for i, ra in la.iterrows():
        if not ra["doc_no"]:
            continue
        for j, rb in lb.iterrows():
            if j not in lb_u and rb["doc_no"] == ra["doc_no"]:
                la_u.add(i); lb_u.add(j)
                df_v = round(ra["amt"] - rb["amt"], 2)
                st_v = "Matched" if abs(df_v) < 0.01 else (f"Rounding Diff ({df_v:+.2f})" if abs(df_v) <= 1.0 else f"Amount Diff ({df_v:+.2f})")
                m_rows.append({"Date": ra["date"] or rb["date"], "Document / Invoice No.": ra["doc_no"], "Type": ra["type"], ca: ra["amt"], cb: rb["amt"], "Difference (INR)": df_v, "Status": st_v})
                break

    for i, ra in la.iterrows():
        if i in la_u:
            continue
        for j, rb in lb.iterrows():
            if j not in lb_u and abs(ra["amt"] - rb["amt"]) < 0.01:
                la_u.add(i); lb_u.add(j)
                m_rows.append({"Date": ra["date"] or rb["date"], "Document / Invoice No.": ra["doc_no"] or rb["doc_no"] or ra["part"][:35], "Type": ra["type"], ca: ra["amt"], cb: rb["amt"], "Difference (INR)": 0.0, "Status": "Matched"})
                break

    for i, ra in la.iterrows():
        if i not in la_u:
            doc = ra["doc_no"] or ra["part"][:40]
            m_rows.append({"Date": ra["date"], "Document / Invoice No.": doc, "Type": ra["type"], ca: ra["amt"], cb: 0.0, "Difference (INR)": ra["amt"], "Status": f"Missing in {name_b}"})
            miss_rows.append({"Date": ra["date"], "Entry Type": ra["type"], "Document / Invoice No.": doc, "Amount (INR)": ra["amt"], "Missing In": name_b, "Action Required": f"Check & enter in {name_b}"})

    for j, rb in lb.iterrows():
        if j not in lb_u:
            doc = rb["doc_no"] or rb["part"][:40]
            m_rows.append({"Date": rb["date"], "Document / Invoice No.": doc, "Type": rb["type"], ca: 0.0, cb: rb["amt"], "Difference (INR)": -rb["amt"], "Status": f"Missing in {name_a}"})
            miss_rows.append({"Date": rb["date"], "Entry Type": rb["type"], "Document / Invoice No.": doc, "Amount (INR)": rb["amt"], "Missing In": name_a, "Action Required": f"Check & enter in {name_a}"})

    df_m, df_ms = pd.DataFrame(m_rows), pd.DataFrame(miss_rows)
    sum_df = pd.DataFrame([
        {"Particulars": f"Total Entries in {name_a}", "Count": len(la), "Amount (INR)": round(float(la["amt"].sum()), 2)},
        {"Particulars": f"Total Entries in {name_b}", "Count": len(lb), "Amount (INR)": round(float(lb["amt"].sum()), 2)},
        {"Particulars": "Exact Matched Entries", "Count": int((df_m["Status"] == "Matched").sum()), "Amount (INR)": round(float(df_m.loc[df_m["Status"] == "Matched", ca].sum()), 2)},
        {"Particulars": "Rounding / Amount Diff Entries", "Count": int(df_m["Status"].str.contains("Diff").sum()), "Amount (INR)": round(float(df_m.loc[df_m["Status"].str.contains("Diff"), "Difference (INR)"].sum()), 2)},
        {"Particulars": f"Missing in {name_b}", "Count": int((df_m["Status"] == f"Missing in {name_b}").sum()), "Amount (INR)": round(float(df_m.loc[df_m["Status"] == f"Missing in {name_b}", ca].sum()), 2)},
        {"Particulars": f"Missing in {name_a}", "Count": int((df_m["Status"] == f"Missing in {name_a}").sum()), "Amount (INR)": round(float(df_m.loc[df_m["Status"] == f"Missing in {name_a}", cb].sum()), 2)},
    ])

    st.success(f"Auto Mode: **{reco_mode}** | Matched: **{int((df_m['Status'] == 'Matched').sum())}** | Missing/Diff: **{len(df_ms) + int(df_m['Status'].str.contains('Diff').sum())}** (**0 AI**)")
    t1, t2, t3 = st.tabs(["Reconciliation Summary", "Missing Entries Details", "Invoice & Payment Matching"])
    t1.dataframe(sum_df, use_container_width=True)
    t2.dataframe(df_ms, use_container_width=True)
    t3.dataframe(df_m, use_container_width=True)

    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        sum_df.to_excel(writer, sheet_name="Reconciliation Summary", index=False)
        df_ms.to_excel(writer, sheet_name="Missing Entries Details", index=False)
        df_m.to_excel(writer, sheet_name="Invoice & Payment Matching", index=False)
        style_workbook(writer)
        ws = writer.sheets["Invoice & Payment Matching"]
        for idx in range(2, len(df_m) + 2):
            ws[f"F{idx}"] = f"=ROUND(D{idx}-E{idx},2)"
    out_name = f"{safe_name(selected_firm)}_Ledger_Reconciliation_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    st.download_button(f"📥 Download Excel ({out_name})", data=buf.getvalue(), file_name=out_name, mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", use_container_width=True)
