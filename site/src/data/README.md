# Derived tables

Aggregate tables produced by `uv run courtdelay build` from the sources below. They contain no
party names, no decision texts and no per-file docket records. Each table carries a
`bias_statement` column; definitions are in `docs/methods.md`, each table carries its vintage; the per-request log (`data/manifest.jsonl`) is kept locally and is not part of this repository.

| Prefix | Source | Licence / terms | Attribution |
|---|---|---|---|
| s1_ | Statistics Canada, Integrated Criminal Court Survey | Statistics Canada Open Licence | "Source: Statistics Canada, tables 35-10-0027/0029/0172-0176. Reproduced and distributed on an 'as is' basis with the permission of Statistics Canada." |
| s3_ | A2AJ Canadian Case Law (Hugging Face) | A2AJ work MIT; upstream court terms (non-commercial, no full-text reproduction) | Rehaag, Wallace & McCarten, "A2AJ Canadian Case Law" (2025), Hugging Face |
| s4_ | Refugee Law Lab, Luck of the Draw III | CC BY-NC 4.0 | Refugee Law Lab, York University |
| s5_ | Supreme Court of Canada statistics | Government of Canada non-commercial reproduction | Supreme Court of Canada |
| s6_ | Court of Appeal for Ontario Annual Report 2023-2024 | Ontario Courts publication | Court of Appeal for Ontario |
| s7_ | Ontario Court of Justice criminal statistics | Ministry of the Attorney General data; the Court disclaims accuracy | Ontario Court of Justice |
| s8_ | Federal Court, Federal Court of Appeal activity summaries | Government of Canada non-commercial reproduction | Federal Court; Federal Court of Appeal |
| s9_ | Commissioner for Federal Judicial Affairs, via the Internet Archive | Government of Canada non-commercial reproduction | Office of the Commissioner for Federal Judicial Affairs Canada |
| s10_ | Federal Court and Federal Court of Appeal public court-file search (census of file records; aggregates only) | Government of Canada non-commercial reproduction (Crown copyright) | Federal Court; Federal Court of Appeal (Courts Administration Service). Durations and counts are our own derivation, not the courts' statistics. |
| link_ | Our linkage of A2AJ decisions to court files (S10) and to Refugee Law Lab dockets (S4): match rates only | As for s3_, s4_ and s10_ | As for s3_, s4_ and s10_ |

Use is non-commercial (inherited from the CC BY-NC and court terms above).

Kaplan-Meier tables (`s4_..._km_by_cohort`, `s10_..._km_by_cohort`): the `p50`, `p75`, `p90` columns
carry Brookmeyer–Crowley 95% limits (`_lo`, `_hi`). An empty `_hi` beside a filled `_lo` means the
data do not yet reach an upper limit (an open interval), not a missing value. An empty estimate,
with both limits empty, means the quantile is not reached or rests on too few files still open.

`source_vintage.json` records, for each open-data source refreshed on GitHub Actions, the fetch date of the data behind the committed tables. `courtdelay build` leaves a source's tables alone when the local copy of that source is older.
