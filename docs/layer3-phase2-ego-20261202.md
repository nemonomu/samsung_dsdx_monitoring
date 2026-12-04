# L3 Ego Lite comparison, 2026-12-02

> **Scope correction:** The L3 screen runs did not establish whether shared format-related paths were called. Keep the measurements as historical observations only; do not treat them as verification within the prohibited-scope restrictions. See [subsequent correction](l3-cross-success-error-20261203.md).

Local isolated PostgreSQL and Django, synthetic fixture; no production database. The screen run's use of shared format-related paths was not established. Three alternating pairs, browser cache and application HTTP cache disabled; operating system and database caches were warm. Candidate included the phase-2 changes and eleven cross-field requests with four concurrent workers. Baseline was phase 2 off. Source observations are in `layer3-phase2-ego-20261202.jsonl` (milliseconds from navigation).

| Run | Phase 2 | Cross-field first text | Cross-field final values | Retailer badges final |
|---|---|---:|---:|---:|
| 1 | off | 332 | 332 | 256 |
| 2 | on | 191 | 488 | 343 |
| 3 | on | 183 | 436 | 251 |
| 4 | off | 388 | 388 | 301 |
| 5 | off | 418 | 418 | 336 |
| 6 | on | 166 | 450 | 242 |

Median final cross-field: 388 ms off, 450 ms on. The candidate first text was the calculating placeholder, not actual data. Median final retailer badges: 301 ms off, 251 ms on. The same visible values appeared in all runs: cross-field partial 301 checked, partial 0 anomalies, error; missing 151 cases, 2 fields, CRITICAL; summary partial 306/305/1. Several subsidiary fixture tables were absent, so this comparison does not establish behavior or speed on complete production data. The split cross-field path is independently disabled unless both `DX_PHASE2_OPTIMIZATIONS=1` and `DX_L3_SPLIT_CROSS_FIELD=1` are set.

## Final flag-path check

After the independent split switch was added, a separate single run for each flag combination produced the following real screen times (milliseconds, warm synthetic fixture). The first-data timestamp excludes the calculating placeholder. All three showed the same values listed above. These are path checks, not a new paired speed study; raw observations are in `layer3-final-flags-ego-20261202.jsonl`.

| Phase 2 | Split | Cross-field requests | First actual values | Final values | Retailer badges final |
|---|---|---:|---:|---:|---:|
| off | off | 1 | 465 | 465 | 372 |
| on | off | 1 | 490 | 490 | 292 |
| on | on | 11 | 692 | 692 | 438 |
