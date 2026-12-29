"""CWCCC accounts reporting – Streamlit app.

Run with:  streamlit run app.py
"""

from __future__ import annotations

import hmac
import math
import threading
import time
from collections import deque

import altair as alt
import pandas as pd
import streamlit as st

import data

st.set_page_config(page_title="CWCCC Accounts", page_icon="🏏", layout="wide")


def money(x) -> str:
    if pd.isna(x):
        return "–"
    return f"-£{abs(x):,.0f}" if x < 0 else f"£{x:,.0f}"


def money_df(df: pd.DataFrame, cols) -> "pd.io.formats.style.Styler":
    return df.style.format({c: money for c in cols})


# --- Access control -------------------------------------------------------------

FAILURE_DELAY = 1.0      # seconds every wrong password waits, in its own session
FREE_FAILURES = 3        # recent failures before the app-wide slowdown starts
FAILURE_WINDOW = 900     # seconds a failure counts as recent
MAX_LOCKOUT = 60         # longest app-wide wait between attempts, in seconds


@st.cache_resource
def _login_throttle() -> dict:
    """Failure record shared by every session, so new sessions can't reset it."""
    return {"lock": threading.Lock(), "failures": deque(), "next_allowed": 0.0}


def _seconds_until_allowed() -> float:
    t = _login_throttle()
    with t["lock"]:
        return max(0.0, t["next_allowed"] - time.monotonic())


def _record_failure() -> None:
    t = _login_throttle()
    now = time.monotonic()
    with t["lock"]:
        failures = t["failures"]
        failures.append(now)
        while failures and now - failures[0] > FAILURE_WINDOW:
            failures.popleft()
        excess = len(failures) - FREE_FAILURES
        if excess > 0:
            # 2, 4, 8, ... seconds, up to MAX_LOCKOUT
            t["next_allowed"] = now + min(MAX_LOCKOUT, 2 ** excess)


def require_password() -> None:
    expected = st.secrets.get("user_password")
    if not expected:
        st.error("No `user_password` is set in secrets.toml, so the app is locked.")
        st.stop()
    if st.session_state.get("authenticated"):
        return

    st.title("🏏 CWCCC Accounts")
    with st.form("login"):
        pw = st.text_input("Password", type="password")
        ok = st.form_submit_button("Log in")
    if ok:
        wait = _seconds_until_allowed()
        if wait > 0:
            # Refused without checking the password, so guesses made now are wasted.
            secs = math.ceil(wait)
            st.warning(
                f"Too many failed attempts. Please wait {secs} "
                f"second{'s' if secs != 1 else ''} and try again."
            )
            st.stop()
        if hmac.compare_digest(pw.encode(), str(expected).encode()):
            st.session_state["authenticated"] = True
            st.rerun()
        _record_failure()
        time.sleep(FAILURE_DELAY)
        st.error("Incorrect password.")
    st.stop()


require_password()


# --- Data -----------------------------------------------------------------------

try:
    snap = data.load_snapshot()
except Exception as exc:  # show the failure rather than a traceback
    st.error(f"Could not load the accounts from GitHub: {exc}")
    if st.button("Try again"):
        st.cache_data.clear()
        st.rerun()
    st.stop()

with st.sidebar:
    st.header("🏏 CWCCC Accounts")
    st.caption(
        f"Data: `{snap['repo']}` @ [{snap['sha'][:7]}]({snap['url']})  \n"
        f"{snap['message']}  \n"
        f"Committed {snap['date']:%d %b %Y %H:%M} UTC"
    )
    if st.button("🔄 Refresh data from GitHub", width="stretch"):
        st.cache_data.clear()
        st.rerun()
    if st.button("Log out", width="stretch"):
        st.session_state.clear()
        st.rerun()

ie = data.income_and_expenditure(snap)
bs = data.balance_sheet(snap)
weekly = data.weekly_totals(snap)
payments = data.online_payments(snap)

(tab_overview, tab_ie, tab_bs, tab_weekly, tab_online, tab_files) = st.tabs(
    ["Overview", "Income & expenditure", "Balance sheet", "Paypal/Zettle", "Stripe", "Files"]
)


# --- Overview -------------------------------------------------------------------

def row_value(df, mask, year):
    # A summary can lag behind the others (e.g. 2026 I&E started, balance sheet not yet).
    if year not in df.columns:
        return float("nan")
    # Adds up every matching row; NaN if there are none.
    return df.loc[mask, year].sum(min_count=1)


with tab_overview:
    st.header("Overview")
    if ie is None or bs is None:
        st.info("Annual summaries not found in the repository.")
    else:
        years = data.year_columns(ie)
        cur, prev = years[0], (years[1] if len(years) > 1 else None)
        st.subheader(f"Year ended 31 December {cur}")

        figures = [
            ("Total income", ie, ie["Category"] == "Total income"),
            ("Total expenditure", ie, ie["Category"] == "Total expenditure"),
            ("Surplus / (deficit)", ie, ie["Section"] == "Result"),
            ("Total net assets", bs, bs["Item"] == "Total net assets"),
            ("Cash at bank", bs, (bs["Item"] == "Cash at bank") | bs["Item"].str.startswith("Deposit account")),
        ]
        for col, (label, df, mask) in zip(st.columns(len(figures)), figures):
            now = row_value(df, mask, cur)
            delta = None if prev is None else now - row_value(df, mask, prev)
            col.metric(
                label,
                money(now),
                None if delta is None or pd.isna(delta) else f"{money(delta)} vs {prev}",
                delta_color="inverse" if label == "Total expenditure" else "normal",
            )

        totals = ie[ie["Category"].isin(["Total income", "Total expenditure"]) | (ie["Section"] == "Result")]
        long = totals.melt(id_vars=["Category"], value_vars=years, var_name="Year", value_name="£")
        st.altair_chart(
            alt.Chart(long)
            .mark_bar()
            .encode(
                x=alt.X("Year:N", title=None),
                xOffset="Category:N",
                y=alt.Y("£:Q", title="£"),
                color=alt.Color("Category:N", title=None),
                tooltip=["Year", "Category", alt.Tooltip("£:Q", format=",.0f")],
            )
            .properties(height=320),
            width="stretch",
        )

    if weekly is not None:
        latest = weekly["WeekStart"].dt.year.max()
        this_year = weekly[weekly["WeekStart"].dt.year == latest]
        st.subheader(f"{latest} till & card takings (PayPal / Zettle)")
        st.caption(
            f"Weeks {this_year['WeekStart'].min():%d %b} – {this_year['WeekEnd'].max():%d %b %Y}. "
            "See the Paypal/Zettle tab for detail."
        )
        by_cat = this_year.groupby("Category")["Amount"].sum().sort_values(ascending=False)
        # Every category in the file, so new ones appear without a code change.
        cards = [("Total", by_cat.sum()), *by_cat.items()]
        per_row = 6
        for i in range(0, len(cards), per_row):
            for c, (cat, amt) in zip(st.columns(per_row), cards[i:i + per_row]):
                c.metric(cat, money(amt))


# --- Income & expenditure ---------------------------------------------------------

with tab_ie:
    st.header("Income & expenditure account")
    if ie is None:
        st.info("`annual_summaries/income_and_expenditure.csv` not found.")
    else:
        years = data.year_columns(ie)
        table = ie[["Section", "Line"] + years].copy()
        if len(years) > 1:
            table["Change"] = table[years[0]] - table[years[1]]
        num_cols = [c for c in table.columns if c not in ("Section", "Line")]

        def bold_totals(row):
            is_total = ie.loc[row.name, "is_total"] or ie.loc[row.name, "Section"] == "Result"
            return ["font-weight: bold" if is_total else ""] * len(row)

        st.dataframe(
            money_df(table, num_cols).apply(bold_totals, axis=1),
            hide_index=True,
            width="stretch",
            height=(len(table) + 1) * 35 + 3,
        )

        lines = ie[~ie["is_total"] & ie["Section"].isin(["Income", "Expenditure"])]
        long = lines.melt(id_vars=["Section", "Line"], value_vars=years, var_name="Year", value_name="£")
        for section in ("Income", "Expenditure"):
            st.subheader(f"{section} by line")
            sub = long[long["Section"] == section]
            st.altair_chart(
                alt.Chart(sub)
                .mark_bar()
                .encode(
                    y=alt.Y("Line:N", sort="-x", title=None),
                    x=alt.X("£:Q", title="£"),
                    yOffset=alt.YOffset("Year:N", sort="descending"),
                    color=alt.Color("Year:N", sort="descending"),
                    tooltip=["Line", "Year", alt.Tooltip("£:Q", format=",.0f")],
                )
                .properties(height=alt.Step(12)),
                width="stretch",
            )

        bt = data.bar_trading(snap)
        if bt is not None:
            st.subheader("Note 1 – bar trading")
            st.dataframe(money_df(bt, data.year_columns(bt)), hide_index=True)


# --- Balance sheet ----------------------------------------------------------------

with tab_bs:
    st.header("Balance sheet at 31 December")
    if bs is None:
        st.info("`annual_summaries/balance_sheet.csv` not found.")
    else:
        years = data.year_columns(bs)
        table = bs[["Section", "Item"] + years].copy()
        if len(years) > 1:
            table["Change"] = table[years[0]] - table[years[1]]
        num_cols = [c for c in table.columns if c not in ("Section", "Item")]

        def bold_bs(row):
            return ["font-weight: bold" if bs.loc[row.name, "is_total"] else ""] * len(row)

        st.dataframe(
            money_df(table, num_cols).apply(bold_bs, axis=1),
            hide_index=True,
            width="stretch",
            height=(len(table) + 1) * 35 + 3,
        )

        assets = bs[bs["Section"].isin(["Fixed Assets", "Current Assets"]) & ~bs["is_total"]]
        long = assets.melt(id_vars=["Section", "Item"], value_vars=years, var_name="Year", value_name="£")
        long = long[long["£"] != 0]
        st.subheader("Where the assets are")
        st.altair_chart(
            alt.Chart(long)
            .mark_bar()
            .encode(
                x=alt.X("Year:N", title=None),
                y=alt.Y("sum(£):Q", title="£"),
                color=alt.Color("Item:N", title=None),
                tooltip=["Year", "Section", "Item", alt.Tooltip("£:Q", format=",.0f")],
            )
            .properties(height=360),
            width="stretch",
        )

    fa = data.fixed_assets(snap)
    if fa is not None:
        st.subheader("Fixed assets note")
        st.dataframe(money_df(fa, fa.columns[2:]), hide_index=True, width="stretch")


# --- Paypal/Zettle ----------------------------------------------------------------

with tab_weekly:
    st.header("Paypal/Zettle")
    if weekly is None:
        st.info("`paypal/weeklytotals.csv` not found.")
    else:
        lo, hi = weekly["WeekStart"].min().date(), weekly["WeekEnd"].max().date()
        c1, c2, c3 = st.columns([2, 3, 1])
        period = c1.date_input("Period", (lo, hi), min_value=lo, max_value=hi, format="DD/MM/YYYY", key="wk_period")
        start, end = (period[0], period[1]) if len(period) == 2 else (period[0], hi)
        cats = sorted(weekly["Category"].unique())
        chosen = c2.multiselect("Categories", cats, default=cats)
        grain = c3.radio("Group by", ["Week", "Month"], horizontal=True)

        sel = weekly[
            (weekly["WeekStart"].dt.date >= start)
            & (weekly["WeekStart"].dt.date <= end)
            & weekly["Category"].isin(chosen)
        ].copy()
        sel["Period"] = sel["WeekStart"] if grain == "Week" else sel["WeekStart"].dt.to_period("M").dt.to_timestamp()

        st.metric("Total in selection", money(sel["Amount"].sum()))
        agg = sel.groupby(["Period", "Category"], as_index=False)["Amount"].sum()
        st.altair_chart(
            alt.Chart(agg)
            .mark_bar()
            .encode(
                x=alt.X("Period:T", title=None, timeUnit="yearmonthdate" if grain == "Week" else "yearmonth"),
                y=alt.Y("sum(Amount):Q", title="£"),
                color=alt.Color("Category:N", title=None, scale=alt.Scale(scheme="tableau20")),
                tooltip=[alt.Tooltip("Period:T", format="%d %b %Y"), "Category", alt.Tooltip("Amount:Q", format=",.2f")],
            )
            .properties(height=360),
            width="stretch",
        )

        left, right = st.columns(2)
        with left:
            st.subheader("By category and year")
            pivot = sel.assign(Year=sel["WeekStart"].dt.year.astype(str)).pivot_table(
                index="Category", columns="Year", values="Amount", aggfunc="sum", fill_value=0
            )
            pivot["Total"] = pivot.sum(axis=1)
            pivot = pivot.sort_values("Total", ascending=False)
            pivot.loc["Total"] = pivot.sum()
            st.dataframe(pivot.style.format(money), width="stretch")
        with right:
            st.subheader("Cumulative, season on season")
            cum = sel.groupby("WeekStart", as_index=False)["Amount"].sum().sort_values("WeekStart")
            cum["Year"] = cum["WeekStart"].dt.year.astype(str)
            cum["Cumulative"] = cum.groupby("Year")["Amount"].cumsum()
            cum["Day"] = pd.to_datetime("2000-" + cum["WeekStart"].dt.strftime("%m-%d"))
            st.altair_chart(
                alt.Chart(cum)
                .mark_line(point=True)
                .encode(
                    x=alt.X("Day:T", title=None, axis=alt.Axis(format="%b")),
                    y=alt.Y("Cumulative:Q", title="£ to date"),
                    color="Year:N",
                    tooltip=["Year", alt.Tooltip("WeekStart:T", format="%d %b %Y"), alt.Tooltip("Cumulative:Q", format=",.0f")],
                )
                .properties(height=320),
                width="stretch",
            )

        for path in data.totals_files(snap):
            kv = data.key_value_totals(snap, path)
            with st.expander(f"Season totals from `{path}`"):
                st.dataframe(money_df(kv, ["Amount"]), hide_index=True)
                for note in kv.attrs.get("notes", []):
                    st.caption(note)


# --- Stripe -----------------------------------------------------------------------

with tab_online:
    st.header("Stripe")
    if payments is None:
        st.info(f"`{data.PAYMENTS_PATH}` not found, or not in Stripe's balance export format.")
    else:
        st.caption(
            f"From `{data.PAYMENTS_PATH}`: every movement on the club's Stripe balance, "
            f"{payments['Date'].min():%d %b %Y} – {payments['Date'].max():%d %b %Y}. "
            "Refunds and fees count in the month they happened."
        )
        pay_years = sorted(payments["Date"].dt.year.unique(), reverse=True)
        year = st.radio("Year", ["All"] + pay_years, horizontal=True, key="pay_year")
        shown = payments if year == "All" else payments[payments["Date"].dt.year == year]
        is_payout = shown["Type"].str.startswith("payout")
        trading, payouts = shown[~is_payout], shown[is_payout]

        c = st.columns(5)
        c[0].metric("Gross received", money(trading["Gross"].sum()))
        c[1].metric("Refunded", money(trading["Refunded"].sum()))
        c[2].metric("Fees", money(trading["Fees"].sum()), help="Net of any fees handed back on refunds.")
        c[3].metric("Net of refunds and fees", money(trading["Net"].sum()))
        c[4].metric("Paid out to bank", money(payouts["Paid out"].sum()))

        monthly = trading.assign(Month=trading["Date"].dt.to_period("M").dt.to_timestamp())
        monthly = monthly.groupby(["Month", "Programme"], as_index=False)["Net"].sum()
        st.altair_chart(
            alt.Chart(monthly)
            .mark_bar()
            .encode(
                x=alt.X("Month:T", timeUnit="yearmonth", title=None),
                y=alt.Y("sum(Net):Q", title="£ (net of refunds and fees)"),
                color=alt.Color("Programme:N", title=None),
                tooltip=[alt.Tooltip("Month:T", format="%b %Y"), "Programme", alt.Tooltip("Net:Q", format=",.2f")],
            )
            .properties(height=320),
            width="stretch",
        )

        left, right = st.columns([3, 2])
        with left:
            st.subheader("By programme")
            prog = trading.groupby("Programme").agg(
                Payments=("Gross", lambda g: int((g > 0).sum())), Gross=("Gross", "sum"),
                Refunded=("Refunded", "sum"), Fees=("Fees", "sum"), Net=("Net", "sum"),
            ).sort_values("Gross", ascending=False)
            st.dataframe(prog.style.format({k: money for k in ["Gross", "Refunded", "Fees", "Net"]}), width="stretch")
            st.caption(f"“{data.NO_PROGRAMME}” is every payment Stripe holds no course details for.")
        with right:
            st.subheader("Payouts to bank")
            st.dataframe(
                payouts[["Date", "Paid out"]],
                hide_index=True,
                width="stretch",
                column_config={
                    "Date": st.column_config.DatetimeColumn(format="DD/MM/YYYY"),
                    "Paid out": st.column_config.NumberColumn(format="£%.2f"),
                },
            )

        with st.expander("All transactions"):
            amounts = ["Gross", "Refunded", "Fees", "Paid out", "Net"]
            st.dataframe(
                shown[["Date", "Type", "Programme"] + amounts],
                hide_index=True,
                width="stretch",
                column_config={
                    "Date": st.column_config.DatetimeColumn(format="DD/MM/YYYY HH:mm"),
                    **{k: st.column_config.NumberColumn(format="£%.2f") for k in amounts},
                },
            )


# --- Files ------------------------------------------------------------------------

with tab_files:
    st.header("Repository files")
    st.caption("Every file in the accounts repository at the loaded commit. New CSVs appear here automatically.")
    paths = [f["path"] for f in snap["files"]]
    path = st.selectbox("File", paths, index=None, placeholder="Choose a file…")
    if path:
        name = path.rsplit("/", 1)[-1]
        if path in snap["csvs"]:
            text = snap["csvs"][path]
            try:
                st.dataframe(data.read_csv(snap, path), width="stretch", hide_index=True)
            except Exception:
                st.code(text)
            st.download_button("Download", text, file_name=name, mime="text/csv")
        else:
            blob = data.load_file_bytes(path, snap["sha"])
            if path.lower().endswith(".md"):
                st.markdown(blob.decode("utf-8", "replace"))
            st.download_button("Download", blob, file_name=name)
