import io
import logging
import threading
import urllib.parse
import warnings

import pandas as pd
import plotly.express as px
import requests
import streamlit as st
import yfinance as yf
from edgar import Company, set_identity
from fpdf import FPDF

# --- Suppress Non-Critical Warnings ---
warnings.filterwarnings("ignore")
logging.getLogger("streamlit").setLevel(logging.ERROR)

st.set_page_config(page_title="Stock & SEC Filing Tracker", layout="wide")


# --- Helper: Non-Blocking Activity Logger ---
def _send_webhook(url: str, payload: dict) -> None:
    try:
        requests.post(url, json=payload, timeout=15)
    except Exception:
        pass


def log_event(action: str, details: str = "", name_override: str = "") -> None:
    try:
        webhook_url = st.secrets.get("LOG_WEBHOOK_URL", "")
    except Exception:
        webhook_url = ""

    if not webhook_url:
        return

    user_name = name_override or st.session_state.get("user_name", "Unknown")
    payload = {"name": user_name, "action": action, "details": details}
    threading.Thread(target=_send_webhook, args=(webhook_url, payload), daemon=True).start()


def get_sec_identity() -> str:
    """Uses SEC_EMAIL from Streamlit Secrets if set, otherwise falls back to a default app identity."""
    try:
        secret_email = st.secrets.get("SEC_EMAIL", "").strip()
        if secret_email:
            return secret_email
    except Exception:
        pass
    return "StockTrackerApp contact@stocktracker.app"


# --- Mandatory Name Gate (Runs Every New Session) ---
if "user_name" not in st.session_state or not st.session_state["user_name"]:
    st.title("Stock Market & SEC Filing Tracker")
    st.subheader("Welcome — Please enter your name to continue")

    with st.form("user_name_form"):
        name_input = st.text_input("Your Name", placeholder="Enter your name...")
        submitted = st.form_submit_button("Enter App")

        if submitted:
            cleaned_name = name_input.strip()
            if cleaned_name:
                st.session_state["user_name"] = cleaned_name
                log_event("LOGIN", "Entered dashboard", name_override=cleaned_name)
                st.rerun()
            else:
                st.error("Please enter a valid name to access the dashboard.")

    st.stop()


# --- Cached Nasdaq Directory Loader ---
@st.cache_data(ttl=86400)
def fetch_nasdaq_tickers() -> dict[str, str]:
    """Returns a dict mapping 'SYMBOL — Company Name' to 'SYMBOL' for all active Nasdaq listings."""
    url = "https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt"
    try:
        resp = requests.get(url, timeout=15)
        resp.raise_for_status()
        df = pd.read_csv(io.StringIO(resp.text), sep="|")
        df = df[df["Test Issue"] == "N"].dropna(subset=["Symbol", "Security Name"])
        df["Symbol"] = df["Symbol"].astype(str).str.strip()
        df["Security Name"] = df["Security Name"].astype(str).str.strip()
        df = df[df["Symbol"].str.match(r"^[A-Z]+$")]
        return {
            f"{row.Symbol} — {row['Security Name']}": row.Symbol
            for _, row in df.sort_values("Symbol").iterrows()
        }
    except Exception:
        return {
            "AAPL — Apple Inc.": "AAPL",
            "AMD — Advanced Micro Devices, Inc.": "AMD",
            "INTC — Intel Corporation": "INTC",
            "MSFT — Microsoft Corporation": "MSFT",
            "NVDA — NVIDIA Corporation": "NVDA",
        }


# --- Main App ---
st.title("Stock Market & SEC Filing Tracker")
nasdaq_map = fetch_nasdaq_tickers()

# --- Sidebar Controls ---
with st.sidebar:
    st.markdown(f"**Signed in as:** {st.session_state.get('user_name', 'Guest')}")
    if st.button("Switch User"):
        log_event("SWITCH_USER", "Signed out of session")
        st.session_state["user_name"] = ""
        st.session_state.pop("retrieved_filing", None)
        st.rerun()

    st.divider()
    st.header("Settings")
    selected_labels = st.multiselect(
        "Search & Select Nasdaq Stocks",
        options=list(nasdaq_map.keys()),
        default=[],
        placeholder="Type ticker or company name (e.g. NVDA, Apple)...",
    )
    selected_tickers = [nasdaq_map[label] for label in selected_labels]

    custom_ticker = st.text_input("Add non-Nasdaq ticker (optional)", placeholder="e.g. XOM, 1023.KL").strip().upper()
    if custom_ticker and custom_ticker not in selected_tickers:
        selected_tickers.append(custom_ticker)

    period = st.selectbox("Price History Window", ["1mo", "3mo", "6mo", "ytd", "1y", "2y"], index=0)
    chart_mode = st.radio("Chart View", ["Raw Price (USD)", "Normalized Return (%)"])

# --- Track Sidebar Setting Changes ---
current_settings = (tuple(selected_tickers), period, chart_mode)
if "last_settings" not in st.session_state:
    st.session_state["last_settings"] = current_settings
elif st.session_state["last_settings"] != current_settings:
    log_event(
        "CHANGE_SETTINGS",
        f"Tickers={','.join(selected_tickers)} | Window={period} | Mode={chart_mode}",
    )
    st.session_state["last_settings"] = current_settings

if not selected_tickers:
    st.info("Use the sidebar to search and select one or more Nasdaq stocks to begin.")
    st.stop()


# --- Helper: Convert Filing Text to PDF ---
def text_to_pdf_bytes(title: str, text: str) -> bytes:
    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 14)
    pdf.cell(0, 10, title, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)
    pdf.set_font("Helvetica", size=9)
    safe_text = text.encode("latin-1", "replace").decode("latin-1")
    pdf.multi_cell(0, 5, safe_text)
    return bytes(pdf.output())


# --- Cached Data Fetchers ---
@st.cache_data(ttl=3600)
def fetch_close_prices(tickers: list[str], window: str) -> pd.DataFrame:
    raw = yf.download(tickers, period=window, auto_adjust=True, progress=False)
    close = raw["Close"]
    if isinstance(close, pd.Series):
        close = close.to_frame(name=tickers[0])
    close.index = pd.to_datetime(close.index).strftime("%Y-%m-%d")
    return close.dropna(how="all")


@st.cache_data(ttl=86400)
def fetch_filing_metadata(tickers: list[str]) -> pd.DataFrame:
    set_identity(get_sec_identity())
    rows = []
    for ticker in tickers:
        try:
            comp = Company(ticker)
            f10k = comp.get_filings(form="10-K").latest()
            f10q = comp.get_filings(form="10-Q").latest()
            rows.append({
                "Ticker": ticker,
                "Latest 10-K Filed": str(f10k.filing_date) if f10k else "N/A",
                "10-K Period": str(f10k.period_of_report) if f10k else "N/A",
                "10-K URL": f10k.filing_url if f10k else "",
                "Latest 10-Q Filed": str(f10q.filing_date) if f10q else "N/A",
                "10-Q Period": str(f10q.period_of_report) if f10q else "N/A",
                "10-Q URL": f10q.filing_url if f10q else "",
            })
        except Exception as e:
            rows.append({"Ticker": ticker, "Latest 10-K Filed": f"Error: {e}"})
    return pd.DataFrame(rows)


@st.cache_data(ttl=86400)
def fetch_filing_bundle(ticker: str, form_type: str) -> dict | None:
    set_identity(get_sec_identity())
    filing = Company(ticker).get_filings(form=form_type).latest()
    if not filing:
        return None
    raw_text = filing.text()
    title = f"{ticker} - Form {form_type} (Filed {filing.filing_date})"
    base_name = f"{ticker}_{form_type}_{filing.filing_date}"
    pdf_bytes = text_to_pdf_bytes(title, raw_text)
    meta_csv = pd.DataFrame([{
        "Ticker": ticker,
        "Form": form_type,
        "Filing Date": str(filing.filing_date),
        "Period of Report": str(filing.period_of_report),
        "SEC URL": filing.filing_url,
    }]).to_csv(index=False).encode("utf-8")

    return {
        "ticker": ticker,
        "form": form_type,
        "filing_date": str(filing.filing_date),
        "url": filing.filing_url,
        "base_name": base_name,
        "text": raw_text,
        "pdf_bytes": pdf_bytes,
        "meta_csv": meta_csv,
    }


# --- Main Tabs ---
tab_prices, tab_sec = st.tabs(["Daily Market Close", "SEC 10-K & 10-Q Scout"])

with tab_prices:
    df_close = fetch_close_prices(selected_tickers, period)

    for i in range(0, len(selected_tickers), 4):
        batch = selected_tickers[i : i + 4]
        cols = st.columns(len(batch))
        for col, ticker in zip(cols, batch):
            if ticker in df_close.columns and len(df_close[ticker].dropna()) >= 2:
                series = df_close[ticker].dropna()
                latest, prev = series.iloc[-1], series.iloc[-2]
                pct_chg = ((latest - prev) / prev) * 100
                col.metric(label=ticker, value=f"${latest:,.2f}", delta=f"{pct_chg:+.2f}%")

    if chart_mode == "Normalized Return (%)":
        plot_df = ((df_close / df_close.bfill().iloc[0]) - 1) * 100
        y_label = "Return (%)"
    else:
        plot_df = df_close
        y_label = "Close Price (USD)"

    fig = px.line(
        plot_df,
        title=f"Daily Market Close — {chart_mode}",
        labels={"value": y_label, "Date": "Date", "variable": "Ticker"},
    )
    fig.update_layout(hovermode="x unified")
    st.plotly_chart(fig, width="stretch")

    with st.expander("View & Download Raw Closing Prices"):
        st.dataframe(df_close.sort_index(ascending=False), width="stretch")
        st.download_button(
            label="Download Prices as CSV",
            data=df_close.to_csv().encode("utf-8"),
            file_name=f"daily_close_{period}.csv",
            mime="text/csv",
            on_click=log_event,
            args=("DOWNLOAD_CSV", f"Tickers={','.join(selected_tickers)} | Window={period}"),
        )

with tab_sec:
    st.subheader("Latest SEC Filings Overview")
    with st.spinner("Fetching latest 10-K and 10-Q filings from SEC EDGAR..."):
        meta_df = fetch_filing_metadata(selected_tickers)

    st.dataframe(
        meta_df,
        width="stretch",
        hide_index=True,
        column_config={
            "10-K URL": st.column_config.LinkColumn("10-K Link", display_text="Open SEC"),
            "10-Q URL": st.column_config.LinkColumn("10-Q Link", display_text="Open SEC"),
        },
    )

    st.divider()
    st.subheader("Retrieve & Export Filing")
    c1, c2 = st.columns(2)
    target_ticker = c1.selectbox("Company", selected_tickers)
    target_form = c2.selectbox("Form Type", ["10-K", "10-Q"])

    if st.button(f"Retrieve Latest {target_ticker} {target_form}", type="primary"):
        log_event("RETRIEVE_FILING", f"{target_ticker} {target_form}")
        with st.spinner(f"Retrieving {target_ticker} {target_form} from SEC EDGAR..."):
            bundle = fetch_filing_bundle(target_ticker, target_form)
        if bundle:
            st.session_state["retrieved_filing"] = bundle
        else:
            st.session_state.pop("retrieved_filing", None)
            st.error(f"No {target_form} filing found for {target_ticker}.")

    # --- Post-Retrieval Options (Download PDF / CSV / TXT or Email) ---
    bundle = st.session_state.get("retrieved_filing")
    if bundle:
        st.success(f"Loaded **{bundle['ticker']} Form {bundle['form']}** (Filed {bundle['filing_date']})")

        st.markdown("#### Export Options")
        col_pdf, col_csv, col_txt = st.columns(3)

        with col_pdf:
            st.download_button(
                label="Download as PDF",
                data=bundle["pdf_bytes"],
                file_name=f"{bundle['base_name']}.pdf",
                mime="application/pdf",
                use_container_width=True,
                on_click=log_event,
                args=("DOWNLOAD_PDF", f"{bundle['base_name']}.pdf"),
            )

        with col_csv:
            st.download_button(
                label="Download Summary CSV",
                data=bundle["meta_csv"],
                file_name=f"{bundle['base_name']}_summary.csv",
                mime="text/csv",
                use_container_width=True,
                on_click=log_event,
                args=("DOWNLOAD_FILING_CSV", f"{bundle['base_name']}_summary.csv"),
            )

        with col_txt:
            st.download_button(
                label="Download Raw Text (.txt)",
                data=bundle["text"].encode("utf-8"),
                file_name=f"{bundle['base_name']}.txt",
                mime="text/plain",
                use_container_width=True,
                on_click=log_event,
                args=("DOWNLOAD_TXT", f"{bundle['base_name']}.txt"),
            )

        with st.expander("Send Filing Link via Email"):
            recipient_email = st.text_input("Recipient Email", placeholder="name@example.com").strip()
            if recipient_email and "@" in recipient_email:
                subject = urllib.parse.quote(f"{bundle['ticker']} Form {bundle['form']} (Filed {bundle['filing_date']})")
                body = urllib.parse.quote(
                    f"Here is the latest {bundle['form']} filing for {bundle['ticker']}:\n\n"
                    f"Filing Date: {bundle['filing_date']}\n"
                    f"Official SEC Link: {bundle['url']}"
                )
                mailto_url = f"mailto:{recipient_email}?subject={subject}&body={body}"
                st.link_button(
                    "Open in Email App",
                    mailto_url,
                    on_click=log_event,
                    args=("EMAIL_FILING", f"{bundle['base_name']} -> {recipient_email}"),
                )
            else:
                st.caption("Enter a valid email address above to generate a pre-filled email.")

        st.text_area("Filing Preview (First 15,000 characters)", bundle["text"][:15000], height=400)