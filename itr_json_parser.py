import json
import re


def _num(val, default=0.0):
    if val is None or isinstance(val, bool):
        return default
    if isinstance(val, (int, float)):
        return float(val)
    s = re.sub(r"[^\d.\-]", "", str(val).strip())
    if not s or s in ("-", ".", "-."):
        return default
    try:
        return float(s)
    except Exception:
        return default


def _find_first_key(obj, keys):
    if isinstance(obj, dict):
        for k in keys:
            if k in obj and obj[k] not in (None, "", []):
                return obj[k]
        for v in obj.values():
            found = _find_first_key(v, keys)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = _find_first_key(item, keys)
            if found is not None:
                return found
    return None


def parse_uploaded_json_for_autofill(raw_text):
    """Parses either App AI JSON or Income Tax Portal ITR JSON into Tab 2 session keys."""
    cleaned = str(raw_text or "").strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("Valid JSON object nahi mila.")
    data = json.loads(cleaned[start : end + 1])

    # Case 1: App AI JSON format
    if "profile" in data and isinstance(data["profile"], dict) and "income" in data:
        prof = data.get("profile") or {}
        inc = data.get("income") or {}
        ded = data.get("deductions") or {}
        tax = data.get("taxes") or {}
        turn_dig = _num(inc.get("net_business_bank_receipts")) or max(
            0.0, _num(inc.get("bank_total_credits")) - _num(inc.get("non_business_credits"))
        )
        return {
            "source_type": "AI_JSON",
            "recommended_itr": data.get("recommended_itr", "ITR-4 (Sugam)"),
            "session_fields": {
                "inp_name": str(prof.get("name", "")).strip(),
                "inp_pan": str(prof.get("pan", "")).upper().strip(),
                "inp_dob": str(prof.get("dob", "")).strip(),
                "inp_mobile": str(prof.get("mobile", "")).strip(),
                "inp_email": str(prof.get("email", "")).strip(),
                "inp_address": str(prof.get("address", "")).strip(),
                "inp_bank": str(prof.get("bank_details", "")).strip(),
                "inp_salary": _num(inc.get("gross_salary")),
                "inp_turn_dig": turn_dig,
                "inp_turn_cash": 0.0,
                "inp_biz_profit": round(turn_dig * 0.06) if turn_dig > 0 else 0.0,
                "inp_biz_mode": "44AD - Presumptive Business (6% / 8%)" if turn_dig > 0 else "No Business Income",
                "inp_stcg": _num(inc.get("stcg_111a")),
                "inp_ltcg": _num(inc.get("ltcg_112a")),
                "inp_sav_int": _num(inc.get("savings_int")),
                "inp_fd_int": _num(inc.get("fd_int")),
                "inp_div": _num(inc.get("dividend")),
                "inp_80c": _num(ded.get("ded_80c")),
                "inp_80d": _num(ded.get("ded_80d")),
                "inp_tds": _num(tax.get("tds_paid")),
                "inp_adv": _num(tax.get("advance_tax")),
                "inp_sat": _num(tax.get("self_asst_tax")),
            },
        }

    # Case 2: Income Tax Portal ITR JSON format
    pan = str(_find_first_key(data, ["PANNo", "pan", "AssesseePAN"]) or "").upper().strip()
    first_n = str(_find_first_key(data, ["FirstName"]) or "").strip()
    mid_n = str(_find_first_key(data, ["MiddleName"]) or "").strip()
    last_n = str(_find_first_key(data, ["SurNameOrOrgName", "LastName"]) or "").strip()
    full_name = " ".join(p for p in (first_n, mid_n, last_n) if p).strip()

    dob = str(_find_first_key(data, ["DOB", "DateOfBirth", "OrgFoundDate"]) or "").strip()
    mobile = str(_find_first_key(data, ["MobileNo", "MobileNoSec"]) or "").strip()
    email = str(_find_first_key(data, ["EmailAddress"]) or "").strip()
    addr = str(_find_first_key(data, ["ResidenceNo", "AddrDetail"]) or "").strip()
    ifsc = str(_find_first_key(data, ["IFSCCode"]) or "").strip()
    acc_no = str(_find_first_key(data, ["BankAccountNo"]) or "").strip()
    bank_str = ", ".join(p for p in (acc_no, ifsc) if p)

    salary = _num(_find_first_key(data, ["GrossSalary", "Salary", "IncomeFromSal"]))
    turn_dig = _num(_find_first_key(data, ["GrossTurnRecvBank", "TotReceiptBank", "TurnoverBank"]))
    turn_cash = _num(_find_first_key(data, ["GrossTurnRecvCash", "TotReceiptCash", "TurnoverCash"]))
    biz_profit = _num(_find_first_key(data, ["TotPresumInc44AD", "PresumptiveInc44AD", "TotalIncomeOfIW", "ProfitsGainsBP"]))
    sav_int = _num(_find_first_key(data, ["SavingsBankInterest", "InterestInc"]))
    div_val = _num(_find_first_key(data, ["DividendInc"]))
    ded_80c = _num(_find_first_key(data, ["Section80C"]))
    ded_80d = _num(_find_first_key(data, ["Section80D"]))
    tds_val = _num(_find_first_key(data, ["TotalTDSOnSalaries", "TotTDSOnOthThanSal", "TotalTaxDeducted"]))
    adv_tax = _num(_find_first_key(data, ["AdvanceTax"]))
    sat_tax = _num(_find_first_key(data, ["SelfAssessmentTax"]))

    form_name = str(_find_first_key(data, ["FormName"]) or "ITR-4").upper()
    rec_itr = "ITR-4 (Sugam)" if "4" in form_name else ("ITR-3" if "3" in form_name else ("ITR-2" if "2" in form_name else "ITR-1 (Sahaj)"))

    has_biz = (turn_dig + turn_cash + biz_profit) > 0
    return {
        "source_type": "PORTAL_JSON",
        "recommended_itr": rec_itr,
        "session_fields": {
            "inp_name": full_name,
            "inp_pan": pan,
            "inp_dob": dob,
            "inp_mobile": mobile,
            "inp_email": email,
            "inp_address": addr,
            "inp_bank": bank_str,
            "inp_salary": salary,
            "inp_turn_dig": turn_dig,
            "inp_turn_cash": turn_cash,
            "inp_biz_profit": biz_profit,
            "inp_biz_mode": "44AD - Presumptive Business (6% / 8%)" if has_biz else "No Business Income",
            "inp_stcg": 0.0,
            "inp_ltcg": 0.0,
            "inp_sav_int": sav_int,
            "inp_fd_int": 0.0,
            "inp_div": div_val,
            "inp_80c": ded_80c,
            "inp_80d": ded_80d,
            "inp_tds": tds_val,
            "inp_adv": adv_tax,
            "inp_sat": sat_tax,
        },
    }
