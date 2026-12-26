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
    p = (prompt or "").lower()
    if not p.strip():
        return True
    return any(w in p for w in ["match", "reco", "reconcile", "compare", "diff", "mismatch", "milao", "milan", "check", "2b"])


def is_summary_intent(prompt: str) -> bool:
    p = (prompt or "").lower()
    return any(w in p for w in ["summary", "sampary", "samary", "party", "paty", "wise", "total", "group", "b2b", "2b", "gst"])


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


def run_single_file_python_summary(
    filename: str, raw_bytes: bytes, prompt_text: str, selected_firm: str, rules: dict, ai_cfg: dict = None
) -> bool:
    df_raw, mode = load_bytes_file(filename, raw_bytes, prompt_text, ai_cfg=ai_cfg)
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
        party_summary = work.groupby("Party", as_index=False).sum().round(2).sort_values(by=work.columns[-1], ascending=False)
    else:
        party_summary = (
            pd.DataFrame({"Party": party_series.values, "Amount": std.loc[valid_mask, "amount"].values})
            .groupby("Party", as_index=False)
            .agg(Entries=("Amount", "count"), Total_Amount=("Amount", "sum"))
            .round(2)
            .sort_values(by="Total_Amount", ascending=False)
        )
    st.success(f"Python Local Summary ready! Reader: `{mode}` (**0 AI tokens**) | Parties: **{len(party_summary)}**")
    st.dataframe(party_summary, use_container_width=True)
    total_row = {"Party": "GRAND TOTAL", **{c: round(float(party_summary[c].sum()), 2) for c in party_summary.columns[1:]}}
    excel_df = pd.concat([party_summary, pd.DataFrame([total_row])], ignore_index=True)
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        excel_df.to_excel(writer, sheet_name="Party_Wise_Summary", index=False)
        df_raw.to_excel(writer, sheet_name="Raw_Data", index=False)
        style_workbook(writer)
    out_name = f"{safe_name(selected_firm)}_Party_Summary_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    st.download_button(
        f"📥 Download Excel ({out_name})",
        data=buf.getvalue(),
        file_name=out_name,
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        use_container_width=True,
    )
    return True


def run_reconciliation(
    name_a: str, bytes_a: bytes, name_b: str, bytes_b: bytes, quick_cmd: str, selected_firm: str, ai_cfg: dict = None
):
    """Handles GSTR-2B vs Books AND Party Ledger / Challan / Bill / CN Reconciliation (0 AI)."""
    df_a_raw, mode_a = load_bytes_file(name_a, bytes_a, quick_cmd, ai_cfg=ai_cfg)
    df_b_raw, mode_b = load_bytes_file(name_b, bytes_b, quick_cmd, ai_cfg=ai_cfg)
    reco_mode = detect_mode(quick_cmd, df_a_raw, df_b_raw)

    cols_a = " ".join(str(c).lower() for c in df_a_raw.columns)
    cols_b = " ".join(str(c).lower() for c in df_b_raw.columns)
    is_gstr2b_reco = (
        "gstr" in name_a.lower()
        or "2b" in name_a.lower()
        or "gstr" in name_b.lower()
        or "2b" in name_b.lower()
        or "gstin of supplier" in cols_a
        or "gstin of supplier" in cols_b
        or reco_mode == "GSTR-2B vs Books"
    )

    # MODE 1: GSTR-2B vs Books (Side-by-Side with live Excel formulas)
    if is_gstr2b_reco:
        if (
            "gstr" in name_b.lower() or "2b" in name_b.lower() or "gstin of supplier" in cols_b
        ) and not ("gstr" in name_a.lower() or "2b" in name_a.lower()):
            df_2b_raw, name_2b, df_bk_raw, name_bk = df_b_raw, name_b, df_a_raw, name_a
        else:
            df_2b_raw, name_2b, df_bk_raw, name_bk = df_a_raw, name_a, df_b_raw, name_b

        def extract_gst_cols(df: pd.DataFrame) -> pd.DataFrame:
            cl = {c: str(c).lower().strip() for c in df.columns}
            def pick(keys):
                for c, lc in cl.items():
                    if any(k in lc for k in keys) and not lc.endswith("_1") and not lc.endswith("_2"):
                        return c
                return None

            c_gstin = pick(["gstin/uin", "gstin of supplier", "gstin"])
            c_party = pick(["trade/legal", "particulars", "party", "supplier", "name"])
            c_inv = pick(["invoice number", "voucher no", "inv", "bill no", "vch", "ref"])
            c_date = pick(["invoice date", "date", "dt"])
            c_inv_val = pick(["invoice value", "gross total"])
            c_taxable = pick(["taxable value", "taxable", "value"])
            c_igst = pick(["integrated tax", "igst"])
            c_cgst = pick(["central tax", "cgst"])
            c_sgst = pick(["state/ut tax", "sgst"])

            out = pd.DataFrame(index=df.index)
            out["gstin"] = df[c_gstin].fillna("").astype(str).map(norm_text).str.upper() if c_gstin else ""
            out["party"] = df[c_party].fillna("").astype(str).map(norm_text) if c_party else ""
            out["inv_no"] = df[c_inv].fillna("").astype(str).map(norm_text) if c_inv else ""
            out["inv_key"] = out["inv_no"].map(lambda x: re.sub(r"[^A-Z0-9]", "", x.upper()))
            out["date"] = df[c_date].fillna("").astype(str).map(norm_text) if c_date else ""
            out["inv_val"] = df[c_inv_val].map(parse_num).round(2) if c_inv_val else 0.0
            out["taxable"] = df[c_taxable].map(parse_num).round(2) if c_taxable else 0.0
            out["igst"] = df[c_igst].map(parse_num).round(2) if c_igst else 0.0
            out["cgst"] = df[c_cgst].map(parse_num).round(2) if c_cgst else 0.0
            out["sgst"] = df[c_sgst].map(parse_num).round(2) if c_sgst else 0.0
            out["match_key"] = [
                f"{g}|{k}" if (g and k) else (k if k else f"{p}|{t}")
                for g, k, p, t in zip(out["gstin"], out["inv_key"], out["party"].str.upper(), out["taxable"])
            ]
            return out[(out["party"].ne("")) | (out["gstin"].ne("")) | (out["inv_no"].ne(""))].copy()

        g2b, gbk = extract_gst_cols(df_2b_raw), extract_gst_cols(df_bk_raw)
        agg_spec = {"gstin": "first", "party": "first", "inv_no": "first", "date": "first", "inv_val": "sum", "taxable": "sum", "igst": "sum", "cgst": "sum", "sgst": "sum"}
        m = pd.merge(g2b.groupby("match_key", as_index=False).agg(agg_spec), gbk.groupby("match_key", as_index=False).agg(agg_spec), on="match_key", how="outer", suffixes=("_2b", "_bk"))

        rows_out = []
        for _, r in m.iterrows():
            has_2b = pd.notna(r.get("gstin_2b")) or pd.notna(r.get("inv_no_2b"))
            has_bk = pd.notna(r.get("gstin_bk")) or pd.notna(r.get("inv_no_bk"))
            t_2b, i_2b, c_2b, s_2b = [float(r[f"{k}_2b"]) if pd.notna(r.get(f"{k}_2b")) else 0.0 for k in ["taxable", "igst", "cgst", "sgst"]]
            t_bk, i_bk, c_bk, s_bk = [float(r[f"{k}_bk"]) if pd.notna(r.get(f"{k}_bk")) else 0.0 for k in ["taxable", "igst", "cgst", "sgst"]]
            d_val, d_igst, d_cgst, d_sgst = round(t_bk - t_2b, 2), round(i_bk - i_2b, 2), round(c_bk - c_2b, 2), round(s_bk - s_2b, 2)
            if has_2b and not has_bk:
                status = "bill not in books (Only 2B)"
            elif has_bk and not has_2b:
                status = "bill not uplod (Only Books)"
            elif abs(d_val) < 0.01 and abs(d_igst) < 0.01 and abs(d_cgst) < 0.01 and abs(d_sgst) < 0.01:
                status = "Matched"
            else:
                status = f"Diff (Val:{d_val:+.2f}, IGST:{d_igst:+.2f}, CGST:{d_cgst:+.2f}, SGST:{d_sgst:+.2f})"
            rows_out.append({
                "2B_GSTIN": r.get("gstin_2b", "") if has_2b else "", "2B_Party": r.get("party_2b", "") if has_2b else "",
                "2B_Invoice_No": r.get("inv_no_2b", "") if has_2b else "", "2B_Date": r.get("date_2b", "") if has_2b else "",
                "2B_Invoice_Value": round(float(r["inv_val_2b"]), 2) if (has_2b and pd.notna(r.get("inv_val_2b"))) else 0.0,
                "2B_Taxable": round(t_2b, 2), "2B_IGST": round(i_2b, 2), "2B_CGST": round(c_2b, 2), "2B_SGST": round(s_2b, 2),
                "Status / Remark": status,
                "Books_Date": r.get("date_bk", "") if has_bk else "", "Books_Particulars": r.get("party_bk", "") if has_bk else "",
                "Books_Voucher_No": r.get("inv_no_bk", "") if has_bk else "", "Books_GSTIN": r.get("gstin_bk", "") if has_bk else "",
                "Books_Taxable": round(t_bk, 2), "Books_IGST": round(i_bk, 2), "Books_CGST": round(c_bk, 2), "Books_SGST": round(s_bk, 2),
                "Diff_Value": d_val, "Diff_IGST": d_igst, "Diff_CGST": d_cgst, "Diff_SGST": d_sgst,
            })

        reco_df = pd.DataFrame(rows_out)
        matched_cnt = int((reco_df["Status / Remark"] == "Matched").sum()) if not reco_df.empty else 0
        st.success(f"Auto Mode: **GSTR-2B vs Books** | Matched: **{matched_cnt}** | Diff/Missing: **{len(reco_df) - matched_cnt}** (**0 AI tokens**)")
        st.dataframe(reco_df, use_container_width=True)
        out_buf = io.BytesIO()
        with pd.ExcelWriter(out_buf, engine="openpyxl") as writer:
            reco_df.to_excel(writer, sheet_name="2B_vs_Books_Reco", index=False)
            df_2b_raw.to_excel(writer, sheet_name="GSTR_2B_Raw", index=False)
            df_bk_raw.to_excel(writer, sheet_name="Books_Raw", index=False)
            style_workbook(writer)
            ws = writer.sheets["2B_vs_Books_Reco"]
            for row_idx in range(2, len(reco_df) + 2):
                ws[f"S{row_idx}"] = f"=ROUND(O{row_idx}-F{row_idx},2)"
                ws[f"T{row_idx}"] = f"=ROUND(P{row_idx}-G{row_idx},2)"
                ws[f"U{row_idx}"] = f"=ROUND(Q{row_idx}-H{row_idx},2)"
                ws[f"V{row_idx}"] = f"=ROUND(R{row_idx}-I{row_idx},2)"
        out_name = f"{safe_name(selected_firm)}_2B_vs_Books_Reco_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
        st.download_button(f"📥 Download Excel ({out_name})", data=out_buf.getvalue(), file_name=out_name, mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", use_container_width=True)
        return

    # MODE 2: Professional Party Ledger / Challan / Bill / CN Reco (0 AI)
    def extract_clean_ledger(df: pd.DataFrame) -> pd.DataFrame:
        skip_words = [
            "opening balance", "closing balance", "transaction totals", "control totals",
            "page no", "run date", "posting dt", "document type", "delivery plant",
            "customer id", "ledger account", "dehradun road", "phone :", "e-mail"
        ]
        date_pat = re.compile(r"\b\d{1,2}[-/\.]\d{1,2}[-/\.]\d{2,4}\b|\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2}\b", re.I)
        inv_pat = re.compile(r"\b[A-Z]{2}\d{8,14}\b|\b92\d{7,10}\b")
        amt_pat = re.compile(r"\b\d{1,3}(?:,\d{2,3})*\.\d{2}\b|\b\d+\.\d{2}\b")

        parsed = []
        for _, row in df.iterrows():
            blob = " ".join(norm_text(x) for x in row.tolist() if norm_text(x))
            if not blob:
                continue
            low = blob.lower()
            if any(sw in low for sw in skip_words):
                continue

            raw_amts = [parse_num(m.group(0)) for m in amt_pat.finditer(blob)]
            raw_amts = [a for a in raw_amts if a > 0]
            if not raw_amts:
                continue
            if len(raw_amts) >= 2 and (low.endswith("cr") or low.endswith("dr") or "balance" in low or raw_amts[-1] > raw_amts[0]):
                tx_amt = raw_amts[-2] if len(raw_amts) == 2 else raw_amts[0]
            else:
                tx_amt = raw_amts[0]

            dm = date_pat.search(blob)
            d_val = dm.group(0) if dm else ""
            invs = inv_pat.findall(blob.upper())
            doc_no = invs[-1] if invs else ""

            if any(w in low for w in ["payment", "chq", "cheque", "neft", "rtgs", "dz", "ag."]):
                etype = "Payment"
            elif any(w in low for w in ["credit note", "cn ", "92016"]):
                etype = "Credit Note"
            else:
                etype = "Invoice"

            parsed.append({
                "date": d_val, "doc_no": doc_no, "type": etype,
                "particulars": blob[:95], "amount": round(tx_amt, 2),
            })
        return pd.DataFrame(parsed)

    la = extract_clean_ledger(df_a_raw)
    lb = extract_clean_ledger(df_b_raw)

    if la.empty and lb.empty:
        st.warning("Dono files mein readable transaction rows nahi mili.")
        return

    la_used, lb_used = set(), set()
    matched_rows, missing_rows = [], []

    # Pass 1: Match by Invoice / Credit Note Number (with Rs 1 rounding tolerance)
    for i, ra in la.iterrows():
        if not ra["doc_no"]:
            continue
        for j, rb in lb.iterrows():
            if j in lb_used or not rb["doc_no"]:
                continue
            if ra["doc_no"] == rb["doc_no"]:
                la_used.add(i)
                lb_used.add(j)
                diff = round(ra["amount"] - rb["amount"], 2)
                status = "Matched" if abs(diff) < 0.01 else (f"Rounding Diff ({diff:+.2f})" if abs(diff) <= 1.0 else f"Amount Diff ({diff:+.2f})")
                matched_rows.append({
                    "Date": ra["date"] or rb["date"], "Document / Invoice No.": ra["doc_no"],
                    "Type": ra["type"], f"{name_a} (INR)": ra["amount"], f"{name_b} (INR)": rb["amount"],
                    "Difference (INR)": diff, "Status": status,
                })
                break

    # Pass 2: Match remaining by exact Amount
    for i, ra in la.iterrows():
        if i in la_used:
            continue
        for j, rb in lb.iterrows():
            if j in lb_used:
                continue
            if abs(ra["amount"] - rb["amount"]) < 0.01:
                la_used.add(i)
                lb_used.add(j)
                matched_rows.append({
                    "Date": ra["date"] or rb["date"],
                    "Document / Invoice No.": ra["doc_no"] or rb["doc_no"] or ra["particulars"][:35],
                    "Type": ra["type"], f"{name_a} (INR)": ra["amount"], f"{name_b} (INR)": rb["amount"],
                    "Difference (INR)": 0.0, "Status": "Matched",
                })
                break

    # Pass 3: Unmatched / Missing Entries
    for i, ra in la.iterrows():
        if i not in la_used:
            matched_rows.append({
                "Date": ra["date"], "Document / Invoice No.": ra["doc_no"] or ra["particulars"][:40],
                "Type": ra["type"], f"{name_a} (INR)": ra["amount"], f"{name_b} (INR)": 0.0,
                "Difference (INR)": ra["amount"], "Status": f"Missing in {name_b}",
            })
            missing_rows.append({
                "Date": ra["date"], "Entry Type": ra["type"], "Document / Invoice No.": ra["doc_no"] or ra["particulars"][:40],
                "Amount (INR)": ra["amount"], "Missing In": name_b, "Action Required": f"Check & enter in {name_b}",
            })

    for j, rb in lb.iterrows():
        if j not in lb_used:
            matched_rows.append({
                "Date": rb["date"], "Document / Invoice No.": rb["doc_no"] or rb["particulars"][:40],
                "Type": rb["type"], f"{name_a} (INR)": 0.0, f"{name_b} (INR)": rb["amount"],
                "Difference (INR)": -rb["amount"], "Status": f"Missing in {name_a}",
            })
            missing_rows.append({
                "Date": rb["date"], "Entry Type": rb["type"], "Document / Invoice No.": rb["doc_no"] or rb["particulars"][:40],
                "Amount (INR)": rb["amount"], "Missing In": name_a, "Action Required": f"Check & enter in {name_a}",
            })

    df_match = pd.DataFrame(matched_rows)
    df_miss = pd.DataFrame(missing_rows)
    col_a_amt, col_b_amt = f"{name_a} (INR)", f"{name_b} (INR)"

    summary_df = pd.DataFrame([
        {"Particulars": f"Total Entries in {name_a}", "Count": len(la), "Amount (INR)": round(float(la["amount"].sum()), 2)},
        {"Particulars": f"Total Entries in {name_b}", "Count": len(lb), "Amount (INR)": round(float(lb["amount"].sum()), 2)},
        {"Particulars": "Exact Matched Entries", "Count": int((df_match["Status"] == "Matched").sum()), "Amount (INR)": round(float(df_match.loc[df_match["Status"] == "Matched", col_a_amt].sum()), 2)},
        {"Particulars": "Rounding / Amount Diff Entries", "Count": int(df_match["Status"].str.contains("Diff").sum()), "Amount (INR)": round(float(df_match.loc[df_match["Status"].str.contains("Diff"), "Difference (INR)"].sum()), 2)},
        {"Particulars": f"Missing in {name_b} (Only in {name_a})", "Count": 
