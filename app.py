
import streamlit as st
import pandas as pd
import plotly.express as px
import numpy as np

st.set_page_config(
    page_title="Spotify Listening Analytics",
    page_icon="🎧",
    layout="wide"
)

st.title("🎧 Spotify Listening Analytics")
st.caption("Discover the story behind your listening habits.")

# Demo dataset
def demo_data():
    rng = np.random.default_rng(42)

    artists = ["Artist A", "Artist B", "Artist C",
               "Artist D", "Artist E"]

    return pd.DataFrame({
        "Artist": rng.choice(artists, 1000),
        "Track": rng.choice(
            ["Track 1", "Track 2", "Track 3",
             "Track 4", "Track 5"], 1000
        ),
        "Date": pd.to_datetime(
            rng.choice(pd.date_range(
                "2026-01-01", "2026-12-31"), 1000)
        ),
        "Minutes": rng.uniform(0.5, 5, 1000)
    })


# Sidebar
st.sidebar.header("Data & Filters")

files = st.sidebar.file_uploader(
    "Upload Spotify streaming history",
    type=["json"],
    accept_multiple_files=True
)

if files:
    frames = []

    for file in files:
        raw = pd.read_json(file)

        if "ms_played" in raw.columns:
            raw = raw.rename(columns={
                "ts": "Date",
                "master_metadata_album_artist_name": "Artist",
                "master_metadata_track_name": "Track",
                "ms_played": "Milliseconds"
            })

        elif "msPlayed" in raw.columns:
            raw = raw.rename(columns={
                "endTime": "Date",
                "artistName": "Artist",
                "trackName": "Track",
                "msPlayed": "Milliseconds"
            })

        required = ["Date", "Artist", "Track", "Milliseconds"]

        if all(col in raw.columns for col in required):
            frames.append(raw[required])

    if not frames:
        st.error("No compatible streaming history files found.")
        st.stop()

    df = pd.concat(frames, ignore_index=True)
    df["Date"] = pd.to_datetime(
        df["Date"], errors="coerce", utc=True
    ).dt.tz_convert(None)

    df["Minutes"] = pd.to_numeric(
        df["Milliseconds"], errors="coerce"
    ) / 60000

    df = df.dropna(subset=[
        "Date", "Artist", "Track", "Minutes"
    ])

    st.success("Spotify listening history loaded!")

else:
    df = demo_data()
    st.info("Demo mode — upload your Spotify data to personalize.")

if df.empty:
    st.warning("No listening records are available.")
    st.stop()

# Date filter
dates = st.sidebar.date_input(
    "Date range",
    value=(df["Date"].min().date(),
           df["Date"].max().date())
)

if len(dates) != 2:
    st.stop()

df = df[
    (df["Date"].dt.date >= dates[0]) &
    (df["Date"].dt.date <= dates[1])
]

# Key statistics
col1, col2, col3, col4 = st.columns(4)

col1.metric("Listening Hours",
            f"{df['Minutes'].sum() / 60:,.1f}")

col2.metric("Listening Events", f"{len(df):,}")

col3.metric("Unique Artists", df["Artist"].nunique())

col4.metric("Unique Tracks",
            df[["Artist", "Track"]].drop_duplicates().shape[0])

# Top artists
artists = df.groupby("Artist", as_index=False)["Minutes"].sum()
artists = artists.nlargest(10, "Minutes")

# Top tracks
tracks = df.groupby(
    ["Artist", "Track"], as_index=False
)["Minutes"].sum()

tracks = tracks.nlargest(10, "Minutes")
tracks["Song"] = tracks["Track"] + " — " + tracks["Artist"]

left, right = st.columns(2)

with left:
    st.subheader("Top Artists")

    fig = px.bar(
        artists, x="Minutes", y="Artist",
        orientation="h",
        color_discrete_sequence=["#1DB954"]
    )

    fig.update_yaxes(autorange="reversed")
    st.plotly_chart(fig, use_container_width=True)

with right:
    st.subheader("Top Tracks")

    fig = px.bar(
        tracks, x="Minutes", y="Song",
        orientation="h",
        color_discrete_sequence=["#1DB954"]
    )

    fig.update_yaxes(autorange="reversed")
    st.plotly_chart(fig, use_container_width=True)

# Monthly listening trends
st.subheader("Monthly Listening Activity")

monthly = df.groupby(
    pd.Grouper(key="Date", freq="MS")
)["Minutes"].sum().reset_index()

fig = px.area(
    monthly,
    x="Date",
    y="Minutes",
    color_discrete_sequence=["#1DB954"]
)

st.plotly_chart(fig, use_container_width=True)

# Data table
with st.expander("View listening records"):
    st.dataframe(df)
