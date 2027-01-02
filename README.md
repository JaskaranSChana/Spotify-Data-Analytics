# Soundprint — Music Listening Analytics

An independent, privacy-aware music-history explorer. Built for a data science portfolio, Soundprint transforms Spotify streaming-history exports into an interactive analytical workspace, with a clearly labeled synthetic demo for visitors.

[Launch the live dashboard](https://jaskaran-spotify-analytics.streamlit.app/) · [Source repository](https://github.com/JaskaranSChana/Spotify-Data-Analytics)

> Demo data, artist names and track names are fictional. This is not an official Spotify product. Actual export compatibility still needs confirmation against a real user export.

## Overview design

The Overview source selector switches between fictional demo, imported history, and a count-based ListenBrainz snapshot. Demo and ListenBrainz views do not delete a loaded import; changing the demo/import source resets its selection and personalized results. The original demo and imported Overview has four primary metrics, a Daily/Monthly listening chart, grouped insights, artist and track rankings, and period comparisons. A clearly labeled fictional demo is available without an account, and the responsive sidebar uses the existing keyboard-accessible Streamlit radio navigation with Material icons.

## Listening activity design

The activity page shares Overview's metric cards, charcoal panels, compact chart labels and responsive layout. Busiest weekday and peak listening hour use separate totals from the filtered heatmap in the chosen time zone; tied peaks are displayed together. These describe total minutes, not typical daily averages. Estimated session counts and selected listening time per session retain the original session-gap definition.

## What questions does it answer?

| View | Features |
| --- | --- |
| Overview | Listening time, events, unique artists/tracks, active days, streaks, repeat share, daily and monthly trends, equal-window comparison, top rankings; ListenBrainz recent record counts, UTC date/month trends, weekday counts and rankings |
| Listening activity | Weekday and local-hour heatmap, busiest weekday and peak listening hour by total minutes, estimated listening sessions, weekday totals, session duration distribution |
| Artists & tracks | Ranked lists with proportional bars, Minutes/Events switch, top 5–25 selector, individual artist metrics and monthly history, favorite tracks, aggregate CSV export |
| Discover | History-based Made for you suggestions, manual artist search, artist and track suggestions, and Spotify search links powered by MusicBrainz and ListenBrainz Radio; rule-based listening style, music taste evolution, first-observed artists and monthly discovery, rediscovery of declining past favorites, repeat behavior, concentration, effective artist count, skip/shuffle rate where available, platform and end reasons |
| Data & account | Read-only ListenBrainz recent-listen snapshots, listening-history source, optional-field coverage counts and bars, ZIP/JSON import review and audit, privacy and metric definitions, aggregate CSV exports, confirmed clear or replacement of imported history |

## Technology and architecture

- Python 3.12, Pandas, NumPy, Plotly, Streamlit
- `app.py`: visual presentation, controls, charts and exports
- `listenbrainz_history.py`: bounded, read-only public recent-listen retrieval and count-based summaries
- `recommendations.py`: public artist search, candidate selection, bounded API requests, and response validation
- `analytics.py`: data ingestion, cleaning, time-zone conversion, features, grouping and metrics; deliberately independent of Streamlit
- `.streamlit/config.toml`: theme and file-size settings
- `tests/`: calculation and Streamlit page-execution tests
- `examples/demo_history.json`: small fictional upload fixture
- `.github/workflows/tests.yml`: test automation on push and pull requests

## Run locally on macOS

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
python -m streamlit run app.py
```

The project also works in a compatible Python environment on Linux or Windows (venv activation differs). Open `http://localhost:8501` if the browser does not open automatically.

## Try the importer

Open **Overview** and choose **Explore demo** to try the complete dashboard using fictional data. To try the importer instead, choose **Import listening history**, click **Download sample JSON** to get a fictional fixture (or use `examples/demo_history.json` from the repository), acknowledge the upload notice, upload the sample, then click **Preview history**. The **File requirements and limits** section has the import limits. Check the accepted count, excluded and duplicate rows, date range and available optional fields. Click **Open dashboard** to activate the reviewed data. The fixture has five music events including one private-session event. By default, four events, three artists, three distinct tracks, and about 9.2 listening minutes (displayed as 0.2 hours) should remain. Turning on private-session events reveals all five records, four tracks, and about 12.2 minutes. Turn private-session events off again. In **Artists & tracks**, switch between Minutes and Events and select Harbor Theory to verify its one listening event and one unique track. Rankings use the same filters, with bars scaled to the largest value in each list. Try the 30-second filter to remove the 10-second event. In **Data & account**, check the optional-field coverage and import audit, download filtered CSV aggregates, and choose **Clear listening history**, then **Confirm clear history**, when done. Source management and audit remain available even when no events match the filters. Starting a replacement import for a retained imported history requires confirmation, even while viewing demo data.

### Import your own history (local use recommended)

1. Request **Extended Streaming History** from your [Spotify account privacy page](https://www.spotify.com/account/privacy/).
2. Run Soundprint locally for private listening history. In the importer, acknowledge the notice and choose the downloaded ZIP, or select individual music history JSON files.
3. Click **Preview history**. Common Spotify history filenames inside a ZIP (such as `Streaming_History_Audio_2026_0.json` or `StreamingHistory_music_0.json`) are detected automatically. Other ZIP members, including account profile files, are skipped. Individually selected JSON is checked by its data schema.
4. Review accepted events, invalid/excluded rows, probable duplicates, optional-field coverage and any unreadable files. Only click **Open dashboard** when you are happy with the review. Changing the uploads or withdrawing consent invalidates the preview. The dashboard maintains its existing privacy and other filters.

Each import accepts up to 20 uploads / 80 MiB total, 80 MiB expanded history, 100 history JSON files, 2,000 entries per ZIP, and 300,000 source rows. ZIPs are read in memory without extracting files onto disk; only stored and deflated members are supported. Batches exceeding these limits are rejected entirely. Malformed or unsupported files produce warnings and valid files can still be used after review. Very large archives may need to be reduced to a smaller set of history JSON files; separate imports replace rather than append history. If your archive's naming scheme differs, select the music-history JSON files manually.

There is no automatic Spotify account sync. The importer operates on user-selected exports rather than connecting to Spotify's Web API. Real-world export compatibility still needs local verification.

## Metric definitions and methodological limitations

### Music taste evolution

Discover includes monthly listening-minute shares for up to three highest-minute artists in the selected range, with all selected minutes in each month as the denominator. The diversity line is the effective number of artists (exponential Shannon entropy of all selected artist-minute shares). Months without matching records have undefined values and gaps; edge months may be partial. At least two active months are needed to display trends. All existing date, duration, artist, privacy and timezone filters apply, so results describe the selection, not the listener's complete taste. This analysis uses demo or imported history only.

Compare adjacent 14-, 30-, or 60-day windows ending at the selected end date. Both windows must fit inside the selected dates and have at least 10 selected events on at least three active days. Rising and fading favorites show up to three artists in each direction, ranked by change in listening-time share (percentage points). A change must be at least 3 percentage points, with at least three artist events in the higher-share window. A missing artist in an otherwise eligible window has zero share of those records. These descriptive thresholds are project choices, not statistical significance tests. A rise in share can occur even with lower total minutes. No genre, mood, or preference is inferred.


- Listening time is milliseconds played ÷ 60,000. Displayed hours are minutes ÷ 60. Listening events are normalized positive-duration records of at most 24 hours, not Spotify's official qualified-stream metric.
- Timestamps are event ends in UTC. Local dates and hours derive from the selected time zone; minutes are attributed to the end time, not allocated across bins for long events.
- Unique tracks use the Spotify track URI when available and normalized artist/title otherwise. Avoid combining overlapping standard and extended exports; track identity is imperfect across formats.
- Probable duplicate records match timestamp, artist, title and played duration. Ordinary repeated plays at different times remain.
- Sessions use estimated start time (`event end − played duration`) and a selectable idle gap. Session KPIs are for sessions represented in the filter, and durations sum only selected events.
- Repeat share is the percentage of selected events whose track occurs more than once in the selected period. Top-five share is the fraction of selected listening minutes attributable to its five leading artists. Effective artist count is the exponential of Shannon entropy of artist time shares: one for complete concentration, and N for N equally listened-to artists.
- Discovery refers to the first observed artist event in the eligible imported history. It does not assert a true first-ever discovery.
- Discover lists up to five artists first observed in the eligible history during the selected date range who have at least one matching filtered event; their displayed minutes use the selected filters.
- Listening style is a descriptive rule, not a personality assessment or ML prediction. It requires at least 30 selected events and 7 active days. Repeat-track event share of 75% or higher is The Loyal Listener; 35% or lower is The Variety Seeker; between those values is The Mix Maker.
- Rediscover favorites compares the last two adjacent 30-day calendar windows entirely within the selected date range. Each needs at least 3 active listening days. An earlier top-five artist by time qualifies with at least 10 minutes and 3 events across 2 days in the earlier window and at least a 25% drop in minutes in the latest window. Results are ordered by earlier listening minutes, not predicted preference. Incomplete history or changes in overall listening can affect this comparison; it does not prove a change in taste.
- Skip and shuffle rates divide true flags by known flags only; standard history might omit these fields. Known private sessions are excluded by default, but missing privacy flags are not proof of public listening.
- Standard history may not reliably distinguish music from other media. Extended music events missing track/artist metadata are excluded.
- Genre, mood, audio-feature analysis, global listener percentile and official Spotify Wrapped scores are not calculated: the export alone cannot reliably provide them.
- Manual artist recommendations use a manually selected public artist, not the imported history. They are available without loading any history. The Similar, Balanced and Explore controls select the easy, medium and hard modes of ListenBrainz Radio; results can overlap. The app extracts unique artist identities from the returned recording candidates, removes the seed, and lists up to eight names alphabetically. The app also resolves up to one returned recording ID per suggested artist in a bounded ListenBrainz metadata batch, using exact recording IDs, the actual credited names and recording titles. Only unresolved IDs fall back to a MusicBrainz recording search. It omits unavailable details, duplicate title/credit pairs, and the seed recordings; artist suggestions and previously resolved tracks remain available if the recording lookup fails. Temporary API errors are retried automatically, with at most three attempts per request, increasing delays, and respect for Retry-After and ListenBrainz quota-reset headers. The primary metadata request uses at most two attempts before the MusicBrainz fallback. Retry songs requests only unresolved recording IDs, without generating new artist suggestions. Successful public recording metadata is cached in memory for up to 24 hours (at most 512 recordings per process); failures are not cached. Spotify search links use the public artist name or track title plus artist credit; exact Spotify IDs and catalog availability are not verified. Manual discovery does not calculate similarity scores, exclude previously heard artists or tracks, or generate music. Coverage varies and either external service can be unavailable.

- **Made for you:** choose up to three of the six most-listened-to eligible artists in the filtered imported history and confirm their MusicBrainz identities. The demo never sends fictional names. Combine Balanced radio candidates from each confirmed seed and prioritize the candidates by summed listening minutes of their related seeds, with deterministic tie-breaking. Exclude exact normalized artist names and credited artist–title pairs from the full eligible history. Alternate spellings, collaborations and versions may still appear. Up to eight recording IDs are resolved per generation; incomplete service responses and small results are possible. This is explainable, rule-based personalization, not an AI model or a match-probability score.


## ListenBrainz public profile

In **Data & account**, enter your public ListenBrainz username, acknowledge the data notice, and select **Load recent listens**. No token, password, Spotify connection, or OAuth ownership verification is required. This reads up to 100 recent public listen records using one bounded request; existing shared rate limits and transient retries apply. Only timestamps, artist names and track titles are retained in session memory. Refresh explicitly replaces the snapshot, including deletions in the returned window; it does not paginate the entire history or accumulate records in the background. Failed refreshes keep the previous snapshot, and disconnect clears the profile and snapshot from the session. ListenBrainz listening data is public; don't assume that public records are private data.

The panel shows counts, unique normalized artist names and credited artist/title pairs, top artists by returned listen count, and the latest ten records with UTC timestamps. These are counts of the recent snapshot, not your full history, listening minutes, or skip rate. Select **ListenBrainz** under **Overview → Listening data source** to view recorded listens, unique artist names, unique normalized artist/title pairs, active UTC days, daily or monthly record counts, ranked artists and tracks, and weekday counts. Dates are UTC and only returned records contribute to counts; missing days do not prove inactivity. Source switching retains the normalized import and the public snapshot independently in the session. Other analytics pages still use demo or imported history, not the ListenBrainz snapshot. Imported-history filters do not apply to this count-based Overview, and the public snapshot does not feed history-based recommendations or exports. Full history would require a separate official export workflow and explicit authorization. See the [ListenBrainz core API](https://listenbrainz.readthedocs.io/en/latest/users/api/core.html) and [public data information](https://listenbrainz.org/data/).

## Privacy

For the public deployment use the synthetic demo or a deliberately anonymized fixture. Raw personal history can contain IP addresses, identifiers, timestamps and private-session information. ZIPs can also include unrelated sensitive account files: although the app skips those members, the full archive is uploaded to the server. Streamlit transmits uploaded bytes to the server; using a hosted app is **not** the same as local-only processing. The normalizer selects a limited schema rather than preserving unused fields. No raw history is written to disk by the application or included in its repository. Run locally for sensitive data; review exported aggregates before sharing. Artist discovery sends only the artist name manually entered to MusicBrainz when Search artists is pressed, then the chosen public artist ID and preference to ListenBrainz and up to eight returned public recording IDs to ListenBrainz's metadata API when Find recommendations is pressed. Only unresolved recording IDs are sent to MusicBrainz as a fallback. Clicking a Spotify search link navigates to Spotify with the displayed public names; the app does not query the Spotify API. Made for you sends only the explicitly chosen artist names when Match favorite artists is pressed; confirmed public artist IDs and bounded recording IDs are sent only when Find personalized recommendations is pressed. No raw history rows, listening durations, previously heard track lists, account identifiers or uploads are included in those requests. Known private-session events are excluded even if enabled in global filters; unknown flags cannot identify private events. Search results are session-scoped; only successful public recording titles and credits are shared in a bounded in-memory cache. The app does not persist search results or perform background requests.

## Research and references

- [Spotify: Understanding your data](https://support.spotify.com/us/article/understanding-your-data/) — supported information and extended history fields.
- [Spotify: 2025 Wrapped methodology](https://newsroom.spotify.com/2025-12-05/wrapped-methodology-explained/) — example of how different metrics answer different listening questions; Soundprint uses its own, separately documented calculations.
- [ListenBrainz recording metadata API](https://listenbrainz.readthedocs.io/en/latest/users/api/metadata.html) — batch lookup for public recording titles and artist credits.
- [MusicBrainz artist search](https://musicbrainz.org/doc/MusicBrainz_API/Search/ArtistSearch), [recording search](https://musicbrainz.org/doc/MusicBrainz_API/Search/RecordingSearch), [API rate limiting](https://musicbrainz.org/doc/MusicBrainz_API/Rate_Limiting), and [data licenses](https://musicbrainz.org/doc/About/Data_License) — public artist identities and service requirements.
- [ListenBrainz Radio API](https://listenbrainz.readthedocs.io/en/latest/users/api/core.html) and [ListenBrainz data](https://listenbrainz.org/data/) — public artist candidates.
- [Streamlit: upload behavior](https://docs.streamlit.io/knowledge-base/using-streamlit/where-file-uploader-store-when-deleted) and [theming](https://docs.streamlit.io/develop/concepts/configuration/theming) — hosting/privacy and interface configuration.

## Testing

`python -m unittest discover -s tests -v` verifies units, input formats, privacy-field removal, bad rows, duplicate rows, time zones, sessions, discovery, flags, filters, deterministic demo generation all five demo dashboard pages, the welcome screen, simulated JSON and ZIP uploads, archive limits, cross-file deduplication, review confirmation and invalidation, import errors, and clearing session data. Artist discovery tests simulate service responses, failures, stale results, and explicit user actions without external requests. The GitHub Actions workflow runs the test suite automatically if committed.

## Author

Jaskaran Chana — Data Science student, San José State University.

Developed using an AI-assisted workflow; code is intended to be reviewed, understood, tested and iterated on by the author.

If a Streamlit Community Cloud deployment appears to use an outdated imported Python module after merging, use Manage app → Reboot app to reload all modules.
