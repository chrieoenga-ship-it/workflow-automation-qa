"""Workflow monitoring dashboard (Streamlit).

Every figure on every page is read from the SQLite database the workflow writes
to; nothing is hard-coded. Start it from the project folder:

    streamlit run dashboard/app.py

The database path comes from config/settings.json or the WFQA_DB_PATH variable.
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.config import load_settings  # noqa: E402
from src.database import Database  # noqa: E402
from src.logging_config import close_logging, setup_logging  # noqa: E402
from src.reporting import REPORTS, build_summary  # noqa: E402
from src.workflow import WorkflowRunner, new_execution_id  # noqa: E402

BLUE, GOOD, BAD, WARN, GREY = "#338ced", "#0aac23", "#dc3c3d", "#e0a020", "#8a93a0"
INK, MUTED, GRID = "#F5F7FA", "#9AA3AF", "#2A2D33"
STATUS_COLOURS = {"succeeded": GOOD, "failed": BAD, "rejected": WARN, "skipped": GREY}
CATEGORY_ORDER = ["SCHEMA", "BUSINESS_RULE", "DUPLICATE", "INGESTION", "API_TRANSIENT", "API_PERMANENT", "RETRY_EXHAUSTED"]
SAMPLE_INPUTS = {
    "orders.csv (195 rows, main sample)": ROOT / "data" / "input" / "orders.csv",
    "orders_sample.json (12 rows, JSON)": ROOT / "data" / "input" / "orders_sample.json",
    "edge_cases/malformed.json (unusable file)": ROOT / "data" / "input" / "edge_cases" / "malformed.json",
}

st.set_page_config(page_title="Workflow Automation Monitor", page_icon="⚙️", layout="wide")
st.markdown("""
<style>
.block-container{padding-top:2rem;max-width:1320px}
.kpi{background:#141518;border:1px solid #23262B;border-radius:12px;padding:14px 16px;height:100%}
.kpi small{display:block;color:#9AA3AF;font-size:.76rem;text-transform:uppercase;letter-spacing:.05em}
.kpi b{display:block;font-size:1.6rem;margin-top:4px;color:#F5F7FA}
.kpi span{color:#9AA3AF;font-size:.8rem}
.badge{display:inline-block;padding:3px 10px;border-radius:999px;font-size:.8rem;font-weight:600;border:1px solid}
.sub{color:#9AA3AF;margin-top:-.6rem}
</style>""", unsafe_allow_html=True)

settings = load_settings()
DB_PATH = settings.db_path


# ------------------------------------------------------------------------ data access
def read(sql: str, params: tuple = ()) -> pd.DataFrame:
    if not DB_PATH.exists():
        return pd.DataFrame()
    with sqlite3.connect(DB_PATH) as conn:
        return pd.read_sql_query(sql, conn, params=params)


def kpi(col, label, value, note=""):
    col.markdown(f'<div class="kpi"><small>{label}</small><b>{value}</b><span>{note}</span></div>', unsafe_allow_html=True)


def badge(status: str) -> str:
    colour = {"completed": GOOD, "interrupted": WARN, "failed": BAD, "running": BLUE}.get(status, GREY)
    return f'<span class="badge" style="color:{colour};border-color:{colour}">{status.upper()}</span>'


def style(fig, height=330):
    fig.update_layout(height=height, margin=dict(l=10, r=10, t=44, b=10), paper_bgcolor="rgba(0,0,0,0)",
                      plot_bgcolor="rgba(0,0,0,0)", font=dict(color=INK), title_font=dict(size=15),
                      showlegend=bool(fig.layout.showlegend))
    fig.update_xaxes(gridcolor=GRID, zeroline=False)
    fig.update_yaxes(gridcolor=GRID, zeroline=False)
    return fig


def hbar(labels, values, title, colours=None, xlabel="count"):
    fig = go.Figure(go.Bar(x=list(values), y=list(labels), orientation="h", text=list(values), textposition="outside",
                           marker_color=colours or BLUE, marker_line=dict(color="#0A0A0B", width=2), cliponaxis=False,
                           hovertemplate="%{y}: %{x}<extra></extra>"))
    top = max([1, *values])
    fig.update_layout(title=title, xaxis_title=xlabel, xaxis=dict(range=[0, top * 1.2]), yaxis=dict(autorange="reversed"))
    return style(fig, height=max(240, 38 * len(list(labels)) + 90))


def download(df: pd.DataFrame, label: str, name: str, key: str):
    st.download_button(label, df.to_csv(index=False).encode("utf-8"), file_name=name, mime="text/csv", key=key)


# --------------------------------------------------------------------------- sidebar
st.sidebar.title("Workflow Automation Monitor")
st.sidebar.caption("Portfolio project 05 · Chrie Papi")
executions = read("SELECT * FROM workflow_executions ORDER BY started_at DESC, rowid DESC")
page = st.sidebar.radio("Page", ["Overview", "Run workflow", "Execution history", "Orders", "Error log",
                                 "Retry history", "Reports"], key="page")
selected = None
if not executions.empty:
    labels = [f"{r.execution_id} · {r.status}" for r in executions.itertuples()]
    choice = st.sidebar.selectbox("Execution", labels, index=0, key="execution")
    selected = executions.iloc[labels.index(choice)]
st.sidebar.markdown("---")
st.sidebar.caption(f"Database: `{DB_PATH.name}`  \n{len(executions)} execution(s) stored")

if executions.empty and page != "Run workflow":
    st.title("Workflow Automation Monitor")
    st.info("No executions are stored yet. Open **Run workflow** in the sidebar, or run "
            "`python -m src.cli run data/input/orders.csv` in a terminal, then refresh.")
    st.stop()

eid = selected["execution_id"] if selected is not None else None

# ------------------------------------------------------------------------- overview
if page == "Overview":
    st.title("Workflow overview")
    s = build_summary(Database(DB_PATH), eid)
    t = s["totals"]
    st.markdown(f"{badge(s['status'])} &nbsp; `{eid}` &nbsp; input `{Path(s['input_file']).name}` &nbsp; "
                f"started {s['started_at'][:19].replace('T', ' ')} UTC", unsafe_allow_html=True)
    st.write("")
    c = st.columns(4)
    kpi(c[0], "Records read", t["records_read"], "rows in the input file")
    kpi(c[1], "Succeeded", t["succeeded"], "accepted by the order API")
    kpi(c[2], "Failed", t["failed"], "API error after retries, or permanent")
    kpi(c[3], "Rejected", t["rejected"], "invalid or duplicate input rows")
    st.write("")
    c = st.columns(4)
    rate = s["success_rate_of_sent_orders"]
    kpi(c[0], "Success rate", f"{rate:.1f}%" if rate is not None else "–", "of orders sent to the API")
    kpi(c[1], "Retries", t["retries"], f"across {t['orders_retried']} order(s)")
    kpi(c[2], "Skipped", t["skipped_already_processed"], "already confirmed in an earlier run")
    dur = s["duration_seconds"]
    kpi(c[3], "Duration", f"{dur:.2f} s" if dur is not None else "–", f"resumed {s['resumed_count']} time(s)")
    if s.get("error"):
        st.error(f"Run error {s['error']['code']}: {s['error']['message']}")
    st.write("")
    st.write("")

    left, right = st.columns(2)
    outcome = {"succeeded": t["succeeded"], "failed": t["failed"], "rejected": t["rejected"],
               "skipped": t["skipped_already_processed"]}
    left.plotly_chart(hbar(outcome.keys(), outcome.values(), "Outcome of every input record",
                           [STATUS_COLOURS[k] for k in outcome]), use_container_width=True)
    cats = {r["category"]: r["count"] for r in s["errors_by_category"]}
    order = [c_ for c_ in CATEGORY_ORDER if c_ in cats]
    right.plotly_chart(hbar(order, [cats[c_] for c_ in order], "Errors by category"), use_container_width=True)

    stages = read("SELECT stage, event, COUNT(*) AS n FROM processing_events WHERE execution_id = ? "
                  "GROUP BY stage, event ORDER BY MIN(id)", (eid,))
    codes = pd.DataFrame(s["errors_by_code"])
    l2, r2 = st.columns(2)
    if not codes.empty:
        top = codes.head(12)
        l2.plotly_chart(hbar(top["error_code"], top["count"], "Most frequent error codes"), use_container_width=True)
    with r2:
        st.subheader("Workflow status by stage")
        st.dataframe(stages.rename(columns={"n": "events"}), hide_index=True, use_container_width=True, height=330)

# --------------------------------------------------------------------- run workflow
elif page == "Run workflow":
    st.title("Run the workflow")
    st.markdown('<p class="sub">Runs the real pipeline against the local mock order API and stores the result '
                'in the database shown in the sidebar.</p>', unsafe_allow_html=True)
    src = st.selectbox("Input file", list(SAMPLE_INPUTS))
    interrupt = st.number_input("Simulate a crash after N accepted orders (0 = no crash)", min_value=0, value=0, step=1)
    if st.button("Run workflow", type="primary"):
        new_id = new_execution_id()
        setup_logging(settings.log_dir, new_id, console=False)
        with st.spinner("Processing orders (scripted API failures and timeouts take a few seconds)…"), Database(DB_PATH) as db:
            result = WorkflowRunner(settings, db).run(SAMPLE_INPUTS[src], interrupt_after=interrupt or None,
                                                      execution_id=new_id)
        close_logging()
        st.session_state["last_run"] = {"id": result.execution_id, "status": result.status, "totals": result.totals,
                                        "stages": [vars(x) for x in result.stages],
                                        "duration": result.summary["duration_seconds"]}
        st.rerun()  # refresh the sidebar's execution list
    last = st.session_state.get("last_run")
    if last:
        st.markdown(f"{badge(last['status'])} &nbsp; `{last['id']}` &nbsp; {last['duration']} s", unsafe_allow_html=True)
        keys = ["records_read", "succeeded", "failed", "rejected", "skipped_already_processed", "retries"]
        names = ["Records read", "Succeeded", "Failed", "Rejected", "Skipped", "Retries"]
        for col, key, name in zip(st.columns(6), keys, names, strict=True):
            kpi(col, name, last["totals"][key])
        if last["stages"]:
            st.write("")
            st.subheader("Stage results")
            stages_df = pd.DataFrame(last["stages"]).rename(columns={"rejected": "rejected or failed"})
            st.dataframe(stages_df, hide_index=True, use_container_width=True)
        if last["status"] == "interrupted":
            st.warning(f"Interrupted on purpose. Resume with `python -m src.cli resume {last['id']}`.")
        st.caption("Select the new execution in the sidebar to see its details on the other pages.")

# ----------------------------------------------------------------- execution history
elif page == "Execution history":
    st.title("Execution history")
    df = executions.copy()
    df["success_rate_%"] = (df["succeeded"] / (df["succeeded"] + df["failed"]).where(lambda x: x > 0) * 100).round(1)
    cols = ["execution_id", "status", "started_at", "duration_s", "total_records", "succeeded", "failed", "rejected",
            "skipped", "retries", "success_rate_%", "resumed_count", "input_file", "error_code"]
    st.dataframe(df[cols], hide_index=True, use_container_width=True)
    download(df[cols], "Download history (CSV)", "execution_history.csv", "dl_hist")
    chrono = df.iloc[::-1]
    left, right = st.columns(2)
    fig = go.Figure()
    for status, colour in (("succeeded", GOOD), ("failed", BAD), ("rejected", WARN), ("skipped", GREY)):
        fig.add_bar(x=chrono["execution_id"], y=chrono[status], name=status, marker_color=colour,
                    marker_line=dict(color="#0A0A0B", width=2))
    fig.update_layout(barmode="stack", title="Records per execution", showlegend=True,
                      legend=dict(orientation="v", yanchor="top", y=1, xanchor="left", x=1.02),
                      xaxis=dict(tickangle=-30))
    left.plotly_chart(style(fig, 380), use_container_width=True)
    fig = go.Figure(go.Scatter(x=chrono["execution_id"], y=chrono["duration_s"], mode="lines+markers",
                               line=dict(color=BLUE, width=2), marker=dict(size=9)))
    fig.update_layout(title="Execution duration (seconds)", xaxis=dict(tickangle=-30))
    right.plotly_chart(style(fig, 380), use_container_width=True)

# ------------------------------------------------------------------------------ orders
elif page == "Orders":
    st.title("Orders")
    orders = read("SELECT e.order_id, e.row_number, e.status, o.customer_email, o.product_sku, o.quantity, o.unit_price, "
                  "o.currency, o.total, o.country, e.attempts, e.confirmation_id, e.api_duplicate, e.error_code, "
                  "e.error_message, e.updated_at FROM execution_orders e JOIN orders o ON o.order_id = e.order_id "
                  "WHERE e.execution_id = ? ORDER BY e.row_number", (eid,))
    rejected = read("SELECT row_number, order_id, error_codes, messages FROM rejected_records WHERE execution_id = ? "
                    "ORDER BY row_number", (eid,))
    st.markdown(f'<p class="sub">Execution <code>{eid}</code>: {len(orders)} order(s) sent to the API, '
                f'{len(rejected)} row(s) rejected before sending.</p>', unsafe_allow_html=True)
    f1, f2, f3 = st.columns(3)
    status_f = f1.multiselect("Status", sorted(orders["status"].unique()) if not orders.empty else [])
    country_f = f2.multiselect("Country", sorted(orders["country"].unique()) if not orders.empty else [])
    search = f3.text_input("Search order ID or email")
    view = orders
    if status_f:
        view = view[view["status"].isin(status_f)]
    if country_f:
        view = view[view["country"].isin(country_f)]
    if search:
        mask = view["order_id"].str.contains(search, case=False) | view["customer_email"].str.contains(search, case=False)
        view = view[mask]
    st.dataframe(view, hide_index=True, use_container_width=True, height=420)
    download(view, f"Download {len(view)} order(s) (CSV)", f"orders_{eid}.csv", "dl_orders")
    st.subheader("Rejected input rows")
    st.dataframe(rejected, hide_index=True, use_container_width=True, height=300)
    download(rejected, "Download rejected rows (CSV)", f"rejected_{eid}.csv", "dl_rej")

# --------------------------------------------------------------------------- error log
elif page == "Error log":
    st.title("Error log")
    errors = read("SELECT id, created_at, stage, category, error_code, order_id, row_number, field, http_status, "
                  "retryable, message FROM errors WHERE execution_id = ? ORDER BY id", (eid,))
    f1, f2, f3 = st.columns(3)
    cat_f = f1.multiselect("Category", [c_ for c_ in CATEGORY_ORDER if c_ in set(errors["category"])])
    code_f = f2.multiselect("Error code", sorted(errors["error_code"].unique()) if not errors.empty else [])
    text = f3.text_input("Search message or order ID")
    view = errors
    if cat_f:
        view = view[view["category"].isin(cat_f)]
    if code_f:
        view = view[view["error_code"].isin(code_f)]
    if text:
        view = view[view["message"].str.contains(text, case=False) | view["order_id"].fillna("").str.contains(text, case=False)]
    st.markdown(f'<p class="sub">{len(view)} of {len(errors)} error(s) shown for <code>{eid}</code>.</p>',
                unsafe_allow_html=True)
    st.dataframe(view, hide_index=True, use_container_width=True, height=460)
    download(view, "Download filtered errors (CSV)", f"errors_{eid}.csv", "dl_err")
    log_file = settings.log_dir / f"{eid}.log"
    if log_file.exists():
        with st.expander(f"Execution log file ({log_file.name})"):
            st.code(log_file.read_text(encoding="utf-8")[-12000:], language="log")

# ------------------------------------------------------------------------ retry history
elif page == "Retry history":
    st.title("Retry history")
    hist = read("SELECT order_id, attempt, outcome, error_code, http_status, delay_before_next, duration_s, message, "
                "created_at FROM retry_history WHERE execution_id = ? ORDER BY id", (eid,))
    per_order = hist.groupby("order_id").agg(attempts=("attempt", "max"), final=("outcome", "last")).reset_index()
    retried = per_order[per_order["attempts"] > 1].sort_values(["attempts", "order_id"], ascending=[False, True])
    c = st.columns(4)
    kpi(c[0], "API calls", len(hist))
    kpi(c[1], "Orders retried", len(retried))
    kpi(c[2], "Recovered by retry", int((retried["final"] == "success").sum()))
    kpi(c[3], "Retry limit reached", int((retried["final"] == "retryable_error").sum()))
    st.write("")
    left, right = st.columns(2)
    dist = per_order["attempts"].value_counts().sort_index()
    fig = go.Figure(go.Bar(x=[f"{i} attempt{'s' if i > 1 else ''}" for i in dist.index], y=dist.values, text=dist.values,
                           textposition="outside", marker_color=BLUE, marker_line=dict(color="#0A0A0B", width=2),
                           cliponaxis=False))
    fig.update_layout(title="Orders by number of API attempts", yaxis=dict(range=[0, max(1, dist.max()) * 1.18]))
    left.plotly_chart(style(fig), use_container_width=True)
    failures = hist[hist["outcome"] != "success"]["error_code"].value_counts()
    right.plotly_chart(hbar(failures.index, failures.values, "Failed attempts by error code"), use_container_width=True)
    st.subheader("Orders that needed more than one attempt")
    detail = hist[hist["order_id"].isin(retried["order_id"])]
    st.dataframe(detail, hide_index=True, use_container_width=True, height=360)
    download(hist, "Download full retry history (CSV)", f"retry_history_{eid}.csv", "dl_retry")

# ------------------------------------------------------------------------------ reports
elif page == "Reports":
    st.title("Reports")
    st.markdown(f'<p class="sub">Generated from the database for <code>{eid}</code>. The same files are written to '
                f'<code>reports/{eid}/</code> by the command line.</p>', unsafe_allow_html=True)
    summary = build_summary(Database(DB_PATH), eid)
    st.download_button("Execution summary (JSON)", json.dumps(summary, indent=2).encode("utf-8"),
                       file_name=f"summary_{eid}.json", mime="application/json", key="dl_sum")
    titles = {"successful_orders": "Successful transactions", "failed_orders": "Failed transactions",
              "rejected_records": "Rejected records", "retry_history": "Retry history", "errors": "Defect and error report"}
    for name, sql in REPORTS.items():
        df = read(sql, (eid,))
        st.subheader(f"{titles[name]} · {len(df)} row(s)")
        c1, c2, _ = st.columns([1, 1, 3])
        with c1:
            download(df, "CSV", f"{name}_{eid}.csv", f"csv_{name}")
        with c2:
            st.download_button("JSON", df.to_json(orient="records", indent=2).encode("utf-8"),
                               file_name=f"{name}_{eid}.json", mime="application/json", key=f"json_{name}")
        st.dataframe(df.head(8), hide_index=True, use_container_width=True)
