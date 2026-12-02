import os
import json
from datetime import datetime, date, timedelta

import requests
import streamlit as st

FASTAPI_URL = os.getenv("BACKEND_URL", "https://sales-inventory-ai-application-backend.onrender.com").rstrip("/")
# Read-only route that returns the latest saved summary (no upload needed).
# Keeps your existing `report_router` variable name; SUMMARY_ROUTE also works.
_route = os.getenv("report_router") or os.getenv("SUMMARY_ROUTE") or "/latest_summary"
SALES_SUMMARY_ROUTE = "/" + _route.strip().lstrip("/")
SALES_JSON_PATH = os.path.join("json_uploads", "sales_summary.json")

CACHE_SECONDS = 30       # how long a fetched result is reused
AUTO_REFRESH = "60s"     # how often the KPI cards re-check for new data
REQUEST_TIMEOUT = 30     # Render free instances can take a while to wake up


@st.cache_data(ttl=CACHE_SECONDS, show_spinner=False)
def _fetch_live_summary() -> dict:
    """GET the latest summary from the FastAPI backend (errors are not cached)."""
    res = requests.get(
        f"{FASTAPI_URL}{SALES_SUMMARY_ROUTE}",
        headers={"Cache-Control": "no-cache"},
        timeout=REQUEST_TIMEOUT,
    )
    res.raise_for_status()
    return res.json()


def _read_json_file() -> tuple[dict, float]:
    with open(SALES_JSON_PATH, "r", encoding="utf-8") as f:
        data = json.load(f, parse_constant=lambda _:None)
    return data, os.path.getmtime(SALES_JSON_PATH)


def _load_summary() -> tuple[dict, str, bool, str]:
    """Return (summary, source label, is_live, error text)."""
    try:
        data = _fetch_live_summary()
        return data.get("summary", data), "live from backend", True, ""
    except Exception as e:
        err = f"{type(e).__name__}: {e}"
        if not os.path.exists(SALES_JSON_PATH):
            raise FileNotFoundError(
                f"Backend unreachable ({err}) and no fallback file at `{SALES_JSON_PATH}`."
            )
        data, mtime = _read_json_file()
        stamp = datetime.fromtimestamp(mtime).strftime("%d %b %Y, %H:%M")
        return data.get("summary", data), f"saved file (last updated {stamp})", False, err


def _parse_date(value) -> date | None:
    """Best-effort parse of the backend's end_date."""
    if not value:
        return None
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%Y/%m/%d", "%d %b %Y", "%B %d, %Y"):
        try:
            return datetime.strptime(text[:10] if "%d %b" not in fmt and "%B" not in fmt else text, fmt).date()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError:
        return None


def _totals(block: dict) -> tuple[float, float]:
    products = block.get("products", [])
    revenue = sum(p.get("total_revenue", 0) for p in products)
    profit = sum(p.get("profit", 0) for p in products)
    return revenue, profit


@st.fragment(run_every=AUTO_REFRESH)
def render_kpi_banner():
    """Show 4 store KPI cards with the latest sales data.

    Pulls from the backend's /sales_summary endpoint. If the backend can't be
    reached it falls back to json_uploads/sales_summary.json and says so, so
    old numbers are never shown as if they were current.
    """
    try:
        summary, source, is_live, err = _load_summary()
    except Exception as e:
        st.warning(f"Could not load KPI summary: {e}")
        return

    curr = summary.get("last_recorded_sales", {})
    w7 = summary.get("last_7_days", {})
    m30 = summary.get("last_30_days", {})

    curr_rev, _ = _totals(curr)
    w7_rev, w7_prof = _totals(w7)
    m30_rev, m30_prof = _totals(m30)

    latest_raw = curr.get("end_date", "N/A")
    latest_date = _parse_date(latest_raw)

    # --- Be upfront when the numbers are not current ---
    if not is_live:
        st.warning(
            f"The backend could not be reached, so these figures come from a **{source}** "
            "and may be out of date. If the backend is waking up, press **Refresh data** in a minute."
        )
    elif latest_date and latest_date < date.today() - timedelta(days=1):
        st.info(
            f"The newest sales on record are from **{latest_raw}**. "
            "If you've sold since then, that data hasn't been added on the backend yet."
        )

    products_30d = m30.get("products", [])
    if products_30d:
        top_item = max(products_30d, key=lambda x: x.get("total_revenue", 0))
        top_sku = str(top_item.get("product_name", "N/A")).title()
        top_sku_rev = f"₦{top_item.get('total_revenue', 0):,.2f} (30d)"
    else:
        top_sku = "N/A"
        top_sku_rev = "No sales data"

    k1, k2, k3, k4 = st.columns(4)
    k1.metric(
        label="Latest Day Revenue",
        value=f"₦{curr_rev:,.2f}",
        delta=f"Date: {latest_raw}",
        delta_color="off",
    )
    k2.metric(
        label="Last 7 Days Revenue",
        value=f"₦{w7_rev:,.2f}",
        delta=f"Profit: ₦{w7_prof:,.2f}",
    )
    k3.metric(
        label="Last 30 Days Revenue",
        value=f"₦{m30_rev:,.2f}",
        delta=f"Profit: ₦{m30_prof:,.2f}",
    )
    k4.metric(
        label="Top Performing SKU",
        value=top_sku,
        delta=top_sku_rev,
    )

    st.caption(f"Data: {source} • checked {datetime.now().strftime('%H:%M:%S')}")
    if st.button("Refresh data", key="kpi_refresh"):
        _fetch_live_summary.clear()
        st.rerun(scope="fragment")

    with st.expander("Data details"):
        st.write(f"**Source:** {source}")
        st.write(f"**Endpoint:** `{FASTAPI_URL}{SALES_SUMMARY_ROUTE}`")
        if err:
            st.write(f"**Backend error:** `{err}`")
        st.write(f"**Latest day period:** {curr.get('start_date', 'N/A')} to {latest_raw}")
        st.write(f"**Last 7 days period:** {w7.get('start_date', 'N/A')} to {w7.get('end_date', 'N/A')}")
        st.write(f"**Last 30 days period:** {m30.get('start_date', 'N/A')} to {m30.get('end_date', 'N/A')}")

    st.divider()
