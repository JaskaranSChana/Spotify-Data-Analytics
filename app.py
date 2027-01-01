"""Soundprint: an independent, interactive Spotify-history explorer."""
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from analytics import (artist_summary, compare_windows, daily_trend, discovery_series, enrich,
                       filter_history, hourly_heatmap, import_history, make_demo,
                       metrics, track_summary)

st.set_page_config(page_title="Soundprint | Music Analytics", layout="wide", initial_sidebar_state="auto")
ACCENT, MUTED, LIGHT_GRAY = "#36C98F", "#A3A3A3", "#D6D6D6"
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def chart(fig, key, height=345):
    """Consistent visual system for every analytic chart."""
    fig.update_layout(template="plotly_dark", paper_bgcolor="rgba(0,0,0,0)",
                      plot_bgcolor="rgba(0,0,0,0)", font=dict(color="#F5F5F5", size=14),
                      margin=dict(l=12, r=14, t=16, b=32), height=height,
                      legend=dict(orientation="h", y=1.10, x=0), hoverlabel=dict(bgcolor="#202020"))
    fig.update_xaxes(gridcolor="#343434", zeroline=False, automargin=True)
    fig.update_yaxes(gridcolor="#343434", zeroline=False, automargin=True)
    st.plotly_chart(fig, width="stretch", key=key, theme=None,
                    config={"displaylogo": False, "displayModeBar": False})


def kpis(items):
    for col, (label, value) in zip(st.columns(len(items)), items):
        with col:
            with st.container(border=True):
                st.metric(label, value)


def rank_chart(table, label, key, color=ACCENT, metric="minutes", n=10):
    top = table.nlargest(n, metric).copy()
    metric_label = "Listening minutes" if metric == "minutes" else "Listening events"
    # Explicit category order avoids ambiguity when rows have tied values.
    top["display"] = top[label].astype(str)
    # Add a suffix only when different track identifiers produce the same label.
    duplicate = top.display.duplicated(keep=False)
    if duplicate.any():
        top.loc[duplicate, "display"] += " [" + (top.loc[duplicate].groupby("display").cumcount() + 1).astype(str) + "]"
    fig = px.bar(top, x=metric, y="display", orientation="h",
                 color_discrete_sequence=[color], labels={metric: metric_label, "display": ""})
    fig.update_yaxes(categoryorder="array", categoryarray=top.display.tolist(), autorange="reversed", showgrid=False)
    fig.update_traces(hovertemplate="%{y}<br>%{x:,.1f}<extra></extra>")
    chart(fig, key, height=max(290, 38 * len(top) + 84))


def pct(value):
    return "N/A" if value is None else f"{value:.1f}%"


def safe_csv(table):
    # Protect spreadsheet users from formulas embedded in untrusted metadata.
    sanitized = table.copy()
    for col in sanitized.select_dtypes(include=["object", "string"]):
        sanitized[col] = sanitized[col].map(
            lambda x: "'" + x if isinstance(x, str) and x.lstrip().startswith(("=", "+", "-", "@")) else x
        )
    return sanitized.to_csv(index=False).encode("utf-8")


# The landing page uses Streamlit's native widgets: no new dependencies, no JS.
# CSS is limited to spacing, readable labels and the navigation highlight.
st.markdown("""
<style>
[data-testid="stMainBlockContainer"] {
    max-width: 1120px;
    padding-top: 32px;
    padding-bottom: 48px;
}
[data-testid="stSidebar"] [role="radiogroup"] { gap: 8px; }
.st-key-navigation [role="radiogroup"] label {
    min-height: 44px;
    width: 100%;
    padding: 8px;
    border-radius: 8px;
    box-sizing: border-box;
}
.st-key-navigation [role="radiogroup"] label:has(input:checked) {
    background: #303030;
}
.st-key-navigation [role="radiogroup"] label:focus-within {
    outline: 2px solid #36C98F;
    outline-offset: 2px;
}
.stButton button, .stDownloadButton button { min-height: 44px; border-radius: 8px; }
.st-key-welcome_panel [data-testid="stVerticalBlock"] { gap: 16px; }
[data-testid="stMarkdownContainer"] { overflow-wrap: anywhere; }
@media (max-width: 640px) {
    [data-testid="stMainBlockContainer"] { padding: 24px 16px 32px; }
}
</style>
""", unsafe_allow_html=True)

PAGES = ["Overview", "Listening activity", "Artists & tracks", "Discover", "Data & account"]
st.session_state.setdefault("source_mode", "welcome")
st.session_state.setdefault("data_revision", 0)


def choose_source(mode, go_overview=True):
    """Start a different data source and discard the previous session's import."""
    st.session_state["source_mode"] = mode
    st.session_state["data_revision"] += 1
    st.session_state.pop("imported_history", None)
    st.session_state.pop("import_audit", None)
    if go_overview:
        st.session_state["navigation"] = "Overview"


# Navigation remains visible before and after loading a history.
st.sidebar.title("Soundprint")
st.sidebar.caption("Music listening analytics")
st.sidebar.divider()
section = st.sidebar.radio("Dashboard", PAGES, key="navigation", label_visibility="collapsed")
source = st.session_state["source_mode"]
revision = st.session_state["data_revision"]
loaded = source == "demo" or (source == "import" and "imported_history" in st.session_state)
st.sidebar.divider()
if source == "demo":
    st.sidebar.caption("Data source: fictional demo")
elif loaded:
    st.sidebar.caption("Data source: imported history")
else:
    st.sidebar.caption("No listening history loaded")
st.sidebar.caption("Independent project · Not affiliated with Spotify")


def welcome_actions(key_prefix):
    """Exactly one prominent action, plus a quieter import alternative."""
    left, right = st.columns(2)
    left.button("Explore demo", type="primary", width="stretch", key=key_prefix + "_demo",
                on_click=choose_source, args=("demo",))
    right.button("Import listening history", width="stretch", key=key_prefix + "_import",
                 on_click=choose_source, args=("import",))


def render_import():
    """Load an explicitly selected export; keep normalized records in session memory only."""
    st.subheader("Import listening history")
    st.write("Choose the JSON streaming-history files from your Spotify data download.")
    st.warning("On the hosted app, use anonymized or fictional files only. Spotify exports may contain personal information. Run Soundprint locally for private history.")
    consent = st.checkbox("I understand that files are processed by the running app", key=f"consent_{revision}")
    uploads = st.file_uploader("Streaming-history JSON files", type=["json"], accept_multiple_files=True,
                               disabled=not consent, key=f"uploads_{revision}")
    left, right = st.columns(2)
    analyze = left.button("Analyze history", type="primary", width="stretch", disabled=not consent or not uploads,
                          key=f"analyze_{revision}")
    right.button("Back to overview", width="stretch", key="cancel_import", on_click=choose_source,
                 args=("welcome",))
    st.caption("Supported: standard and extended streaming-history JSON. Up to 20 files and 80 MB total.")
    if analyze:
        if len(uploads) > 20 or sum(f.size for f in uploads) > 80 * 1024 * 1024:
            st.error("Choose 20 or fewer JSON files with a combined size under 80 MB.")
            return
        with st.spinner("Reading listening history…"):
            frame, audit = import_history([(f.name, f.getvalue()) for f in uploads])
        for warning in audit.warnings:
            st.warning(warning)
        if frame.empty:
            st.error("No valid listening records found. Choose streaming-history files, not other account-data JSON files.")
            return
        st.session_state["imported_history"] = frame
        st.session_state["import_audit"] = audit
        st.session_state["data_revision"] += 1
        st.rerun()


st.title(section)
if not loaded:
    if section == "Overview" and source == "welcome":
        st.write("Explore your listening history and understand your music taste.")
        with st.container(border=True, key="welcome_panel"):
            st.subheader("Explore your listening habits")
            st.write("Try Soundprint with fictional demo data or import your own listening history.")
            welcome_actions("welcome")
        st.subheader("What you can explore")
        cols = st.columns(3)
        for col, heading, body in zip(cols,
            ["Listening patterns", "Favorite artists & tracks", "Music discovery"],
            ["See when and how often you listen.", "Explore your most-listened-to music.", "Understand discovery, repeat listening and playback habits."]):
            with col:
                st.markdown(f"**{heading}**")
                st.write(body)
        st.caption("No personal listening history imported.")
    elif source == "import" and section in ("Overview", "Data & account"):
        render_import()
    else:
        st.info("Load a listening history to explore this page.")
        welcome_actions("empty_page")
    st.stop()

if source == "demo":
    base, audit = make_demo(), None
    mode = "Fictional demo"
else:
    base, audit = st.session_state["imported_history"], st.session_state["import_audit"]
    mode = "Imported history"

# Management stays accessible on the account page even if filters return no data.
if section == "Data & account":
    st.write("Manage the listening history used across Soundprint.")
    st.caption(f"Current source: {mode}")
    a, b = st.columns(2)
    a.button("Import listening history", type="primary", width="stretch", key="account_import",
             on_click=choose_source, args=("import", False))
    b.button("Clear data and return to overview", width="stretch", key="clear_data",
             on_click=choose_source, args=("welcome",))
    with st.expander("About Spotify account connections"):
        st.write("Automatic Spotify connections and personalized recommendations are not available yet. The complete extended listening history must be imported from an export.")

# Global filters are intentionally grouped beneath navigation so the sidebar stays calm.
with st.sidebar.expander("Filters", expanded=False):
    zone = st.selectbox("Listening time zone", ["America/Los_Angeles", "UTC", "America/New_York",
                       "Europe/London", "Asia/Kolkata", "Asia/Tokyo", "Australia/Sydney"])
    include_private = st.checkbox("Include known private-session events", value=False,
                                           help="Unknown flags are retained; standard exports may not include this field.")
    if not include_private:
        eligible = base.loc[~base.private.fillna(False)].copy()
    else:
        eligible = base.copy()
    if not eligible.empty:
        gap = st.select_slider("Session gap (minutes)", options=[15, 30, 45, 60, 90], value=30,
                                       help="Starts a new estimated session when the gap from the previous recorded event exceeds this value.")
        full = enrich(eligible, zone, gap)
        lo, hi = full.day.min().date(), full.day.max().date()
        period = st.date_input("Date range", value=(lo, hi), min_value=lo, max_value=hi,
                                       key=f"dates_{revision}_{zone}_{lo}_{hi}")
        names = sorted(full.artist.unique())
        selected = st.multiselect("Artists (optional)", names, key=f"artists_{revision}_{include_private}")
        min_seconds = st.select_slider("Minimum listening duration", options=[0, 15, 30, 60, 120], value=0,
                                             format_func=lambda x: "All positive durations" if x == 0 else f"{x} seconds")

if eligible.empty:
    st.warning("All available events are excluded by your private-session setting. Open Filters to include them.")
    st.stop()
if not isinstance(period, (tuple, list)) or len(period) != 2:
    st.info("Choose both a start and end date in Filters to continue.")
    st.stop()
start, end = period
df = filter_history(full, start, end, selected, min_seconds)
st.caption(f"{mode} · {start:%b %d, %Y} – {end:%b %d, %Y} · {zone.replace('_', ' ')}")
if section == "Overview" and source == "demo":
    st.info("You're viewing fictional listening data. Use Import listening history to explore a compatible export.")
    st.button("Import listening history", on_click=choose_source, args=("import",), key="overview_import")
if df.empty:
    st.warning("No events match your filters. Widen the date range, reduce the minimum duration, or clear the artist filter.")
    st.stop()

summary = metrics(df)
artists = artist_summary(df)
tracks = track_summary(df)
daily = daily_trend(df, start, end)

if section == "Overview":
    st.header("Listening overview")
    kpis([("Listening hours", f"{summary['hours']:,.1f}"), ("Listening events", f"{summary['events']:,}"),
          ("Unique artists", f"{summary['artists']:,}"), ("Unique tracks", f"{summary['tracks']:,}")])
    kpis([("Active days", f"{summary['active_days']:,}"), ("Longest active streak", f"{summary['streak']} days"),
          ("Events on repeat tracks", f"{summary['repeat_share']:.1f}%")])
    with st.container(border=True):
        st.subheader("Listening over time")
        aggregation = st.radio("Time scale", ["Daily", "Monthly"], horizontal=True, key="trend_scale")
        if aggregation == "Daily":
            fig = go.Figure()
            fig.add_trace(go.Scatter(x=daily.date, y=daily.minutes, name="Daily minutes", mode="lines",
                                     line=dict(color=MUTED, width=1), opacity=.60))
            fig.add_trace(go.Scatter(x=daily.date, y=daily.rolling_7d, name="7-day average", mode="lines",
                                     line=dict(color=ACCENT, width=3)))
            fig.update_yaxes(title="Minutes")
        else:
            monthly = daily.groupby(pd.Grouper(key="date", freq="MS")).minutes.sum().reset_index()
            fig = px.bar(monthly, x="date", y="minutes", color_discrete_sequence=[ACCENT], labels={"date": "Month", "minutes": "Minutes"})
        chart(fig, "overview_time", height=365)
    with st.container(border=True):
        st.subheader("Compare recent periods")
        days = st.select_slider("Days per period", options=[7, 14, 30, 60], value=30)
        if (pd.Timestamp(end) - pd.Timestamp(start)).days + 1 >= 2 * days:
            compared = compare_windows(df, end, days)
            prior, recent = compared.iloc[0], compared.iloc[1]
            c1, c2, c3 = st.columns(3)
            for c, label, key in [(c1, "Recent listening hours", "minutes"), (c2, "Recent listening events", "events"), (c3, "Recent unique artists", "artists")]:
                current, previous = recent[key], prior[key]
                value = f"{current / 60:,.1f}" if key == "minutes" else f"{current:,.0f}"
                delta = f"{(current - previous)/previous:+.1%} vs previous" if previous else None
                c.metric(label, value, delta=delta, delta_color="off")
            st.caption(f"Previous: {prior.start:%b %d}–{prior.end:%b %d, %Y}; recent: {recent.start:%b %d}–{recent.end:%b %d, %Y}. Equal calendar windows using the same filters. If the previous value is zero, percentage change is not shown.")
        else:
            st.info("Choose a wider date range to compare two equal periods.")
    a, b = st.columns(2)
    with a:
        with st.container(border=True):
            st.subheader("Top artists")
            rank_chart(artists, "artist", "overview_artists", n=8)
    with b:
        with st.container(border=True):
            st.subheader("Top tracks")
            rank_chart(tracks, "label", "overview_tracks", color=MUTED, n=8)
    with st.container(border=True):
        st.subheader("What stands out")
        top = artists.iloc[0]
        busiest = daily.loc[daily.minutes.idxmax()]
        st.write(f"Top artist: {top.artist} — {top.minutes/60:.1f} listening hours ({top.share_pct:.1f}% of selected listening time).")
        st.write(f"Peak listening day: {busiest.date:%B %d, %Y} — {busiest.minutes:.0f} minutes.")
        st.write(f"The five most-listened-to artists account for {summary['top5_share']:.1f}% of listening time.")
        st.caption("Listening events count recorded plays with positive duration, after your filters. They are not Spotify's official stream-count metric.")
    with st.expander("View listening records"):
        records = df[["artist", "track", "local_time", "minutes"]].copy()
        records = records.rename(columns={"artist": "Artist", "track": "Track", "local_time": "Event end", "minutes": "Minutes"})
        st.dataframe(records, hide_index=True, width="stretch")

elif section == "Listening activity":
    kpis([("Sessions represented", f"{summary['sessions']:,}"), ("Median selected minutes / session", f"{summary['median_session_minutes']:.1f}"),
          ("Active days", f"{summary['active_days']:,}")])
    with st.container(border=True):
        st.subheader("When you listen")
        heat = hourly_heatmap(df)
        fig = go.Figure(go.Heatmap(z=heat.to_numpy(), x=[f"{i:02d}:00" for i in range(24)], y=DAYS,
                                  colorscale=[[0,"#202020"],[.30,"#174333"],[.65,"#247B5A"],[1,"#36C98F"]],
                                  colorbar=dict(title="Minutes"), hovertemplate="%{y}, %{x}<br>%{z:.1f} min<extra></extra>"))
        fig.update_yaxes(autorange="reversed")
        fig.update_xaxes(nticks=12, title="Local event-end hour")
        chart(fig, "heatmap", height=325)
        st.caption("Minutes are attributed to the local hour when each event ends. Longer events may span multiple hours.")
    a, b = st.columns(2)
    with a:
        with st.container(border=True):
            st.subheader("Listening by weekday")
            week = df.groupby("weekday").minutes.sum().reindex(range(7), fill_value=0).reset_index()
            week["day"] = DAYS
            chart(px.bar(week, x="day", y="minutes", labels={"day":"", "minutes":"Total minutes"},
                         color_discrete_sequence=[MUTED]), "weekday")
    with b:
        with st.container(border=True):
            st.subheader("Session duration distribution")
            sessions = df.groupby("session").minutes.sum().rename("minutes").reset_index()
            chart(px.histogram(sessions, x="minutes", nbins=25, labels={"minutes":"Selected minutes per session"},
                               color_discrete_sequence=[ACCENT]), "sessions")
    st.caption(f"Sessions are estimates from the full eligible history using a {gap}-minute idle-gap rule. Date, artist, and duration filters can show only part of a session; no exact session start is claimed.")

elif section == "Artists & tracks":
    rank = st.radio("Rank by", ["Listening minutes", "Listening events"], horizontal=True)
    metric = "minutes" if rank == "Listening minutes" else "events"
    top_n = st.slider("Number of results", min_value=5, max_value=25, value=10, step=5)
    a, b = st.columns(2)
    with a:
        with st.container(border=True):
            st.subheader("Artist ranking")
            rank_chart(artists, "artist", "explore_artists", metric=metric, n=top_n)
    with b:
        with st.container(border=True):
            st.subheader("Track ranking")
            rank_chart(tracks, "label", "explore_tracks", color=MUTED, metric=metric, n=top_n)
    with st.container(border=True):
        st.subheader("Explore one artist")
        chosen = st.selectbox("Artist", artists.artist.tolist())
        chosen_df = df[df.artist == chosen]
        a, b = st.columns(2)
        with a:
            artist_daily = daily_trend(chosen_df, start, end)
            trend = artist_daily.groupby(pd.Grouper(key="date", freq="MS")).minutes.sum().reset_index()
            chart(px.line(trend, x="date", y="minutes", markers=True, color_discrete_sequence=[ACCENT],
                          labels={"date":"Month", "minutes":"Minutes"}), "artist_trend")
        with b:
            rank_chart(track_summary(chosen_df), "label", "artist_tracks", color=LIGHT_GRAY, n=7)
    st.subheader("Artist summary table")
    display = artists.rename(columns={"artist":"Artist", "minutes":"Minutes", "events":"Events", "tracks":"Unique tracks", "share_pct":"Time share (%)"}).round(2)
    st.dataframe(display, hide_index=True, width="stretch")
    st.download_button("Download artist summary CSV", safe_csv(display), "soundprint_artists.csv", "text/csv")

elif section == "Discover":
    st.caption("Explore listening discovery and behavior. Personalized recommendations are planned, not available yet.")
    new = discovery_series(full, df, start, end)
    kpis([("First-observed artists in period", f"{new.new_artists.sum():,}"),
          ("Events on repeat tracks", f"{summary['repeat_share']:.1f}%"),
          ("Top-five artist time share", f"{summary['top5_share']:.1f}%"),
          ("Effective artist count", f"{summary['effective_artists']:.1f}")])
    with st.container(border=True):
        st.subheader("Artist discovery over time")
        fig = px.bar(new, x="month", y="new_artists", color_discrete_sequence=[ACCENT],
                     labels={"month":"Month", "new_artists":"First-observed artists"})
        chart(fig, "discovery")
        st.caption("Discovery means an artist's earliest observed event in the eligible imported history, not your true first-ever listen. Repeat share is the fraction of filtered events belonging to tracks that occur more than once in the selected period. Effective artist count is exp(Shannon entropy of artist listening-time shares): 1 means all time goes to one artist; larger values indicate more balanced listening.")
    st.subheader("Playback behavior")
    known_skip = int(df.skipped.notna().sum())
    known_shuffle = int(df.shuffle.notna().sum())
    kpis([("Skip rate (known flags)", pct(summary["skip_rate"])), ("Shuffle rate (known flags)", pct(summary["shuffle_rate"]))])
    st.caption(f"Skip flag coverage: {known_skip:,}/{len(df):,} events. Shuffle flag coverage: {known_shuffle:,}/{len(df):,} events. Unknown flags are excluded from rate denominators.")
    a, b = st.columns(2)
    with a:
        with st.container(border=True):
            st.subheader("Playback platform")
            platforms = df.loc[df.platform.ne("")].groupby("platform").minutes.sum().rename("minutes").reset_index()
            if platforms.empty:
                st.info("Platform details aren't available in this history format.")
            else:
                rank_chart(platforms, "platform", "platforms", n=8, color=MUTED)
    with b:
        with st.container(border=True):
            st.subheader("Why events ended")
            reasons = df.loc[df.end_reason.ne("")].groupby("end_reason").size().rename("events").reset_index()
            if reasons.empty:
                st.info("End-reason details aren't available in this history format.")
            else:
                rank_chart(reasons, "end_reason", "end_reasons", n=8, metric="events", color=LIGHT_GRAY)
    st.caption("Skip, shuffle, device and end reason depend on extended-history fields. No mood, genre, global popularity, or official Wrapped score is inferred.")

else:
    st.header("Data quality & export")
    if audit:
        kpis([("Supported files", f"{audit.supported_files}/{audit.files}"), ("Source rows", f"{audit.input_rows:,}"),
              ("Excluded / invalid", f"{audit.excluded_rows:,}"), ("Duplicate rows", f"{audit.duplicates:,}")])
        st.write(f"Accepted history: {audit.accepted_rows:,} normalized events before privacy and other filters.")
        if audit.warnings:
            for warning in audit.warnings:
                st.warning(warning)
    else:
        st.success(f"Synthetic dataset: {len(base):,} generated music events. No personal data is included.")
    private_count = int(base.private.fillna(False).sum())
    st.write(f"Known private-session events in source: {private_count:,}. Current selection: {len(df):,} events.")
    coverage = pd.DataFrame({"Optional field": ["Skip flag", "Shuffle flag", "Private flag", "Platform", "Album", "End reason"],
                             "Available events": [df.skipped.notna().sum(), df.shuffle.notna().sum(), df.private.notna().sum(),
                                                  df.platform.ne("").sum(), df.album.ne("").sum(), df.end_reason.ne("").sum()]})
    coverage["Coverage (%)"] = (coverage["Available events"] / len(df) * 100).round(1)
    st.dataframe(coverage, hide_index=True, width="stretch")
    st.subheader("Download aggregate results")
    st.caption("Exports include the selected artists/tracks or daily totals; review the contents before sharing.")
    c1, c2, c3 = st.columns(3)
    c1.download_button("Artist CSV", safe_csv(artists.round(2)), "soundprint_artists.csv", "text/csv")
    c2.download_button("Track CSV", safe_csv(tracks.drop(columns=["track_key", "label"]).round(2)), "soundprint_tracks.csv", "text/csv")
    c3.download_button("Daily totals CSV", safe_csv(daily.round(2)), "soundprint_daily.csv", "text/csv")
    with st.expander("Data definitions and limitations", expanded=True):
        st.markdown("""
- **Source:** standard or extended streaming-history JSON; music events only when music-specific fields identify them. Basic exports may not distinguish other media.
- **Time:** milliseconds played divided by 60,000. Event timestamps represent playback ends; local dates and hours use your chosen time zone.
- **Listening event:** a positive-duration record of at most 24 hours with a valid timestamp, artist and track; not an official Spotify stream.
- **Unique tracks:** track URI when available; otherwise normalized artist and title. Mixing historical export formats can produce imperfect identity matching.
- **Duplicates:** same timestamp, artist, track and played duration; removed as probable duplicate export records.
- **Privacy:** sensitive unused fields are not retained in normalized results. This does not prevent raw files from reaching the server during upload. Use local execution for personal data.
""")
    st.markdown("[Spotify data export reference](https://support.spotify.com/us/article/understanding-your-data/) · [Streamlit upload behavior](https://docs.streamlit.io/knowledge-base/using-streamlit/where-file-uploader-store-when-deleted)")
