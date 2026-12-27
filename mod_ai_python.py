import io
import re
from datetime import datetime

import numpy as np
import pandas as pd
import streamlit as st

from ai_core import call_ai_chat, read_any_file, style_excel


def render_ai_python_tab(ai_cfg: dict):
    st.subheader("5) 2-Step AI Prompt → Python Runner")
    st.caption("स्टेप 1: AI को अपना नियम लिखें और Python कोड बनवाएँ → स्टेप 2: कोड कॉपी/पेस्ट करके Python से रन करें")

    files = st.file_uploader("डेटा फ़ाइलें अपलोड करें (PDF / Excel / CSV)", type=["xlsx", "xls", "csv", "pdf"], accept_multiple_files=True, key="ap_files")
    loaded_dfs, schema_txt = {}, []
    if files:
        for i, uf in enumerate(files, 1):
            df = read_any_file(uf.name, uf.getvalue())
            loaded_dfs[f"df_{i}"] = df
            schema_txt.append(f"`df_{i}` ({uf.name}): columns={list(df.columns)[:20]}\nSample:\n{df.head(3).to_csv(index=False)}")

    c1, c2 = st.columns(2)

    with c1:
        st.markdown("### स्टेप 1: AI Prompt (अपनी भाषा में लिखें)")
        user_prompt = st.text_area("AI को क्या काम करवाना है?", height=160, placeholder="उदाहरण: df_1 और df_2 को Bill No से मैच करो और Difference की नई शीट बनाओ...", key="ap_user_prompt")
        if st.button("🤖 AI से Python कोड बनवाएँ", type="primary", use_container_width=True):
            if not user_prompt.strip():
                st.warning("पहले अपना प्रॉम्प्ट लिखें।")
            else:
                with st.spinner("AI डेटा फ़ॉर्मेट समझकर Python कोड लिख रहा है..."):
                    try:
                        sys_p = (
                            "You are an expert Python/pandas developer for Indian accounting. "
                            "Available variables: pd, np, re, io, datetime, dfs, df_1, df_2... "
                            "Save final DataFrames in `output_sheets = {'Sheet1': final_df}`. Return ONLY ```python ... ``` code."
                        )
                        reply = call_ai_chat(
                            [{"role": "system", "content": sys_p}, {"role": "user", "content": "\n---\n".join(schema_txt) + f"\n\nTask:\n{user_prompt}"}],
                            ai_cfg,
                        )
                        m = re.search(r"```(?:python)?\s*(.*?)```", reply, flags=re.S)
                        st.session_state["generated_py_code"] = (m.group(1) if m else reply).strip()
                        st.success("Python कोड तैयार है! दाईं तरफ़ कॉपी/पेस्ट करके Run करें।")
                    except Exception as exc:
                        st.error(f"AI Error: {exc}")

        if st.session_state.get("generated_py_code"):
            st.markdown("**AI द्वारा बनाया गया Python कोड (Copy करें):**")
            st.code(st.session_state["generated_py_code"], language="python")

    with c2:
        st.markdown("### स्टेप 2: Python Runner (कोड पेस्ट करें व चलाएँ)")
        py_code = st.text_area("यहाँ Python कोड पेस्ट करें:", value=st.session_state.get("generated_py_code", ""), height=260, key="ap_py_runner")
        if st.button("▶ Run Python Code", type="primary", use_container_width=True):
            if not py_code.strip():
                st.warning("पहले Python कोड पेस्ट करें।")
            else:
                try:
                    env = {"pd": pd, "np": np, "re": re, "io": io, "datetime": datetime, "dfs": loaded_dfs, "output_sheets": {}, **loaded_dfs}
                    exec(py_code, env)
                    out_sheets = env.get("output_sheets", {})
                    if not isinstance(out_sheets, dict) or not out_sheets:
                        st.warning("कोड के अंत में `output_sheets = {'Result': df}` होना ज़रूरी है।")
                    else:
                        buf = io.BytesIO()
                        with pd.ExcelWriter(buf, engine="openpyxl") as w:
                            for sname, sdf in out_sheets.items():
                                if isinstance(sdf, pd.DataFrame):
                                    sdf.to_excel(w, sheet_name=re.sub(r'[\\/*?:\[\]]', "_", str(sname))[:31], index=False)
                            style_excel(w)
                        out_name = f"AI_Python_Output_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
                        st.success(f"{len(out_sheets)} शीट तैयार हो गईं!")
                        st.download_button(f"📥 Download Excel ({out_name})", buf.getvalue(), out_name, use_container_width=True)
                except Exception as exc:
                    st.error(f"Python Error: {exc}")
