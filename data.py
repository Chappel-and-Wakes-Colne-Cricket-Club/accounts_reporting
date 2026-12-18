"""Load and parse the club's financial data from the private GitHub repository."""

from __future__ import annotations

import io
import re

import pandas as pd
import requests
import streamlit as st

DEFAULT_REPO = "Chappel-and-Wakes-Colne-Cricket-Club/accounts"
API = "https://api.github.com"
CACHE_TTL = 60 * 60  # seconds; the sidebar "Refresh" button clears it sooner

# Columns of the Stripe export the app uses, and the names it shows them under.
PAYMENT_COLUMNS = {
    "Created date (UTC)": "Date",
    "Amount": "Amount",
    "Amount Refunded": "Refunded",
    "Fee": "Fee",
    "Status": "Status",
    "Statement Descriptor": "Descriptor",
    "Description": "Description",
}


class DataError(RuntimeError):
    pass


def _repo() -> str:
    return st.secrets.get("github_repo", DEFAULT_REPO)


def _branch() -> str | None:
    return st.secrets.get("github_branch")


def _get(path: str, raw: bool = False) -> requests.Response:
    token = st.secrets.get("github_pat")
    if not token:
        raise DataError("No `github_pat` in secrets.toml.")
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github.raw" if raw else "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    resp = requests.get(f"{API}/repos/{_repo()}{path}", headers=headers, timeout=30)
    if resp.status_code == 401:
        raise DataError("GitHub rejected the access token (401). Has the PAT expired?")
    if resp.status_code == 404:
        raise DataError(f"GitHub returned 404 for {path}. Does the PAT have access to {_repo()}?")
    resp.raise_for_status()
    return resp


@st.cache_data(ttl=CACHE_TTL, show_spinner="Fetching accounts from GitHub…")
def load_snapshot() -> dict:
    """Latest commit, the file tree and the text of every CSV, pinned to one commit."""
    branch = _branch() or _get("").json()["default_branch"]
    commit = _get(f"/commits/{branch}").json()
    sha = commit["sha"]
    tree = _get(f"/git/trees/{sha}?recursive=1").json()["tree"]
    files = sorted(
        ({"path": e["path"], "size": e.get("size", 0)} for e in tree if e["type"] == "blob"),
        key=lambda f: f["path"],
    )
    csvs = {
        f["path"]: _get(f"/contents/{f['path']}?ref={sha}", raw=True).content.decode("utf-8-sig")
        for f in files
        if f["path"].lower().endswith(".csv")
    }
    return {
        "repo": _repo(),
        "branch": branch,
        "sha": sha,
        "date": pd.Timestamp(commit["commit"]["committer"]["date"]),
        "message": commit["commit"]["message"].splitlines()[0],
        "url": commit["html_url"],
        "files": files,
        "csvs": csvs,
    }


@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def load_file_bytes(path: str, sha: str) -> bytes:
    return _get(f"/contents/{path}?ref={sha}", raw=True).content


def read_csv(snapshot: dict, path: str) -> pd.DataFrame | None:
    text = snapshot["csvs"].get(path)
    if text is None:
        return None
    return pd.read_csv(io.StringIO(text), skipinitialspace=True)


def year_columns(df: pd.DataFrame) -> list[str]:
    """Columns named like a year, newest first."""
    return sorted((c for c in df.columns if re.fullmatch(r"\d{4}", str(c))), reverse=True)


def _numeric_years(df: pd.DataFrame) -> pd.DataFrame:
    for c in year_columns(df):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    return df


# --- Annual summaries ---------------------------------------------------------

def income_and_expenditure(snapshot: dict) -> pd.DataFrame | None:
    df = read_csv(snapshot, "annual_summaries/income_and_expenditure.csv")
    if df is None:
        return None
    df = _numeric_years(df)
    df["Item"] = df["Item"].fillna("")
    df["Line"] = df.apply(
        lambda r: f"{r['Category']} – {r['Item']}" if r["Item"] else r["Category"], axis=1
    )
    df["is_total"] = (df["Item"] == "Subtotal") | df["Category"].str.startswith("Total")
    return df


def balance_sheet(snapshot: dict) -> pd.DataFrame | None:
    df = read_csv(snapshot, "annual_summaries/balance_sheet.csv")
    if df is None:
        return None
    df = _numeric_years(df)
    df["is_total"] = df["Item"].str.contains(r"^Total|^Net current assets|carried forward", regex=True)
    return df


def bar_trading(snapshot: dict) -> pd.DataFrame | None:
    df = read_csv(snapshot, "annual_summaries/notes_bar_trading.csv")
    return None if df is None else _numeric_years(df)


def fixed_assets(snapshot: dict) -> pd.DataFrame | None:
    return read_csv(snapshot, "annual_summaries/notes_fixed_assets.csv")


# --- PayPal / Zettle ----------------------------------------------------------

def weekly_totals(snapshot: dict) -> pd.DataFrame | None:
    df = read_csv(snapshot, "paypal/weeklytotals.csv")
    if df is None:
        return None
    df["WeekStart"] = pd.to_datetime(df["WeekStart"])
    df["WeekEnd"] = pd.to_datetime(df["WeekEnd"])
    df["Amount"] = pd.to_numeric(df["Amount"], errors="coerce").fillna(0)
    df["Category"] = df["Category"].replace({"none": "Uncategorised"})
    return df


def key_value_totals(snapshot: dict, path: str) -> pd.DataFrame | None:
    """Parse files like paypal/totals_2026.csv: `name_total, value` lines plus # comments."""
    text = snapshot["csvs"].get(path)
    if text is None:
        return None
    rows, notes = [], []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("#"):
            notes.append(line.lstrip("# "))
            continue
        key, _, value = line.partition(",")
        label = re.sub(r"_total$", "", key.strip(), flags=re.I).replace("_", " ").strip()
        rows.append({"Item": label[:1].upper() + label[1:], "Amount": pd.to_numeric(value.strip(), errors="coerce")})
    df = pd.DataFrame(rows)
    df.attrs["notes"] = notes
    return df


def totals_files(snapshot: dict) -> list[str]:
    return sorted((p for p in snapshot["csvs"] if re.search(r"totals_\d{4}\.csv$", p)), reverse=True)


# --- Online payments (Stripe export) --------------------------------------------

def _programme(row) -> str:
    desc = row["Description"] if isinstance(row["Description"], str) else ""
    if ":" in desc:
        return desc.split(":", 1)[1].split(",")[0].strip()
    if desc:
        return desc.strip()
    return row["Descriptor"] if isinstance(row["Descriptor"], str) and row["Descriptor"] else "Other"


PAYMENT_PATHS = ("stripe/unified_payments.csv", "paypal/unified_payments.csv")


def payments_path(snapshot: dict) -> str | None:
    """Where the Stripe export lives (it moved from paypal/ to stripe/)."""
    return next((p for p in PAYMENT_PATHS if p in snapshot["csvs"]), None)


def online_payments(snapshot: dict) -> pd.DataFrame | None:
    path = payments_path(snapshot)
    if path is None:
        return None
    df = read_csv(snapshot, path)
    df = df[[c for c in PAYMENT_COLUMNS if c in df.columns]].rename(columns=PAYMENT_COLUMNS)
    df["Date"] = pd.to_datetime(df["Date"])
    for c in ("Amount", "Refunded", "Fee"):
        df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0)
    df["Status"] = df["Status"].astype(str)
    df["Programme"] = df.apply(_programme, axis=1)
    df["Net"] = df["Amount"] - df["Refunded"]
    return df.sort_values("Date", ascending=False)
