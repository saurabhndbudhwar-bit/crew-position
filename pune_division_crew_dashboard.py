import os
import re
import glob
import numpy as np
import pandas as pd
import streamlit as st
import plotly.express as px
import plotly.graph_objects as go

st.set_page_config(
    page_title="Pune Division | Multi-Lobby Crew Accountal & Efficiency Simulator",
    page_icon="🚂",
    layout="wide",
    initial_sidebar_state="expanded"
)

# ---------------------------------------------------------
# 1. DATA INGESTION & PARSING
# ---------------------------------------------------------
ACTIVE_STATUSES = ["REST", "SIGNON", "CALLED", "SGNOFF", "BOOKED"]
ON_DUTY_STATUSES = ["SIGNON", "CALLED", "BOOKED"]
UNAVAIL_STATUSES = ["LEAVE", "SICK LEAVE", "NONRUN", "DRAFTED", "ABSEN"]

def parse_hhmm(val):
    if pd.isna(val) or str(val).strip() in ["", "-"]:
        return np.nan
    s = str(val).strip()
    parts = s.split(":")
    if len(parts) == 2:
        try:
            return float(parts[0]) + float(parts[1]) / 60.0
        except ValueError:
            return np.nan
    try:
        return float(s)
    except ValueError:
        return np.nan

def extract_skills(name):
    s = str(name).upper()
    tags = []
    if "4G" in s:
        tags.append("4G")
    if "6G" in s:
        tags.append("6G")
    if "12" in s:
        tags.append("12")
    if "ACDC" in s or "AC DC" in s:
        tags.append("AC/DC")
    if "LRD" in s:
        tags.append("LRD")
    if "MMR" in s:
        tags.append("MMR")
    return ", ".join(tags) if tags else "Standard/Untagged"

@st.cache_data
def load_cms_files(uploaded_files=None, folder_path="."):
    dfs = []
    sources = []

    if uploaded_files:
        for uf in uploaded_files:
            raw = pd.read_excel(uf, header=None)
            uf.seek(0)
            df = pd.read_excel(uf, header=2)
            sources.append((uf.name, raw, df))
    else:
        pattern = os.path.join(folder_path, "Complete Crew Accountal*.xlsx")
        for fp in sorted(glob.glob(pattern)):
            raw = pd.read_excel(fp, header=None)
            df = pd.read_excel(fp, header=2)
            sources.append((os.path.basename(fp), raw, df))

    for fname, raw, df in sources:
        hdr_note = str(raw.iloc[1, 0]) if len(raw) > 1 else ""
        m_lobby = re.search(r"LOBBY:([A-Z0-9]+)", hdr_note)
        lobby = m_lobby.group(1) if m_lobby else "UNKNOWN"
        m_print = re.search(r"Print Date Time\s*:\s*([0-9\-:\s]+)", hdr_note)
        print_dt = m_print.group(1).strip() if m_print else "N/A"

        df.columns = [str(c).strip() for c in df.columns]
        if "CREW ID" not in df.columns:
            continue
        df = df[df["CREW ID"].notna()].copy()
        df["LOBBY"] = lobby
        df["PRINT_TIME"] = print_dt
        df["SOURCE_FILE"] = fname
        dfs.append(df)

    if not dfs:
        return pd.DataFrame()

    full = pd.concat(dfs, ignore_index=True)
    full["STATUS"] = full["STATUS"].astype(str).str.strip().str.upper()
    full["AVAIL STTN"] = full["AVAIL STTN"].astype(str).str.strip().str.upper()
    full["FN_HOURS"] = full["FORTNIGHT Hrs"].apply(parse_hhmm)
    full["SKILLS"] = full["CREW NAME"].apply(extract_skills)
    full["IS_4G6G12"] = (
        full["CREW NAME"].str.contains("4G", na=False)
        & full["CREW NAME"].str.contains("6G", na=False)
        & full["CREW NAME"].str.contains("12", na=False)
    )
    full["IS_ACDC"] = full["CREW NAME"].str.contains("ACDC|AC DC", regex=True, na=False)
    full["IS_HOME"] = full["AVAIL STTN"] == full["LOBBY"]

    for col in ["AVAIL TIME", "CALLED TIME", "ACK TIME", "SIGN ON TIME", "LAST SIGNOFF TIME"]:
        if col in full.columns:
            full[col + "_DT"] = pd.to_datetime(full[col], errors="coerce", dayfirst=True)

    full["ACK_LAG_MIN"] = (full["ACK TIME_DT"] - full["CALLED TIME_DT"]).dt.total_seconds() / 60.0
    full["CALL_TO_SIGNON_MIN"] = (full["SIGN ON TIME_DT"] - full["CALLED TIME_DT"]).dt.total_seconds() / 60.0

    def bucket_status(s):
        if s in ON_DUTY_STATUSES:
            return "Active Duty (SIGNON/CALLED/BOOKED)"
        if s == "REST":
            return "Resting Reserve (REST)"
        if s == "SGNOFF":
            return "Recently Signed Off (SGNOFF)"
        if s in ["LEAVE", "SICK LEAVE"]:
            return "Leave & Sickness (LEAVE/SL)"
        return "Non-Running / Admin (NONRUN/DRAFTED/ABSEN)"

    full["PIPELINE_GROUP"] = full["STATUS"].apply(bucket_status)
    return full

# ---------------------------------------------------------
# 2. SIDEBAR: DATA SOURCE & FILTERS
# ---------------------------------------------------------
st.sidebar.title("🚂 DD & Division Crew Control")
st.sidebar.caption("Pune Division | CMS Live Accountal Analytics")

uploaded = st.sidebar.file_uploader(
    "Upload CMS Complete Crew Accountal (.xlsx)",
    type=["xlsx"],
    accept_multiple_files=True,
    help="Leave blank to auto-load all 'Complete Crew Accountal*.xlsx' files in the working directory."
)

df_raw = load_cms_files(uploaded_files=uploaded if uploaded else None)

if df_raw.empty:
    st.error("No CMS Crew Accountal Excel files found. Please place 'Complete Crew Accountal*.xlsx' in the app folder or upload them via the sidebar.")
    st.stop()

all_lobbies = sorted(df_raw["LOBBY"].unique().tolist())
selected_lobbies = st.sidebar.multiselect("Filter Lobbies", options=all_lobbies, default=all_lobbies)

all_statuses = sorted(df_raw["STATUS"].unique().tolist())
selected_statuses = st.sidebar.multiselect("Filter CMS Status", options=all_statuses, default=all_statuses)

skill_filter = st.sidebar.selectbox(
    "Competency / Traction Filter",
    ["All Crew", "Full Route/Traction (4G+6G+12)", "AC/DC Qualified (ACDC)", "Partial / Standard LPG"]
)

fn_range = st.sidebar.slider(
    "Fortnight Duty Hours Range",
    min_value=0.0,
    max_value=float(np.ceil(df_raw["FN_HOURS"].max())),
    value=(0.0, float(np.ceil(df_raw["FN_HOURS"].max()))),
    step=5.0
)

df = df_raw[
    (df_raw["LOBBY"].isin(selected_lobbies))
    & (df_raw["STATUS"].isin(selected_statuses))
    & (df_raw["FN_HOURS"].fillna(0).between(fn_range[0], fn_range[1]))
].copy()

if skill_filter == "Full Route/Traction (4G+6G+12)":
    df = df[df["IS_4G6G12"]]
elif skill_filter == "AC/DC Qualified (ACDC)":
    df = df[df["IS_ACDC"]]
elif skill_filter == "Partial / Standard LPG":
    df = df[~df["IS_4G6G12"]]

# ---------------------------------------------------------
# 3. HEADER & TOP KPIs
# ---------------------------------------------------------
st.title("Multi-Lobby Crew Accountal & Efficiency Dashboard")
st.markdown(
    f"**Snapshot:** `{df_raw['PRINT_TIME'].iloc[0]}` | **Lobbies Loaded:** `{', '.join(all_lobbies)}` | "
    "**Cadre:** Loco Pilot Goods (LPG) *(Excludes Temp Transfer, Temporary Inactive, DGRADE & DEGRADE per CMS header)*"
)

total_crew = len(df)
active_pool = df["STATUS"].isin(ACTIVE_STATUSES).sum()
on_duty_now = df["STATUS"].isin(ON_DUTY_STATUSES).sum()
rest_pool = (df["STATUS"] == "REST").sum()
unavail_pool = df["STATUS"].isin(UNAVAIL_STATUSES).sum()
outstation_cnt = (~df["IS_HOME"]).sum()
mean_fn = df["FN_HOURS"].mean() if total_crew > 0 else 0.0
ge90_cnt = (df["FN_HOURS"] >= 90).sum()

c1, c2, c3, c4, c5, c6 = st.columns(6)
c1.metric("Accounted Crew", f"{total_crew}", f"{len(selected_lobbies)} Lobbies")
c2.metric("Usable Pool (Active+Rest)", f"{active_pool}", f"{(active_pool/total_crew*100 if total_crew else 0):.1f}% of cadre")
c3.metric("Active Duty (Signon/Called)", f"{on_duty_now}", f"REST Reserve: {rest_pool}")
c4.metric("Unavailable (Leave/SL/Nonrun)", f"{unavail_pool}", f"{(unavail_pool/total_crew*100 if total_crew else 0):.1f}% erosion")
c5.metric("Outstation Crew", f"{outstation_cnt}", f"{(outstation_cnt/total_crew*100 if total_crew else 0):.1f}% away from HQ")
c6.metric("Mean Fortnight Load", f"{mean_fn:.1f} h", f"{ge90_cnt} crew >= 90h")

st.divider()

# ---------------------------------------------------------
# 4. MAIN TABS
# ---------------------------------------------------------
tab_comp, tab_sim, tab_rest, tab_drill = st.tabs([
    "📊 Cross-Lobby Efficiency Comparison",
    "🎛️ What-If Scenario Simulator",
    "⏱️ Rest, Calling & Workload Diagnostics",
    "📋 Crew Roster & Exception Audit"
])

# === TAB 1: CROSS-LOBBY EFFICIENCY COMPARISON ===
with tab_comp:
    st.subheader("Lobby-by-Lobby Efficiency & Availability Matrix")

    lobby_rows = []
    for lb in selected_lobbies:
        sub = df[df["LOBBY"] == lb]
        n = len(sub)
        if n == 0:
            continue
        act = sub["STATUS"].isin(ACTIVE_STATUSES).sum()
        ond = sub["STATUS"].isin(ON_DUTY_STATUSES).sum()
        rst = (sub["STATUS"] == "REST").sum()
        sgn_on = (sub["STATUS"] == "SIGNON").sum()
        cld = (sub["STATUS"] == "CALLED").sum()
        bkd = (sub["STATUS"] == "BOOKED").sum()
        sgn_off = (sub["STATUS"] == "SGNOFF").sum()
        lv = (sub["STATUS"] == "LEAVE").sum()
        sl = (sub["STATUS"] == "SICK LEAVE").sum()
        nr = (sub["STATUS"] == "NONRUN").sum()
        drf = (sub["STATUS"] == "DRAFTED").sum()
        absn = (sub["STATUS"] == "ABSEN").sum()
        home = sub["IS_HOME"].sum()
        outst = n - home
        fn_avg = sub["FN_HOURS"].mean()
        fn_med = sub["FN_HOURS"].median()
        fn_max = sub["FN_HOURS"].max()
        ge90 = (sub["FN_HOURS"] >= 90).sum()

        # Composite Efficiency Score (0-100):
        # 50% Active Pool %, 30% Fortnight Utilization (normalized to 80h target, capped at 100), 20% Home-Lobby Retention %
        avail_score = (act / n) * 100.0
        util_score = min((fn_avg / 80.0) * 100.0, 100.0) if pd.notna(fn_avg) else 0.0
        home_score = (home / n) * 100.0
        eff_index = round(0.50 * avail_score + 0.30 * util_score + 0.20 * home_score, 1)

        lobby_rows.append({
            "Lobby": lb,
            "Total Crew": n,
            "Usable Pool": act,
            "Availability %": round(act / n * 100, 1),
            "Active Duty %": round(ond / n * 100, 1),
            "REST": rst,
            "SIGNON": sgn_on,
            "CALLED": cld,
            "BOOKED": bkd,
            "SGNOFF": sgn_off,
            "LEAVE": lv,
            "SICK LEAVE": sl,
            "NONRUN": nr,
            "DRAFTED": drf,
            "ABSEN": absn,
            "At HQ": home,
            "Outstation": outst,
            "Outstation %": round(outst / n * 100, 1),
            "Mean FN Hrs": round(fn_avg, 1),
            "Median FN Hrs": round(fn_med, 1),
            "Max FN Hrs": round(fn_max, 1),
            "Crew >=90h": ge90,
            "Efficiency Index": eff_index
        })

    comp_df = pd.DataFrame(lobby_rows)
    if not comp_df.empty:
        st.dataframe(
            comp_df.sort_values("Total Crew", ascending=False),
            use_container_width=True,
            hide_index=True
        )
        st.caption(
            "**Composite Efficiency Index (0–100):** Weighted index combining **50% Usable Pool Availability %** (`REST+SIGNON+CALLED+SGNOFF+BOOKED`), "
            "**30% Fortnight Duty Utilization** (benchmarked against 80h/fortnight), and **20% Home-Lobby Retention %**."
        )

        col_g1, col_g2 = st.columns(2)
        with col_g1:
            status_melt = comp_df.melt(
                id_vars=["Lobby", "Total Crew"],
                value_vars=["REST", "SIGNON", "CALLED", "BOOKED", "SGNOFF", "LEAVE", "SICK LEAVE", "NONRUN", "DRAFTED", "ABSEN"],
                var_name="Status",
                value_name="Crew Count"
            )
            status_melt = status_melt[status_melt["Crew Count"] > 0]
            fig_stack = px.bar(
                status_melt,
                x="Lobby",
                y="Crew Count",
                color="Status",
                title="Status Composition Across Lobbies",
                barmode="stack",
                color_discrete_map={
                    "REST": "#0F294A", "SIGNON": "#2563EB", "CALLED": "#0D9488",
                    "BOOKED": "#0284C7", "SGNOFF": "#6366F1", "LEAVE": "#D97706",
                    "SICK LEAVE": "#DC2626", "NONRUN": "#64748B", "DRAFTED": "#7C3AED", "ABSEN": "#991B1B"
                }
            )
            fig_stack.update_layout(height=410, margin=dict(t=45, b=20))
            st.plotly_chart(fig_stack, use_container_width=True)

        with col_g2:
            fig_box = px.box(
                df,
                x="LOBBY",
                y="FN_HOURS",
                color="LOBBY",
                points="all",
                title="Fortnight Duty Hours Dispersion by Lobby",
                labels={"LOBBY": "Lobby", "FN_HOURS": "Fortnight Hours"}
            )
            fig_box.add_hline(y=90, line_dash="dash", line_color="#DC2626", annotation_text="90h High-Load Line")
            fig_box.update_layout(height=410, showlegend=False, margin=dict(t=45, b=20))
            st.plotly_chart(fig_box, use_container_width=True)

# === TAB 2: WHAT-IF SCENARIO SIMULATOR ===
with tab_sim:
    st.subheader("Interactive Scenario Explorer: Leave, Rest, Non-Run, Sick Leave & Sign-On Recovery")
    st.markdown(
        "Adjust operational levers below to simulate how reducing leave/sickness, reclaiming `NONRUN`/`DRAFTED` crew, "
        "tightening rest/calling turnarounds, or redeploying outstation crew changes **daily usable footplate strength** and **train-pair capacity**."
    )

    sim_col1, sim_col2 = st.columns([1.05, 1.35])

    with sim_col1:
        st.markdown("#### 1. Configure Operational Levers")
        target_lobby = st.selectbox("Select Scope for Simulation", ["All Selected Lobbies"] + selected_lobbies)
        sim_base = df if target_lobby == "All Selected Lobbies" else df[df["LOBBY"] == target_lobby]

        base_total = len(sim_base)
        base_rest = (sim_base["STATUS"] == "REST").sum()
        base_signon = (sim_base["STATUS"] == "SIGNON").sum()
        base_called = (sim_base["STATUS"] == "CALLED").sum()
        base_booked = (sim_base["STATUS"] == "BOOKED").sum()
        base_sgnoff = (sim_base["STATUS"] == "SGNOFF").sum()
        base_leave = (sim_base["STATUS"] == "LEAVE").sum()
        base_sl = (sim_base["STATUS"] == "SICK LEAVE").sum()
        base_nonrun = (sim_base["STATUS"] == "NONRUN").sum()
        base_drafted = (sim_base["STATUS"] == "DRAFTED").sum()
        base_absen = (sim_base["STATUS"] == "ABSEN").sum()
        base_outst = (~sim_base["IS_HOME"]).sum()

        leave_cut_pct = st.slider("Planned LEAVE Reduction / Staggering (%)", 0, 60, 20, 5)
        sl_cut_pct = st.slider("SICK LEAVE & ABSEN Reduction (%)", 0, 80, 30, 5)
        nonrun_reclaim_pct = st.slider("NONRUN & DRAFTED Reclaimed to Running (%)", 0, 100, 50, 10)
        rest_turnaround_boost_pct = st.slider("REST-to-SIGNON Dispatch Acceleration (%)", 0, 30, 10, 5,
                                              help="Simulates faster call-ACK, outstation turnaround sync, and rest-window alignment.")
        avg_duty_per_trip = st.slider("Assumed Duty Hours per Goods Train Turn", 6.0, 12.0, 8.5, 0.5)

    with sim_col2:
        st.markdown("#### 2. Simulated Capacity & Efficiency Impact")
        rec_from_leave = base_leave * (leave_cut_pct / 100.0)
        rec_from_sl = (base_sl + base_absen) * (sl_cut_pct / 100.0)
        rec_from_nonrun = (base_nonrun + base_drafted) * (nonrun_reclaim_pct / 100.0)
        total_recovered_crew = rec_from_leave + rec_from_sl + rec_from_nonrun

        base_usable = base_rest + base_signon + base_called + base_booked + base_sgnoff
        sim_usable = min(float(base_total), base_usable + total_recovered_crew)

        base_active_dispatch = base_signon + base_called + base_booked
        # Accelerated rest dispatch shifts a share of resting pool into active train workings
        extra_dispatched = (base_rest + total_recovered_crew) * (rest_turnaround_boost_pct / 100.0)
        sim_active_dispatch = min(sim_usable, base_active_dispatch + extra_dispatched)

        base_avail_pct = (base_usable / base_total * 100) if base_total else 0.0
        sim_avail_pct = (sim_usable / base_total * 100) if base_total else 0.0

        # Fortnight hours capacity gain (assuming recovered crew average 70h/fortnight)
        extra_fn_hours = total_recovered_crew * 70.0 + extra_dispatched * avg_duty_per_trip
        extra_trips_fortnight = extra_fn_hours / avg_duty_per_trip

        m1, m2, m3 = st.columns(3)
        m1.metric("Usable Running Pool", f"{sim_usable:.1f} crew", f"+{sim_usable - base_usable:.1f} crew ({sim_avail_pct - base_avail_pct:+.1f}%)")
        m2.metric("Active Duty / Dispatched", f"{sim_active_dispatch:.1f} crew", f"+{sim_active_dispatch - base_active_dispatch:.1f} simultaneous turns")
        m3.metric("Additional Fortnight Capacity", f"+{extra_fn_hours:,.0f} hrs", f"+{extra_trips_fortnight:.1f} goods turns / fortnight")

        # Waterfall / Before-After comparison chart
        wf_df = pd.DataFrame({
            "Pool Metric": ["Usable Running Pool", "Active Duty (Signon/Called/Booked)", "Unavailable (Leave/SL/Nonrun/Drafted)"],
            "Baseline": [base_usable, base_active_dispatch, base_total - base_usable],
            "Simulated": [round(sim_usable, 1), round(sim_active_dispatch, 1), round(base_total - sim_usable, 1)]
        })
        wf_melt = wf_df.melt(id_vars="Pool Metric", var_name="Scenario", value_name="Crew")
        fig_sim = px.bar(
            wf_melt,
            x="Pool Metric",
            y="Crew",
            color="Scenario",
            barmode="group",
            text="Crew",
            title=f"Baseline vs. Simulated Crew Pool ({target_lobby})",
            color_discrete_map={"Baseline": "#64748B", "Simulated": "#0D9488"}
        )
        fig_sim.update_traces(textposition="outside")
        fig_sim.update_layout(height=360, margin=dict(t=45, b=20))
        st.plotly_chart(fig_sim, use_container_width=True)

        st.info(
            f"**Breakdown of Recovered Crew (+{total_recovered_crew:.1f} LPG):** "
            f"`+{rec_from_leave:.1f}` from staggered LEAVE | `+{rec_from_sl:.1f}` from SICK LEAVE/ABSEN control | "
            f"`+{rec_from_nonrun:.1f}` from NONRUN/DRAFTED closure."
        )

# === TAB 3: REST, CALLING & WORKLOAD DIAGNOSTICS ===
with tab_rest:
    st.subheader("Rest Pool Reserve, Calling Latency & Outstation Matrix")

    r_col1, r_col2 = st.columns(2)
    with r_col1:
        # Mean Fortnight Hours by Status & Lobby
        st_fn = df.groupby(["LOBBY", "STATUS"], as_index=False)["FN_HOURS"].mean()
        fig_st_fn = px.bar(
            st_fn,
            x="STATUS",
            y="FN_HOURS",
            color="LOBBY",
            barmode="group",
            title="Mean Fortnight Duty Hours by CMS Status & Lobby",
            labels={"FN_HOURS": "Mean Fortnight Hours", "STATUS": "CMS Status"}
        )
        fig_st_fn.update_layout(height=400, margin=dict(t=45, b=20))
        st.plotly_chart(fig_st_fn, use_container_width=True)

    with r_col2:
        # Outstation cross-tab heatmap
        sttn_ct = pd.crosstab(df["LOBBY"], df["AVAIL STTN"])
        fig_hm = px.imshow(
            sttn_ct,
            text_auto=True,
            aspect="auto",
            color_continuous_scale="Blues",
            title="Lobby-to-Available Station Footprint Matrix",
            labels=dict(x="Available Station (AVAIL STTN)", y="Home Lobby", color="Crew")
        )
        fig_hm.update_layout(height=400, margin=dict(t=45, b=20))
        st.plotly_chart(fig_hm, use_container_width=True)

    st.markdown("#### Call-to-Acknowledgement & Sign-On Latency Audit")
    ack_df = df[df["ACK_LAG_MIN"].notna() & (df["ACK_LAG_MIN"] >= 0)].copy()
    if not ack_df.empty:
        ack_summary = ack_df.groupby("LOBBY", as_index=False).agg(
            Tracked_Calls=("ACK_LAG_MIN", "count"),
            Mean_ACK_Min=("ACK_LAG_MIN", lambda s: round(s.mean(), 1)),
            Median_ACK_Min=("ACK_LAG_MIN", lambda s: round(s.median(), 1)),
            Max_ACK_Min=("ACK_LAG_MIN", lambda s: round(s.max(), 1)),
            Mean_Call_to_SignOn_Min=("CALL_TO_SIGNON_MIN", lambda s: round(s.dropna().mean(), 1) if len(s.dropna()) else np.nan)
        )
        st.dataframe(ack_summary, use_container_width=True, hide_index=True)

        slow_calls = ack_df[ack_df["ACK_LAG_MIN"] > 15].sort_values("ACK_LAG_MIN", ascending=False)
        if not slow_calls.empty:
            st.warning(f"**{len(slow_calls)} Crew Exceeded 15-Min Call Acknowledgement Benchmark:**")
            st.dataframe(
                slow_calls[["LOBBY", "CREW ID", "CREW NAME", "STATUS", "AVAIL STTN", "CALLED TIME", "ACK TIME", "SIGN ON TIME", "ACK_LAG_MIN", "TRAIN NO"]],
                use_container_width=True,
                hide_index=True
            )
    else:
        st.info("No records with paired CALLED TIME and ACK TIME in the current filter selection.")

# === TAB 4: CREW ROSTER & EXCEPTION AUDIT ===
with tab_drill:
    st.subheader("Crew-Level Drilldown & Exception Watchlist")

    ex_col1, ex_col2, ex_col3 = st.columns(3)
    with ex_col1:
        st.markdown("**High Fortnight Load (>= 90h)**")
        hi_fn = df[df["FN_HOURS"] >= 90].sort_values("FN_HOURS", ascending=False)
        st.dataframe(hi_fn[["LOBBY", "CREW ID", "CREW NAME", "STATUS", "AVAIL STTN", "FORTNIGHT Hrs"]], use_container_width=True, hide_index=True)

    with ex_col2:
        st.markdown("**NONRUN / DRAFTED / ABSEN Crew**")
        nr_df = df[df["STATUS"].isin(["NONRUN", "DRAFTED", "ABSEN"])].sort_values(["LOBBY", "STATUS"])
        st.dataframe(nr_df[["LOBBY", "CREW ID", "CREW NAME", "STATUS", "AVAIL STTN", "FORTNIGHT Hrs", "AVAIL TIME"]], use_container_width=True, hide_index=True)

    with ex_col3:
        st.markdown("**LEAVE & SICK LEAVE Roster**")
        lv_df = df[df["STATUS"].isin(["LEAVE", "SICK LEAVE"])].sort_values(["LOBBY", "STATUS"])
        st.dataframe(lv_df[["LOBBY", "CREW ID", "CREW NAME", "STATUS", "FORTNIGHT Hrs", "AVAIL TIME"]], use_container_width=True, hide_index=True)

    st.markdown("#### Full Filtered Crew Accountal Table")
    display_cols = [
        "LOBBY", "CREW ID", "CREW NAME", "SKILLS", "STATUS", "FORTNIGHT Hrs",
        "AVAIL STTN", "AVAIL TIME", "CALLED TIME", "ACK TIME", "SIGN ON TIME",
        "LAST SIGNOFF TIME", "TRAIN NO", "FROM STTN", "TO STTN"
    ]
    st.dataframe(df[display_cols], use_container_width=True, hide_index=True)
    csv_export = df[display_cols].to_csv(index=False).encode("utf-8")
    st.download_button("⬇️ Download Filtered Accountal CSV", data=csv_export, file_name="pune_div_crew_accountal_filtered.csv", mime="text/csv")
