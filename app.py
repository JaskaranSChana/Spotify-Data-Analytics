"""Soundprint: an independent, interactive Spotify-history explorer."""
from hashlib import sha256
from html import escape
from pathlib import Path

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

import recommendations as rec
import listenbrainz_history as lb

from analytics import (MAX_ARCHIVE_MEMBERS, MAX_HISTORY_BYTES, MAX_HISTORY_FILES, MAX_HISTORY_ROWS,
                       MAX_UPLOADS, MAX_UPLOAD_BYTES, activity_patterns, artist_summary,
                       compare_windows, daily_trend, discovery_series, enrich,
                       end_reason_label, filter_history, first_observed_artists, hourly_heatmap,
                       import_history, listening_profile, make_demo, metrics, rediscover_artists, track_summary,
                       taste_evolution, taste_change)

st.set_page_config(page_title="Soundprint | Music Analytics", layout="wide", initial_sidebar_state="auto")
ACCENT, MUTED, LIGHT_GRAY = "#36C98F", "#A3A3A3", "#D6D6D6"
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def chart(fig, key, height=345):
    """Consistent visual system for every analytic chart."""
    fig.update_layout(template="plotly_dark", paper_bgcolor="rgba(0,0,0,0)",
                      plot_bgcolor="rgba(0,0,0,0)", font=dict(color="#F5F5F5", size=12),
                      margin=dict(l=12, r=14, t=16, b=32), height=height,
                      legend=dict(orientation="h", y=1.10, x=0, font=dict(size=12)),
                      hoverlabel=dict(bgcolor="#202020", font=dict(size=13)))
    fig.update_xaxes(gridcolor="#343434", zeroline=False, automargin=True,
                     tickfont=dict(size=12), title_font=dict(size=13))
    fig.update_yaxes(gridcolor="#343434", zeroline=False, automargin=True,
                     tickfont=dict(size=12), title_font=dict(size=13))
    st.plotly_chart(fig, width="stretch", key=key, theme=None,
                    config={"displaylogo": False, "displayModeBar": False})


def kpis(items):
    for col, (label, value) in zip(st.columns(len(items)), items):
        with col:
            with st.container(border=True):
                st.metric(label, value)


def rank_chart(table, label, key, color=ACCENT, metric="minutes", n=10, compact_labels=False, height=None):
    top = table.nlargest(n, metric).copy()
    metric_label = "Listening minutes" if metric == "minutes" else "Listening events"
    # Explicit category order avoids ambiguity when rows have tied values.
    top["display"] = top[label].astype(str)
    if compact_labels:
        top["display"] = top["display"].map(lambda name: name if len(name) <= 38 else name[:35] + "…")
    # Add a suffix only when different track identifiers produce the same label.
    duplicate = top.display.duplicated(keep=False)
    if duplicate.any():
        top.loc[duplicate, "display"] += " [" + (top.loc[duplicate].groupby("display").cumcount() + 1).astype(str) + "]"
    fig = px.bar(top, x=metric, y="display", orientation="h",
                 color_discrete_sequence=[color], labels={metric: metric_label, "display": ""})
    fig.update_yaxes(categoryorder="array", categoryarray=top.display.tolist(), autorange="reversed", showgrid=False)
    fig.update_traces(customdata=top[label].astype(str).tolist(),
                      hovertemplate="%{customdata}<br>%{x:,.1f}<extra></extra>")
    chart(fig, key, height=height if height is not None else max(290, 38 * len(top) + 84))


def ranking_list(table, metric, n, *, tracks=False, label, show_artist=True, count_unit="event"):
    """Accessible ranked rows with full names and a bar relative to the leader."""
    top = table.nlargest(n, metric).copy()
    if top.empty:
        st.info("No results for the selected filters.")
        return
    maximum = float(top[metric].max())
    if tracks:
        # Distinct track identifiers can share both title and artist.
        duplicate = top.duplicated(["track", "artist"], keep=False)
        occurrence = top.groupby(["track", "artist"]).cumcount() + 1
        top["display_name"] = top["track"]
        top.loc[duplicate, "display_name"] += " [" + occurrence[duplicate].astype(str) + "]"
    else:
        top["display_name"] = top["artist"]

    rows = []
    for rank, (_, row) in enumerate(top.iterrows(), start=1):
        value = float(row[metric])
        if metric == "minutes":
            quantity = "<0.1 min" if 0 < value < 0.05 else f"{value:,.1f} min"
        else:
            quantity = f"{int(value):,} " + (count_unit if value == 1 else count_unit + "s")
        width = min(100.0, max(0.0, 100 * value / maximum)) if maximum > 0 else 0.0
        name = escape(str(row["display_name"]))
        detail = f'<span class="rank-artist">{escape(str(row["artist"]))}</span>' if tracks and show_artist else ""
        rows.append(
            '<li class="rank-row">'
            f'<span class="rank-number" aria-hidden="true">{rank}</span>'
            f'<div class="rank-name"><span>{name}</span>{detail}'
            '<div class="rank-meter" aria-hidden="true">'
            f'<span style="width:{width:.4f}%"></span></div></div>'
            f'<span class="rank-value">{escape(quantity)}</span></li>'
        )
    # Imported artist/track names are untrusted text, never raw HTML.
    # The only inline style value is a bounded numeric percentage.
    st.html(f'<ol class="soundprint-ranking" role="list" aria-label="{escape(label, quote=True)}">{"".join(rows)}</ol>')


def discovery_list(items, label):
    """Readable, unranked list with escaped imported metadata."""
    rows = []
    for name, detail, value in items:
        rows.append(
            '<li class="discovery-row"><div class="discovery-name">'
            f'<span>{escape(str(name))}</span>'
            f'<span class="discovery-detail">{escape(str(detail))}</span></div>'
            f'<span class="discovery-value">{escape(str(value))}</span></li>'
        )
    st.html(f'<ul class="soundprint-discovery-list" role="list" aria-label="{escape(label, quote=True)}">'
            f'{"".join(rows)}</ul>')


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


# Visual presentation only. Native Streamlit widgets retain their Python
# state, keyboard interaction and accessibility semantics.
st.markdown("""
<style>
[data-testid="stMainBlockContainer"] {
    max-width: 1280px;
    /* Leave space below Streamlit's fixed toolbar, including the flex header. */
    padding-top: 72px;
    padding-bottom: 48px;
    padding-inline: 32px;
}
[data-testid="stSidebarUserContent"] h2 {
    font-size: 24px;
    padding-top: 0;
    padding-bottom: 8px;
}
[data-testid="stSidebarUserContent"] hr { margin-block: 8px; }
.st-key-navigation [data-testid="stRadioGroup"] {
    gap: 8px;
    align-items: stretch;
}
.st-key-navigation [data-testid="stRadioGroup"] > * {
    width: 100%;
    min-width: 0;
}
.st-key-navigation [data-testid="stRadioOption"] {
    display: flex;
    align-items: center;
    min-height: 44px;
    width: 100%;
    padding: 8px 16px;
    border-radius: 8px;
    box-sizing: border-box;
    color: #D6D6D6;
    cursor: pointer;
}
.st-key-navigation [data-testid="stRadioOption"] [data-testid="stMarkdownContainer"] p {
    font-size: 16px;
    line-height: 1.25;
    overflow-wrap: anywhere;
    color: inherit;
}
.st-key-navigation [data-testid="stRadioOption"] [data-testid="stMarkdownContainer"] {
    color: inherit;
}
/* Hide only the decorative indicator next to the markdown label.
    The underlying radio input stays in the DOM and accessible. */
.st-key-navigation [data-testid="stRadioOption"] > div:has(> [data-testid="stMarkdownContainer"]) > div:first-child:not([data-testid="stMarkdownContainer"]) {
    display: none;
}
.st-key-navigation [data-testid="stRadioOption"]:hover {
    background: #292929;
}
.st-key-navigation [data-testid="stRadioOption"]:has(input:checked),
.st-key-navigation [data-testid="stRadioOption"][data-selected],
.st-key-navigation [data-testid="stRadioGroup"] > [data-selected] [data-testid="stRadioOption"],
.st-key-navigation [data-testid="stRadioGroup"] > *:has(input:checked) [data-testid="stRadioOption"] {
    background: #303030;
    color: #36C98F;
    box-shadow: inset 3px 0 #36C98F;
}
.st-key-navigation [data-testid="stRadioOption"]:has(input:focus-visible),
.st-key-navigation [data-testid="stRadioOption"][data-focus-visible],
.st-key-navigation [data-testid="stRadioGroup"] > *:has(input:focus-visible) [data-testid="stRadioOption"] {
    outline: 2px solid #36C98F;
    outline-offset: 2px;
}
.stButton button, .stDownloadButton button, .st-key-trend_scale button {
    min-height: 44px;
    border-radius: 8px;
}
.stButton button[data-testid="stBaseButton-primary"]:not(:disabled) {
    background: #36C98F;
    border-color: #36C98F;
    color: #121212;
}
.stButton button[data-testid="stBaseButton-primary"]:not(:disabled):hover {
    background: #2AB77F;
    border-color: #2AB77F;
    color: #121212;
}
.stButton button:focus-visible, .stDownloadButton button:focus-visible,
.st-key-trend_scale button:focus-visible {
    outline: 2px solid #F5F5F5;
    outline-offset: 2px;
}
.st-key-page_header h1 {
    font-size: 36px;
    line-height: 1.15;
    padding: 0;
}
.st-key-page_header [data-testid="stButton"] { max-width: 100%; }
:is(.st-key-overview_stats, .st-key-activity_stats) { container-type: inline-size; }
:is(.st-key-overview_stats, .st-key-activity_stats) [data-testid="stHorizontalBlock"] {
    display: grid;
    gap: 16px;
}
.st-key-overview_stats [data-testid="stHorizontalBlock"] {
    grid-template-columns: repeat(4, minmax(0, 1fr));
}
.st-key-activity_stats [data-testid="stHorizontalBlock"] {
    grid-template-columns: repeat(3, minmax(0, 1fr));
}
:is(.st-key-overview_stats, .st-key-activity_stats) [data-testid="stColumn"] {
    width: 100% !important;
    min-width: 0 !important;
    max-width: none !important;
}
:is(.st-key-overview_stats, .st-key-activity_stats) [data-testid="stMetric"] {
    min-width: 0;
    padding: 16px;
    background: #202020;
    border-radius: 8px;
}
:is(.st-key-overview_stats, .st-key-activity_stats) [data-testid="stMetricLabel"] p,
.st-key-overview_insights [data-testid="stMetricLabel"] p,
.st-key-activity_patterns [data-testid="stMetricLabel"] p {
    white-space: normal;
    overflow-wrap: anywhere;
    font-size: 16px;
}
:is(.st-key-overview_stats, .st-key-activity_stats) [data-testid="stMetricValue"],
.st-key-overview_insights [data-testid="stMetricValue"],
.st-key-activity_patterns [data-testid="stMetricValue"] {
    font-size: 32px;
    white-space: normal;
    overflow-wrap: anywhere;
}
/* Keep long activity values and labels legible rather than clipped inside
   Streamlit's default truncating metric markdown. */
.st-key-activity_stats :is([data-testid="stMetricLabel"], [data-testid="stMetricValue"]) :is([data-testid="stMarkdownContainer"], p),
.st-key-activity_patterns :is([data-testid="stMetricLabel"], [data-testid="stMetricValue"]) :is([data-testid="stMarkdownContainer"], p) {
    white-space: normal;
    overflow: visible;
    text-overflow: clip;
    overflow-wrap: anywhere;
}
.st-key-overview_trend,
.st-key-overview_insights,
.st-key-overview_artists_panel,
.st-key-overview_tracks_panel,
.st-key-overview_comparison,
.st-key-activity_heatmap,
.st-key-activity_patterns,
.st-key-activity_weekday,
.st-key-activity_sessions,
.st-key-artists_rank_panel,
.st-key-tracks_rank_panel,
.st-key-artist_explorer,
.st-key-artist_summary_panel,
.st-key-made_for_you_panel,
.st-key-recommendation_panel,
.st-key-discover_profile,
.st-key-discover_journey,
.st-key-discover_evolution,
.st-key-discover_recent,
.st-key-discover_favorites,
.st-key-discover_playback,
.st-key-account_listenbrainz,
.st-key-account_source,
.st-key-account_coverage,
.st-key-account_exports,
.st-key-account_privacy,
.st-key-import_upload,
.st-key-import_preview_panel,
.st-key-welcome_panel {
    background: #202020;
    border-radius: 8px;
    padding: 24px;
    box-sizing: border-box;
    min-width: 0;
}
.st-key-overview_trend h3,
.st-key-overview_insights h3,
.st-key-overview_artists_panel h3,
.st-key-overview_tracks_panel h3,
.st-key-overview_comparison h3,
.st-key-activity_heatmap h3,
.st-key-activity_patterns h3,
.st-key-activity_weekday h3,
.st-key-activity_sessions h3,
.st-key-artists_rank_panel h3,
.st-key-tracks_rank_panel h3,
.st-key-artist_explorer h3,
.st-key-artist_summary_panel h3,
.st-key-made_for_you_panel h3,
.st-key-recommendation_panel h3,
.st-key-discover_profile h3,
.st-key-discover_journey h3,
.st-key-discover_evolution h3,
.st-key-discover_recent h3,
.st-key-discover_favorites h3,
.st-key-discover_playback h3,
.st-key-account_listenbrainz h3,
.st-key-account_source h3,
.st-key-account_coverage h3,
.st-key-account_exports h3,
.st-key-account_privacy h3,
.st-key-import_upload h3,
.st-key-import_preview_panel h3,
.st-key-welcome_panel h3 {
    padding-block: 0 8px;
    font-size: 24px;
}
.st-key-overview_insights [data-testid="stHorizontalBlock"] {
    align-items: stretch;
    margin-bottom: 8px;
}

/* Artists & tracks: compact controls, ordered rankings and full text labels. */
.st-key-artist_rank_metric button { min-height: 44px; }
:is(.st-key-artist_rank_limit, .st-key-artist_explorer_choice) [data-baseweb="select"] > div {
    min-height: 44px;
}
.st-key-artist_rankings, .st-key-artist_detail_stats, .st-key-artist_detail_charts {
    container-type: inline-size;
}
:is(.st-key-artist_rankings, .st-key-artist_detail_stats, .st-key-artist_detail_charts) [data-testid="stHorizontalBlock"] {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 16px;
}
.st-key-artist_detail_stats [data-testid="stHorizontalBlock"] {
    grid-template-columns: repeat(3, minmax(0, 1fr));
}
:is(.st-key-artist_rankings, .st-key-artist_detail_stats, .st-key-artist_detail_charts) [data-testid="stColumn"] {
    width: 100% !important;
    min-width: 0 !important;
    max-width: none !important;
}
.st-key-artist_detail_stats [data-testid="stMetricLabel"] p {
    font-size: 16px;
}
.st-key-artist_detail_stats [data-testid="stMetricValue"] {
    font-size: 32px;
}
.st-key-artist_detail_stats :is([data-testid="stMetricLabel"], [data-testid="stMetricValue"]) :is([data-testid="stMarkdownContainer"], p) {
    white-space: normal;
    overflow: visible;
    text-overflow: clip;
    overflow-wrap: anywhere;
}
[data-testid="stHtml"] ol.soundprint-ranking {
    list-style: none;
    padding: 0;
    margin: 0;
}
.soundprint-ranking .rank-row {
    display: grid;
    grid-template-columns: 2ch minmax(0, 1fr) auto;
    align-items: start;
    column-gap: 16px;
    padding-block: 8px;
    border-bottom: 1px solid #343434;
    font-size: 16px;
    line-height: 1.4;
}
.soundprint-ranking .rank-row:last-child { border-bottom: none; }
.soundprint-ranking .rank-name {
    display: flex;
    flex-direction: column;
    gap: 0;
    min-width: 0;
    overflow-wrap: anywhere;
    font-weight: 500;
    color: #F5F5F5;
}
.soundprint-ranking .rank-number, .soundprint-ranking .rank-artist {
    color: #B3B3B3;
    font-weight: 400;
}
.soundprint-ranking .rank-artist { font-size: 14px; }
.soundprint-ranking .rank-value {
    text-align: end;
    color: #F5F5F5;
    font-variant-numeric: tabular-nums;
    white-space: nowrap;
}
.soundprint-ranking .rank-meter {
    margin-top: 8px;
    background: #383838;
    border-radius: 8px;
    height: 4px;
    overflow: hidden;
}
.soundprint-ranking .rank-meter span {
    display: block;
    height: 100%;
    background: #36C98F;
    border-radius: inherit;
}
@container (max-width: 720px) {
    :is(.st-key-artist_rankings, .st-key-artist_detail_charts) [data-testid="stHorizontalBlock"] {
        grid-template-columns: minmax(0, 1fr);
    }
}
@container (max-width: 480px) {
    .st-key-artist_detail_stats [data-testid="stHorizontalBlock"] {
        grid-template-columns: minmax(0, 1fr);
    }
    .soundprint-ranking .rank-row { column-gap: 8px; }
    .soundprint-ranking .rank-value { white-space: normal; overflow-wrap: anywhere; max-width: 13ch; }
}


/* Discover: artist recommendations and listening-history insights. */
:is(.st-key-made_for_you_panel, .st-key-recommendation_panel) {
    max-width: 100%;
    container-type: inline-size;
}
:is(.st-key-made_for_you_panel, .st-key-recommendation_panel) :is(button, input, [data-baseweb="select"] > div) {
    min-height: 44px;
}
:is(.st-key-made_for_you_panel, .st-key-recommendation_panel) [data-baseweb="select"] {
    min-width: 0;
}
.st-key-rec_preference button { min-height: 44px; }
:is(.st-key-made_for_you_panel, .st-key-recommendation_panel) [data-testid="stMarkdownContainer"] {
    overflow-wrap: anywhere;
}
/* The search and results use two columns on wide screens and stack on phones. */
.st-key-rec_search_row [data-testid="stHorizontalBlock"] {
    display: grid;
    grid-template-columns: minmax(0, 1fr) minmax(144px, 184px);
    align-items: end;
    gap: 8px;
}
:is(.st-key-made_result_grid, .st-key-rec_result_grid) [data-testid="stHorizontalBlock"] {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 32px;
}
:is(.st-key-rec_search_row, .st-key-rec_result_grid, .st-key-made_result_grid) [data-testid="stColumn"] {
    max-width: none;
    min-width: 0;
    width: 100% !important;
}
[data-testid="stHtml"] .recommendation-list {
    list-style: none;
    padding: 0;
    margin: 0;
}
.recommendation-list li {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 4px 12px;
    min-height: 56px;
    padding: 8px 0;
    border-bottom: 1px solid #383838;
}
.recommendation-list li:last-child { border-bottom: 0; }
.recommendation-list .recommendation-name {
    display: flex;
    flex-direction: column;
    flex: 1 1 140px;
    min-width: 0;
    font-size: 16px;
    overflow-wrap: anywhere;
}
.recommendation-list .recommendation-credit {
    color: #B3B3B3;
    font-size: 14px;
}
.recommendation-list .recommendation-actions {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 4px 12px;
}
.recommendation-list a {
    display: inline-flex;
    align-items: center;
    min-height: 44px;
    color: #F5F5F5;
    font-size: 14px;
    text-decoration: none;
}
.recommendation-list a.recommendation-details { color: #B3B3B3; }
.recommendation-list a:hover { color: #36C98F; text-decoration: underline; }
.recommendation-list a:focus-visible { outline: 2px solid #36C98F; outline-offset: 2px; }
@container (max-width: 780px) {
    :is(.st-key-made_result_grid, .st-key-rec_result_grid) [data-testid="stHorizontalBlock"] {
        grid-template-columns: minmax(0, 1fr);
        gap: 16px;
    }
}
@container (max-width: 480px) {
    .st-key-rec_search_row [data-testid="stHorizontalBlock"] {
        grid-template-columns: minmax(0, 1fr);
    }
}

.st-key-discover_profile h3 {
    color: #36C98F;
    font-size: 32px;
}
.st-key-discover_profile_stats {
    border-top: 1px solid #383838;
    padding-top: 16px;
}
:is(.st-key-discover_profile_stats, .st-key-discover_artist_lists,
    .st-key-discover_playback_stats, .st-key-discover_playback_charts) {
    container-type: inline-size;
}
:is(.st-key-discover_profile_stats, .st-key-discover_artist_lists,
    .st-key-discover_playback_stats, .st-key-discover_playback_charts) [data-testid="stHorizontalBlock"] {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 16px;
}
.st-key-discover_profile_stats [data-testid="stHorizontalBlock"] {
    grid-template-columns: repeat(3, minmax(0, 1fr));
}
:is(.st-key-discover_profile_stats, .st-key-discover_artist_lists,
    .st-key-discover_playback_stats, .st-key-discover_playback_charts) [data-testid="stColumn"] {
    width: 100% !important;
    min-width: 0 !important;
    max-width: none !important;
}
:is(.st-key-discover_profile_stats, .st-key-discover_playback_stats) [data-testid="stMetricLabel"] p {
    font-size: 16px;
    white-space: normal;
    overflow-wrap: anywhere;
}
:is(.st-key-discover_profile_stats, .st-key-discover_playback_stats) [data-testid="stMetricValue"] {
    font-size: 32px;
}
:is(.st-key-discover_profile_stats, .st-key-discover_playback_stats)
:is([data-testid="stMetricLabel"], [data-testid="stMetricValue"])
:is([data-testid="stMarkdownContainer"], p) {
    white-space: normal;
    overflow: visible;
    text-overflow: clip;
    overflow-wrap: anywhere;
}
[data-testid="stHtml"] ul.soundprint-discovery-list {
    list-style: none;
    margin: 0;
    padding: 0;
}
.soundprint-discovery-list .discovery-row {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    align-items: start;
    gap: 16px;
    padding-block: 8px;
    border-bottom: 1px solid #343434;
    font-size: 16px;
    line-height: 1.4;
}
.soundprint-discovery-list .discovery-row:last-child { border-bottom: none; }
.soundprint-discovery-list .discovery-name {
    display: flex;
    flex-direction: column;
    gap: 8px;
    font-weight: 500;
    min-width: 0;
    overflow-wrap: anywhere;
}
.soundprint-discovery-list .discovery-detail {
    font-size: 14px;
    color: #B3B3B3;
    font-weight: 400;
}
.soundprint-discovery-list .discovery-value {
    text-align: end;
    font-variant-numeric: tabular-nums;
    overflow-wrap: anywhere;
    max-width: 14ch;
}
@container (max-width: 720px) {
    :is(.st-key-discover_artist_lists, .st-key-discover_playback_charts) [data-testid="stHorizontalBlock"] {
        grid-template-columns: minmax(0, 1fr);
    }
}
@container (max-width: 480px) {
    :is(.st-key-discover_profile_stats, .st-key-discover_playback_stats) [data-testid="stHorizontalBlock"] {
        grid-template-columns: minmax(0, 1fr);
    }
    .soundprint-discovery-list .discovery-row { gap: 8px; }
}


/* Account settings: compact field coverage, native downloads, safe wrapping. */
:is(.st-key-account_coverage, .st-key-account_audit, .st-key-account_exports,
    .st-key-account_privacy, .st-key-account_source, .st-key-import_preview_panel) {
    container-type: inline-size;
}
[data-testid="stHtml"] ul.soundprint-coverage {
    list-style: none;
    margin: 0;
    padding: 0;
}
.soundprint-coverage .coverage-row {
    display: grid;
    grid-template-columns: minmax(0, 2fr) minmax(0, 1fr) minmax(0, 14ch) 7ch;
    grid-template-areas: "name meter count percent";
    align-items: center;
    column-gap: 16px;
    padding-block: 8px;
    border-bottom: 1px solid #343434;
    font-size: 16px;
    line-height: 1.4;
}
.soundprint-coverage .coverage-row:last-child { border-bottom: none; }
.soundprint-coverage .coverage-name {
    grid-area: name;
    min-width: 0;
    overflow-wrap: anywhere;
}
.soundprint-coverage .coverage-meter {
    grid-area: meter;
    background: #383838;
    border-radius: 8px;
    height: 6px;
    overflow: hidden;
}
.soundprint-coverage .coverage-meter span {
    display: block;
    height: 100%;
    background: #36C98F;
    border-radius: inherit;
}
.soundprint-coverage .coverage-count {
    grid-area: count;
    font-size: 14px;
    color: #B3B3B3;
    text-align: right;
    overflow-wrap: anywhere;
}
.soundprint-coverage .coverage-percent {
    grid-area: percent;
    font-variant-numeric: tabular-nums;
    text-align: right;
}
.st-key-account_audit [data-testid="stHorizontalBlock"] {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 16px;
}
.st-key-account_exports [data-testid="stHorizontalBlock"] {
    display: grid;
    grid-template-columns: minmax(0, 2fr) minmax(0, 1fr);
    align-items: center;
    gap: 16px;
}
:is(.st-key-account_audit, .st-key-account_exports) [data-testid="stColumn"] {
    width: 100% !important;
    min-width: 0 !important;
    max-width: none !important;
}
.st-key-account_audit [data-testid="stMetricLabel"] p {
    font-size: 16px;
    white-space: normal;
    overflow-wrap: anywhere;
}
.st-key-account_audit [data-testid="stMetricValue"] {
    font-size: 28px;
}
.st-key-account_audit :is([data-testid="stMetricLabel"], [data-testid="stMetricValue"])
:is([data-testid="stMarkdownContainer"], p) {
    white-space: normal;
    overflow: visible;
    text-overflow: clip;
    overflow-wrap: anywhere;
}
:is(.st-key-account_artist_export, .st-key-account_track_export) {
    border-bottom: 1px solid #343434;
    padding-bottom: 16px;
}
@container (max-width: 650px) {
    .st-key-account_audit [data-testid="stHorizontalBlock"] {
        grid-template-columns: repeat(2, minmax(0, 1fr));
    }
}
@container (max-width: 520px) {
    .soundprint-coverage .coverage-row {
        grid-template-columns: minmax(0, 1fr) auto;
        grid-template-areas: "name percent" "meter meter" "count count";
        gap: 8px;
    }
    .soundprint-coverage .coverage-count { text-align: left; }
    .st-key-account_exports [data-testid="stHorizontalBlock"] {
        grid-template-columns: minmax(0, 1fr);
        gap: 8px;
    }
}
@container (max-width: 340px) {
    .st-key-account_audit [data-testid="stHorizontalBlock"] {
        grid-template-columns: minmax(0, 1fr);
    }
}

/* Import review: compact metrics that stack on narrow screens. */
.st-key-import_preview_stats [data-testid="stHorizontalBlock"] {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 16px;
}
.st-key-import_preview_stats [data-testid="stColumn"] {
    width: 100% !important;
    min-width: 0 !important;
    max-width: none !important;
}
.st-key-import_preview_stats [data-testid="stMetricLabel"] p {
    white-space: normal;
    overflow-wrap: anywhere;
}
@container (max-width: 520px) {
    .st-key-import_preview_stats [data-testid="stHorizontalBlock"] {
        grid-template-columns: minmax(0, 1fr);
    }
}
[data-testid="stMarkdownContainer"] { overflow-wrap: anywhere; }
@container (max-width: 720px) {
    .st-key-overview_stats [data-testid="stHorizontalBlock"] {
        grid-template-columns: repeat(2, minmax(0, 1fr));
    }
}
@container (max-width: 560px) {
    .st-key-activity_stats [data-testid="stHorizontalBlock"] {
        grid-template-columns: minmax(0, 1fr);
    }
}
@container (max-width: 320px) {
    .st-key-overview_stats [data-testid="stHorizontalBlock"] {
        grid-template-columns: minmax(0, 1fr);
    }
}
@media (min-width: 901px) {
    [data-testid="stSidebar"][data-collapsed="false"] {
        width: 248px !important;
        min-width: 248px !important;
        max-width: 248px !important;
    }
    [data-testid="stSidebarResizeHandle"] { display: none; }
}
@media (max-width: 640px) {
    [data-testid="stMainBlockContainer"] { padding: 64px 16px 32px; }
    .st-key-page_header h1 { font-size: 32px; }
    :is(.st-key-overview_stats, .st-key-activity_stats) [data-testid="stMetric"] { padding: 8px; }
    :is(.st-key-overview_stats, .st-key-activity_stats) [data-testid="stMetricValue"] { font-size: 24px; }
    .st-key-overview_trend, .st-key-overview_insights,
    .st-key-overview_artists_panel, .st-key-overview_tracks_panel,
    .st-key-overview_comparison, .st-key-welcome_panel,
    .st-key-activity_heatmap, .st-key-activity_patterns,
    .st-key-activity_weekday, .st-key-activity_sessions,
    .st-key-artists_rank_panel, .st-key-tracks_rank_panel,
    .st-key-artist_explorer, .st-key-artist_summary_panel,
    .st-key-made_for_you_panel, .st-key-recommendation_panel,
    .st-key-discover_profile, .st-key-discover_journey, .st-key-discover_evolution,
    .st-key-discover_recent, .st-key-discover_favorites, .st-key-discover_playback,
    .st-key-account_listenbrainz, .st-key-account_source, .st-key-account_coverage,
    .st-key-account_exports, .st-key-account_privacy,
    .st-key-import_upload, .st-key-import_preview_panel { padding: 16px; }
    .st-key-activity_patterns [data-testid="stMetricValue"],
    .st-key-artist_detail_stats [data-testid="stMetricValue"],
    .st-key-discover_profile_stats [data-testid="stMetricValue"],
    .st-key-discover_playback_stats [data-testid="stMetricValue"] { font-size: 24px; }
    .st-key-discover_profile h3 { font-size: 24px; }
    .st-key-account_audit [data-testid="stMetricValue"] { font-size: 24px; }
}
/* Overview data-source controls and count-based public-profile view. */
.st-key-overview_source_choice [data-testid="stRadioGroup"] {
    gap: 8px;
    flex-wrap: wrap;
}
.st-key-overview_source_choice [data-testid="stRadioOption"] {
    border: 1px solid #454545;
    border-radius: 8px;
    min-height: 44px;
    padding: 8px 16px;
}
.st-key-overview_source_choice [data-testid="stRadioOption"]:has(input:checked),
.st-key-overview_source_choice [data-selected] [data-testid="stRadioOption"] {
    border-color: #36C98F;
    background: #25332D;
}
.st-key-overview_source_choice [data-testid="stRadioOption"]:has(input:focus-visible) {
    outline: 2px solid #F5F5F5;
    outline-offset: 2px;
}
.st-key-lb_overview_notice { overflow-wrap: anywhere; }
.st-key-lb_overview_notice [data-testid="stText"] { white-space: pre-wrap; overflow-wrap: anywhere; }
@media (max-width: 480px) {
    .st-key-overview_source_choice [data-testid="stRadioGroup"] { flex-direction: column; }
}
.st-key-taste_period_days [data-baseweb="select"] > div { min-height: 44px; }
.st-key-discover_artist_lists_taste { container-type: inline-size; }
.st-key-discover_artist_lists_taste [data-testid="stHorizontalBlock"] {
    display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px;
}
.st-key-discover_artist_lists_taste [data-testid="stColumn"] {
    min-width: 0; width: 100% !important;
}
@container (max-width: 560px) {
    .st-key-discover_artist_lists_taste [data-testid="stHorizontalBlock"] {
        grid-template-columns: minmax(0, 1fr);
    }
}
/* Public-profile snapshot: keep long profile and track labels within the panel. */
.st-key-account_listenbrainz [data-testid="stText"],
.st-key-account_listenbrainz [data-testid="stMarkdownContainer"] { overflow-wrap: anywhere; }
.st-key-account_listenbrainz :is(button, input) { min-height: 44px; }
.st-key-account_listenbrainz .discovery-value { white-space: normal; text-align: right; max-width: 18ch; }
@media (max-width: 640px) {
    .st-key-lb_metrics [data-testid="stHorizontalBlock"] {
        display: grid;
        grid-template-columns: minmax(0, 1fr);
        gap: 8px;
    }
    .st-key-lb_metrics [data-testid="stColumn"] { width: 100% !important; min-width: 0; }
}
</style>
""", unsafe_allow_html=True)

PAGES = ["Overview", "Listening activity", "Artists & tracks", "Discover", "Data & account"]
PAGE_ICONS = {
    "Overview": "dashboard",
    "Listening activity": "monitoring",
    "Artists & tracks": "music_note",
    "Discover": "explore",
    "Data & account": "settings",
}
st.session_state.setdefault("source_mode", "welcome")
st.session_state.setdefault("data_revision", 0)
st.session_state.setdefault("overview_lb", False)


def clear_personalized_state():
    for key in list(st.session_state):
        if key.startswith("made_"):
            st.session_state.pop(key, None)


def choose_source(mode, go_overview=True, *, retain_import=False):
    """Explicit source activation; only confirmed replacement/clear discards saved data."""
    st.session_state["source_mode"] = mode
    st.session_state["overview_lb"] = False
    st.session_state["data_revision"] += 1
    if not retain_import:
        st.session_state.pop("imported_history", None)
        st.session_state.pop("import_audit", None)
    st.session_state.pop("import_preview", None)
    st.session_state.pop("account_pending_action", None)
    clear_personalized_state()
    if go_overview:
        st.session_state["navigation"] = "Overview"


def activate_saved_import():
    """Resume an existing normalized import instead of asking for the file again."""
    choose_source("import", retain_import=True)


def change_overview_source():
    choice = st.session_state["overview_source_choice"]
    if choice == "ListenBrainz":
        st.session_state["overview_lb"] = True
        st.session_state.pop("import_preview", None)
    elif choice == "Demo":
        if st.session_state["source_mode"] != "demo":
            choose_source("demo", retain_import=True)
        else:
            st.session_state["overview_lb"] = False
    elif choice == "Imported history":
        if st.session_state["source_mode"] != "import":
            activate_saved_import()
        else:
            st.session_state["overview_lb"] = False


def open_listenbrainz_account():
    st.session_state["navigation"] = "Data & account"


# Navigation remains visible before and after loading a history.
st.sidebar.header("Soundprint", anchor=False, icon=":material/graphic_eq:")
section = st.sidebar.radio(
    "Dashboard", PAGES, key="navigation", label_visibility="collapsed", width="stretch",
    format_func=lambda page: f":material/{PAGE_ICONS[page]}: {page}",
)
if section != "Data & account":
    st.session_state.pop("account_pending_action", None)
if section not in ("Overview", "Data & account"):
    st.session_state.pop("import_preview", None)
source = st.session_state["source_mode"]
revision = st.session_state["data_revision"]
loaded = source == "demo" or (source == "import" and "imported_history" in st.session_state)
st.sidebar.divider()
if section == "Overview" and st.session_state["overview_lb"]:
    st.sidebar.caption("ListenBrainz · recent public records")
elif source == "demo":
    st.sidebar.caption("Fictional demo data")
elif loaded:
    st.sidebar.caption("Imported history")
else:
    st.sidebar.caption("No history loaded")
if section != "Overview" and st.session_state["overview_lb"]:
    st.sidebar.caption("ListenBrainz analytics are currently on Overview only.")
st.sidebar.caption("Independent project · Not affiliated with Spotify")


def welcome_actions(key_prefix, primary=True):
    """Exactly one prominent action, plus a quieter import alternative."""
    left, right = st.columns(2)
    left.button("Explore demo", type="primary" if primary else "secondary", width="stretch", key=key_prefix + "_demo",
                on_click=choose_source, args=("demo",))
    right.button("Import listening history", width="stretch", key=key_prefix + "_import",
                 on_click=activate_saved_import)


def import_source_summary(audit):
    """Compact audit detail without exposing the user's filenames."""
    def count(n, singular, plural):
        return f"{n:,} {singular if n == 1 else plural}"

    return " · ".join([
        count(audit.uploads, "upload", "uploads"),
        count(audit.archives, "ZIP archive", "ZIP archives"),
        f"{audit.supported_files:,} of {audit.files:,} history files supported",
        count(audit.ignored_members, "unrelated ZIP entry ignored", "unrelated ZIP entries ignored"),
    ])


def clear_import_preview():
    """Invalidate a pending review when consent or the selected uploads change."""
    st.session_state.pop("import_preview", None)


def render_import():
    """Preview normalized data before explicitly activating a listening history."""
    with st.container(key="import_upload", width=900):
        st.subheader("Import listening history")
        st.write("Upload a listening history ZIP or JSON files.")
        with st.expander("How do I get my listening history?"):
            st.markdown(
                "1. Open your Spotify [account privacy page](https://www.spotify.com/account/privacy/).\n"
                "2. Request Extended Streaming History and follow Spotify's download instructions.\n"
                "3. For private data, run Soundprint locally and select the downloaded ZIP "
                "or the individual music history JSON files inside it."
            )
        st.caption("No history file? Try the importer with a fictional sample.")
        st.download_button("Download sample JSON",
                           data=(Path(__file__).resolve().parent / "examples" / "demo_history.json").read_bytes(),
                           file_name="soundprint_sample_history.json", mime="application/json",
                           type="secondary", icon=":material/download:", on_click="ignore",
                           key=f"sample_history_{revision}")
        st.warning("Hosted app: use fictional or anonymized files only. Uploads send the full file "
                   "(including all ZIP contents) to the server. Run Soundprint locally for private history.")
        consent = st.checkbox("I understand that files are processed by the running app",
                              key=f"consent_{revision}", on_change=clear_import_preview)
        uploads = st.file_uploader("Listening history (ZIP or JSON)", type=["zip", "json"],
                                   accept_multiple_files=True, disabled=not consent,
                                   key=f"uploads_{revision}", on_change=clear_import_preview)
        if not consent or not uploads:
            clear_import_preview()
        pending = st.session_state.get("import_preview")
        valid_preview = pending is not None and not pending[0].empty and not pending[1].errors
        with st.expander("File requirements and limits"):
            st.markdown(
                f"- Up to {MAX_UPLOADS} files per import; {MAX_UPLOAD_BYTES // (1024 * 1024)} MiB combined upload size.\n"
                f"- ZIP or JSON, with at most {MAX_HISTORY_BYTES // (1024 * 1024)} MiB of expanded history.\n"
                f"- Up to {MAX_HISTORY_FILES:,} history JSON files, {MAX_ARCHIVE_MEMBERS:,} entries per ZIP, "
                f"and {MAX_HISTORY_ROWS:,} source rows.\n"
                "- ZIP files must use stored or deflated compression for history entries."
            )
        left, right = st.columns(2)
        analyze = left.button("Preview history", type="secondary" if valid_preview else "primary",
                              icon=":material/visibility:", width="stretch",
                              disabled=not consent or not uploads, key=f"analyze_{revision}")
        right.button("Back to overview", width="stretch", key="cancel_import", on_click=choose_source,
                     args=("welcome",))
        if analyze:
            clear_import_preview()
            if len(uploads) > MAX_UPLOADS or sum(f.size for f in uploads) > MAX_UPLOAD_BYTES:
                st.error("Choose 20 or fewer uploads with a combined size of at most 80 MiB.")
                return
            with st.spinner("Checking listening history…"):
                frame, audit = import_history([(f.name, f.getvalue()) for f in uploads])
            # Only normalized records and the audit are retained for this review.
            st.session_state["import_preview"] = (frame, audit)
            st.rerun()

    if pending is None:
        return
    frame, audit = pending
    with st.container(key="import_preview_panel", width=900):
        st.subheader("Review your import")
        for error in audit.errors:
            st.error(error)
        if audit.errors:
            st.caption("Nothing was loaded. Select a smaller batch and preview again.")
            return
        st.caption(import_source_summary(audit))
        for warning in audit.warnings:
            st.warning(warning)
        if frame.empty:
            st.error("No valid listening records found. Choose music streaming-history JSON files or a compatible ZIP.")
            return

        with st.container(key="import_preview_stats"):
            for col, (label, value) in zip(st.columns(3), [
                ("Accepted events", audit.accepted_rows),
                ("Excluded / invalid rows", audit.excluded_rows),
                ("Duplicate rows", audit.duplicates),
            ]):
                col.metric(label, f"{value:,}")
        st.caption(f"History: {frame.timestamp.min():%b %d, %Y} – {frame.timestamp.max():%b %d, %Y} (UTC) "
                   f"· {audit.input_rows:,} rows from supported files before cleaning.")
        private_count = int(frame.private.fillna(False).sum())
        st.caption(f"Known private-session events: {private_count:,} (hidden by default). "
                   "Unknown privacy flags cannot identify private sessions.")
        with st.expander("Optional information in accepted history"):
            coverage_list(frame)
            st.caption("Missing fields are left unknown. Some charts may be unavailable.")
        if audit.warnings:
            st.info("Some files could not be used. Review the warnings before opening the dashboard.")
        if st.button("Open dashboard", type="primary", icon=":material/arrow_forward:",
                     width="stretch", key=f"confirm_import_{revision}"):
            st.session_state["imported_history"] = frame
            st.session_state["import_audit"] = audit
            st.session_state["data_revision"] += 1
            clear_personalized_state()
            clear_import_preview()
            st.rerun()


def set_account_confirmation(action):
    st.session_state["account_pending_action"] = action


def cancel_account_confirmation():
    st.session_state.pop("account_pending_action", None)


def coverage_list(df):
    """Optional-field coverage over selected records, never zero-denominator percentages."""
    fields = [
        ("Skip information", df.skipped.notna().sum()),
        ("Shuffle information", df.shuffle.notna().sum()),
        ("Private-session information", df.private.notna().sum()),
        ("Playback platform", df.platform.ne("").sum()),
        ("Album information", df.album.ne("").sum()),
        ("Playback end reason", df.end_reason.ne("").sum()),
    ]
    total = len(df)
    rows = []
    for label, count in fields:
        count = int(count)
        value = 100 * count / total
        percent = f"{value:.0f}%" if value.is_integer() else f"{value:.1f}%"
        rows.append(
            '<li class="coverage-row">'
            f'<span class="coverage-name">{escape(label)}</span>'
            '<span class="coverage-meter" aria-hidden="true">'
            f'<span style="width:{value:.4f}%"></span></span>'
            f'<span class="coverage-count">{count:,} / {total:,} events</span>'
            f'<span class="coverage-percent">{percent}</span></li>'
        )
    st.html('<ul class="soundprint-coverage" role="list" aria-label="Optional field coverage">'
            f'{"".join(rows)}</ul>')



def disconnect_listenbrainz():
    """Remove only the linked public profile and its snapshot from this session."""
    for key in ("lb_snapshot", "lb_username", "lb_consent", "lb_error"):
        st.session_state.pop(key, None)


def reset_listenbrainz_error():
    st.session_state.pop("lb_error", None)


def clear_all_listening_history():
    disconnect_listenbrainz()
    choose_source("welcome")


def load_listenbrainz_snapshot(username):
    """Explicit user action only; preserve the last good snapshot on failure."""
    try:
        snapshot = lb.fetch_recent(username)
    except rec.RecommendationError as exc:
        st.session_state["lb_error"] = str(exc)
        return
    st.session_state["lb_snapshot"] = snapshot
    st.session_state.pop("lb_error", None)


def render_listenbrainz():
    """Manage the public recent history used by the count-based Overview."""
    with st.container(key="account_listenbrainz"):
        st.subheader("ListenBrainz")
        snapshot = st.session_state.get("lb_snapshot")
        if snapshot is None:
            st.write("Load recent music listens from your public ListenBrainz profile.")
            st.caption("No password or API token is needed. This does not sign in to Spotify or verify account ownership. "
                       "Only load a profile you are comfortable viewing on this server.")
            st.markdown("[Create a ListenBrainz account or view your profile](https://listenbrainz.org/)")
            username = st.text_input("ListenBrainz username", key="lb_username",
                                     max_chars=lb.MAX_USERNAME_LENGTH, placeholder="Your public username",
                                     on_change=reset_listenbrainz_error)
            consent = st.checkbox("I understand my public username is sent to ListenBrainz and recent records "
                                  "are loaded into this Soundprint session.", key="lb_consent")
            if st.button("Load recent listens", key="lb_connect", type="primary",
                         icon=":material/sync:", width="stretch", disabled=not username.strip() or not consent):
                with st.spinner("Loading recent listens…"):
                    load_listenbrainz_snapshot(username)
                if "lb_snapshot" in st.session_state:
                    st.rerun()
            if st.session_state.get("lb_error"):
                st.error(st.session_state["lb_error"])
                st.caption("Check the public profile name and try again.")
            return

        st.markdown("**Public profile linked**")
        st.text(snapshot.username)
        st.caption(f"Last refreshed {snapshot.refreshed_at:%b %d, %Y · %H:%M UTC}. "
                   f"Up to {lb.MAX_RECENT_LISTENS} recent records; refresh replaces this snapshot. "
                   "No automatic background sync.")
        left, right = st.columns(2)
        if left.button("Refresh recent listens", key="lb_refresh", type="primary",
                       icon=":material/refresh:", width="stretch"):
            with st.spinner("Refreshing recent listens…"):
                load_listenbrainz_snapshot(snapshot.username)
            st.rerun()
        right.button("Disconnect profile", key="lb_disconnect", icon=":material/link_off:",
                     width="stretch", on_click=disconnect_listenbrainz)
        if st.session_state.get("lb_error"):
            st.warning("Refresh failed. Showing your last successful snapshot. " + st.session_state["lb_error"])
        st.caption("View this snapshot in Overview by selecting ListenBrainz. Imported-history filters do not apply. "
                   "Actual played minutes, skip flags and private-session status are not inferred.")
        if not snapshot.listens:
            st.info("This profile has no recent listens yet. Record some listens in ListenBrainz, then refresh.")
            return
        with st.container(key="lb_metrics"):
            for col, (label, value) in zip(st.columns(3), [
                ("Recent listens", len(snapshot.listens)),
                ("Distinct artist names", snapshot.unique_artists),
                ("Distinct track–artist pairs", snapshot.unique_tracks),
            ]):
                col.metric(label, f"{value:,}")
        if snapshot.excluded:
            st.caption(f"{snapshot.excluded:,} of {snapshot.received:,} returned records lacked usable details and were excluded.")
        st.caption(f"Snapshot: {snapshot.listens[-1].utc_time} – {snapshot.listens[0].utc_time}")
        st.markdown("**Most-listened-to artists in this snapshot**")
        discovery_list([(name, "", f"{count:,} " + ("listen" if count == 1 else "listens"))
                        for name, count in snapshot.top_artists()], "ListenBrainz top artists")
        st.markdown("**Latest listens**")
        discovery_list([(item.track, item.artist, item.utc_time) for item in snapshot.listens[:10]],
                       "ListenBrainz latest listens")
        st.caption("Disconnect removes these loaded records and profile details from this session, "
                   "not from ListenBrainz. No token or full listening-history file is stored by this connection.")

def render_account(base=None, audit=None, mode="No history loaded", selected_df=None,
                   start=None, end=None, zone=None, selection_message=None):
    """Keep source management accessible even when selected data is unavailable."""
    has_source = base is not None
    has_selection = selected_df is not None and not selected_df.empty
    pending = st.session_state.get("account_pending_action")

    with st.container(key="account_source"):
        st.subheader("Listening history")
        if has_source:
            st.markdown(f"**{mode}** · Active")
            st.caption(f"{len(base):,} normalized listening events before filters." +
                       (" No personal data is included." if mode == "Fictional demo" else ""))
        else:
            st.write("No listening history loaded.")
        if "imported_history" in st.session_state:
            if mode != "Imported history":
                st.caption("An imported history is retained in this session.")
                st.button("View imported history", key="account_resume_import", width="stretch",
                          on_click=activate_saved_import)
            st.button("Import listening history", type="primary", icon=":material/upload:",
                      width="stretch", key="account_import", on_click=set_account_confirmation,
                      args=("replace",))
            if pending == "replace":
                st.warning("Starting a new import clears the current imported history from this session. "
                           "Your original files and previous downloads will not be deleted.")
                left, right = st.columns(2)
                left.button("Continue to import", key="confirm_replace_data", width="stretch",
                            on_click=choose_source, args=("import", False))
                right.button("Cancel", key="cancel_replace_data", width="stretch",
                             on_click=cancel_account_confirmation)
        else:
            st.button("Import listening history", type="primary", icon=":material/upload:",
                      width="stretch", key="account_import", on_click=choose_source,
                      args=("import", False))
        if not has_source:
            st.button("Explore demo", width="stretch", key="account_demo", on_click=choose_source,
                      args=("demo",))
        st.divider()
        st.markdown("**Spotify connection**")
        st.caption("Direct account sync is not supported. Use a listening-history export instead.")
        st.markdown("[Request your Spotify history](https://www.spotify.com/account/privacy/)")

    render_listenbrainz()

    with st.container(key="account_coverage"):
        st.subheader("Data coverage")
        if has_source:
            private_count = int(base.private.fillna(False).sum())
            if selected_df is not None:
                st.caption(f"{len(selected_df):,} selected events · {private_count:,} known private-session events in source.")
            else:
                st.caption(f"{private_count:,} known private-session events in source.")
        if start is not None and end is not None and zone:
            st.caption(f"{start:%b %d, %Y} – {end:%b %d, %Y} · {zone.replace('_', ' ')}")
        if has_selection:
            coverage_list(selected_df)
            st.caption("Coverage counts records with known values, not whether skip, shuffle or private-session flags are true.")
        elif selection_message:
            st.info(selection_message)
        else:
            st.info("Import listening history or explore the demo to see data coverage.")

        if audit:
            with st.expander("Import audit", expanded=bool(audit.warnings)):
                with st.container(key="account_audit"):
                    items = [
                        ("Supported files", f"{audit.supported_files}/{audit.files}"),
                        ("Source rows", f"{audit.input_rows:,}"),
                        ("Excluded / invalid", f"{audit.excluded_rows:,}"),
                        ("Duplicate rows", f"{audit.duplicates:,}"),
                    ]
                    for col, (label, value) in zip(st.columns(4), items):
                        col.metric(label, value)
                st.caption(import_source_summary(audit))
                st.caption(f"Accepted history: {audit.accepted_rows:,} normalized events before privacy and other filters.")
                for warning in audit.warnings:
                    st.warning(warning)

    with st.container(key="account_exports"):
        st.subheader("Export data")
        st.caption("Downloads contain the selected listening history in aggregate form. Review them before sharing.")
        if has_selection:
            rows = [
                ("artist", "Artist statistics", "Listening time, event totals, unique tracks and time share.",
                 artist_summary(selected_df).round(2), "Download artist CSV", "soundprint_artists.csv"),
                ("track", "Track statistics", "Artist, track, listening minutes and event totals.",
                 track_summary(selected_df).drop(columns=["track_key", "label"]).round(2),
                 "Download track CSV", "soundprint_tracks.csv"),
                ("daily", "Daily listening", "Daily listening minutes and seven-day averages.",
                 daily_trend(selected_df, start, end).round(2),
                 "Download daily CSV", "soundprint_daily.csv"),
            ]
            for kind, heading, detail, table, label, filename in rows:
                with st.container(key=f"account_{kind}_export"):
                    text_col, button_col = st.columns([2, 1], vertical_alignment="center")
                    text_col.markdown(f"**{heading}**")
                    text_col.caption(detail)
                    button_col.download_button(label, safe_csv(table), filename, "text/csv",
                                               icon=":material/download:", width="stretch",
                                               key=f"account_{kind}_csv")
        else:
            st.info("Load listening history and select matching events to enable CSV downloads.")

    with st.container(key="account_privacy"):
        st.subheader("Privacy & data management")
        st.write("Uploaded files reach the running server. Unused sensitive fields are excluded from normalized results; run Soundprint locally for private listening history.")
        if has_source or "imported_history" in st.session_state or st.session_state.get("lb_snapshot") is not None:
            st.button("Clear listening history", icon=":material/delete_outline:", key="clear_data",
                      on_click=set_account_confirmation, args=("clear",))
            if pending == "clear":
                st.warning("Clear loaded history and any ListenBrainz profile snapshot from this session, then return to Overview? "
                           "Original files, previous downloads and provider records will not be deleted.")
                left, right = st.columns(2)
                left.button("Confirm clear history", key="confirm_clear_data", width="stretch",
                            on_click=clear_all_listening_history)
                right.button("Cancel", key="cancel_clear_data", width="stretch",
                             on_click=cancel_account_confirmation)
        else:
            st.caption("No loaded listening history to clear.")

    with st.expander("Data definitions and limitations", expanded=False):
        st.markdown("""
- **Imported dashboard source:** standard or extended streaming-history JSON, uploaded individually or inside a compatible ZIP; music events only when music-specific fields identify them. Basic exports may not distinguish other media.
- **Time:** milliseconds played divided by 60,000. Event timestamps represent playback ends; local dates and hours use your chosen time zone.
- **Listening event:** a positive-duration record of at most 24 hours with a valid timestamp, artist and track; not an official Spotify stream.
- **Unique tracks:** track URI when available; otherwise normalized artist and title. Mixing historical export formats can produce imperfect identity matching.
- **Duplicates:** same timestamp, artist, track and played duration; removed as probable duplicate export records.
- **ListenBrainz snapshot:** up to 100 recent public records, counted separately; no listening-duration or privacy flags are inferred.
- **Privacy:** sensitive unused fields are not retained in normalized results. This does not prevent raw files from reaching the server during upload. Use local execution for personal data.
""")
    st.markdown("[Spotify data export reference](https://support.spotify.com/us/article/understanding-your-data/) · [Streamlit upload behavior](https://docs.streamlit.io/knowledge-base/using-streamlit/where-file-uploader-store-when-deleted)")


def reset_artist_results():
    """Never show suggestions tied to a previous artist or preference."""
    st.session_state.pop("rec_result", None)


def reset_artist_search():
    st.session_state.pop("rec_search", None)
    st.session_state.pop("rec_seed", None)
    reset_artist_results()


def recommendation_rows(items, tracks=False, *, label=None, reasons=None):
    """Render bounded public metadata as readable, keyboard-accessible links."""
    rows = []
    for item in items:
        name = item.title if tracks else item.name
        credit = item.artist_credit if tracks else ""
        query_label = f"{name} by {credit}" if tracks else name
        credit_html = f'<span class="recommendation-credit">{escape(credit)}</span>' if credit else ""
        related = (reasons or {}).get(item.mbid, ())
        if related:
            credit_html += f'<span class="recommendation-credit">Related to {escape(", ".join(related))}</span>'
        rows.append(
            '<li><div class="recommendation-name">'
            f'<strong>{escape(name)}</strong>{credit_html}</div>'
            '<div class="recommendation-actions">'
            f'<a href="{escape(item.spotify_url, quote=True)}" target="_blank" rel="noopener noreferrer" '
            f'aria-label="Search Spotify for {escape(query_label, quote=True)}">Spotify search ↗</a>'
            f'<a class="recommendation-details" href="{escape(item.url, quote=True)}" '
            f'target="_blank" rel="noopener noreferrer" aria-label="MusicBrainz details for '
            f'{escape(query_label, quote=True)}">Details ↗</a></div></li>'
        )
    label = label or ("Recommended tracks" if tracks else "Recommended artists")
    st.html(f'<ul class="recommendation-list" aria-label="{escape(label, quote=True)}">{"".join(rows)}</ul>')



def render_made_for_you(df=None, base=None, scope=()):
    """Explicitly approved, history-based discovery. Demo never triggers a lookup."""
    with st.container(key="made_for_you_panel"):
        st.subheader("Made for you")
        st.write("Discover artists and tracks based on your most-listened-to artists.")
        if source != "import" or base is None:
            st.caption(("The demo contains fictional artists. " if source == "demo" else "") +
                       "Import listening history to personalize recommendations, or use the manual artist search below.")
            st.button("Import listening history", key="made_import", icon=":material/upload:",
                      on_click=activate_saved_import)
            return
        if df is None or df.empty:
            st.caption("No listening events match your selection. Adjust Filters to get started.")
            return
        # Even when the global private-session filter is enabled, do not use known
        # private events for discovery or send their artist names.
        eligible = df.loc[~df.private.fillna(False)]
        top = artist_summary(eligible)
        names = {str(row.artist): float(row.minutes) for row in top.head(6).itertuples()
                 if 0 < len(str(row.artist)) <= rec.MAX_QUERY_LENGTH and row.minutes > 0}
        if not names:
            st.caption("No eligible artists in this selection. Known private-session events are excluded here.")
            return
        scope_key = sha256(repr((scope, tuple(names.items()))).encode()).hexdigest()[:20]
        # Discard old recommendation state as soon as the source or filters change.
        if st.session_state.get("made_scope") != scope_key:
            for key in list(st.session_state):
                if key.startswith("made_") and key != "made_for_you_panel":
                    st.session_state.pop(key, None)
            st.session_state["made_scope"] = scope_key
        seeds = st.multiselect(
            "Choose up to 3 favorite artists", list(names), default=list(names)[:rec.MAX_TASTE_SEEDS],
            max_selections=rec.MAX_TASTE_SEEDS, key="made_seeds",
            format_func=lambda name: f"{name} · {names[name]:,.1f} min",
        )
        selection = tuple(seeds)
        st.caption("Matching sends only the selected artist names to MusicBrainz. Finding suggestions sends "
                   "confirmed public artist IDs to ListenBrainz and public recording IDs to metadata services. "
                   "Listening times, existing tracks and raw files stay in the running app. "
                   "Known private events are excluded; unknown privacy flags cannot identify private sessions.")
        matched = st.session_state.get("made_matches")
        if matched and matched["selection"] != selection:
            st.session_state.pop("made_matches", None)
            st.session_state.pop("made_result", None)
            matched = None
        if st.button("Match favorite artists", type="primary" if not matched else "secondary",
                     key="made_match_button", disabled=not seeds, icon=":material/search:", width="stretch"):
            matches, errors = {}, {}
            with st.spinner("Matching your selected artists…"):
                for name in seeds:
                    try:
                        matches[name] = rec.search_artists(name)
                    except rec.RecommendationError as exc:
                        errors[name] = str(exc)
            for key in list(st.session_state):
                if key.startswith("made_identity_"):
                    st.session_state.pop(key, None)
            matched = {"selection": selection, "matches": matches, "errors": errors}
            st.session_state["made_matches"] = matched
            st.session_state.pop("made_result", None)
        if not matched:
            return
        approved = []
        st.caption("Confirm each artist's identity. You can leave uncertain matches unselected.")
        for i, name in enumerate(seeds):
            if name in matched["errors"]:
                st.warning(f"{name}: {matched['errors'][name]}")
                continue
            candidates = matched["matches"].get(name, [])
            if not candidates:
                st.caption(f"No MusicBrainz matches for {name}.")
                continue
            matches = {a.mbid: a for a in candidates}
            labels = {a.mbid: a.name + (f" — {a.details}" if a.details else "") for a in candidates}
            counts = {label: list(labels.values()).count(label) for label in labels.values()}
            labels = {mbid: label if counts[label] == 1 else f"{label} ({mbid[:8]})"
                      for mbid, label in labels.items()}
            key = f"made_identity_{sha256(repr((selection, i)).encode()).hexdigest()[:16]}"
            mbid = st.selectbox(f"Artist match: {name}", list(matches), index=None,
                                format_func=labels.__getitem__, placeholder="Choose matching artist", key=key)
            if mbid is not None:
                approved.append(rec.TasteSeed(matches[mbid], names[name]))
        unique = len({seed.artist.mbid for seed in approved}) == len(approved)
        if not unique:
            st.warning("Select distinct artist identities to continue.")
        signature = tuple((seed.artist.mbid, seed.minutes) for seed in approved)
        old = st.session_state.get("made_result")
        if old and old["signature"] != signature:
            st.session_state.pop("made_result", None)
            old = None
        if st.button("Find personalized recommendations", type="primary", icon=":material/explore:",
                     key="made_generate", disabled=not approved or not unique, width="stretch"):
            # Exclusions use the full eligible history, not merely the visible dates.
            history = base.loc[~base.private.fillna(False)]
            heard_artists = set(history.artist)
            heard_tracks = set(zip(history.artist, history.track))
            with st.spinner("Finding music based on your confirmed artists…"):
                try:
                    result = rec.personalize(approved, heard_artists, heard_tracks)
                    old = {"signature": signature, "result": result}
                except rec.RecommendationError as exc:
                    if old and old.get("result"):
                        old = {**old, "refresh_notice": "Could not refresh. Showing previous suggestions for these artists."}
                    else:
                        old = {"signature": signature, "error": str(exc)}
            st.session_state["made_result"] = old
        if not old:
            return
        if "error" in old:
            st.error(old["error"])
            return
        if old.get("refresh_notice"):
            st.info(old["refresh_notice"])
        result = old["result"]
        st.caption(f"Based on {len(approved)} confirmed favorite artist(s). Suggestions from ListenBrainz "
                   "are prioritized by the listening time of related favorite artists, not a match probability. "
                   "Exact known artist names and artist–track pairs are excluded using your full eligible history. "
                   "Alternate spellings and versions may still appear.")
        if result.notice:
            st.info(result.notice)
        with st.container(key="made_result_grid"):
            artists_col, tracks_col = st.columns(2, gap="large")
            with artists_col:
                st.markdown("**Artists to explore**")
                if result.artists:
                    recommendation_rows(result.artists, label="Personalized artists", reasons=result.artist_reasons)
                else:
                    st.caption("No new artist names found in this batch. Try a different combination.")
            with tracks_col:
                st.markdown("**Tracks to explore**")
                if result.tracks:
                    recommendation_rows(result.tracks, tracks=True, label="Personalized tracks", reasons=result.track_reasons)
                else:
                    st.caption("No unheard exact artist–track pairs found in this batch. Try a different combination.")
        st.caption("Spotify links open searches, not verified exact versions. Coverage varies.")

def render_recommendations():
    """Recommendations use explicit public artist lookups only, independent of filters."""
    with st.container(key="recommendation_panel"):
        st.subheader("Find your next favorite")
        st.write("Choose an artist you enjoy and discover related artists and songs.")
        with st.container(key="rec_search_row"):
            input_col, search_col = st.columns([5, 1], gap="small", vertical_alignment="bottom")
            with input_col:
                query = st.text_input("Search for an artist", key="rec_query", max_chars=rec.MAX_QUERY_LENGTH,
                                      placeholder="e.g. Frank Ocean", on_change=reset_artist_search)
            search = st.session_state.get("rec_search")
            # Streamlit can discard widget state when navigating away; reject stale searches.
            if search is not None and search["query"] != query.strip():
                reset_artist_search()
                search = None
            with search_col:
                search_clicked = st.button("Search artists", key="rec_search_button", icon=":material/search:",
                                           type="primary" if not search or not search.get("artists") else "secondary",
                                           disabled=not query.strip(), width="stretch")
        if search_clicked:
            reset_artist_search()
            with st.spinner("Searching MusicBrainz…"):
                try:
                    search = {"query": query.strip(), "artists": rec.search_artists(query)}
                except rec.RecommendationError as exc:
                    search = {"query": query.strip(), "error": str(exc)}
            st.session_state["rec_search"] = search
            st.rerun()

        if search:
            if "error" in search:
                st.error(search["error"])
            elif not search["artists"]:
                st.info("No matching artists found. Try a different spelling or artist.")
            else:
                matches = {artist.mbid: artist for artist in search["artists"]}
                labels = {mbid: artist.name + (f" — {artist.details}" if artist.details else "")
                          for mbid, artist in matches.items()}
                # Disambiguate even when the service has identically named records.
                counts = {label: list(labels.values()).count(label) for label in labels.values()}
                labels = {mbid: label if counts[label] == 1 else f"{label} ({mbid[:8]})"
                          for mbid, label in labels.items()}
                seed = st.selectbox("Choose the matching artist", options=list(matches), index=None,
                                    format_func=labels.__getitem__, placeholder="Select an artist",
                                    key="rec_seed", on_change=reset_artist_results)
                preference = st.segmented_control("Discovery preference", list(rec.MODES), default="Balanced",
                                                  key="rec_preference", on_change=reset_artist_results)
                st.caption("Similar: familiar direction · Balanced: a mix · Explore: broader radio selection. "
                           "Results may overlap.")
                if st.button("Find recommendations", type="primary", icon=":material/explore:",
                             key="rec_find", disabled=seed is None or preference is None, width="stretch"):
                    previous = st.session_state.get("rec_result")
                    if previous and (previous["seed"], previous["preference"]) != (seed, preference):
                        previous = None
                    with st.spinner("Finding related artists and songs…"):
                        try:
                            discovery = rec.discover(seed, preference)
                            result = {"artists": discovery.artists, "tracks": discovery.tracks,
                                      "track_notice": discovery.track_notice,
                                      "pending_recording_ids": discovery.pending_recording_ids}
                            if previous and previous.get("tracks") and not discovery.tracks and discovery.track_notice:
                                result = {**previous, "refresh_notice": "New song details could not load. Showing your previous suggestions."}
                        except rec.RecommendationError as exc:
                            if previous and previous.get("artists"):
                                result = {**previous, "refresh_notice": f"Could not refresh suggestions. Showing your previous results. {exc}"}
                            else:
                                result = {"error": str(exc)}
                    st.session_state["rec_result"] = {"seed": seed, "preference": preference, **result}
                result = st.session_state.get("rec_result")
                if result and (result["seed"], result["preference"]) == (seed, preference):
                    if "error" in result:
                        st.error(result["error"])
                    elif not result["artists"]:
                        st.info("No related artists were returned for this selection. Try another artist or preference.")
                    else:
                        if result.get("refresh_notice"):
                            st.info(result["refresh_notice"])
                        st.caption("Suggestions from ListenBrainz, listed alphabetically, not ranked. "
                                   "Spotify search opens matching names; availability and exact versions may vary.")
                        with st.container(key="rec_result_grid"):
                            artists_col, tracks_col = st.columns(2, gap="large")
                            with artists_col:
                                st.markdown("**Artists to explore**")
                                recommendation_rows(result["artists"])
                            with tracks_col:
                                st.markdown("**Recommended tracks**")
                                if result["tracks"]:
                                    recommendation_rows(result["tracks"], tracks=True)
                                if result["track_notice"]:
                                    st.info(result["track_notice"])
                                elif not result["tracks"]:
                                    st.info("No song details available for this selection.")
                                if result.get("pending_recording_ids"):
                                    label = "Retry remaining songs" if result["tracks"] else "Retry songs"
                                    if st.button(label, key="rec_retry_tracks", icon=":material/refresh:", width="stretch"):
                                        with st.spinner("Retrying song details…"):
                                            updated = rec.retry_tracks(result["pending_recording_ids"], result["tracks"])
                                        st.session_state["rec_result"] = {
                                            **result, "tracks": updated.tracks,
                                            "pending_recording_ids": updated.pending_recording_ids,
                                            "track_notice": updated.track_notice,
                                        }
                                        st.rerun()
        st.caption("Search sends your entered artist name to MusicBrainz. Recommendations send the selected artist ID "
                   "and preference to ListenBrainz, then public recording IDs to ListenBrainz for song details and to "
                   "MusicBrainz only if details are missing. "
                   "Manual artist search does not use imported listening history.")
        with st.expander("How recommendations work"):
            st.write("These suggestions are based on public ListenBrainz Radio data for your chosen artist, not your "
                     "listening history. ListenBrainz provides recording titles and artist credits, with MusicBrainz "
                     "as a fallback for missing details. "
                     "Coverage varies, and suggestions may include artists or songs you already know. "
                     "Spotify links are searches, not verified exact track or artist links.")
            st.markdown("[MusicBrainz artist search](https://musicbrainz.org/doc/MusicBrainz_API/Search/ArtistSearch) · "
                        "[MusicBrainz recording search](https://musicbrainz.org/doc/MusicBrainz_API/Search/RecordingSearch) · "
                        "[ListenBrainz Radio API](https://listenbrainz.readthedocs.io/en/latest/users/api/core.html) · "
                        "[ListenBrainz metadata API](https://listenbrainz.readthedocs.io/en/latest/users/api/metadata.html)")


def render_taste_evolution(df, start, end):
    """Explore the composition of selected listening time without inferring genre or mood."""
    with st.container(key="discover_evolution"):
        st.subheader("Music taste evolution")
        st.caption("How your share of listening time changes within the selected history and filters.")
        trend, diversity = taste_evolution(df, start, end)
        if diversity.effective_artists.notna().sum() < 2:
            st.info("Select listening records from at least two different months to see a trend.")
        else:
            st.markdown("**Artist listening share**")
            fig = go.Figure()
            for i, artist in enumerate(trend.columns):
                label = artist if len(artist) <= 24 else f"{artist[:21]}… ({i+1})"
                fig.add_trace(go.Scatter(
                    x=trend.index.strftime("%Y-%m-%d").tolist(),
                    y=[None if pd.isna(v) else float(v) for v in trend[artist]],
                    name=escape(label), mode="lines+markers", connectgaps=False,
                    line=dict(color=[ACCENT, LIGHT_GRAY, MUTED][i], width=3 if i == 0 else 2,
                              dash=["solid", "dash", "dot"][i]),
                    customdata=[escape(artist)] * len(trend),
                    hovertemplate="%{customdata}<br>%{x|%b %Y}<br>%{y:.1f}% of listening time<extra></extra>"))
            fig.update_xaxes(type="date", tickformat="%b %Y", nticks=5, showgrid=False)
            fig.update_yaxes(title="Listening share (%)", range=[0, 100], ticksuffix="%")
            chart(fig, "taste_share", height=270)
            st.caption("Up to three artists with the most listening minutes across the selection; "
                       "share is divided by all selected minutes in each month. "
                       "Months without records have gaps, and the first or last month may be partial.")

            st.markdown("**Listening diversity**")
            fig = go.Figure(go.Scatter(
                x=diversity.month.dt.strftime("%Y-%m-%d").tolist(),
                y=[None if pd.isna(v) else float(v) for v in diversity.effective_artists],
                mode="lines+markers", connectgaps=False, showlegend=False,
                line=dict(color=ACCENT, width=2),
                hovertemplate="%{x|%b %Y}<br>%{y:.1f} effective artists<extra></extra>"))
            fig.update_xaxes(type="date", tickformat="%b %Y", nticks=5, showgrid=False)
            fig.update_yaxes(title="Effective artists", rangemode="tozero")
            chart(fig, "taste_diversity", height=230)
            st.caption("Effective artists measures how evenly listening time is spread. "
                       "1 means a single artist; 5 means listening is as balanced as five equally played artists. "
                       "It is not a genre or mood score.")

        st.divider()
        st.markdown("**Compare recent periods**")
        days = st.selectbox("Days per period", [14, 30, 60], index=1,
                            format_func=lambda n: f"{n} days", key="taste_period_days")
        changes, status = taste_change(df, start, end, days)
        if status == "short_range":
            st.info(f"Select at least {2 * days} calendar days for this comparison.")
        elif status == "sparse":
            st.info("Both periods need at least 10 listening events across three active days.")
        else:
            finish = pd.Timestamp(end)
            recent_start = finish - pd.Timedelta(days=days - 1)
            prior_end = recent_start - pd.Timedelta(days=1)
            prior_start = recent_start - pd.Timedelta(days=days)
            st.caption(f"Previous: {prior_start:%b %d, %Y} – {prior_end:%b %d, %Y} · "
                       f"Recent: {recent_start:%b %d, %Y} – {finish:%b %d, %Y}")
            with st.container(key="discover_artist_lists_taste"):
                a, b = st.columns(2, gap="medium")
                rising = changes.loc[changes.change_pp.gt(0)].head(3)
                fading = changes.loc[changes.change_pp.lt(0)].sort_values(
                    ["change_pp", "artist"], ascending=[True, True]).head(3)
                for col, title, rows in [(a, "Rising favorites", rising), (b, "Fading favorites", fading)]:
                    with col:
                        st.markdown(f"**{title}**")
                        if rows.empty:
                            st.info("No qualifying changes in this selection.")
                        else:
                            discovery_list([
                                (row.artist, f"{row.previous_share:.1f}% → {row.recent_share:.1f}% of time",
                                 f"{row.change_pp:+.1f} pp")
                                for row in rows.itertuples(index=False)
                            ], title)
        st.caption("Changes are in percentage points (pp), not relative percent. "
                   "At least 3 pp and three artist events in the higher-share period are required. "
                   "A share can rise even if listening minutes fall; this does not prove a change in preference.")


def render_listenbrainz_overview():
    """Count-based analytics only for a bounded snapshot; no imported-history filters."""
    snapshot = st.session_state.get("lb_snapshot")
    with st.container(key="lb_overview_notice"):
        if snapshot is None:
            with st.container(key="welcome_panel"):
                st.subheader("Connect a ListenBrainz profile")
                st.write("Load recent public listens to see your favorite music and listening patterns.")
                st.button("Set up ListenBrainz", key="overview_lb_setup", type="primary",
                          icon=":material/link:", on_click=open_listenbrainz_account)
            return
        st.text(f"Public profile: {snapshot.username}")
        st.caption(f"Last refreshed {snapshot.refreshed_at:%b %d, %Y · %H:%M UTC} · "
                   f"Up to {lb.MAX_RECENT_LISTENS} recent public records, not full history.")
        st.button("Manage or refresh profile", key="overview_lb_manage", type="primary",
                  icon=":material/settings:", on_click=open_listenbrainz_account)
        if st.session_state.get("lb_error"):
            st.warning("Refresh failed. Showing your last successful snapshot. " + st.session_state["lb_error"])
        st.caption("Overview uses UTC dates and recorded listens only. Other analytics pages still use demo "
                   "or imported history. Listening duration and private-session flags are not available here.")
        if snapshot.excluded:
            st.caption(f"{snapshot.excluded:,} of {snapshot.received:,} returned records were excluded.")
        if not snapshot.listens:
            st.info("This profile has no recent listens yet. Record some listens in ListenBrainz, then refresh.")
            return
        st.caption(f"Observed range: {snapshot.listens[-1].utc_time} – {snapshot.listens[0].utc_time}")

    with st.container(key="overview_stats"):
        for col, (label, value) in zip(st.columns(4), [
            ("Recorded listens", len(snapshot.listens)),
            ("Unique artist names", snapshot.unique_artists),
            ("Unique tracks", snapshot.unique_tracks),
            ("Active days (UTC)", snapshot.active_days),
        ]):
            col.metric(label, f"{value:,}")

    with st.container(key="overview_trend"):
        with st.container(horizontal=True, horizontal_alignment="distribute",
                          vertical_alignment="center", gap="small"):
            st.subheader("Listening over time", width="content")
            aggregation = st.segmented_control("Time scale", ["Daily", "Monthly"], default="Daily",
                                               required=True, label_visibility="collapsed",
                                               key="lb_trend_scale", width="content")
        counts = snapshot.counts_over_time(monthly=aggregation == "Monthly")
        fig = go.Figure(go.Bar(x=[day for day, _ in counts], y=[count for _, count in counts],
                               marker_color=ACCENT, hovertemplate=("%{x|%Y-%m}<br>%{y} recorded listens<extra></extra>"
                               if aggregation == "Monthly" else "%{x|%Y-%m-%d}<br>%{y} recorded listens<extra></extra>")))
        fig.update_xaxes(type="date", title="UTC month" if aggregation == "Monthly" else "UTC date",
                         tickformat="%b %Y" if aggregation == "Monthly" else "%b %d, %Y", nticks=5, showgrid=False)
        fig.update_yaxes(title="Recorded listens", rangemode="tozero", dtick=1 if max(n for _, n in counts) < 6 else None)
        chart(fig, "lb_overview_time", height=310)
        st.caption("Bars count only returned records. Gaps in this limited snapshot are not proof of inactivity.")

    with st.container(key="artist_rankings"):
        a, b = st.columns(2, gap="medium")
        with a, st.container(key="overview_artists_panel"):
            st.subheader("Top artists")
            artists = pd.DataFrame(snapshot.top_artists(8), columns=["artist", "events"])
            ranking_list(artists, "events", 8, label="ListenBrainz Overview artists", count_unit="listen")
        with b, st.container(key="overview_tracks_panel"):
            st.subheader("Top tracks")
            tracks = pd.DataFrame(snapshot.top_tracks(8), columns=["artist", "track", "events"])
            ranking_list(tracks, "events", 8, tracks=True, label="ListenBrainz Overview tracks", count_unit="listen")

    with st.container(key="overview_insights"):
        st.subheader("Listening by weekday")
        counts = snapshot.weekday_counts()
        fig = go.Figure(go.Bar(x=DAYS, y=counts, marker_color=ACCENT,
                               hovertemplate="%{x}<br>%{y} recorded listens<extra></extra>"))
        fig.update_yaxes(title="Recorded listens", rangemode="tozero", dtick=1 if max(counts) < 6 else None)
        fig.update_xaxes(showgrid=False)
        chart(fig, "lb_overview_weekday", height=270)
        st.caption("Total returned listens by UTC weekday, not a typical weekly average. Unique tracks use normalized artist/title pairs.")




# Use the same title sizing and toolbar clearance on every view.
with st.container(horizontal=True, horizontal_alignment="distribute",
                  vertical_alignment="center", gap="small", key="page_header"):
    st.title(section, width="content")
    if (loaded and section == "Overview" and source == "demo"
            and not st.session_state["overview_lb"] and "imported_history" not in st.session_state):
        st.button("Import listening history", type="primary", icon=":material/upload:",
                  on_click=choose_source, args=("import",), key="overview_import", wrap=True)

if section == "Overview":
    # Keep this widget in sync with actions such as Explore demo or Clear history.
    active_choice = ("ListenBrainz" if st.session_state["overview_lb"] else
                     {"demo": "Demo", "import": "Imported history"}.get(source))
    st.session_state["overview_source_choice"] = active_choice
    st.radio("Listening data source", ["Demo", "Imported history", "ListenBrainz"],
             index=None, horizontal=True, key="overview_source_choice", on_change=change_overview_source)
    if st.session_state["overview_lb"]:
        render_listenbrainz_overview()
        st.stop()

if not loaded:
    if section == "Overview" and source == "welcome":
        st.write("Explore your listening history and understand your music taste.")
        with st.container(key="welcome_panel"):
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
    elif source == "import" and section in ("Overview", "Data & account") and not st.session_state["overview_lb"]:
        render_import()
    elif section == "Data & account":
        render_account()
    elif section == "Discover":
        render_made_for_you()
        render_recommendations()
        st.info("Load a listening history to see your listening insights below.")
        welcome_actions("empty_page", primary=False)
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

# Selection-independent account actions stay available even with no matching data.
df = None
start = end = None
selection_message = None
selection_level = "warning"
if eligible.empty:
    selection_message = "All available events are excluded by your private-session setting. Open Filters to include them."
elif not isinstance(period, (tuple, list)) or len(period) != 2:
    selection_message = "Choose both a start and end date in Filters to continue."
    selection_level = "info"
else:
    start, end = period
    df = filter_history(full, start, end, selected, min_seconds)
    if df.empty:
        selection_message = "No events match your filters. Widen the date range, reduce the minimum duration, or clear the artist filter."

if section == "Data & account":
    render_account(base, audit, mode, df, start, end, zone, selection_message)
    st.stop()

if start is not None and end is not None:
    st.caption(f"{mode} · {start:%b %d, %Y} – {end:%b %d, %Y} · {zone.replace('_', ' ')}")
if section == "Discover":
    scope = (revision, start, end, zone, tuple(selected) if start is not None else (),
             min_seconds if start is not None else None, include_private)
    render_made_for_you(df, base, scope)
    render_recommendations()

if selection_message:
    if selection_level == "info":
        st.info(selection_message)
    else:
        st.warning(selection_message)
    st.stop()

summary = metrics(df)
artists = artist_summary(df)
tracks = track_summary(df)
daily = daily_trend(df, start, end)

if section == "Overview":
    # Four primary numbers remain above the first chart; secondary metrics
    # are grouped into Listening insights rather than another row of cards.
    with st.container(key="overview_stats"):
        items = [("Listening hours", f"{summary['hours']:,.1f}"),
                 ("Listening events", f"{summary['events']:,}"),
                 ("Unique artists", f"{summary['artists']:,}"),
                 ("Unique tracks", f"{summary['tracks']:,}")]
        for col, (label, value) in zip(st.columns(4), items):
            col.metric(label, value)

    with st.container(key="overview_trend"):
        with st.container(horizontal=True, horizontal_alignment="distribute",
                          vertical_alignment="center", gap="small"):
            st.subheader("Listening over time", width="content")
            aggregation = st.segmented_control("Time scale", ["Daily", "Monthly"], default="Daily",
                                               required=True, label_visibility="collapsed",
                                               key="trend_scale", width="content")
        if aggregation == "Daily":
            fig = go.Figure()
            fig.add_trace(go.Scatter(x=daily.date, y=daily.minutes, name="Daily minutes", mode="lines",
                                     line=dict(color=MUTED, width=1), opacity=.60))
            fig.add_trace(go.Scatter(x=daily.date, y=daily.rolling_7d, name="7-day average", mode="lines",
                                     line=dict(color=ACCENT, width=3)))
            fig.update_yaxes(title="Minutes")
        else:
            monthly = daily.groupby(pd.Grouper(key="date", freq="MS")).minutes.sum().reset_index()
            fig = px.bar(monthly, x="date", y="minutes", color_discrete_sequence=[ACCENT],
                         labels={"date": "Month", "minutes": "Minutes"})
        chart(fig, "overview_time", height=310)

    with st.container(key="overview_insights"):
        st.subheader("Listening insights")
        for col, (label, value) in zip(st.columns(3), [
            ("Active days", f"{summary['active_days']:,}"),
            ("Longest active streak", f"{summary['streak']} days"),
            ("Events on repeat tracks", f"{summary['repeat_share']:.1f}%"),
        ]):
            col.metric(label, value)
        st.markdown("**What stands out**")
        top = artists.iloc[0]
        busiest = daily.loc[daily.minutes.idxmax()]
        st.write(f"Top artist: {top.artist} — {top.minutes/60:.1f} listening hours ({top.share_pct:.1f}% of selected listening time).")
        st.write(f"Peak listening day: {busiest.date:%B %d, %Y} — {busiest.minutes:.0f} minutes.")
        st.write(f"The five most-listened-to artists account for {summary['top5_share']:.1f}% of listening time.")
        st.caption("Listening events count recorded plays with positive duration, after your filters. They are not Spotify's official stream-count metric.")

    a, b = st.columns(2, gap="medium")
    with a:
        with st.container(key="overview_artists_panel"):
            st.subheader("Top artists")
            rank_chart(artists, "artist", "overview_artists", n=8, compact_labels=True)
    with b:
        with st.container(key="overview_tracks_panel"):
            st.subheader("Top tracks")
            rank_chart(tracks, "label", "overview_tracks", color=MUTED, n=8, compact_labels=True)

    with st.container(key="overview_comparison"):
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

    with st.expander("View listening records"):
        records = df[["artist", "track", "local_time", "minutes"]].copy()
        records = records.rename(columns={"artist": "Artist", "track": "Track", "local_time": "Event end", "minutes": "Minutes"})
        st.dataframe(records, hide_index=True, width="stretch")

elif section == "Listening activity":
    # Match Overview's primary metric strip, using the same existing session
    # definitions and filters. The estimates are explained below the values.
    with st.container(key="activity_stats"):
        items = [
            ("Estimated sessions", f"{summary['sessions']:,}"),
            ("Median minutes / session", f"{summary['median_session_minutes']:.1f}"),
            ("Active days", f"{summary['active_days']:,}"),
        ]
        for col, (label, value) in zip(st.columns(3), items):
            col.metric(label, value)
        st.caption("Sessions and their listening minutes are estimates based on the selected events.")

    heat = hourly_heatmap(df)
    patterns = activity_patterns(heat)

    with st.container(key="activity_heatmap"):
        st.subheader("When you listen")
        hours = [f"{i:02d}:00" for i in range(24)]
        fig = go.Figure(go.Heatmap(
            z=heat.to_numpy(), x=hours, y=DAYS, zmin=0,
            xgap=2, ygap=2,
            colorscale=[[0, "#292929"], [.30, "#174333"], [.65, "#247B5A"], [1, ACCENT]],
            colorbar=dict(title=dict(text="Minutes", font=dict(size=13)),
                          tickfont=dict(size=12), thickness=12, len=.92),
            hovertemplate="%{y} · %{x}<br>%{z:,.1f} minutes<extra></extra>",
        ))
        fig.update_yaxes(autorange="reversed", showgrid=False)
        fig.update_xaxes(showgrid=False, tickmode="array",
                         tickvals=["00:00", "06:00", "12:00", "18:00"],
                         ticktext=["12 AM", "6 AM", "12 PM", "6 PM"],
                         title="Local event-end hour")
        chart(fig, "heatmap", height=275)
        st.caption("Minutes are attributed to the local hour when each event ends. Longer events may span multiple hours.")

    # Both peaks are calculated by summing the same heatmap cells along a
    # single dimension, so they agree with the current filtered chart.
    with st.container(key="activity_patterns"):
        st.subheader("Listening patterns")
        day_col, hour_col = st.columns(2)
        days = [WEEKDAYS[i] for i in patterns["weekdays"]]
        peak_hours = [f"{hour:02d}:00–{hour:02d}:59" for hour in patterns["hours"]]
        day_value = days[0] if len(days) == 1 else f"Tie · {len(days)} days" if days else "N/A"
        hour_value = f"{patterns['hours'][0]:02d}:00" if len(peak_hours) == 1 else f"Tie · {len(peak_hours)} hours" if peak_hours else "N/A"
        day_col.metric("Busiest weekday", day_value)
        if days:
            day_col.caption(f"{patterns['weekday_minutes']:,.1f} minutes" + (" each · " + ", ".join(days) if len(days) > 1 else ""))
        hour_col.metric("Peak listening hour", hour_value)
        if peak_hours:
            hour_col.caption(f"{patterns['hour_minutes']:,.1f} minutes" + (" each · " if len(peak_hours) > 1 else " · ") + ", ".join(peak_hours))
        st.caption("Peaks use total listening minutes in the selected history, not an average per calendar day.")

    a, b = st.columns(2, gap="medium")
    with a:
        with st.container(key="activity_weekday"):
            st.subheader("Listening by weekday")
            week = df.groupby("weekday").minutes.sum().reindex(range(7), fill_value=0)
            bar_colors = [ACCENT if i in patterns["weekdays"] else MUTED for i in range(7)]
            fig = go.Figure(go.Bar(x=DAYS, y=week.to_numpy(), marker_color=bar_colors,
                                   hovertemplate="%{x}<br>%{y:,.1f} minutes<extra></extra>"))
            fig.update_xaxes(showgrid=False)
            fig.update_yaxes(title="Minutes", rangemode="tozero")
            chart(fig, "weekday", height=245)
    with b:
        with st.container(key="activity_sessions"):
            st.subheader("Session durations")
            sessions = df.groupby("session").minutes.sum().rename("minutes").reset_index()
            fig = px.histogram(sessions, x="minutes", nbins=25,
                               labels={"minutes": "Listening minutes / session"},
                               color_discrete_sequence=[ACCENT])
            fig.update_yaxes(title="Sessions", rangemode="tozero")
            chart(fig, "sessions", height=245)
            st.caption(f"Sessions are estimates from the full eligible history using a {gap}-minute idle-gap rule. Date, artist, and duration filters can show only part of a session; no exact session start is claimed.")


elif section == "Artists & tracks":
    # Keep the controls together, with native wrapping on smaller screens.
    with st.container(key="artist_rank_controls", horizontal=True, wrap=True,
                      horizontal_alignment="left", vertical_alignment="bottom", gap="medium"):
        rank = st.segmented_control("Rank by", ["Minutes", "Events"], default="Minutes",
                                    required=True, key="artist_rank_metric", width="content")
        top_n = st.selectbox("Number of results", [5, 10, 15, 20, 25], index=1,
                             format_func=lambda n: f"Top {n}", key="artist_rank_limit", width=160)
    metric = "minutes" if rank == "Minutes" else "events"
    st.caption("Bars are scaled to the leading result in each list.")
    with st.container(key="artist_rankings"):
        a, b = st.columns(2, gap="medium")
        with a:
            with st.container(key="artists_rank_panel"):
                st.subheader("Top artists")
                ranking_list(artists, metric, top_n, label="Top artists")
        with b:
            with st.container(key="tracks_rank_panel"):
                st.subheader("Top tracks")
                ranking_list(tracks, metric, top_n, tracks=True, label="Top tracks")

    with st.container(key="artist_explorer"):
        st.subheader("Explore an artist")
        options = artists.artist.tolist()
        # When a global filter excludes the previous artist, choose a valid one.
        if st.session_state.get("artist_explorer_choice") not in options:
            st.session_state["artist_explorer_choice"] = options[0]
        chosen = st.selectbox("Artist", options, key="artist_explorer_choice")
        chosen_df = df[df.artist == chosen]
        with st.container(key="artist_detail_stats"):
            items = [
                ("Listening hours", f"{chosen_df.minutes.sum() / 60:,.1f}"),
                ("Listening events", f"{len(chosen_df):,}"),
                ("Unique tracks", f"{chosen_df.track_key.nunique():,}"),
            ]
            for col, (label, value) in zip(st.columns(3), items):
                col.metric(label, value)
        with st.container(key="artist_detail_charts"):
            a, b = st.columns(2, gap="medium")
            with a:
                st.markdown("**Monthly listening history**")
                artist_daily = daily_trend(chosen_df, start, end)
                trend = artist_daily.groupby(pd.Grouper(key="date", freq="MS")).minutes.sum().reset_index()
                fig = px.line(trend, x="date", y="minutes", markers=True, color_discrete_sequence=[ACCENT],
                              labels={"date": "Month", "minutes": "Minutes"})
                fig.update_yaxes(rangemode="tozero")
                chart(fig, "artist_trend", height=285)
            with b:
                st.markdown(f"**Favorite tracks by {metric}**")
                # The surrounding dropdown already identifies this artist.
                ranking_list(track_summary(chosen_df), metric, 7, tracks=True,
                             label="Favorite tracks", show_artist=False)
    with st.container(key="artist_summary_panel"):
        st.subheader("Artist summary table")
        display = artists.rename(columns={"artist": "Artist", "minutes": "Minutes", "events": "Events",
                                          "tracks": "Unique tracks", "share_pct": "Time share (%)"}).round(2)
        st.dataframe(display, hide_index=True, width="stretch")
        st.download_button("Download artist summary CSV", safe_csv(display), "soundprint_artists.csv", "text/csv")

elif section == "Discover":
    # The descriptive profile and all counts use the same existing filters.
    new_artists = first_observed_artists(full, df, start, end)
    new = discovery_series(full, df, start, end)
    profile_name, profile_description = listening_profile(summary)
    with st.container(key="discover_profile"):
        st.markdown("**Your listening style**")
        st.subheader(profile_name)
        st.write(profile_description)
        st.caption("A rule-based description of this selection, not a personality assessment.")
        with st.container(key="discover_profile_stats"):
            c1, c2, c3 = st.columns(3)
            c1.metric("Events on repeat tracks", f"{summary['repeat_share']:.1f}%")
            c2.metric("First-observed artists", f"{len(new_artists):,}")
            c3.metric("Time with top 5 artists", f"{summary['top5_share']:.1f}%")

    render_taste_evolution(df, start, end)

    with st.container(key="discover_journey"):
        st.subheader("Your discovery journey")
        fig = px.bar(new, x="month", y="new_artists", color_discrete_sequence=[ACCENT],
                     labels={"month": "Month", "new_artists": "Artists"})
        fig.update_xaxes(showgrid=False)
        fig.update_yaxes(rangemode="tozero", tickformat=",d",
                         dtick=1 if new.new_artists.max() <= 10 else None)
        fig.update_traces(hovertemplate="%{x|%b %Y}<br>%{y:d} first-observed artists<extra></extra>")
        chart(fig, "discovery", height=250)
        st.caption("Artists first observed in your eligible listening history, by month.")

    favorites, favorite_status = rediscover_artists(df, start, end)
    with st.container(key="discover_artist_lists"):
        a, b = st.columns(2, gap="medium")
        with a:
            with st.container(key="discover_recent"):
                st.subheader("Recent discoveries")
                if new_artists.empty:
                    st.info("No artists first appeared in your history during the selected dates.")
                else:
                    discovery_list([
                        (row.artist, f"First seen {row.first_seen:%b %d, %Y}",
                         f"{row.minutes:,.1f} min")
                        for row in new_artists.head(5).itertuples(index=False)
                    ], "Recent discoveries")
                st.caption("Up to five most recently first-observed artists. Minutes use the selected filters.")
        with b:
            with st.container(key="discover_favorites"):
                st.subheader("Rediscover favorites")
                if favorite_status == "short_range":
                    st.info("Select at least 60 calendar days to compare two 30-day periods.")
                elif favorite_status == "sparse":
                    st.info("Both 30-day periods need at least three active listening days.")
                elif favorites.empty:
                    st.info("None of the earlier top five artists meet the rediscovery rule in this selection.")
                else:
                    discovery_list([
                        (row.artist, f"{row.previous_minutes:,.1f} → {row.recent_minutes:,.1f} min",
                         f"{row.decline_pct:.0f}% less")
                        for row in favorites.itertuples(index=False)
                    ], "Rediscover favorites")
                st.caption("Earlier vs latest 30 days, ending on the selected end date. Shows past favorites with at least 25% less listening time.")
    st.caption("These insights revisit your selected listening history; artist and song recommendations above use your chosen artist only.")

    with st.container(key="discover_playback"):
        st.subheader("Playback behavior")
        known_skip = int(df.skipped.notna().sum())
        known_shuffle = int(df.shuffle.notna().sum())
        with st.container(key="discover_playback_stats"):
            a, b = st.columns(2)
            a.metric("Skip rate", pct(summary["skip_rate"]))
            b.metric("Shuffle rate", pct(summary["shuffle_rate"]))
        st.caption(f"Known flags: skip {known_skip:,}/{len(df):,} events · shuffle {known_shuffle:,}/{len(df):,}. Missing flags are excluded from rates.")
        with st.container(key="discover_playback_charts"):
            a, b = st.columns(2, gap="medium")
            with a:
                st.markdown("**Playback platform**")
                platforms = df.loc[df.platform.ne("")].groupby("platform").minutes.sum().rename("minutes").reset_index()
                if platforms.empty:
                    st.info("Platform details aren't available in this history format.")
                else:
                    rank_chart(platforms, "platform", "platforms", n=8, color=MUTED, compact_labels=True,
                               height=max(190, 32 * min(8, len(platforms)) + 80))
            with b:
                st.markdown("**Why events ended**")
                reasons = df.loc[df.end_reason.ne("")].groupby("end_reason").size().rename("events").reset_index()
                if reasons.empty:
                    st.info("End-reason details aren't available in this history format.")
                else:
                    reasons["reason"] = reasons.end_reason.map(end_reason_label)
                    rank_chart(reasons, "reason", "end_reasons", n=8, metric="events", color=MUTED,
                               compact_labels=True, height=max(190, 32 * min(8, len(reasons)) + 80))

    with st.expander("How these insights are calculated"):
        st.markdown("**Listening style:** requires at least 30 selected listening events across 7 active days. "
                    "The Loyal Listener: 75% or more of events on repeated tracks; The Variety Seeker: 35% or less; "
                    "The Mix Maker: between those thresholds. These are descriptive project rules, not validated categories.")
        st.markdown("**First-observed artists:** artists whose earliest eligible history event falls in the selected date range "
                    "and who have at least one event matching the current filters. This is not a true first-ever listen.")
        st.markdown("**Events on repeat tracks:** percentage of selected events belonging to tracks that occur more than once "
                    "in the selected period, including their first event.")
        st.markdown("**Time with top 5 artists:** fraction of selected listening minutes attributable to the five leading artists.")
        st.markdown(f"**Effective artist count: {summary['effective_artists']:.1f}.** The exponential of Shannon entropy of artist "
                    "listening-time shares; 1 means all time goes to one artist, and larger values indicate more balanced listening.")
        st.markdown("**Rediscover favorites:** compares two adjacent 30-day periods fully inside the selected dates. "
                    "Each needs at least three active listening days. Earlier top-five artists need at least 10 minutes, 3 events "
                    "across 2 days, and at least a 25% time decrease to qualify. Lower listening time does not establish a change in taste.")
        st.markdown("**Playback behavior:** skip, shuffle, platform and end reason depend on the fields in your history. "
                    "Unknown flag values are excluded; charts show up to eight categories with recorded values. "
                    "No mood, genre, global popularity, or official Wrapped score is inferred.")

