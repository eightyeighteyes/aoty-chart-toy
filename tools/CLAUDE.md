# tools/: spike results

Measurements from the spikes these tools ran. Each later design cites them.

## 2026 release index (AOTY-13 spike, 2026-11-21)

Tools: `tools/mb_index_dump.py`, `tools/mb_index_crawl.py`, `tools/mb_index_eval.py`.
Output goes to `data/mb_index/`.

- **Search can't page past 500 results.** If `offset + limit > 500`, MusicBrainz returns
  HTTP 400 "Must retrieve at most 500 search results".
- **Paging is unreliable even below 500.** Results with equal scores move between pages: a
  3-page partition came back 4% short.
- **Day ranges overlap.** A partial date `2026-01` matches every day in January, and `"2026"`
  matches the whole year.
- **What does work: split by release-group id range.** Take the whole-year query
  `firstreleasedate:[2026 TO 2026-12-31]` and add `rgid:[lo TO hi]`; UUIDs compare as
  strings. Halve each range until it fits on one page of 100. The ranges don't overlap, so
  the per-range counts must add up to the total, and they did exactly. `aoty.mb_get`
  returns `count`/`offset` for this.
- **Counts:** 2026 has about 159.7k release groups:

  | Type | Count |
  |---|---|
  | Single | 82k |
  | Album | 51k |
  | EP | 21k |
  | No type | 2.7k |
  | Broadcast | 1.1k |
  | Other | 1.2k |

  About 2.1k have only a partial date (`2026` or `2026-MM`).
- **Full search crawl:** 79–84 min and 3,600–3,700 attempts, 42–44% of them 503s. The index is
  41 MB of JSON (9.6 MB gzipped).
  - Two back-to-back crawls (21:15 and 22:40 ET) both returned exactly their range counts, with
    no failed pages.
  - The second crawl contains all of the first, plus 25 new release groups, which is exactly how
    much the count grew. No record changed between the two, so the crawl is repeatable.
- **JSON dump:** `release-group.tar.xz` is 1.24 GB. A new dump comes out twice a week.
  - Download: 14.5 min at 1.4 MB/s from the laptop.
  - Parse: 4.66M records take 8 min of CPU, with a peak RSS of 5.4 GB. This builder holds
    every dated title in memory.
  - Records have type, date, credits and aliases, but **no releases or track counts**.
- **Hit rate, scored against all 1,530 albums M0 looked up:**
  - The dump keymap plus `pick_year` found **568/568** of M0's 2026 albums, with **0**
    false positives.
  - It also found Marmozets "CO.WAR.DICE.", which M0's live search had missed (a null
    there).
  - **A 2026-only index isn't enough.** The crawl and the 2026 subset of the dump both call
    Weezer "Weezer" a 2026 album, because a 2026 release group of that name exists. The
    1994 album only wins when release groups from all years are candidates.
  - That's why `keymap.json` holds every release group, of any year, whose `norm(title)`
    matches a 2026 one: 137k titles, 809k candidates, 173 MB (39 MB gzipped).
- **The dump goes stale quickly.** The crawl found 687 release groups from 2026 that weren't
  in a dump made about 22 h earlier. Only 57% of those are dated within the last 30 days or
  later; the rest are older releases being backfilled. So an index miss doesn't prove an
  album isn't from 2026.
- **Track counts:**
  - The release-group dump doesn't have them.
  - `release.tar.xz` (23 GB, about 5M releases) has per-medium `track-count`, `status` and
    the release group's type and date. A full pass is about 3.5 h, mostly download time at
    1.8 MB/s, plus about 2 h of CPU.
  - A live lookup costs 1.8 s per release group (one `release` search on `rgid:`). That's
    about 36 h for all 72k 2026 Albums and EPs.
- The AOTY-20 index that came out of this is in "Release index (AOTY-20)" below. Track counts stay
  live; if the `mb` lane can't keep up, a weekly `release.tar.xz` pass filtered to the target
  year is the fallback.

## Last.fm data cost (AOTY-11 spike, 2026-11-21, 19 members)

- Year to date, members have 3.4k–34k scrobbles (mean 11.3k), which is 17–170 `getRecentTracks` pages
  at 200 per page. Each page takes about 1 s, so a heavy backfill is 3 min single-threaded. There were
  no error-29 rate limits at 4 req/s.
- **`user.getWeeklyAlbumChart` takes arbitrary `from`/`to`**, not only `getWeeklyChartList` boundaries
  (Sunday 12:00 UTC). Shifted weeks, a calendar month and the current partial week match counted
  scrobbles exactly. It is live, with no lag. **Each response is capped at about 1,000 album rows**
  (`limit` doesn't lift it), so the year-to-date range comes back short. Split any range whose result
  is near the cap.
- **Charts group by album artist; scrobbles carry only the track artist.** Compilations ("Various
  Artists") and featured-artist tracks split into many keys when you count scrobbles. Weekly play totals
  are still identical. Charts match `getTopAlbums`/M0's grouping; counting scrobbles doesn't.
- Charts have album MBIDs (69–83% of rows) but **no images**. Recent tracks have covers for about 94%
  of albums and MBIDs for about 84%. `extended=1` adds nothing for either and makes pages 61% bigger,
  so don't use it.
- The now-playing track is returned even for a pinned window in the past, so drop rows with no `date`.
  A nonexistent user returns error 6. The private-account error (17?) wasn't tested, because no member
  hides their listening.

## Albums of any year: cost (AOTY-115 spike, 2026-12-18, 19 members)

`tools/history_spike.py`, run against all 19 `.env` members from registration (2004–2026) to now.
Both of its controls passed:
- Last.fm: a split 2008 year's chart total equalled its counted scrobbles, 2,120 = 2,120.
- Index: the shards reproduced AOTY-20 on M0's candidates, 1,183 agreeing and 0 disagreeing.

**Last.fm: a whole history is cheap as year ranges.**
- One range chart per year, split on the cap, takes 3 to 371 calls per member; the median is 36. The
  heaviest member, with 520k plays over 22 years, took 371 calls in 8 min.
- Calls take about 1.3 s each, mostly server time. So 0.5 s pacing isn't the limit, and the minutes
  are roughly calls × 1.3 s.
- In sync's weekly store format the same histories would be 51–1,221 calls, up to about 25 min:
  3–10× more. **Settled past years want range buckets** (AOTY-117).
- Back-dated plays before the registration year were negligible: 47 plays, one member.

**Albums: the table grows by about 135k.**
- The 19 histories hold 135,449 distinct albums. Only 19% are in two or more histories.
- Each heavy member still adds 5.6k–26k albums nobody else has. Sharing the table doesn't save much
  across histories, unlike a single year.
- Light members (by plays) add 0.7k–5k albums each.

**Index.** Trusted answers cover 34% of history albums, untrusted 18%, and 48% have no hit. Of the
untrusted, 16.5k are typed Single, 5.7k EP, and 1.6k matched only on an edition-stripped title.

**Lane hours: the per-miss retries dominate.** The model counts MusicBrainz requests at 1.27 s each.
Year searches take a batch of 20 plus one request per miss; track lookups are batched (low) up to
1.8 s per album (high).

| work, on a cold table | year h | track h (low–high) | lane days (high) |
|---|---|---|---|
| every history album (135k) | 24.5 | 2.5–35.3 | 2.5 |
| top 150 per member and listening year (14k) | 1.2 | 0.4–5.5 | 0.3 |

- One heavy member alone is 2–6 year hours plus up to 9 track hours.
- The 64.9k index misses cost one request each: about 23 h of the year searches.

**Track counts: from the dump.** One `release.tar.xz` pass on AWS takes about 3 h (23 GB at 7.6 MB/s,
plus parsing 5.0M records). It costs no MusicBrainz requests, whatever the album count. Doing the same
live is up to 35 lane hours for 70k dated albums. The recommendation is on AOTY-36: live track lookups
only for mb-hot, and the dump for the rest.

**Trusting old years more saves almost nothing.**
- 18.7k untrusted hits are dated 2024 or earlier. Trusting them skips about 0.3 lane hours, because a
  found album shares its batch.
- Where M0's cache had them (a sample leaning recent), 39 agree and 0 disagree.
- The cost is in misses, not in trust.

**Tag pre-warm per past year: cheap, and covers the plays that matter.**
- `tag.getTopAlbums` for one year takes 20 calls and about 1k albums.
- It covered 24% of the members' 2015 albums but 53% of their 2015 plays.
- For 2020 the figures are 13% of albums and 38% of plays.

"Already known" here is M0's local year cache, a weak proxy. The spike didn't read a real `albums`
table, because that needs admin credentials.
