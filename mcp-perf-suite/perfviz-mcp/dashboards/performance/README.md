# ⏱️ Performance dashboard

The first view will reproduce the saved-run BlazeMeter dashboard for run `84264638`.

| Tab | Input under `<run_id>/blazemeter/` | Behavior |
|---|---|---|
| Summary | `aggregate_performance_report.csv` and `test-results.csv` | Use the ALL row for cards and samples for the P90 trend. |
| Timeline Report | `test-results.csv` | Show failures, mean response time, hits per second and peak virtual users by minute. |
| Request Stats | `aggregate_performance_report.csv` | Rank request rows by the selected response metric before rounding. Show up to ten and sort within that selection. |

Use the published aggregate values directly. If samples are unavailable, keep aggregate results visible and explain why the timeline is missing.
