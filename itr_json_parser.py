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


def _sum_keys(obj, keys):
    total = 0.0
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in keys:
                total += _num(v)
            else:
                total += _sum_keys(v, keys)
    elif isinstance(obj, list):
        for item in obj:
            total += _sum_keys(item, keys)
    return total


def _detect_itr_form(data, raw_text=""):
    explicit = str(_find_first_key(data, ["FormName", "ItrForm", "form_name", "recommended_itr"]) or "").upper()
    blob = f"{explicit} {raw_text[:600].upper()}"
    for code in ("ITR-7", "ITR-6", "ITR-5", "ITR-4", "ITR-3", "ITR-2", "ITR-1"):
        if code in blob or code.replace("-", "") in blob:
            return code
    if "ITR4" in json.dumps(data)[:500]:
        return "ITR-4"
    if "ITR1" in json.dumps(data)[:500]:
        return "ITR-1"
    return "ITR-4"


def _map_recommended_itr(form_code):
    mapping = {
        "ITR-1": "ITR-1 (Sahaj)",
        "ITR-2": "ITR-2",
        "ITR-3": "ITR-3",
        "ITR-4": "ITR-4 (Sugam)",
        "ITR-5": "ITR-5 (Firm/LLP)",
        "ITR-6": "ITR-6 (Company)",
        "ITR-7": "ITR-7 (Trust/Institution)",
    }
    return mapping.get(form_code, "ITR-4 (Sugam)")


def parse_uploaded_json_for_autofill(raw_text):
    """Parses App AI JSON or Portal ITR JSON (ITR-1 to ITR-7) into Tab 2 keys & archive metadata."""
    cleaned = str(raw_text or "").strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("Valid JSON object nahi mila.")
    data = json.loads(cleaned[start : end + 1])

    form_code = _detect_itr_form(data, cleaned)
    rec_itr = _map_recommended_itr(form_code)

    # Case 1: App AI JSON format
    if "profile" in data and isinstance(data["profile"], dict) and "income" in data:
        prof = data.get("profile") or {}
        inc = data.get("income") or {}
        ded = data.get("deductions") or {}
        tax = data.get("taxes") or {}
        turn_dig = _num(inc.get("net_business_bank_receipts")) or max(
            0.0, _num(inc.get("bank_total_credits")) - _num(inc.get("non_business_credits"))
        )
        pan = str(prof.get("pan", "")).upper().strip()
        return {
            "source_type": "AI_JSON",
            "form_code": form_code,
            "recommended_itr": data.get("recommended_itr") or rec_itr,
            "meta": {
                "pan": pan,
                "ack_no": str(data.get("ack_no", "")).strip(),
                "filing_section": str(data.get("filing_section", "")).strip(),
                "assessment_year": str(data.get("assessment_year", "")).strip(),
                "status": str(data.get("status", "Draft / Extracted")).strip(),
            },
            "session_fields": {
                "inp_name": str(prof.get("name", "")).strip(),
                "inp_pan": pan,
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

    # Case 2: Income Tax Portal ITR JSON (ITR-1 to ITR-7)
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

    salary = _num(_find_first_key(data, ["GrossSalary", "Salary", "IncomeFromSal", "AllSalaries"]))
    turn_dig = _num(_find_first_key(data, ["GrossTurnRecvBank", "TotReceiptBank", "TurnoverBank"]))
    turn_cash = _num(_find_first_key(data, ["GrossTurnRecvCash", "TotReceiptCash", "TurnoverCash"]))
    biz_profit = _num(
        _find_first_key(
            data,
            [
                "TotPresumInc44AD",
                "PresumptiveInc44AD",
                "TotalIncomeOfIW",
                "ProfitsGainsBP",
                "TotIncBP",
            ],
        )
    )

    stcg = _sum_keys(data, ["STCG111A", "ShortTermCapGain111A", "TotalSTCG"])
    ltcg = _sum_keys(data, ["LTCG112A", "LongTermCapGain112A", "TotalLTCG"])
    sav_int = _num(_find_first_key(data, ["SavingsBankInterest", "InterestInc", "TotOthSrc"]))
    fd_int = _num(_find_first_key(data, ["InterestFromDeposits", "FDInterest"]))
    div_val = _num(_find_first_key(data, ["DividendInc", "TotDividend"]))

    ded_80c = _num(_find_first_key(data, ["Section80C", "TotalChapterVIA"]))
    ded_80d = _num(_find_first_key(data, ["Section80D"]))

    tds_val = _sum_keys(data, ["TotalTDSOnSalaries", "TotTDSOnOthThanSal", "TotalTaxDeducted"])
    adv_tax = _num(_find_first_key(data, ["AdvanceTax"]))
    sat_tax = _num(_find_first_key(data, ["SelfAssessmentTax"]))

    ack_no = str(_find_first_key(data, ["AckNo", "AcknowledgementNumber", "ReceiptNo"]) or "").strip()
    filing_sec = str(_find_first_key(data, ["ReturnFileSec", "FilingSection"]) or "").strip()
    ay = str(_find_first_key(data, ["AssessmentYear", "AY"]) or "").strip()

    has_biz = (turn_dig + turn_cash + biz_profit) > 0
    biz_mode = (
        "44AD - Presumptive Business (6% / 8%)"
        if form_code == "ITR-4" and has_biz
        else ("Normal Business / P&L" if form_code in ("ITR-3", "ITR-5", "ITR-6") and has_biz else "No Business Income")
    )

    return {
        "source_type": "PORTAL_JSON",
        "form_code": form_code,
        "recommended_itr": rec_itr,
        "meta": {
            "pan": pan,
            "ack_no": ack_no,
            "filing_section": filing_sec,
            "assessment_year": ay,
            "status": "Portal JSON Imported",
        },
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
            "inp_biz_mode": biz_mode,
            "inp_stcg": stcg,
            "inp_ltcg": ltcg,
            "inp_sav_int": sav_int,
            "inp_fd_int": fd_int,
            "inp_div": div_val,
            "inp_80c": ded_80c,
            "inp_80d": ded_80d,
            "inp_tds": tds_val,
            "inp_adv": adv_tax,
            "inp_sat": sat_tax,
        },
    }
