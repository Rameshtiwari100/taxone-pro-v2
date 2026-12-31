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


def _detect_itr_form(data, raw_text=""):
    explicit = str(
        _find_first_key(data, ["FormName", "ItrForm", "form_name", "recommended_itr"]) or ""
    ).upper()
    head_blob = json.dumps(data)[:1500].upper()
    blob = f"{explicit} {head_blob} {raw_text[:400].upper()}"
    for code in ("ITR-7", "ITR-6", "ITR-5", "ITR-4", "ITR-3", "ITR-2", "ITR-1"):
        compact = code.replace("-", "")
        if code in blob or compact in blob or f"FORM_{compact}" in blob:
            return code
    return "ITR-4"


def _map_recommended_itr(form_code):
    return {
        "ITR-1": "ITR-1 (Sahaj)",
        "ITR-2": "ITR-2",
        "ITR-3": "ITR-3",
        "ITR-4": "ITR-4 (Sugam)",
        "ITR-5": "ITR-5 (Firm/LLP)",
        "ITR-6": "ITR-6 (Company)",
        "ITR-7": "ITR-7 (Trust/Institution)",
    }.get(form_code, "ITR-4 (Sugam)")


def _map_filing_section(code):
    s = str(code or "").strip()
    sec_map = {
        "11": "139(1)",
        "12": "139(4)",
        "13": "142(1)",
        "14": "148",
        "15": "153A",
        "16": "153C",
        "17": "139(5)",
        "18": "139(9)",
        "20": "119(2)(b)",
        "21": "139(8A)",
    }
    return sec_map.get(s, s)


def _format_ay(ay_raw):
    s = str(ay_raw or "").strip()
    if re.match(r"^\d{4}$", s):
        yr = int(s)
        return f"{yr}-{str(yr + 1)[-2:]}"
    return s


def _extract_other_sources(data):
    """Extracts Savings Interest, FD Interest, Dividend from OthersIncDtlsOthSrc or direct keys."""
    sav_int, fd_int, div_val = 0.0, 0.0, 0.0
    oth_list = _find_first_key(data, ["OthersIncDtlsOthSrc"])
    if isinstance(oth_list, list):
        for item in oth_list:
            if not isinstance(item, dict):
                continue
            desc = str(item.get("OthSrcNatureDesc") or "").upper()
            amt = _num(item.get("OthSrcOthAmount"))
            if "SAV" in desc:
                sav_int += amt
            elif "IFD" in desc or "FD" in desc or "DEP" in desc:
                fd_int += amt
            elif "DIV" in desc:
                div_val += amt

    if sav_int == 0.0:
        sav_int = _num(_find_first_key(data, ["SavingsBankInterest", "InterestInc"]))
    if fd_int == 0.0:
        fd_int = _num(_find_first_key(data, ["InterestFromDeposits", "FDInterest"]))
    if div_val == 0.0:
        div_val = _num(_find_first_key(data, ["DividendInc", "TotDividend"]))
    return sav_int, fd_int, div_val


def _extract_address(data):
    addr_obj = _find_first_key(data, ["Address"])
    if isinstance(addr_obj, dict):
        parts = [
            addr_obj.get("ResidenceNo"),
            addr_obj.get("ResidenceName"),
            addr_obj.get("RoadOrStreet"),
            addr_obj.get("LocalityOrArea"),
            addr_obj.get("CityOrTownOrDistrict"),
            addr_obj.get("PinCode"),
        ]
        cleaned = [str(p).strip() for p in parts if p not in (None, "", "00", 0)]
        if cleaned:
            return ", ".join(cleaned)
    return str(_find_first_key(data, ["AddrDetail", "ResidenceName", "ResidenceNo"]) or "").strip()


def _extract_bank(data):
    bank_list = _find_first_key(data, ["AddtnlBankDetails"])
    if isinstance(bank_list, list) and bank_list:
        b = bank_list[0] if isinstance(bank_list[0], dict) else {}
        bname = str(b.get("BankName") or "").strip()
        acc = str(b.get("BankAccountNo") or "").strip()
        ifsc = str(b.get("IFSCCode") or "").strip()
        btype = str(b.get("AccountType") or "").strip()
        ref_flag = str(b.get("UseForRefund") or "").lower()
        parts = [p for p in (bname, f"A/C NO: {acc}" if acc else "", f"Type: {btype}" if btype else "", f"IFSC: {ifsc}" if ifsc else "") if p]
        if ref_flag in ("true", "y", "yes"):
            parts.append("Nominated for Refund: Yes")
        if parts:
            return ", ".join(parts)
    bname = str(_find_first_key(data, ["BankName"]) or "").strip()
    acc = str(_find_first_key(data, ["BankAccountNo"]) or "").strip()
    ifsc = str(_find_first_key(data, ["IFSCCode"]) or "").strip()
    return ", ".join(p for p in (bname, acc, ifsc) if p)


def _extract_business_meta(data):
    nat_list = _find_first_key(data, ["NatOfBus44AD", "NatOfBus44ADA", "NatureOfBusiness"])
    if isinstance(nat_list, list) and nat_list:
        item = nat_list[0] if isinstance(nat_list[0], dict) else {}
        tname = str(item.get("NameOfBusiness") or item.get("TradeName1") or "").strip()
        bcode = str(item.get("CodeAD") or item.get("Code") or "").strip()
        if tname and bcode:
            return f"{tname} (Code: {bcode})"
        return tname or bcode
    return str(_find_first_key(data, ["NameOfBusiness", "TradeName1"]) or "").strip()


def parse_uploaded_json_for_autofill(raw_text):
    """Parses Portal ITR JSON (ITR-1 to ITR-7) or App AI JSON into Tab 2 keys, Balance Sheet & metadata."""
    cleaned = str(raw_text or "").strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("Valid JSON object nahi mila.")
    data = json.loads(cleaned[start : end + 1])

    form_code = _detect_itr_form(data, cleaned)
    rec_itr = _map_recommended_itr(form_code)

    # Case 1: App AI JSON
    if isinstance(data.get("profile"), dict) and isinstance(data.get("income"), dict):
        prof = data.get("profile") or {}
        inc = data.get("income") or {}
        ded = data.get("deductions") or {}
        tax = data.get("taxes") or {}
        turn_dig = _num(inc.get("net_business_bank_receipts")) or max(
            0.0, _num(inc.get("bank_total_credits")) - _num(inc.get("non_business_credits"))
        )
        pan = str(prof.get("pan", "")).upper().strip()
        total_inc = (
            _num(inc.get("gross_salary"))
            + turn_dig
            + _num(inc.get("savings_int"))
            + _num(inc.get("fd_int"))
            + _num(inc.get("dividend"))
        )
        return {
            "source_type": "AI_JSON",
            "form_code": form_code,
            "recommended_itr": data.get("recommended_itr") or rec_itr,
            "meta": {
                "pan": pan,
                "name": str(prof.get("name", "")).strip(),
                "father_name": str(prof.get("father_name", "")).strip(),
                "trade_name": str(prof.get("trade_name", "")).strip(),
                "gstin": str(prof.get("gstin", "")).strip(),
                "ack_no": str(data.get("ack_no", "")).strip(),
                "filing_date": str(data.get("filing_date", "")).strip(),
                "filing_due_date": str(data.get("filing_due_date", "")).strip(),
                "filing_section": str(data.get("filing_section", "")).strip(),
                "assessment_year": _format_ay(data.get("assessment_year", "")),
                "total_income": total_inc,
                "status": str(data.get("status", "Draft / Extracted")).strip(),
            },
            "balance_sheet": {},
            "session_fields": {
                "inp_name": str(prof.get("name", "")).strip(),
                "inp_father_name": str(prof.get("father_name", "")).strip(),
                "inp_pan": pan,
                "inp_dob": str(prof.get("dob", "")).strip(),
                "inp_mobile": str(prof.get("mobile", "")).strip(),
                "inp_email": str(prof.get("email", "")).strip(),
                "inp_address": str(prof.get("address", "")).strip(),
                "inp_bank": str(prof.get("bank_details", "")).strip(),
                "inp_trade_name": str(prof.get("trade_name", "")).strip(),
                "inp_gstin": str(prof.get("gstin", "")).strip(),
                "inp_salary": _num(inc.get("gross_salary")),
                "inp_hp_income": _num(inc.get("house_property")),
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
                "inp_int_234": 0.0,
            },
        }

    # Case 2: Income Tax Portal ITR JSON (ITR-1 to ITR-7)
    pan = str(_find_first_key(data, ["PAN", "PANNo", "AssesseeVerPAN", "AssesseePAN", "pan"]) or "").upper().strip()
    first_n = str(_find_first_key(data, ["FirstName"]) or "").strip()
    mid_n = str(_find_first_key(data, ["MiddleName"]) or "").strip()
    last_n = str(_find_first_key(data, ["SurNameOrOrgName", "LastName"]) or "").strip()
    full_name = " ".join(p for p in (first_n, mid_n, last_n) if p).strip()
    if not full_name:
        full_name = str(_find_first_key(data, ["AssesseeVerName"]) or "").strip()

    father_name = str(_find_first_key(data, ["FatherName"]) or "").strip()
    trade_name = _extract_business_meta(data)
    gstin = str(_find_first_key(data, ["GSTINNo", "GSTIN"]) or "").upper().strip()

    dob = str(_find_first_key(data, ["DOB", "DateOfBirth", "OrgFoundDate"]) or "").strip()
    mobile = str(_find_first_key(data, ["MobileNo", "MobileNoSec"]) or "").strip()
    email = str(_find_first_key(data, ["EmailAddress"]) or "").strip()
    addr = _extract_address(data)
    bank_str = _extract_bank(data)

    salary = _num(_find_first_key(data, ["GrossSalary", "Salary", "IncomeFromSal", "AllSalaries"]))
    hp_income = _num(_find_first_key(data, ["TotalIncomeChargeableUnHP", "IncomeFromHP"]))
    turn_dig = _num(
        _find_first_key(
            data,
            ["GrsTrnOverBank", "GrossTurnRecvBank", "TotReceiptBank", "TurnoverBank"],
        )
    )
    turn_cash = _num(
        _find_first_key(
            data,
            ["GrsTotalTrnOverInCash", "GrossTurnRecvCash", "TotReceiptCash", "TurnoverCash"],
        )
    )
    biz_profit = _num(
        _find_first_key(
            data,
            [
                "TotPersumptiveInc44AD",
                "TotPresumInc44AD",
                "PresumptiveInc44AD",
                "IncChargeableUnderBus",
                "IncomeFromBusinessProf",
                "ProfitsGainsBP",
                "TotIncBP",
            ],
        )
    )

    stcg = _num(_find_first_key(data, ["TotalSTCG", "STCG111A", "ShortTermCapGain111A"]))
    ltcg = _num(_find_first_key(data, ["TotalLTCG", "LTCG112A", "LongTermCapGain112A"]))
    sav_int, fd_int, div_val = _extract_other_sources(data)

    ded_block = _find_first_key(data, ["DeductUndChapVIA", "UsrDeductUndChapVIA"]) or {}
    ded_80c = _num(ded_block.get("Section80C") if isinstance(ded_block, dict) else _find_first_key(data, ["Section80C"]))
    ded_80d = _num(ded_block.get("Section80D") if isinstance(ded_block, dict) else _find_first_key(data, ["Section80D"]))

    taxes_paid = _find_first_key(data, ["TaxesPaid"]) or {}
    if isinstance(taxes_paid, dict):
        tds_val = _num(taxes_paid.get("TDS"))
        adv_tax = _num(taxes_paid.get("AdvanceTax"))
        sat_tax = _num(taxes_paid.get("SelfAssessmentTax"))
    else:
        tds_val = _num(_find_first_key(data, ["TotalTaxDeducted", "TotalTDSonOthThanSals", "TotalTDSOnSalaries"]))
        adv_tax = _num(_find_first_key(data, ["AdvanceTax"]))
        sat_tax = _num(_find_first_key(data, ["SelfAssessmentTax"]))

    int_block = _find_first_key(data, ["IntrstPay"]) or {}
    int_234 = 0.0
    if isinstance(int_block, dict):
        int_234 = (
            _num(int_block.get("IntrstPayUs234A"))
            + _num(int_block.get("IntrstPayUs234B"))
            + _num(int_block.get("IntrstPayUs234C"))
            + _num(int_block.get("LateFilingFee234F"))
        )

    total_income = _num(_find_first_key(data, ["TotalIncome", "AggregateIncome"]))
    ack_no = str(_find_first_key(data, ["AckNo", "AcknowledgementNumber", "ReceiptNo"]) or "").strip()
    filing_date = str(_find_first_key(data, ["FilingDate", "JSONCreationDate", "CreationDate"]) or "").strip()
    filing_due_date = str(_find_first_key(data, ["ItrFilingDueDate"]) or "").strip()
    filing_sec = _map_filing_section(_find_first_key(data, ["ReturnFileSec", "FilingSection"]))
    ay = _format_ay(_find_first_key(data, ["AssessmentYear", "AY"]))

    filing_status_label = "Belated" if "139(4)" in filing_sec else ("Revised" if "139(5)" in filing_sec else "Original")

    fin_part = _find_first_key(data, ["FinanclPartclrOfBusiness"]) or {}
    balance_sheet = {}
    if isinstance(fin_part, dict):
        balance_sheet = {
            "capital": _num(fin_part.get("PartnerMemberOwnCapital")),
            "secured_loans": _num(fin_part.get("SecuredLoans")),
            "unsecured_loans": _num(fin_part.get("UnSecuredLoans")),
            "advances": _num(fin_part.get("Advances")),
            "sundry_creditors": _num(fin_part.get("SundryCreditors")),
            "other_liabilities": _num(fin_part.get("OthrCurrLiab")),
            "fixed_assets": _num(fin_part.get("FixedAssets")),
            "investments": _num(fin_part.get("Investments")),
            "inventories": _num(fin_part.get("Inventories")),
            "sundry_debtors": _num(fin_part.get("SundryDebtors")),
            "bank_balance": _num(fin_part.get("BalWithBanks")),
            "cash_in_hand": _num(fin_part.get("CashInHand")),
            "loans_and_advances": _num(fin_part.get("LoansAndAdvances")),
            "other_assets": _num(fin_part.get("OtherAssets")),
        }

    has_biz = (turn_dig + turn_cash + biz_profit) > 0
    biz_mode = (
        "44AD - Presumptive Business (6% / 8%)"
        if form_code == "ITR-4" and has_biz
        else (
            "Normal Business / P&L"
            if form_code in ("ITR-3", "ITR-5", "ITR-6") and has_biz
            else "No Business Income"
        )
    )

    return {
        "source_type": "PORTAL_JSON",
        "form_code": form_code,
        "recommended_itr": rec_itr,
        "meta": {
            "pan": pan,
            "name": full_name,
            "father_name": father_name,
            "trade_name": trade_name,
            "gstin": gstin,
            "ack_no": ack_no,
            "filing_date": filing_date,
            "filing_due_date": filing_due_date,
            "filing_section": filing_sec,
            "assessment_year": ay,
            "total_income": total_income,
            "status": filing_status_label,
        },
        "balance_sheet": balance_sheet,
        "session_fields": {
            "inp_name": full_name,
            "inp_father_name": father_name,
            "inp_pan": pan,
            "inp_dob": dob,
            "inp_mobile": mobile,
            "inp_email": email,
            "inp_address": addr,
            "inp_bank": bank_str,
            "inp_trade_name": trade_name,
            "inp_gstin": gstin,
            "inp_salary": salary,
            "inp_hp_income": hp_income,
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
            "inp_int_234": int_234,
        },
    }


def build_sheet_archive_row(parsed, tax_payable=0.0, best_regime="New Regime"):
    """Validates PAN and builds a clean archive row for ITR_Clients."""
    meta = (parsed or {}).get("meta") or {}
    fields = (parsed or {}).get("session_fields") or {}
    pan = str(meta.get("pan") or fields.get("inp_pan") or "").upper().strip()
    if not re.match(r"^[A-Z]{5}[0-9]{4}[A-Z]$", pan):
        return None, "Valid PAN nahi mila; ITR_Clients mein auto-save rok diya gaya hai."

    return {
        "PAN": pan,
        "Name": str(meta.get("name") or fields.get("inp_name") or "").strip(),
        "AY": str(meta.get("assessment_year") or "").strip(),
        "ITR_Form": str((parsed or {}).get("form_code") or "ITR-4").strip(),
        "Filing_Sec": str(meta.get("filing_section") or "").strip(),
        "Ack_No": str(meta.get("ack_no") or "").strip(),
        "Filing_Date": str(meta.get("filing_date") or "").strip(),
        "Total_Income": _num(meta.get("total_income")),
        "Best_Regime": best_regime,
        "Tax_Payable": _num(tax_payable),
        "Status": str(meta.get("status") or "Imported").strip(),
    }, None


def apply_json_autofill_to_session(session_state, parsed, apply_fn=None):
    """Writes parsed JSON into session_state and sets autofill_applied flag."""
    fields = (parsed or {}).get("session_fields") or {}
    if callable(apply_fn):
        apply_fn(fields)
    else:
        for k, v in fields.items():
            if v not in ("", None):
                session_state[k] = v
    session_state["recommended_itr"] = (parsed or {}).get("recommended_itr", "ITR-4 (Sugam)")
    session_state["itr_json_meta"] = (parsed or {}).get("meta", {})
    session_state["itr_json_balance_sheet"] = (parsed or {}).get("balance_sheet", {})
    session_state["autofill_applied"] = True
