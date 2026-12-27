# ⏱️ Performance dashboard

Inspect saved BlazeMeter results by `test_run_id`.

| Tab | Input under `<test_run_id>/blazemeter/` | Behavior |
|---|---|---|
| Summary | `aggregate_performance_report.csv` and `test-results.csv` | Use the ALL row for cards and samples for the P90 trend. |
| Timeline Report | `test-results.csv` | Show failures, mean response time, hits per second and peak virtual users by minute. |
| Request Stats | `aggregate_performance_report.csv` | Rank request rows by the selected response metric before rounding. Show up to ten and sort within that selection. |

Use the published aggregate values directly. Both CSV files are required. A missing file ends the request with a message identifying the file.

Request Stats preserves the original label, including test-case and step prefixes such as `TC01_S01_Login` and `TC02_TS02_Homepage`. Each metric selects the ten highest values across the full report, breaking ties by label. Click **Request** to sort the selection alphanumerically. Switching the metric recalculates the selection.

During generation, another request for the same uncached run shows Summary and Request Stats immediately. Reopen for charts. Idle intervals have zero observed hits and errors. The charts leave response time and user count undefined for these intervals.
