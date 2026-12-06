import io
import logging
import threading
import urllib.parse
import warnings
from typing import Any, cast

import pandas as pd
import plotly.express as px
import requests
import streamlit as st
import yfinance as yf
from edgar import Company as _Company, set_identity as _set_identity
from fpdf import FPDF

# --- Pylance Type Casts for Dynamic edgartools Exports ---
Company: Any = cast(Any, _Company)
set_identity: Any = cast(Any, _set_identity)

# --- Suppress Non-Critical Warnings ---
warnings.filterwarnings("ignore")
logging.getLogger("streamlit").setLevel(logging.ERROR)

st.set_page_config(page_title="Global Stock & Filing Tracker", layout="wide")

# --- Subtle App Watermark ---
st.markdown(
    """
    <style>
    .app-watermark {
        position: fixed;
        bottom: 12px;
        right: 18px;
        opacity: 0.35;
        font-size: 13px;
        font-weight: 600;
        color: #888888;
        pointer-events: none;
        z-index: 9999;
        user-select: none;
    }
    </style>
    <div class="app-watermark">Built by Kan Ming Xian</div>
    """,
    unsafe_allow_html=True,
)

# --- Country / Exchange Metadata & Report Standards ---
COUNTRY_CONFIG = {
    "United States (Nasdaq & NYSE)": {
        "suffix": "",
        "region": "United States (SEC EDGAR)",
        "annual": "Form 10-K / 20-F",
        "quarterly": "Form 10-Q / 6-K",
        "portal": "SEC EDGAR",
        "url": "https://www.sec.gov/edgar/searchedgar/companysearch",
    },
    "Malaysia (Bursa Malaysia)": {
        "suffix": ".KL",
        "region": "Malaysia (Bursa)",
        "annual": "Annual Report",
        "quarterly": "Quarterly Report",
        "portal": "Bursa Malaysia",
        "url": "https://www.bursamalaysia.com/market_information/announcements/company_announcement",
    },
    "Taiwan (TWSE)": {
        "suffix": ".TW",
        "region": "Taiwan (TWSE)",
        "annual": "Annual Report",
        "quarterly": "Quarterly Financial Report",
        "portal": "Taiwan MOPS",
        "url": "https://emops.twse.com.tw/server-java/t58query",
    },
    "Hong Kong (HKEX)": {
        "suffix": ".HK",
        "region": "Hong Kong (HKEX)",
        "annual": "Annual Report",
        "quarterly": "Interim / Quarterly Results",
        "portal": "HKEXnews",
        "url": "https://www.hkexnews.hk/index.htm",
    },
    "Singapore (SGX)": {
        "suffix": ".SI",
        "region": "Singapore (SGX)",
        "annual": "Annual Report",
        "quarterly": "Half-Year / Quarterly Results",
        "portal": "SGXNet",
        "url": "https://www.sgx.com/securities/company-announcements",
    },
    "Japan (TSE)": {
        "suffix": ".T",
        "region": "Japan (TSE)",
        "annual": "Yukashoken Hokokusho (Annual)",
        "quarterly": "Shihanki Hokokusho (Quarterly)",
        "portal": "EDINET",
        "url": "https://disclosure2.edinet-fsa.go.jp/",
    },
    "United Kingdom (LSE)": {
        "suffix": ".L",
        "region": "UK (LSE)",
        "annual": "Annual Report",
        "quarterly": "Half-Year / Interim Report",
        "portal": "London Stock Exchange",
        "url": "https://www.londonstockexchange.com/news",
    },
    "Australia (ASX)": {
        "suffix": ".AX",
        "region": "Australia (ASX)",
        "annual": "Annual Report",
        "quarterly": "Half-Year / Quarterly Report",
        "portal": "ASX Announcements",
        "url": "https://www.asx.com.au/markets/trade-our-cash-market/announcements",
    },
}

# --- Curated Regional Directories (Numerical Code + Actual Designation) ---
REGIONAL_CATALOG: dict[str, list[tuple[str, str]]] = {
    "Malaysia (Bursa Malaysia)": [
        ("1023", "CIMB Group Holdings Berhad"),
        ("1155", "Malayan Banking Berhad (Maybank)"),
        ("1295", "Public Bank Berhad"),
        ("5398", "Gamuda Berhad"),
        ("5347", "Tenaga Nasional Berhad"),
        ("4863", "Telekom Malaysia Berhad"),
        ("6012", "Maxis Berhad"),
        ("5225", "IHH Healthcare Berhad"),
        ("5183", "PETRONAS Chemicals Group Berhad"),
        ("5681", "PETRONAS Dagangan Berhad"),
        ("6033", "PETRONAS Gas Berhad"),
        ("4197", "Sime Darby Berhad"),
        ("5285", "SD Guthrie Berhad"),
        ("1066", "RHB Bank Berhad"),
        ("5819", "Hong Leong Bank Berhad"),
        ("3816", "MISC Berhad"),
        ("6888", "Axiata Group Berhad"),
        ("3182", "Genting Berhad"),
        ("4715", "Genting Malaysia Berhad"),
        ("0166", "Inari Amertron Berhad"),
    ],
    "Taiwan (TWSE)": [
        ("2330", "Taiwan Semiconductor Manufacturing Co. (TSMC)"),
        ("2317", "Hon Hai Precision Industry (Foxconn)"),
        ("2454", "MediaTek Inc."),
        ("2308", "Delta Electronics, Inc."),
        ("2303", "United Microelectronics Corp. (UMC)"),
        ("2382", "Quanta Computer Inc."),
        ("3711", "ASE Technology Holding Co."),
        ("2412", "Chunghwa Telecom Co., Ltd."),
        ("2881", "Fubon Financial Holding Co."),
        ("2882", "Cathay Financial Holding Co."),
    ],
    "Hong Kong (HKEX)": [
        ("0700", "Tencent Holdings Limited"),
        ("9988", "Alibaba Group Holding Limited"),
        ("0005", "HSBC Holdings plc"),
        ("1299", "AIA Group Limited"),
        ("3690", "Meituan"),
        ("1810", "Xiaomi Corporation"),
        ("0941", "China Mobile Limited"),
        ("0388", "Hong Kong Exchanges and Clearing (HKEX)"),
    ],
    "Singapore (SGX)": [
        ("D05", "DBS Group Holdings Ltd"),
        ("O39", "Oversea-Chinese Banking Corp. (OCBC)"),
        ("U11", "United Overseas Bank Limited (UOB)"),
        ("Z74", "Singapore Telecommunications (Singtel)"),
        ("C6L", "Singapore Airlines Limited"),
    ],
    "Japan (TSE)": [
        ("7203", "Toyota Motor Corporation"),
        ("6758", "Sony Group Corporation"),
        ("8035", "Tokyo Electron Limited"),
        ("9984", "SoftBank Group Corp."),
        ("6861", "Keyence Corporation"),
    ],
    "United Kingdom (LSE)": [
        ("SHEL", "Shell plc"),
        ("AZN", "AstraZeneca PLC"),
        ("HSBA", "HSBC Holdings plc"),
        ("ULVR", "Unilever PLC"),
        ("BP", "BP p.l.c."),
    ],
    "Australia (ASX)": [
        ("BHP", "BHP Group Limited"),
        ("CBA", "Commonwealth Bank of Australia"),
        ("CSL", "CSL Limited"),
        ("NAB", "National Australia Bank Limited"),
        ("WES", "Wesfarmers Limited"),
    ],
}

POPULAR_NYSE = [
    ("XOM", "Exxon Mobil Corporation"),
    ("JPM", "JPMorgan Chase & Co."),
    ("TSM", "Taiwan Semiconductor Manufacturing (ADR)"),
    ("V", "Visa Inc."),
    ("WMT", "Walmart Inc."),
    ("KO", "The Coca-Cola Company"),
]

# --- Cross-Country Financial Metric Mapping (Income Statement, Cash Flow & Balance Sheet) ---
METRIC_SPECS: dict[str, dict[str, Any]] = {
    # Income Statement
    "Total Revenue": {
        "statement": "income",
        "rows": ["Total Revenue", "Operating Revenue", "Total Operating Income As Reported"],
    },
    "Net Income": {
        "statement": "income",
        "rows": ["Net Income", "Net Income Common Stockholders", "Net Income Continuous Operations"],
    },
    "Operating Expense": {
        "statement": "income",
        "rows": [
            "Operating Expense",
            "Total Expenses",
            "Non Interest Expense",
            "Selling General And Administration",
        ],
    },
    "Operating Income": {
        "statement": "income",
        "rows": ["Operating Income", "EBIT", "Pretax Income"],
    },
    "Net Profit Margin (%)": {
        "statement": "income",
        "ratio": ("Net Income", "Total Revenue"),
    },
    "Operating Expense Ratio (%)": {
        "statement": "income",
        "ratio": ("Operating Expense", "Total Revenue"),
    },
    # Cash Flow Statement
    "Free Cash Flow": {
        "statement": "cashflow",
        "rows": ["Free Cash Flow"],
    },
    "Operating Cash Flow": {
        "statement": "cashflow",
        "rows": ["Operating Cash Flow", "Cash Flow From Continuing Operating Activities"],
    },
    # Balance Sheet
    "Total Debt": {
        "statement": "balance",
        "rows": ["Total Debt", "Long Term Debt And Capital Lease Obligation", "Long Term Debt"],
    },
    "Cash & Equivalents": {
        "statement": "balance",
        "rows": [
            "Cash Cash Equivalents And Short Term Investments",
            "Cash And Cash Equivalents",
            "Cash Financial",
        ],
    },
    "Total Assets": {
        "statement": "balance",
        "rows": ["Total Assets"],
    },
    "Stockholders' Equity": {
        "statement": "balance",
        "rows": ["Stockholders Equity", "Common Stock Equity", "Total Equity Gross Minority Interest"],
    },
    "Debt-to-Equity Ratio (%)": {
        "statement": "balance",
        "ratio": ("Total Debt", "Stockholders' Equity"),
    },
}

SUPPORTED_CURRENCIES = ["USD", "MYR", "TWD", "HKD", "SGD", "JPY", "GBP", "AUD"]


# --- Helpers: Webhook, Single-Slot User Settings & SEC Identity ---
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


def fetch_user_settings(user_name: str) -> dict | None:
    webhook_url = get_webhook_url()
    if not webhook_url or not user_name:
        return None
    try:
        resp = requests.get(webhook_url, params={"user": user_name}, timeout=15)
        if resp.status_code == 200:
            data = resp.json()
            if isinstance(data, dict) and "default" in data:
                return data["default"]
    except Exception:
        pass
    return None


def save_user_settings(user_name: str, settings: dict) -> bool:
    webhook_url = get_webhook_url()
    if not webhook_url:
        return False
    try:
        payload = {
            "type": "SAVE_PRESET",
            "name": user_name,
            "preset_name": "default",
            "settings": settings,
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
    upper_t = ticker.upper()
    for cfg in COUNTRY_CONFIG.values():
        suffix = cfg["suffix"]
        if suffix and upper_t.endswith(suffix):
            return cfg
    if "." in upper_t:
        return {
            "region": "International",
            "annual": "Annual Financial Statements",
            "quarterly": "Quarterly Financial Statements",
            "portal": "Yahoo Finance Financials",
            "url": f"https://finance.yahoo.com/quote/{ticker}/financials/",
        }
    return None  # U.S. ticker (SEC EDGAR)


# --- Mandatory Name Gate (Runs Every New Session & Auto-Loads Saved Settings) ---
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
                saved = fetch_user_settings(cleaned_name)
                if saved:
                    st.session_state["watchlist"] = list(saved.get("watchlist", []))
                    st.session_state["sb_period"] = saved.get("period", "1mo")
                    st.session_state["sb_chart_mode"] = saved.get("chart_mode", "Normalized Return (%)")
                    st.session_state["sb_base_currency"] = saved.get("base_currency", "USD")
                log_event("LOGIN", "Entered dashboard", name_override=cleaned_name)
                st.rerun()
            else:
                st.error("Please enter a valid name to access the dashboard.")

    st.stop()


# --- Cached Country Directory Table Builder ---
@st.cache_data(ttl=86400)
def fetch_country_table(country_name: str) -> pd.DataFrame:
    cfg = COUNTRY_CONFIG[country_name]
    report_fmt = f"{cfg['annual']} / {cfg['quarterly']}"

    if country_name == "United States (Nasdaq & NYSE)":
        rows = [
            {"Code": sym, "Company Name": name, "Yahoo Ticker": sym, "Report Format": report_fmt}
            for sym, name in POPULAR_NYSE
        ]
        url = "https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt"
        try:
            resp = requests.get(url, timeout=15)
            resp.raise_for_status()
            df = pd.read_csv(io.StringIO(resp.text), sep="|")
            df = df[df["Test Issue"] == "N"].dropna(subset=["Symbol", "Security Name"])
            df["Symbol"] = df["Symbol"].astype(str).str.strip()
            df["Security Name"] = df["Security Name"].astype(str).str.strip()
            df = df[df["Symbol"].str.match(r"^[A-Z]+$")]
            for _, r in df.sort_values("Symbol").iterrows():
                rows.append({
                    "Code": r["Symbol"],
                    "Company Name": r["Security Name"],
                    "Yahoo Ticker": r["Symbol"],
                    "Report Format": report_fmt,
                })
        except Exception:
            for sym, name in [
                ("AAPL", "Apple Inc."),
                ("AMD", "Advanced Micro Devices, Inc."),
                ("INTC", "Intel Corporation"),
                ("MSFT", "Microsoft Corporation"),
                ("NVDA", "NVIDIA Corporation"),
            ]:
                rows.append({"Code": sym, "Company Name": name, "Yahoo Ticker": sym, "Report Format": report_fmt})
        return pd.DataFrame(rows).drop_duplicates(subset=["Yahoo Ticker"])

    suffix = cfg["suffix"]
    items = REGIONAL_CATALOG.get(country_name, [])
    return pd.DataFrame([
        {
            "Code": code,
            "Company Name": name,
            "Yahoo Ticker": f"{code}{suffix}",
            "Report Format": report_fmt,
        }
        for code, name in items
    ])


# --- Cached Ticker Profile & Market Metrics Resolver ---
@st.cache_data(ttl=3600)
def fetch_ticker_profiles(tickers: list[str]) -> dict[str, dict]:
    profiles = {}
    for t in tickers:
        try:
            info = yf.Ticker(t).info
            name = info.get("shortName") or info.get("longName") or t
            country = info.get("country") or "Unknown"
            currency = info.get("currency") or "USD"
            fin_currency = info.get("financialCurrency") or currency
            live_price = info.get("currentPrice") or info.get("regularMarketPrice")
            high_52w = info.get("fiftyTwoWeekHigh")
            low_52w = info.get("fiftyTwoWeekLow")
            market_cap = info.get("marketCap")
            pe_ratio = info.get("trailingPE")
            div_yield = info.get("dividendYield")
            volume = info.get("regularMarketVolume") or info.get("volume")
        except Exception:
            name, country, currency, fin_currency = t, "Unknown", "USD", "USD"
            live_price = high_52w = low_52w = market_cap = pe_ratio = div_yield = volume = None

        profiles[t] = {
            "name": name,
            "country": country,
            "currency": currency,
            "fin_currency": fin_currency,
            "live_price": live_price,
            "high_52w": high_52w,
            "low_52w": low_52w,
            "market_cap": market_cap,
            "pe_ratio": pe_ratio,
            "div_yield": div_yield,
            "volume": volume,
        }
    return profiles


def format_display_name(ticker: str, profiles: dict[str, dict]) -> str:
    name = profiles.get(ticker, {}).get("name", ticker)
    return f"{ticker} - {name}" if name and name != ticker else ticker


# --- Cached FX Rate & Cross-Country Financial Performance Fetcher ---
@st.cache_data(ttl=3600)
def fetch_fx_rate(from_curr: str, to_curr: str) -> float:
    f_c = from_curr.upper().strip()
    t_c = to_curr.upper().strip()
    if f_c == t_c:
        return 1.0
    scale = 0.01 if from_curr == "GBp" else 1.0
    f_c = "GBP" if from_curr == "GBp" else f_c
    if f_c == t_c:
        return scale
    try:
        hist = yf.Ticker(f"{f_c}{t_c}=X").history(period="5d")
        if hist is not None and not hist.empty and not hist["Close"].dropna().empty:
            return float(hist["Close"].dropna().iloc[-1]) * scale
    except Exception:
        pass
    return scale


def _get_statement_df(yt: yf.Ticker, statement_type: str, freq: str) -> pd.DataFrame | None:
    if statement_type == "income":
        return yt.income_stmt if freq == "Annual" else yt.quarterly_income_stmt
    if statement_type == "cashflow":
        return yt.cashflow if freq == "Annual" else yt.quarterly_cashflow
    if statement_type == "balance":
        return yt.balance_sheet if freq == "Annual" else yt.quarterly_balance_sheet
    return None


def _extract_aligned_series(df: pd.DataFrame, candidates: list[str], freq: str) -> pd.Series | None:
    row_name = next((r for r in candidates if r in df.index), None)
    if not row_name:
        return None
    s = df.loc[row_name].dropna()
    if s.empty:
        return None
    idx_dt = pd.to_datetime(s.index)
    s.index = [
        dt.strftime("%Y") if freq == "Annual" else f"{dt.year}-Q{(dt.month - 1) // 3 + 1}"
        for dt in idx_dt
    ]
    return s.groupby(level=0).last()


@st.cache_data(ttl=86400)
def fetch_financial_comparison(
    tickers: list[str],
    metric: str,
    freq: str,
    base_currency: str,
    _profiles: dict[str, dict],
) -> tuple[pd.DataFrame, list[str]]:
    spec = METRIC_SPECS[metric]
    stmt_type = str(spec["statement"])
    series_dict: dict[str, pd.Series] = {}
    missing_notes: list[str] = []

    for ticker in tickers:
        display_name = format_display_name(ticker, _profiles)
        try:
            yt = yf.Ticker(ticker)
            df = _get_statement_df(yt, stmt_type, freq)
            if df is None or df.empty:
                missing_notes.append(f"{display_name}: No {freq.lower()} {stmt_type} statement data.")
                continue

            if "ratio" in spec:
                num_key, den_key = spec["ratio"]
                num_s = _extract_aligned_series(df, METRIC_SPECS[num_key]["rows"], freq)
                den_s = _extract_aligned_series(df, METRIC_SPECS[den_key]["rows"], freq)
                if num_s is None or den_s is None:
                    missing_notes.append(f"{display_name}: Missing '{num_key}' or '{den_key}' line item.")
                    continue
                aligned = (num_s / den_s).replace([float("inf"), float("-inf")], pd.NA).dropna() * 100
                series_dict[display_name] = aligned
            else:
                raw_s = _extract_aligned_series(df, spec["rows"], freq)
                if raw_s is None:
                    missing_notes.append(f"{display_name}: '{metric}' not reported in standard format.")
                    continue
                fin_curr = _profiles.get(ticker, {}).get("fin_currency", "USD")
                fx_rate = fetch_fx_rate(fin_curr, base_currency)
                series_dict[display_name] = (raw_s * fx_rate) / 1_000_000.0
        except Exception as e:
            missing_notes.append(f"{display_name}: Error ({e})")

    if not series_dict:
        return pd.DataFrame(), missing_notes

    result_df = pd.DataFrame(series_dict).sort_index()
    return result_df, missing_notes


# --- Initialize Session State ---
st.title("Global Stock & Filing Tracker")

for key, default_val in [
    ("watchlist", []),
    ("sb_period", "1mo"),
    ("sb_chart_mode", "Normalized Return (%)"),
    ("sb_base_currency", "USD"),
]:
    if key not in st.session_state:
        st.session_state[key] = default_val

# --- Sidebar Controls ---
with st.sidebar:
    current_user = st.session_state.get("user_name", "Guest")
    st.markdown(f"**Signed in as:** {current_user}")

    if st.button("Switch User"):
        log_event("SWITCH_USER", "Signed out of session")
        for k in [
            "user_name",
            "retrieved_filing",
            "last_settings",
            "watchlist",
            "sb_period",
            "sb_chart_mode",
            "sb_base_currency",
        ]:
            st.session_state.pop(k, None)
        st.rerun()

    if st.button("Save Current View", type="primary"):
        current_cfg = {
            "watchlist": st.session_state["watchlist"],
            "period": st.session_state["sb_period"],
            "chart_mode": st.session_state["sb_chart_mode"],
            "base_currency": st.session_state["sb_base_currency"],
        }
        if save_user_settings(current_user, current_cfg):
            log_event(
                "SAVE_SETTINGS",
                f"Tickers={','.join(current_cfg['watchlist'])} | Curr={current_cfg['base_currency']}",
            )
            st.toast("Current view saved!")
        else:
            st.error("Could not save settings. Check LOG_WEBHOOK_URL in Secrets.")

    with st.popover(f"Currency: {st.session_state['sb_base_currency']}"):
        st.selectbox(
            "Default Comparison Currency",
            SUPPORTED_CURRENCIES,
            key="sb_base_currency",
            help="Used automatically in Tab 2 when comparing stocks from 2+ countries, and as the default in Tab 4.",
        )
        if st.session_state["sb_base_currency"] != "USD" and st.button("Reset to USD"):
            st.session_state["sb_base_currency"] = "USD"
            st.rerun()

    st.divider()
    st.header("Active Watchlist")
    updated_watchlist = st.multiselect(
        "Cross-Country Comparison List",
        options=st.session_state["watchlist"],
        default=st.session_state["watchlist"],
        help="Add stocks from any country in Tab 1. Uncheck items here to remove them.",
    )
    if updated_watchlist != st.session_state["watchlist"]:
        st.session_state["watchlist"] = updated_watchlist
        st.rerun()

    if st.session_state["watchlist"] and st.button("Clear Watchlist", width="stretch"):
        st.session_state["watchlist"] = []
        st.rerun()

    period = st.selectbox("Price History Window", ["1mo", "3mo", "6mo", "ytd", "1y", "2y"], key="sb_period")
    chart_mode = st.radio("Chart View", ["Raw Price", "Normalized Return (%)"], key="sb_chart_mode")

selected_tickers = st.session_state["watchlist"]

# --- Track Setting Changes ---
current_settings = (tuple(selected_tickers), period, chart_mode, st.session_state["sb_base_currency"])
if "last_settings" not in st.session_state:
    st.session_state["last_settings"] = current_settings
elif st.session_state["last_settings"] != current_settings:
    log_event(
        "CHANGE_SETTINGS",
        f"Tickers={','.join(selected_tickers)} | Window={period} | Mode={chart_mode} | Curr={st.session_state['sb_base_currency']}",
    )
    st.session_state["last_settings"] = current_settings


# --- Helper: Convert Text / Tables to PDF (Sanitizes Title & Body for latin-1) ---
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
    if raw is None or raw.empty:
        return pd.DataFrame()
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
        fin_df.columns = [
            c.strftime("%Y-%m-%d") if isinstance(c, pd.Timestamp) else str(c)
            for c in fin_df.columns
        ]
        report_name = ext_meta["annual"] if report_period == "Annual" else ext_meta["quarterly"]
        currency = _profiles.get(ticker, {}).get("fin_currency", "")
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
tab_browse, tab_prices, tab_sec, tab_perf = st.tabs([
    "1. Select Stocks by Country",
    "2. Cross-Country Price Chart",
    "3. Country-Adapted Reports",
    "4. Financial Performance Compare",
])

with tab_browse:
    st.subheader("Pick a Country, Then Select Stocks from the Table")
    c_country, c_search = st.columns([2, 2])
    chosen_country = c_country.selectbox("Country / Exchange", list(COUNTRY_CONFIG.keys()))
    search_term = c_search.text_input(
        "Filter Table by Code or Company Name",
        placeholder="e.g. 1023, CIMB, NVDA...",
    ).strip().lower()

    if chosen_country:
        country_df = fetch_country_table(chosen_country)
        if search_term:
            mask = (
                country_df["Code"].str.lower().str.contains(search_term, na=False)
                | country_df["Company Name"].str.lower().str.contains(search_term, na=False)
            )
            filtered_df = country_df[mask].reset_index(drop=True)
        else:
            filtered_df = country_df.reset_index(drop=True)

        selection_event = st.dataframe(
            filtered_df,
            width="stretch",
            hide_index=True,
            on_select="rerun",
            selection_mode="multi-row",
            key=f"table_{chosen_country}",
        )

        selected_rows = selection_event.selection.rows if selection_event and selection_event.selection else []
        if st.button(
            f"Add {len(selected_rows)} Selected Stock(s) to Active Watchlist",
            type="primary",
            disabled=len(selected_rows) == 0,
        ):
            added = []
            for idx in selected_rows:
                ticker_val = str(filtered_df.iloc[idx]["Yahoo Ticker"])
                if ticker_val not in st.session_state["watchlist"]:
                    st.session_state["watchlist"].append(ticker_val)
                    added.append(ticker_val)
            if added:
                log_event("ADD_STOCKS", f"{chosen_country}: {','.join(added)}")
                st.success(f"Added {', '.join(added)} to your Active Watchlist!")
                st.rerun()
            else:
                st.info("Selected stock(s) are already in your Active Watchlist.")

        st.divider()
        suffix = COUNTRY_CONFIG[chosen_country]["suffix"]
        c_add1, c_add2 = st.columns([3, 1])
        manual_code = c_add1.text_input(
            f"Add another {chosen_country} code not listed above",
            placeholder=(
                f"e.g. {'5398' if suffix == '.KL' else 'AAPL'} (suffix '{suffix}' is added automatically)"
                if suffix
                else "e.g. PLTR, ARM"
            ),
        ).strip().upper()
        if c_add2.button("Add Code", width="stretch"):
            if manual_code:
                full_ticker = (
                    manual_code if (not suffix or manual_code.endswith(suffix)) else f"{manual_code}{suffix}"
                )
                if full_ticker not in st.session_state["watchlist"]:
                    st.session_state["watchlist"].append(full_ticker)
                    log_event("ADD_CUSTOM_STOCK", full_ticker)
                    st.success(f"Added {full_ticker} to Active Watchlist.")
                    st.rerun()

with tab_prices:
    if not selected_tickers:
        st.info("Your Active Watchlist is empty. Select stocks from any country in **Tab 1** to plot them here.")
    else:
        profiles = fetch_ticker_profiles(selected_tickers)
        df_close = fetch_close_prices(selected_tickers, period)

        # Detect mix of 2+ countries or currencies -> convert to chosen default currency (USD by default)
        target_curr = st.session_state["sb_base_currency"]
        countries = {profiles[t]["country"] for t in selected_tickers if profiles[t]["country"] != "Unknown"}
        currencies = {profiles[t]["currency"] for t in selected_tickers}
        use_base_curr = len(countries) >= 2 or len(currencies) >= 2
        display_curr_label = target_curr if use_base_curr else next(iter(currencies), target_curr)

        if use_base_curr:
            st.info(
                f"Mixed countries detected — prices, 52-week ranges, and market caps are automatically converted to **{target_curr}** for direct comparison."
            )

        if df_close.empty:
            st.warning("No price data returned for the selected tickers.")
        else:
            converted_close = df_close.copy()
            fx_rates = {}
            for ticker in selected_tickers:
                curr = profiles[ticker]["currency"]
                rate = fetch_fx_rate(curr, target_curr) if use_base_curr else 1.0
                fx_rates[ticker] = rate
                if ticker in converted_close.columns:
                    converted_close[ticker] = converted_close[ticker] * rate

            for i in range(0, len(selected_tickers), 4):
                batch = selected_tickers[i : i + 4]
                cols = st.columns(len(batch))
                for col, ticker in zip(cols, batch):
                    if ticker in converted_close.columns and len(converted_close[ticker].dropna()) >= 2:
                        series = converted_close[ticker].dropna()
                        latest, prev = series.iloc[-1], series.iloc[-2]
                        pct_chg = ((latest - prev) / prev) * 100
                        curr_lbl = target_curr if use_base_curr else profiles[ticker]["currency"]
                        label = format_display_name(ticker, profiles)
                        col.metric(label=label, value=f"{curr_lbl} {latest:,.2f}", delta=f"{pct_chg:+.2f}%")

            labeled_df = converted_close.rename(
                columns={t: format_display_name(t, profiles) for t in converted_close.columns}
            )

            if chart_mode == "Normalized Return (%)":
                plot_df = ((labeled_df / labeled_df.bfill().iloc[0]) - 1) * 100
                y_label = "Return (%)"
            else:
                plot_df = labeled_df
                y_label = f"Close Price ({display_curr_label})"

            fig = px.line(
                plot_df,
                title=f"Cross-Country Daily Market Close - {chart_mode} ({display_curr_label})"
                if chart_mode != "Normalized Return (%)"
                else f"Cross-Country Daily Market Close - {chart_mode}",
                labels={"value": y_label, "Date": "Date", "variable": "Company"},
            )
            fig.update_layout(hovermode="x unified")
            st.plotly_chart(fig, width="stretch")

            with st.expander(f"View & Download Raw Closing Prices ({display_curr_label})"):
                st.dataframe(labeled_df.round(2).sort_index(ascending=False), width="stretch")
                st.download_button(
                    label="Download Prices as CSV",
                    data=labeled_df.round(2).to_csv().encode("utf-8"),
                    file_name=f"daily_close_{period}_{display_curr_label}.csv",
                    mime="text/csv",
                    on_click=log_event,
                    args=("DOWNLOAD_CSV", f"Tickers={','.join(selected_tickers)} | Window={period}"),
                )

            # --- Market Snapshot & Aspect Comparison ---
            st.divider()
            st.subheader(f"Market Metrics Comparison ({display_curr_label})")

            snapshot_rows = []
            for ticker in selected_tickers:
                p = profiles[ticker]
                rate = fx_rates.get(ticker, 1.0)
                live_p = p["live_price"] * rate if p["live_price"] is not None else None
                h52 = p["high_52w"] * rate if p["high_52w"] is not None else None
                l52 = p["low_52w"] * rate if p["low_52w"] is not None else None
                mcap_b = (p["market_cap"] * rate) / 1e9 if p["market_cap"] is not None else None
                pct_from_high = ((live_p - h52) / h52) * 100 if (live_p and h52) else None
                div_pct = (
                    p["div_yield"] * 100
                    if (p["div_yield"] is not None and p["div_yield"] < 1)
                    else p["div_yield"]
                )

                snapshot_rows.append({
                    "Company": format_display_name(ticker, profiles),
                    "Country": p["country"],
                    f"Live Price ({display_curr_label})": round(live_p, 2) if live_p is not None else None,
                    f"52W High ({display_curr_label})": round(h52, 2) if h52 is not None else None,
                    f"52W Low ({display_curr_label})": round(l52, 2) if l52 is not None else None,
                    "% From 52W High": round(pct_from_high, 2) if pct_from_high is not None else None,
                    f"Market Cap (B {display_curr_label})": round(mcap_b, 2) if mcap_b is not None else None,
                    "P/E Ratio": round(p["pe_ratio"], 2) if p["pe_ratio"] is not None else None,
                    "Dividend Yield (%)": round(div_pct, 2) if div_pct is not None else None,
                    "Volume": int(p["volume"]) if p["volume"] is not None else None,
                })

            snap_df = pd.DataFrame(snapshot_rows)
            st.dataframe(snap_df, width="stretch", hide_index=True)

            numeric_cols = [c for c in snap_df.columns if c not in ("Company", "Country")]
            chosen_aspect = st.selectbox("Compare Market Aspect Visually", numeric_cols, index=0)
            if chosen_aspect:
                aspect_df = snap_df[["Company", chosen_aspect]].dropna()
                if not aspect_df.empty:
                    fig_aspect = px.bar(
                        aspect_df,
                        x="Company",
                        y=chosen_aspect,
                        color="Company",
                        title=f"Comparison: {chosen_aspect}",
                        text_auto=True,
                    )
                    fig_aspect.update_layout(showlegend=False)
                    st.plotly_chart(fig_aspect, width="stretch")
                else:
                    st.caption(f"No data available for {chosen_aspect} across the selected companies.")

with tab_sec:
    if not selected_tickers:
        st.info("Add stocks in **Tab 1** to view their country-specific filings and financial reports.")
    else:
        profiles = fetch_ticker_profiles(selected_tickers)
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
        if selected_display:
            target_ticker = display_map[selected_display]
            target_period = c2.selectbox(
                "Report Type",
                ["Annual", "Quarterly"],
                help="Pulls 10-K/20-F or 10-Q/6-K for U.S. stocks, and Annual/Quarterly Financial Statements for overseas stocks.",
            )

            if target_period and st.button(f"Retrieve Latest {target_period} Report for {selected_display}", type="primary"):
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
            st.success(f"Loaded **{bundle['display_name']} - {bundle['report_label']}**")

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
                    subject = urllib.parse.quote(f"{bundle['display_name']} - {bundle['report_label']}")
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

with tab_perf:
    if not selected_tickers:
        st.info("Add stocks from any country in **Tab 1** to compare their historical financial performance here.")
    else:
        profiles = fetch_ticker_profiles(selected_tickers)
        st.subheader("Cross-Country Annual & Quarterly Financial Comparison")

        p1, p2, p3, p4 = st.columns([2.2, 1.3, 1.5, 1.5])
        selected_metric = p1.selectbox("Financial Metric", list(METRIC_SPECS.keys()))
        selected_freq = p2.selectbox("Period", ["Annual", "Quarterly"])

        if selected_metric and selected_freq:
            is_ratio = "(%)" in selected_metric
            default_curr_idx = SUPPORTED_CURRENCIES.index(st.session_state["sb_base_currency"])
            base_curr = p3.selectbox(
                "Convert Currency To",
                SUPPORTED_CURRENCIES,
                index=default_curr_idx,
                disabled=is_ratio,
                help="Automatically converts overseas financials using live Yahoo Finance FX rates.",
            )
            perf_chart_type = p4.selectbox("Chart Style", ["Grouped Bar", "Line Trend"])

            if base_curr:
                with st.spinner(f"Fetching {selected_freq.lower()} {selected_metric} across selected companies..."):
                    perf_df, notes = fetch_financial_comparison(
                        selected_tickers,
                        selected_metric,
                        selected_freq,
                        base_curr,
                        profiles,
                    )

                if notes:
                    with st.expander("Data Notes / Missing Line Items"):
                        for note in notes:
                            st.caption(f"- {note}")

                if perf_df.empty:
                    st.warning("No comparable financial data found for the selected companies and metric.")
                else:
                    unit_label = "%" if is_ratio else f"Millions ({base_curr})"
                    chart_title = f"{selected_freq} {selected_metric} ({unit_label})"

                    if perf_chart_type == "Grouped Bar":
                        fig_perf = px.bar(
                            perf_df,
                            barmode="group",
                            title=chart_title,
                            labels={"value": unit_label, "index": "Period", "variable": "Company"},
                        )
                    else:
                        fig_perf = px.line(
                            perf_df,
                            markers=True,
                            title=chart_title,
                            labels={"value": unit_label, "index": "Period", "variable": "Company"},
                        )

                    fig_perf.update_layout(hovermode="x unified")
                    st.plotly_chart(fig_perf, width="stretch")

                    with st.expander("View & Download Financial Comparison Table"):
                        st.dataframe(perf_df.round(2), width="stretch")
                        st.download_button(
                            label="Download Comparison as CSV",
                            data=perf_df.round(2).to_csv().encode("utf-8"),
                            file_name=f"financial_compare_{selected_freq}_{selected_metric.replace(' ', '_')}.csv",
                            mime="text/csv",
                            on_click=log_event,
                            args=("DOWNLOAD_PERF_CSV", f"{selected_freq} {selected_metric} ({base_curr})"),
                        )