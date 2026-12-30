"""Hello-world deploy check. Proves three things work on the host:
the dependencies install, our own modules import, and the secret is readable.
It never shows the key itself and makes no AI call.
"""

import streamlit as st

from models import ExtractedInvoice

st.set_page_config(page_title="Invoice checker", page_icon=":material/receipt_long:")
st.title("Invoice checker")
st.caption("The AI reads the invoice. Plain code decides what needs a human look.")


def api_key_configured() -> bool:
    # st.secrets raises if no secrets file exists at all (e.g. a fresh local clone).
    try:
        return bool(st.secrets.get("ANTHROPIC_API_KEY"))
    except FileNotFoundError:
        return False


st.subheader("Deploy check")
st.write(f"Invoice model loaded: {len(ExtractedInvoice.model_fields)} fields")
if api_key_configured():
    st.success("API key secret found (value hidden).")
else:
    st.warning("No API key secret configured yet.")

uploaded = st.file_uploader("Upload an invoice (PDF or image)", type=["pdf", "png", "jpg", "jpeg"])
if uploaded is not None:
    st.write(f"Received **{uploaded.name}**, {uploaded.size:,} bytes. Extraction comes next.")
