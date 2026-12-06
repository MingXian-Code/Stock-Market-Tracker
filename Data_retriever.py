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

st.set_page_config(page_title="Global Stock & Filing Tracker", layout="wide")

# --- Country / Exchange Filing Adaptations ---
EXCHANGE_FILING_MAP = {
    ".KL": {
        "region": "Malaysia (Bursa)",
        "annual": "Annual Report",
        "quarterly": "Quarterly Report",
        "portal": "Bursa Malaysia",
        "url": "https://www.bursamalaysia.com/market_information/announcements/company_announcement",
    },
    ".TW": {
        "region": "Taiwan (TWSE)",
        "annual": "Annual Report",
        "quarterly": "Quarterly Financial Report",
        "portal": "Taiwan MOPS",
        "url": "https://emops.twse.com.tw/server-java/t58query",
    },
    ".TWO": {
        "region": "Taiwan (TPEx)",
        "annual": "Annual Report",
        "quarterly": "Quarterly Financial Report",
        "portal": "Taiwan MOPS",
        "url": "https://emops.twse.com.tw/server-java/t58query",
    },
    ".HK": {
        "region": "Hong Kong (HKEX)",
        "annual": "Annual Report",
        "quarterly": "Interim / Quarterly Results",
        "portal": "HKEXnews",
        "url": "https://www.hkexnews.hk/index.htm",
    },
    ".SI": {
        "region": "Singapore (SGX)",
        "annual": "Annual Report",
        "quarterly": "Half-Year / Quarterly Results",
        "portal": "SGXNet",
        "url": "https://www.sgx.com/securities/company-announcements",
    },
    ".T": {
        "region": "Japan (TSE)",
        "annual": "Yukashoken Hokokusho (Annual)",
        "quarterly": "Shihanki Hokokusho (Quarterly)",
        "portal": "EDINET",
        "url": "https://disclosure2.edinet-fsa.go.jp/",
    },
    ".L": {
        "region": "UK (LSE)",
        "annual": "Annual Report",
        "quarterly": "Half-Year / Interim Report",
        "portal": "Companies House / RNS",
        "url": "https://www.londonstockexchange.com/news",
    },
    ".AX": {
        "region": "Australia (ASX)",
        "annual": "Annual Report",
        "quarterly": "Half-Year / Quarterly Report",
        "portal": "ASX Announcements",
        "url": "https://www.asx.com.au/markets/trade-our-cash-market/announcements",
    },
}


# --- Helpers: Webhook, Presets & SEC Identity ---
def get_webhook_url() -> str:
    try:
        return st.secrets.get("LOG_WEBHOOK_URL", "").strip()
    except Exception:
        return ""


def _send_webhook(url: str, payload: dict) -> None:
    try:
        requests.post(url, json=payload, timeout=15)
    except Exception:
        pass


def log_event(action: str, details: str = "", name_override: str = "") -> None:
    webhook_url = get_webhook_url()
    if not webhook_url:
        return
    user_name = name_override or st.session_state.get("user_name", "Unknown")
    payload = {"name": user_name, "action": action, "details": details}
    threading.Thread(target=_send_webhook, args=(webhook_url, payload), daemon=True).start()


def fetch_user_presets(user_name: str) -> dict:
    webhook_url = get_webhook_url()
    if not webhook_url or not user_name:
        return {}
    try:
        resp = requests.get(webhook_url, params={"user": user_name}, timeout=15)
        if resp.status_code == 200:
            data = resp.json()
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def save_user_preset(user_name: str, preset_name: str, settings: dict) -> bool:
    webhook_url = get_webhook_url()
    if not webhook_url:
        return False
    try:
        payload = {
            "type": "SAVE_PRESET",
            "name": user_name,
            "preset_name": preset_name,
            "settings": settings,
        }
        resp = requests.post(webhook_url, json=payload, timeout=15)
        return resp.status_code == 200
    except Exception:
        return False


def delete_user_preset(user_name: str, preset_name: str) -> bool:
    webhook_url = get_webhook_url()
    if not webhook_url:
        return False
    try:
        payload = {
            "type": "DELETE_PRESET",
            "name": user_name,
            "preset_name": preset_name,
        }
        resp = requests.post(webhook_url, json=payload, timeout=15)
        return resp.status_code == 200
    except Exception:
        return False


def get_sec_identity() -> str:
    try:
        secret_email = st.secrets.get("SEC_EMAIL", "").strip()
        if secret_email:
            return secret_email
    except Exception:
        pass
    return "StockTrackerApp contact@stocktracker.app"


def get_exchange_meta(ticker: str) -> dict | None:
    for suffix, meta in EXCHANGE_FILING_MAP.items():
        if ticker.upper().endswith(suffix):
            return meta
    if "." in ticker:
        return {
            "region": "International",
            "annual": "Annual Financial Statements",
            "quarterly": "Quarterly Financial Statements",
            "portal": "Yahoo Finance Financials",
            "url": f"https://finance.yahoo.com/quote/{ticker}/financials/",
        }
    return None


# --- Mandatory Name Gate (Runs Every New Session) ---
if "user_name" not in st.session_state or not st.session_state["user_name"]:
    st.title("Global Stock & Filing Tracker")
    st.subheader("Welcome — Please enter your name to continue")

    with st.form("user_name_form"):
        name_input = st.text_input("Your Name", placeholder="Enter your name...")
        submitted = st.form_submit_button("Enter App")

        if submitted:
            cleaned_name = name_input.strip()
            if cleaned_name:
                st.session_state["user_name"] = cleaned_name
                st.session_state["user_presets"] = fetch_user_presets(cleaned_name)
                log_event("LOGIN", "Entered dashboard", name_override=cleaned_name)
                st.rerun()
            else:
                st.error("Please enter a valid name to access the dashboard.")

    st.stop()


# --- Cached Nasdaq Directory Loader ---
@st.cache_data(ttl=86400)
def fetch_nasdaq_tickers() -> dict[str, str]:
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


# --- Cached Ticker Profile Resolver (Names, Country, Currency) ---
@st.cache_data(ttl=86400)
def fetch_ticker_profiles(tickers: list[str]) -> dict[str, dict]:
    profiles = {}
    for t in tickers:
        try:
            info = yf.Ticker(t).info
            name = info.get("shortName") or info.get("longName") or t
            country = info.get("country") or "Unknown"
            currency = info.get("currency") or "USD"
        except Exception:
            name, country, currency = t, "Unknown", "USD"
        profiles[t] = {"name": name, "country": country, "currency": currency}
    return profiles


def format_display_name(ticker: str, profiles: dict[str, dict]) -> str:
    name = profiles.get(ticker, {}).get("name", ticker)
    return f"{ticker} — {name}" if name and name != ticker else ticker


# --- Initialize Session State for Sidebar Controls ---
st.title("Global Stock & Filing Tracker")
nasdaq_map = fetch_nasdaq_tickers()

if "user_presets" not in st.session_state:
    st.session_state["user_presets"] = fetch_user_presets(st.session_state["user_name"])

for key, default_val in [
    ("sb_nasdaq", []),
    ("sb_custom", ""),
    ("sb_period", "1mo"),
    ("sb_chart_mode", "Raw Price"),
]:
    if key not in st.session_state:
        st.session_state[key] = default_val

# --- Sidebar Controls ---
with st.sidebar:
    current_user = st.session_state.get("user_name", "Guest")
    st.markdown(f"**Signed in as:** {current_user}")
    if st.button("Switch User"):
        log_event("SWITCH_USER", "Signed out of session")
        for k in ["user_name", "user_presets", "retrieved_filing", "last_settings"]:
            st.session_state.pop(k, None)
        st.rerun()

    st.divider()

    # --- Saved Settings (Presets) Manager ---
    st.header("Saved Settings")
    presets = st.session_state.get("user_presets", {})

    if presets:
        chosen_preset = st.selectbox("Your Saved Presets", list(presets.keys()))
        col_apply, col_del = st.columns(2)

        if col_apply.button("Apply", width="stretch", type="primary"):
            cfg = presets[chosen_preset]
            valid_nasdaq = [lbl for lbl in cfg.get("nasdaq", []) if lbl in nasdaq_map]
            st.session_state["sb_nasdaq"] = valid_nasdaq
            st.session_state["sb_custom"] = cfg.get("custom", "")
            st.session_state["sb_period"] = cfg.get("period", "1mo")
            st.session_state["sb_chart_mode"] = cfg.get("chart_mode", "Raw Price")
            log_event("APPLY_PRESET", chosen_preset)
            st.rerun()

        if col_del.button("Delete", width="stretch"):
            if delete_user_preset(current_user, chosen_preset):
                st.session_state["user_presets"].pop(chosen_preset, None)
                log_event("DELETE_PRESET", chosen_preset)
                st.toast(f"Deleted preset '{chosen_preset}'")
                st.rerun()
            else:
                st.error("Failed to delete preset.")
    else:
        st.caption("No saved presets yet. Configure your stocks below and save them.")

    with st.expander("Save Current Settings"):
        new_preset_name = st.text_input("Preset Name", placeholder="e.g. Tech + Bursa").strip()
        if st.button("Save Preset", width="stretch"):
            if not new_preset_name:
                st.warning("Enter a preset name first.")
            else:
                current_cfg = {
                    "nasdaq": st.session_state["sb_nasdaq"],
                    "custom": st.session_state["sb_custom"],
                    "period": st.session_state["sb_period"],
                    "chart_mode": st.session_state["sb_chart_mode"],
                }
                if save_user_preset(current_user, new_preset_name, current_cfg):
                    st.session_state["user_presets"][new_preset_name] = current_cfg
                    log_event("SAVE_PRESET", new_preset_name)
                    st.success(f"Saved '{new_preset_name}'!")
                    st.rerun()
                else:
                    st.error("Could not save preset. Check LOG_WEBHOOK_URL in Secrets.")

    st.divider()
    st.header("Settings")
    selected_labels = st.multiselect(
        "Search & Select Nasdaq Stocks",
        options=list(nasdaq_map.keys()),
        key="sb_nasdaq",
        placeholder="Type ticker or company name (e.g. NVDA, Apple)...",
    )
    selected_tickers = [nasdaq_map[label] for label in selected_labels]

    custom_input = st.text_input(
        "Add Non-Nasdaq / Overseas Tickers (comma-separated)",
        key="sb_custom",
        placeholder="e.g. XOM, 1023.KL, 2330.TW, 0700.HK",
        help="Use Yahoo Finance suffixes: .KL (Malaysia), .TW (Taiwan), .HK (Hong Kong), .SI (Singapore), .T (Japan), .L (UK).",
    )
    if custom_input:
        for raw_t in custom_input.split(","):
            t = raw_t.strip().upper()
            if t and t not in selected_tickers:
                selected_tickers.append(t)

    period = st.selectbox("Price History Window", ["1mo", "3mo", "6mo", "ytd", "1y", "2y"], key="sb_period")
    chart_mode = st.radio("Chart View", ["Raw Price", "Normalized Return (%)"], key="sb_chart_mode")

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
    st.info("Use the sidebar to apply a saved preset, select Nasdaq stocks, or enter overseas tickers (e.g., `1023.KL`, `2330.TW`, `XOM`).")
    st.stop()

profiles = fetch_ticker_profiles(selected_tickers)


# --- Helper: Convert Text / Tables to PDF ---
def text_to_pdf_bytes(title: str, text: str, monospace: bool = False) -> bytes:
    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 13)
    safe_title = title.replace("—", "-").encode("latin-1", "replace").decode("latin-1")
    pdf.multi_cell(0, 8, safe_title, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)
    pdf.set_font("Courier" if monospace else "Helvetica", size=8 if monospace else 9)
    safe_text = text.replace("—", "-").encode("latin-1", "replace").decode("latin-1")
    pdf.multi_cell(0, 4.5, safe_text)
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
def fetch_filing_metadata(tickers: list[str], _profiles: dict[str, dict]) -> pd.DataFrame:
    set_identity(get_sec_identity())
    rows = []
    for ticker in tickers:
        ext_meta = get_exchange_meta(ticker)
        if ext_meta is None:
            try:
                comp = Company(ticker)
                f_ann = comp.get_filings(form="10-K").latest()
                ann_label = "10-K"
                if not f_ann:
                    f_ann = comp.get_filings(form="20-F").latest()
                    ann_label = "20-F (ADR)"

                f_qtr = comp.get_filings(form="10-Q").latest()
                qtr_label = "10-Q"
                if not f_qtr:
                    f_qtr = comp.get_filings(form="6-K").latest()
                    qtr_label = "6-K (ADR)"

                rows.append({
                    "Company": format_display_name(ticker, _profiles),
                    "Region / Standard": "United States (SEC EDGAR)",
                    "Annual Report": f"{ann_label} ({f_ann.filing_date})" if f_ann else "N/A",
                    "Quarterly Report": f"{qtr_label} ({f_qtr.filing_date})" if f_qtr else "N/A",
                    "Filing Portal": f_ann.filing_url if f_ann else (f_qtr.filing_url if f_qtr else ""),
                })
            except Exception as e:
                rows.append({
                    "Company": format_display_name(ticker, _profiles),
                    "Region / Standard": "United States (SEC EDGAR)",
                    "Annual Report": f"Error: {e}",
                    "Quarterly Report": "N/A",
                    "Filing Portal": "",
                })
        else:
            rows.append({
                "Company": format_display_name(ticker, _profiles),
                "Region / Standard": ext_meta["region"],
                "Annual Report": f"{ext_meta['annual']} (via Yahoo/Portal)",
                "Quarterly Report": f"{ext_meta['quarterly']} (via Yahoo/Portal)",
                "Filing Portal": ext_meta["url"],
            })
    return pd.DataFrame(rows)


@st.cache_data(ttl=86400)
def fetch_filing_bundle(ticker: str, report_period: str, _profiles: dict[str, dict]) -> dict | None:
    display_name = format_display_name(ticker, _profiles)
    ext_meta = get_exchange_meta(ticker)

    if ext_meta is None:
        set_identity(get_sec_identity())
        comp = Company(ticker)
        if report_period == "Annual":
            filing = comp.get_filings(form="10-K").latest()
            form_label = "10-K"
            if not filing:
                filing = comp.get_filings(form="20-F").latest()
                form_label = "20-F"
        else:
            filing = comp.get_filings(form="10-Q").latest()
            form_label = "10-Q"
            if not filing:
                filing = comp.get_filings(form="6-K").latest()
                form_label = "6-K"

        if not filing:
            return None

        raw_text = filing.text()
        title = f"{display_name} - Form {form_label} (Filed {filing.filing_date})"
        base_name = f"{ticker}_{form_label}_{filing.filing_date}"
        pdf_bytes = text_to_pdf_bytes(title, raw_text, monospace=False)
        csv_bytes = pd.DataFrame([{
            "Ticker": ticker,
            "Company": _profiles.get(ticker, {}).get("name", ticker),
            "Form": form_label,
            "Filing Date": str(filing.filing_date),
            "Period of Report": str(filing.period_of_report),
            "SEC URL": filing.filing_url,
        }]).to_csv(index=False).encode("utf-8")

        return {
            "display_name": display_name,
            "report_label": f"Form {form_label} (Filed {filing.filing_date})",
            "url": filing.filing_url,
            "base_name": base_name,
            "text": raw_text,
            "pdf_bytes": pdf_bytes,
            "csv_bytes": csv_bytes,
        }
    else:
        yf_t = yf.Ticker(ticker)
        fin_df = yf_t.financials if report_period == "Annual" else yf_t.quarterly_financials
        if fin_df is None or fin_df.empty:
            return None

        fin_df = fin_df.copy()
        fin_df.columns = [str(c.date()) if hasattr(c, "date") else str(c) for c in fin_df.columns]
        report_name = ext_meta["annual"] if report_period == "Annual" else ext_meta["quarterly"]
        currency = _profiles.get(ticker, {}).get("currency", "")
        table_text = (
            f"Company: {display_name}\n"
            f"Region: {ext_meta['region']} | Currency: {currency}\n"
            f"Official Portal: {ext_meta['url']}\n\n"
            f"{fin_df.to_string()}"
        )
        title = f"{display_name} - {report_name}"
        base_name = f"{ticker.replace('.', '_')}_{report_period}_Financials"
        pdf_bytes = text_to_pdf_bytes(title, table_text, monospace=True)
        csv_bytes = fin_df.to_csv().encode("utf-8")

        return {
            "display_name": display_name,
            "report_label": f"{report_name} ({ext_meta['region']})",
            "url": ext_meta["url"],
            "base_name": base_name,
            "text": table_text,
            "pdf_bytes": pdf_bytes,
            "csv_bytes": csv_bytes,
        }


# --- Main Tabs ---
tab_prices, tab_sec = st.tabs(["Daily Market Close", "Global Filings & Financial Reports"])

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
                curr = profiles.get(ticker, {}).get("currency", "USD")
                label = format_display_name(ticker, profiles)
                col.metric(label=label, value=f"{curr} {latest:,.2f}", delta=f"{pct_chg:+.2f}%")

    labeled_df = df_close.rename(columns={t: format_display_name(t, profiles) for t in df_close.columns})

    if chart_mode == "Normalized Return (%)":
        plot_df = ((labeled_df / labeled_df.bfill().iloc[0]) - 1) * 100
        y_label = "Return (%)"
    else:
        plot_df = labeled_df
        y_label = "Close Price (Local Currency)"

    fig = px.line(
        plot_df,
        title=f"Daily Market Close — {chart_mode}",
        labels={"value": y_label, "Date": "Date", "variable": "Company"},
    )
    fig.update_layout(hovermode="x unified")
    st.plotly_chart(fig, width="stretch")

    with st.expander("View & Download Raw Closing Prices"):
        st.dataframe(labeled_df.sort_index(ascending=False), width="stretch")
        st.download_button(
            label="Download Prices as CSV",
            data=labeled_df.to_csv().encode("utf-8"),
            file_name=f"daily_close_{period}.csv",
            mime="text/csv",
            on_click=log_event,
            args=("DOWNLOAD_CSV", f"Tickers={','.join(selected_tickers)} | Window={period}"),
        )

with tab_sec:
    st.subheader("Global Filings & Regulatory Overview")
    with st.spinner("Checking SEC EDGAR and regional exchange standards..."):
        meta_df = fetch_filing_metadata(selected_tickers, profiles)

    st.dataframe(
        meta_df,
        width="stretch",
        hide_index=True,
        column_config={
            "Filing Portal": st.column_config.LinkColumn("Official Portal", display_text="Open Portal"),
        },
    )

    st.divider()
    st.subheader("Retrieve & Export Report")
    c1, c2 = st.columns(2)
    display_map = {format_display_name(t, profiles): t for t in selected_tickers}
    selected_display = c1.selectbox("Company", list(display_map.keys()))
    target_ticker = display_map[selected_display]
    target_period = c2.selectbox(
        "Report Type",
        ["Annual", "Quarterly"],
        help="Pulls 10-K/20-F or 10-Q/6-K for U.S. stocks, and Annual/Quarterly Financial Statements for overseas stocks.",
    )

    if st.button(f"Retrieve Latest {target_period} Report for {selected_display}", type="primary"):
        log_event("RETRIEVE_FILING", f"{target_ticker} ({target_period})")
        with st.spinner(f"Retrieving {target_period} report for {selected_display}..."):
            bundle = fetch_filing_bundle(target_ticker, target_period, profiles)
        if bundle:
            st.session_state["retrieved_filing"] = bundle
        else:
            st.session_state.pop("retrieved_filing", None)
            st.error(f"No {target_period} report data available for {selected_display}.")

    bundle = st.session_state.get("retrieved_filing")
    if bundle:
        st.success(f"Loaded **{bundle['display_name']} — {bundle['report_label']}**")

        st.markdown("#### Export Options")
        col_pdf, col_csv, col_txt = st.columns(3)

        with col_pdf:
            st.download_button(
                label="Download as PDF",
                data=bundle["pdf_bytes"],
                file_name=f"{bundle['base_name']}.pdf",
                mime="application/pdf",
                width="stretch",
                on_click=log_event,
                args=("DOWNLOAD_PDF", f"{bundle['base_name']}.pdf"),
            )

        with col_csv:
            st.download_button(
                label="Download as CSV",
                data=bundle["csv_bytes"],
                file_name=f"{bundle['base_name']}.csv",
                mime="text/csv",
                width="stretch",
                on_click=log_event,
                args=("DOWNLOAD_FILING_CSV", f"{bundle['base_name']}.csv"),
            )

        with col_txt:
            st.download_button(
                label="Download Raw Text (.txt)",
                data=bundle["text"].encode("utf-8"),
                file_name=f"{bundle['base_name']}.txt",
                mime="text/plain",
                width="stretch",
                on_click=log_event,
                args=("DOWNLOAD_TXT", f"{bundle['base_name']}.txt"),
            )

        with st.expander("Send Report Link via Email"):
            recipient_email = st.text_input("Recipient Email", placeholder="name@example.com").strip()
            if recipient_email and "@" in recipient_email:
                subject = urllib.parse.quote(f"{bundle['display_name']} — {bundle['report_label']}")
                body = urllib.parse.quote(
                    f"Here is the latest {bundle['report_label']} for {bundle['display_name']}:\n\n"
                    f"Official Portal / Filing Link: {bundle['url']}"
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

        st.text_area("Report Preview (First 15,000 characters)", bundle["text"][:15000], height=400)