# DFS Ledger

`index.html` is the DraftKings ledger for NFL and NBA. It loads `entries.json`. There is one bankroll, started at $500. The sport filter (All, NFL, NBA) changes net profit, record, cash rate, ROI, the breakdowns, the chart and the log. The bankroll figure stays the combined bankroll.

Open the page through a web server (GitHub Pages, or a local static server). The browser fetches `entries.json` next to `index.html`.

## Entry schema

`entries.json` is a JSON array, oldest data first. One object per entry:

| Field | Required | Meaning |
| --- | --- | --- |
| `id` | yes | Ledger id. The script uses `dk-{contestId}-{entryId}`. |
| `sport` | yes | `NFL` or `NBA`. The page treats a missing sport as NFL. |
| `date` | yes | `YYYY-MM-DD`. |
| `week` | no | NFL week number. |
| `site` | yes | `DK` or `FD`. |
| `slate` | no | Slate label, such as `Sunday main`. |
| `contest` | yes | Contest name. |
| `contestId` | no | DraftKings contest id, stored as a string. |
| `entryId` | no | DraftKings entry id, stored as a string. |
| `contestType` | no | `Single Entry`, `3-max`, `GPP`, or `Cash`. |
| `fee` | yes | Entry fee in dollars. |
| `guarantee` | no | Contest guarantee in dollars. |
| `field` | no | Field size. Optional on older NFL rows. |
| `rank` | no | Finish rank. Optional. Older NFL rows use `place` instead. |
| `place` | no | Legacy finish place. Shown as the rank when `rank` is absent. |
| `percentile` | no | Percent of the field beaten, one decimal from 0 to 100. Optional. |
| `lineupLabel` | no | Short label. The script uses the DraftKings entry name. |
| `lineup` | no | `[{"slot","player"}, ...]` in roster order. |
| `salary` | no | Salary used. |
| `score` | no | Fantasy points. |
| `cashLine` | no | Cash line, score or place. |
| `winnings` | no | Payout received, not profit. Omit while the entry is pending. |
| `payoutInferred` | no | `true` when `winnings` was not a confirmed payout. |
| `result` | yes | `pending`, `cashed`, or `missed`. |
| `notes` | no | Free text. |

Settled profit is `winnings - fee`. A pending entry contributes $0. Bankroll is `500 + settled profit` across every sport.

The script will not append a second row with the same `contestId` and `entryId`.

## Log a contest

Standings exports are DraftKings CSVs with a UTF-8 BOM. Columns used: Rank, EntryId, EntryName, TimeRemaining, Points, Lineup. Later columns are the player-ownership block and are ignored. Field size is the number of rows with an EntryId. Rank is the Rank column. Percentile is `100 * (entries with a strictly lower score) / field size`, rounded half-up to one decimal. Ties are not beaten. A blank Points cell counts as 0. Entry names match the username exactly, or with a ` (n/n)` suffix.

Omit `--payout` to record $0 and set `payoutInferred`. Pass `--payout` when the payout is known. Add `--infer-payout` to flag an explicit payout as inferred. A final contest with payout greater than 0 is `cashed`; otherwise it is `missed`. If TimeRemaining is not 0, the entry is `pending`.

Contest type is inferred from the name: Single Entry, 3-max, Double Up / 50/50 as Cash, otherwise GPP. Classic NFL and NBA lineups are stored in roster order.

```
python3 dfs/tools/log_from_standings.py CSV --username USER --sport SPORT --date YYYY-MM-DD --contest NAME --contest-id ID --fee FEE [--payout DOLLARS] [--infer-payout] [--entries PATH] [--dry-run]
```

```bash
python3 dfs/tools/log_from_standings.py standings.csv \
  --username ptpoker74 --sport NBA --date 2026-12-14 \
  --contest "NBA $12K And-One [20 Entry Max]" --contest-id 198798078 --fee 1
```

The default entries path is `dfs/entries.json` next to this folder. `--dry-run` prints the rows and does not write. Run `python3 dfs/tools/log_from_standings.py --self-test` to check the parser.
