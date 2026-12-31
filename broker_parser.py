import io
import re
import pandas as pd


def _to_num(val):
    """Safely converts strings like '1,25,000.50', '(450.00)', 'Rs. 120' to float."""
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip()
    if not s or s in ("-", "--", "NA", "N/A", "nan", "None"):
        return None
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg = True
        s = s[1:-1]
    s = re.sub(r"[^\d.\-]", "", s)
    if not s or s in ("-", ".", "-."):
        return None
    try:
        num = float(s)
        return -abs(num) if neg else num
    except Exception:
        return None


def _norm(text):
    return re.sub(r"\s+", " ", str(text or "").strip().lower())


def _detect_sheet_category(sheet_name):
    s = _norm(sheet_name)
    if any(k in s for k in ("summary", "overview", "pnl", "p&l", "report", "tax")):
        if not any(k in s for k in ("f&o", "fno", "future", "option", "intraday", "mutual", "equity", "delivery")):
            return "SUMMARY"
    if any(k in s for k in ("intraday", "speculative", "intra")):
        return "INTRADAY"
    if any(k in s for k in ("f&o", "fno", "future", "option", "derivative", "nfo", "bfo", "mcx", "commodity", "currency", "cds")):
        return "FNO"
    if any(k in s for k in ("mutual", "mf")):
        return "MF"
    if any(k in s for k in ("charge", "expense", "debit", "other")):
        return "CHARGES"
    if any(k in s for k in ("dividend",)):
        return "DIVIDEND"
    if any(k in s for k in ("equity", "delivery", "capital", "stcg", "ltcg", "share", "trade")):
        return "EQUITY"
    return "UNKNOWN"


def _scan_summary_rows(df):
    """Scans key-value summary rows across any broker format."""
    found = {
        "intraday_pnl": None,
        "intraday_turnover": None,
        "fno_pnl": None,
        "fno_turnover": None,
        "stcg": None,
        "ltcg": None,
        "charges": None,
        "dividend": None,
    }

    for _, row in df.iterrows():
        cells = [c for c in row.tolist() if c is not None and not (isinstance(c, float) and pd.isna(c))]
        if len(cells) < 2:
            continue

        # Find first descriptive text label and the rightmost numeric value on the same row
        label = ""
        num_vals = []
        for c in cells:
            nv = _to_num(c)
            if nv is None:
                if not label and len(str(c).strip()) >= 3:
                    label = _norm(c)
            else:
                num_vals.append(nv)

        if not label or not num_vals:
            continue

        val = num_vals[-1]

        if "turnover" in label:
            if any(k in label for k in ("intraday", "speculative")):
                found["intraday_turnover"] = abs(val)
            elif any(k in label for k in ("f&o", "fno", "future", "option", "non-speculative", "derivative", "commodity", "currency")):
                found["fno_turnover"] = (found["fno_turnover"] or 0.0) + abs(val)
            continue

        if any(k in label for k in ("intraday", "speculative")) and any(k in label for k in ("profit", "loss", "p&l", "pnl", "net", "realized", "realised", "gain", "income")):
            found["intraday_pnl"] = val
        elif any(k in label for k in ("f&o", "fno", "future", "option", "non-speculative", "derivative")) and any(k in label for k in ("profit", "loss", "p&l", "pnl", "net", "realized", "realised", "gain", "income")):
            found["fno_pnl"] = (found["fno_pnl"] or 0.0) + val
        elif any(k in label for k in ("short term", "stcg", "short-term")) and not any(k in label for k in ("turnover", "buy value", "sell value")):
            found["stcg"] = (found["stcg"] or 0.0) + val
        elif any(k in label for k in ("long term", "ltcg", "long-term")) and not any(k in label for k in ("turnover", "buy value", "sell value")):
            found["ltcg"] = (found["ltcg"] or 0.0) + val
        elif any(k in label for k in ("total charges", "other debits", "brokerage", "total expenses", "stt", "charges")):
            if found["charges"] is None or "total" in label:
                found["charges"] = abs(val)
        elif "dividend" in label and any(k in label for k in ("total", "net", "dividend")):
            found["dividend"] = abs(val)

    return found


def _find_header_row(df):
    """Finds the actual table header row in broker reports (usually row 5 to 30)."""
    header_keywords = (
        "symbol", "scrip", "instrument", "security", "isin", "stock",
        "profit", "p&l", "pnl", "realized", "realised", "gain",
        "buy value", "sell value", "qty", "quantity", "trade type"
    )
    best_idx = -1
    best_score = 0
    for idx in range(min(40, len(df))):
        row_vals = [_norm(x) for x in df.iloc[idx].tolist()]
        score = sum(1 for cell in row_vals if any(kw in cell for kw in header_keywords))
        if score > best_score:
            best_score = score
            best_idx = idx
    return best_idx if best_score >= 2 else -1


def _pick_col(cols, include_words, exclude_words=()):
    for c in cols:
        cn = _norm(c)
        if any(w in cn for w in include_words) and not any(e in cn for e in exclude_words):
            return c
    return None


def _parse_trade_table(df, sheet_cat):
    """Extracts trade-level P&L, turnover, and STCG/LTCG split from any broker detail sheet."""
    hdr_idx = _find_header_row(df)
    if hdr_idx == -1:
        return None

    headers = [str(x).strip() if pd.notna(x) else f"col_{i}" for i, x in enumerate(df.iloc[hdr_idx].tolist())]
    sub = df.iloc[hdr_idx + 1:].copy()
    sub.columns = headers
    sub = sub.dropna(how="all")

    pnl_col = _pick_col(
        headers,
        ("realized p&l", "realised p&l", "net p&l", "net profit", "profit/loss", "profit / loss", "profit", "p&l", "pnl", "gain", "taxable profit"),
        exclude_words=("unrealized", "unrealised", "%", "percent")
    )
    if not pnl_col:
        return None

    type_col = _pick_col(headers, ("type", "segment", "term", "category", "holding", "period"))
    buy_dt_col = _pick_col(headers, ("buy date", "purchase date", "entry date", "open date"))
    sell_dt_col = _pick_col(headers, ("sell date", "sale date", "exit date", "close date"))
    charges_col = _pick_col(headers, ("charges", "brokerage", "expenses", "total tax"))

    res = {
        "intraday_pnl": 0.0, "intraday_turnover": 0.0,
        "fno_pnl": 0.0, "fno_turnover": 0.0,
        "stcg": 0.0, "ltcg": 0.0, "charges": 0.0, "rows": 0
    }

    for _, r in sub.iterrows():
        # Skip footer/total rows to avoid double counting
        first_cells = " ".join(_norm(x) for x in r.iloc[:3].tolist())
        if any(t in first_cells for t in ("total", "grand total", "sub total", "summary")):
            continue

        pnl = _to_num(r.get(pnl_col))
        if pnl is None:
            continue

        res["rows"] += 1
        if charges_col:
            ch = _to_num(r.get(charges_col))
            if ch is not None:
                res["charges"] += abs(ch)

        row_type = _norm(r.get(type_col)) if type_col else ""

        # Classify trade
        if sheet_cat == "INTRADAY" or "intraday" in row_type or "speculative" in row_type:
            res["intraday_pnl"] += pnl
            res["intraday_turnover"] += abs(pnl)
        elif sheet_cat == "FNO" or any(k in row_type for k in ("f&o", "fno", "future", "option", "derivative")):
            res["fno_pnl"] += pnl
            res["fno_turnover"] += abs(pnl)
        elif "long" in row_type or "ltcg" in row_type:
            res["ltcg"] += pnl
        elif "short" in row_type or "stcg" in row_type:
            res["stcg"] += pnl
        else:
            # Check holding period from buy/sell dates if available
            classified = False
            if buy_dt_col and sell_dt_col:
                try:
                    d1 = pd.to_datetime(r.get(buy_dt_col), dayfirst=True, errors="coerce")
                    d2 = pd.to_datetime(r.get(sell_dt_col), dayfirst=True, errors="coerce")
                    if pd.notna(d1) and pd.notna(d2):
                        days = (d2 - d1).days
                        if days == 0 and sheet_cat == "EQUITY":
                            res["intraday_pnl"] += pnl
                            res["intraday_turnover"] += abs(pnl)
                        elif days > 365:
                            res["ltcg"] += pnl
                        else:
                            res["stcg"] += pnl
                        classified = True
                except Exception:
                    pass
            if not classified:
                res["stcg"] += pnl

    return res if res["rows"] > 0 else None


def parse_broker_pnl_file(uploaded_file):
    """Universal Broker Tax P&L Parser for Excel (.xlsx/.xls) and CSV files."""
    fname = uploaded_file.name.lower()
    raw = uploaded_file.getvalue()

    sheets = {}
    try:
        if fname.endswith(".csv"):
            sheets["CSV_Data"] = pd.read_csv(io.BytesIO(raw), header=None)
        else:
            xl = pd.ExcelFile(io.BytesIO(raw))
            for sname in xl.sheet_names:
                sheets[sname] = xl.parse(sname, header=None)
    except Exception as e:
        return None, f"File read error: {e}"

    summary_found = {
        "intraday_pnl": None, "intraday_turnover": None,
        "fno_pnl": None, "fno_turnover": None,
        "stcg": None, "ltcg": None, "charges": None, "dividend": None
    }
    table_totals = {
        "intraday_pnl": 0.0, "intraday_turnover": 0.0,
        "fno_pnl": 0.0, "fno_turnover": 0.0,
        "stcg": 0.0, "ltcg": 0.0, "charges": 0.0
    }
    sheet_logs = []

    for sname, df in sheets.items():
        if df is None or df.empty:
            continue
        cat = _detect_sheet_category(sname)

        # Pass 1: Summary scan on summary-like or small sheets
        if cat in ("SUMMARY", "UNKNOWN", "CHARGES", "DIVIDEND") or len(df) <= 60:
            s_res = _scan_summary_rows(df)
            for k, v in s_res.items():
                if v is not None and summary_found[k] is None:
                    summary_found[k] = v

        # Pass 2: Trade table scan on detail sheets
        if cat != "SUMMARY":
            t_res = _parse_trade_table(df, cat)
            if t_res:
                for k in table_totals:
                    table_totals[k] += t_res[k]
                sheet_logs.append({
                    "Sheet": sname,
                    "Category": cat,
                    "Trades": t_res["rows"],
                    "Intraday P&L": round(t_res["intraday_pnl"], 2),
                    "F&O P&L": round(t_res["fno_pnl"], 2),
                    "STCG": round(t_res["stcg"], 2),
                    "LTCG": round(t_res["ltcg"], 2),
                })

    # Reconcile: Prefer explicit summary values where found; fallback to trade-table totals
    final = {
        "intraday_pnl": round(summary_found["intraday_pnl"] if summary_found["intraday_pnl"] is not None else table_totals["intraday_pnl"], 2),
        "intraday_turnover": round(summary_found["intraday_turnover"] if summary_found["intraday_turnover"] is not None else table_totals["intraday_turnover"], 2),
        "fno_pnl": round(summary_found["fno_pnl"] if summary_found["fno_pnl"] is not None else table_totals["fno_pnl"], 2),
        "fno_turnover": round(summary_found["fno_turnover"] if summary_found["fno_turnover"] is not None else table_totals["fno_turnover"], 2),
        "stcg_111a": round(summary_found["stcg"] if summary_found["stcg"] is not None else table_totals["stcg"], 2),
        "ltcg_112a": round(summary_found["ltcg"] if summary_found["ltcg"] is not None else table_totals["ltcg"], 2),
        "charges": round(summary_found["charges"] if summary_found["charges"] is not None else table_totals["charges"], 2),
        "dividend": round(summary_found["dividend"] or 0.0, 2),
        "sheet_logs": sheet_logs,
        "sheets_scanned": list(sheets.keys()),
    }

    has_business_trading = (
        abs(final["intraday_pnl"]) > 0 or final["intraday_turnover"] > 0 or
        abs(final["fno_pnl"]) > 0 or final["fno_turnover"] > 0
    )
    final["recommended_itr"] = "ITR-3" if has_business_trading else "ITR-2"
    final["total_trading_turnover"] = round(final["intraday_turnover"] + final["fno_turnover"], 2)
    final["net_trading_profit"] = round(final["intraday_pnl"] + final["fno_pnl"] - final["charges"], 2)

    return final, None
