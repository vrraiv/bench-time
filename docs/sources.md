# Sources: verified status, terms, robots, licences

Verification pass run 2026-11-15 through `scripts/verify_sources.py` (every request cached under
`data/raw/verify/` and logged in `data/manifest.jsonl`). `COURTDELAY_CONTACT` was **unset**
during this session, so the User-Agent read `bench-time/0.1.0 (court-delay research; contact not
configured)`; no Tier 2 docket queries were made and no Tier 3 host was contacted in any way
(the client refuses them; see `BLOCKED_HOSTS` in `common/http.py`).

Status legend: **OK** works as described in the handoff · **MOVED** works at a different URL ·
**PARTIAL** works with caveats · **BLOCKED** refused or forbidden · **UNVERIFIED** not yet checked.

Robots summary (re-read from the cached files by final host, 2026-11-16):
- `www150.statcan.gc.ca` (200, text): `Crawl-delay: 2` for `*` → the client now waits 2 s.
  `www.statcan.gc.ca` (200): standard Drupal file, nothing relevant.
- `www.scc-csc.ca` (200): disallows only two case documents and `/cso-dce/`.
- `www.ontariocourts.ca` (200, 1,299 bytes, `User-agent: *` only, no crawl-delay): disallows
  `/decisions/`, `/coa/en/*`, `/search/`, `/statisticslogs/`, `/coafiles/`, `/scj/files/archive/`
  etc. Checked with the stdlib parser: `/ocj/statistics/`, `/ocj/files/stats/…` and
  `/coa/files/annual-reports/…` are allowed.
- `huggingface.co`, `www.a2aj.ca` (200): `Allow: /`. The client uses 1 s for Hugging Face and the
  4 s default for `api.a2aj.ca` (published limit 1,000 requests/hour; we made 3 requests).
- `api.a2aj.ca` (200): Cloudflare "content signals" boilerplate with no explicit values; the API
  description itself prohibits systematic scraping.
- **No robots.txt at all (HTTP 404 HTML error pages)**: `www.fct-cf.ca`, `www.fca-caf.ca`,
  `www.tcc-cci.ca`, `www.fja.gc.ca`, `www.fja-cmf.gc.ca`, `www.cas-satj.gc.ca`,
  `web.archive.org`. The `*.gc.ca` court hosts redirect to the `.ca` hosts first. Absence of a
  robots file means no stated restriction, not an explicit allowance; we keep 4 s per host.
- `collections.ola.org/robots.txt` redirects to the library's discovery UI (HTML), i.e. none.

The Tier 3 blocklist entry for the Ontario Courts Public Portal uses the hostname
`ontariocourts.on.ca`, which is an **unverified guess** (we did not look it up, to avoid any
request); add the real hostname once the owner confirms it.

---

## Tier 1

### S1 — StatCan Integrated Criminal Court Survey (WDS) — **OK**

- **Method since 2026-11-23:** one request per table, the direct zip
  `GET https://www150.statcan.gc.ca/n1/tbl/csv/{pid}-eng.zip`. Title, reference period, archive
  status and dimensions come from `{pid}_MetaData.csv` inside the zip; the release time is the
  zip's `Last-Modified` header (e.g. 35-10-0029: Thu, 01 Oct 2026 12:30 GMT = 08:30 ET release).
  WDS is no longer called. A 200 response that is not a zip is treated as an outage page: logged
  to the manifest, never cached, retried after 30/60/90/120 s (5 attempts), then the fetch fails.
  `latest_cached_zip` skips any non-zip file. First run 2026-11-23: 9 outage pages over 10
  tables, all recovered on retry.
- Original endpoints (2026-11-15, no longer used): `POST https://www150.statcan.gc.ca/t1/wds/rest/getCubeMetadata`
  (body `[{"productId": 35100029}]`, 8-digit PID) and
  `GET https://www150.statcan.gc.ca/t1/wds/rest/getFullTableDownloadCSV/{pid}/en`, which returns
  `{"status":"SUCCESS","object":"https://www150.statcan.gc.ca/n1/tbl/csv/{pid}-eng.zip"}`.
  The zip holds `{pid}.csv` (long format; `REF_DATE, GEO, DGUID, <dimensions…>, UOM, …, VALUE,
  STATUS`) and `{pid}_MetaData.csv`.
- 35-10-0029-01 metadata: "Adult criminal courts, cases by median elapsed time in days",
  1994–2024 (fiscal years), 133,152 series, released 2026-10-01, status CURRENT.
- Format: CSV in zip. Licence: [Statistics Canada Open Licence]
  (https://www.statcan.gc.ca/en/terms-conditions/open-licence) (the handoff's "Open Government
  Licence" is the wrong name; attribution required). Request spacing 2 s per robots.txt.
- Surprise: the WDS user guide moved to `https://www.statcan.gc.ca/en/developers/wds/user-guide`.
  Whole-table download is far cheaper than per-vector calls; we filter Canada/Ontario locally.
- Data note: see S1 section at the bottom once fetched.
- **Outage 2026-11-23 (applies to S1 and S2):** from at least 02:45 to 07:00 local, every
  www150.statcan.gc.ca URL (WDS metadata, the zip locator and the direct zip) answered **200 OK**
  with StatCan's "We're sorry! The website is currently unavailable" HTML page (93,457 bytes). The
  site also failed to load in the owner's browser, so this was a site-wide outage, not a block.
  StatCan's notice announced maintenance for Saturday 2026-11-21, 07:00-12:00 ET; it apparently
  overran. At 07:04 on 11-23 the site was back but intermittent: 2 of 4 S2 zip requests and 1
  metadata request still got the outage page, the rest succeeded (looks like some servers behind
  the load balancer were still down). The
  Sunday refresh's S1/S2 steps failed on it (JSON parse error); published tables are unchanged.
  Those outage pages are now cached as 200 responses under `data/raw/s1_statcan_iccs/` and
  `data/raw/s2_statcan_civil/`; a later `fetch s1|s2 --refresh` replaces them. The owner reports
  StatCan reliability problems through the week of 2026-11-16 in other repos (SDMX unreliable,
  per-series WDS calls more reliable than whole tables, direct zip URLs working).

### S2 — StatCan Civil Court Survey (WDS) — **OK**

- 35-10-0112-01 and 35-10-0114-01 both resolve through `getFullTableDownloadCSV`. Same mechanics
  and licence as S1. Fetched and tidied (see data note); denominators only, not yet used.

### S3 — A2AJ Canadian Legal Data — **PARTIAL (use parquet, not API)**

- API: `https://api.a2aj.ca/` root is 404; `/docs` (Swagger) and `/openapi.json` work.
  Endpoints: `GET /search` (max `size` 50, **no pagination parameter**), `GET /fetch` (full text
  by citation), `GET /coverage`. Rate limits 1,000 req/h and 5,000 req/day per IP.
  **"Systematic scraping prohibited: for bulk access, see https://a2aj.ca/data/".** So the API
  is unusable for a census; it is fine for spot checks only.
- Bulk: Hugging Face dataset `a2aj/canadian-case-law` (public, ungated, format parquet,
  `lastModified` 2026-11-15). Layout is one file per court: `SCC/train.parquet` (366 MB),
  `ONCA/train.parquet` (185 MB), `FC/train.parquet` (855 MB), `FCA/train.parquet` (145 MB),
  `TCC/train.parquet` (207 MB). Row counts (dataset card): SCC 10,900 (1877–2026); FCA 7,838
  (2001–); ONCA 24,298 (1998–); FC 36,156 (2001–); TCC 8,149 (2003–).
- Schema: `dataset, citation_en/fr, citation2_en/fr, name_en/fr, document_date_en/fr (decision
  date), url_en/fr, scraped_timestamp_en/fr, unofficial_text_en/fr, cases_cited_*,
  cases_citing_*, citing_cases_count, upstream_license`. **No hearing-date, judge or file-number
  fields**: these must be parsed from the text header, as the handoff anticipated.
- **Licence differs from the handoff.** The dataset card says A2AJ's own work is **MIT**, and
  "users must also comply with upstream licenses found in the `upstream_license` field …
  [which] may include limits on commercial use". So the binding terms are the per-row upstream
  court terms, not a blanket CC BY-NC 4.0. We will treat every row as non-commercial,
  attribution-required, not-to-be-indexed until the `upstream_license` values are tabulated
  (first S3 task), and we still publish derived fields only.
- `https://www.a2aj.ca/` is up (robots allow-all).
- **Closing page (added 2026-11-25, on an outside lawyer's tip).** Federal Court, FCA and Tax
  Court texts end with a page of labelled fields (`page_fields`): place of hearing, date of
  hearing, the label naming the judge (which says judgment, order, reasons, assessment of costs,
  or "delivered from the bench"), the date signed ("DATED" / "DATE OF JUDGMENT"), a separate date
  of reasons, and "written representations". Style of cause, appearances and counsel on the
  same page are never read into the output; the judge text is kept as a linking key only.
  Found for 98% of FC and FCA and 96% of TCC decisions (English text, else French). Checks:
  the date signed equals A2AJ's decision date for 99.2% of FC and 98.9% of FCA decisions that
  carry it, but only 88% for the Tax Court (889 differ, median 8 days, spread both ways; not yet
  explained). The page's hearing date equals the one parsed from the opening header for 97.8%
  (FC), 98.1% (FCA) and 92.7% (TCC) of decisions with both. FCA decisions "delivered from the
  bench": 2,088, of which 98.6% are dated the day of the hearing. Place of hearing reads "by
  videoconference" where it was; the Tax Court's page gives only a city, so remote hearings
  cannot be identified there (a handful are noted in the opening header). The page does not
  record when a file ended: "DATED" is the date the decision was signed.
- **Counsel and place (added 2026-11-25).** From the same page's "Appearances" block,
  `counsel_counts` returns counts only (no names): counsel for the first party (applicant,
  appellant, plaintiff), for the other side, for interveners, and whether a party appeared on its
  own behalf. FC and FCA pages give each name and then the side; Tax Court pages give the side
  first. Decisions from 2016: counts found for 97% (FC), 99% (FCA) and 88% (TCC); the side is
  known for 96-99% of counsel; median 2 counsel (FCA 3); a self-represented party in 11% (FC),
  21% (FCA) and 30% (TCC). Name lines joined by "and" or a comma count as two; a firm name on
  its own line would be counted as a person (not measured). `page_place_city`: the city of an
  in-person hearing (none for remote hearings, where the city named is where the judge sat).
  Advice received (2026-11-25): the place in the decision is more reliable than the court
  file's, because registry practice varies. Checks: for Tax Court decisions joined to their
  file, the decision's city equals the file's hearing location in 85% (649 decisions; most
  differences are nearby cities, e.g. Hamilton for Oakville, or Ottawa); for FC and FCA, the
  hearing was in the city of the filing office in 79% (3,108 decisions since 2018).
- **Solicitors of record (added 2026-11-28, pilot).** The block after Appearances lists, for each
  side, the firm or office on the record. `estimate/representation.py` reads it in memory and
  keeps only a representation type per side (private, federal Crown, other public body, legal
  aid or clinic, none). Found for 98.6% (FC), 99.6% (FCA) and 93.1% (TCC) of decisions from
  2016 (all read from English text). A self-represented side is usually left out of the FC/FCA block; Tax Court pages show it
  as blank Name/Firm fields. About 2% of entries are party headings rather than counsel. Method
  and checks: docs/methods.md, "Representation type from the counsel-of-record block".
- **Costs disposition (added 2026-12-01, pilot).** Tax Court decisions open with the formal
  judgment or order, which states the costs disposition ("dismissed, without costs", "costs to
  the Respondent in accordance with the Tariff"). `estimate/costs.py` reads it in memory and
  keeps labels only (who was awarded costs as a role, basis, amount where fixed, kind of
  decision). Read for all but 1 of 1,772 decisions from 2016 (34 from French text). The formal
  title line ("JUDGMENT", "ORDER") is not found in about 3%; where the opening block says
  nothing about costs (about 2%) the closing paragraph of the reasons is read. Method
  and checks: docs/methods.md, "Costs in Tax Court decisions".
- **Dataset expansion (checked 2026-12-02).** The Hugging Face dataset (card "last updated
  2026-11-29") now has 52 folders: besides our five courts, BCCA, BCSC, NSCA, NSSC and other
  Nova Scotia courts, NLCA, YKCA, CMAC, about 15 federal tribunals and about 20 Ontario
  tribunals (the Landlord and Tenant Board has 56,186 decisions, but only from 2025-01-08; most
  Ontario tribunals start in 2026). **Still no Ontario Superior Court or Ontario Court of
  Justice.** Our five courts grew by a few rows each since the 2026-11-15 snapshot (FC +77,
  FCA +14, TCC +10, SCC +3, ONCA +58). **Refresh (2026-12-02):** `fetch()` now reads the
  dataset's `lastModified` (one API request) and downloads a court's file again only when the
  cached copy is older; the new copy is stored beside the old one (vintage = that date) and
  `_parquet_for` uses the most recent.
  Pilots re-run on the refreshed texts (2026-12-02): costs reads 1,781 of 1,782 Tax Court
  decisions (+10, all 2026); gold-set accuracy unchanged. Representation: 19,092 decisions
  (+99, mostly 2026); rule accuracy unchanged; the retrained model's weighted accuracy on
  the gold set moved from 99.2% to 99.1% (one more rule-unknown entry wrong, within the
  CI). No published table changed. Earlier metrics kept as `*_metrics.before_refresh.json`.
- **All folders taken (owner decision 2026-12-02).** `fetch()` now lists the dataset's folders
  (one tree-API request) and downloads every `train.parquet`: 52 folders, 4.55 GB. Only our
  five courts and RPD/RAD/RLLR/SST are parsed; the other 43 are kept raw until a research
  question needs them. Same CC BY-NC 4.0 + `upstream_license` terms. Rows and decision-date
  range (2026-11-29 release): appeal courts BCCA 14,801 (1999-), NSCA 4,766 (1993-),
  NLCA 988 (2009-), YKCA 282 (2000-), CMAC 157 (2001-); trial courts BCSC 52,693 (2000-),
  NSSC 9,326, NSPC 1,627, NSSM 1,680, NSFC 323 (to 2023); federal tribunals CITT 5,385,
  TMOB 3,747, FPSLREB 3,498, CHRT 1,226, CIRB 1,209, OHSTC 811 (to 2025-03), CT 645,
  TATC 543, CART 539, SCT 44, PSDPT 33; Ontario Landlord and Tenant Board 56,186
  (2025-01-08 to 2026-08-04), Social Benefits Tribunal 2,290 (from 2026-04), Law Society
  Tribunal 1,768 + 252 appeals (from 2016), Human Rights Tribunal 789 and Licence Appeal
  Tribunal 762 (from mid-2026), OIC 350 (from 2019), and 16 small Ontario tribunals with
  under 60 decisions each, all from 2025-2026. One `NS-unknown` row. Still no ONSC or ONCJ.
- **Tribunals added (owner approval 2026-12-02): RPD, RAD, RLLR, SST.** These are the
  tribunals the Federal Court (IRB) and the Federal Court of Appeal (Social Security Tribunal)
  review. Same `upstream_license` notice as the courts on every row. Derived fields only, in
  `tribunal_meta.parquet`: citation, decision date, URL, text lengths, the tribunal's own file
  numbers (IRB `TB9-12345`, SST `GE-25-220`), hearing date(s) after an explicit hearing-date
  label, and for SST the division, the form of hearing and the result line. No names. Counts and
  parse rates: RPD 6,729 (2002–2020; file number 97.9%, hearing date 86.7%), RAD 14,216
  (2013–2025; 99.8%; hearing date 1% because the RAD decides almost all appeals on paper), RLLR
  1,044 (2019–2024; 99.8%), SST 18,118 (2013–2026; 98.5%; hearing date 31%: General Division
  55%, Appeal Division 12%). SST division comes from the file-number prefix (AD = Appeal; GE, GP,
  GT = General), because recent citations ("2025 SST 290") no longer name it. Selection: these
  are the decisions the IRB and the SST chose to publish, not all their decisions (RPD stops in
  2020). **Linkage to our court files:** FC decisions rarely name the IRB file (0.6%), but **the
  FC registry entries often do**: 82,777 of 218,639 S4 immigration dockets (38%) carry an
  IRB-format file number, and 12,973 (5.9%; 10–16% of the 2014–2020 filing cohorts) match an
  IRB decision we hold (RAD 6,450, RPD 6,527, RLLR 12). Exact file-number matches, not yet
  spot-checked. In the S10 sample, 736 of 5,006 IMM files (15%) carry an IRB number. FCA:
  0.6% of decisions cite an SST file number, 2.9% since 2016 an SST neutral citation, and 27 of
  7,133 FCA dockets name an SST file, so SST linkage to our files is thin.
- **IRB link tables (built 2026-12-02).** S4 and S10 now keep `irb_file_numbers` (IRB numbers
  named in the registry entries; `common/tribunal.py`). `estimate/linkage.irb_links` joins them to
  the tribunal decisions: `data/processed/links/irb_fc_s4_docket.parquet` and
  `irb_fc_s10_docket.parquet` (one row per court file x IRB decision), with
  `gap_days` = court filing date minus tribunal decision date and `status` plausible (0–75 days),
  filed_before_decision or filed_late. S4: 83,271 dockets name an IRB file; 13,045 link to a
  published IRB decision, 11,376 plausibly (RAD 5,712 and RPD 5,673 plausible pairs; median gap
  26 days, 10th percentile 18, consistent with the 15-day filing limit in IRPA s. 72(2)(b) plus
  time for notice; the limit is from memory, not checked this session). The implausible pairs
  (about 14%) probably name another stage or a related claimant's file (inferred, not checked).
  **Privacy (owner decision 2026-12-02):** the IRB publishes these decisions without the
  claimant's identity, and a Federal Court file number leads to a named applicant, so the join
  could re-identify claimants. The join stays in `data/processed/` for research use only;
  nothing from it is published, and the research log does not describe it in detail. S10 (IMM from
  2022): 650 files name an IRB file, 25 link (20 plausible), because the RPD set stops in 2020 and
  the RAD set in October 2025. Rates by filing year: `link_irb_fc_{s4,s10}_match_rates`, held back
  until a hand check of a sample of pairs.

### S4 — Refugee Law Lab "Luck of the Draw III" — **OK**

- `refugee-law-lab/luck-of-the-draw-iii`: public, ungated, single `train.parquet` (195 MB),
  last modified 2024-01-25. Licence **CC BY-NC 4.0** (confirmed in card).
- Fields: `citation` (docket no. IMM-#-YY), `year`, `name` (style of cause: **drop at parse**),
  `date_filed`, `city_filed`, `nature`, `class`, `track`, `documents` (list of
  `{RE_NO, DOCNO, DOC_DT, RECORDED_ENTRY}`), `source_url`, `scraped_timestamp`. All FC
  immigration dockets filed 1997–2022 as of November 2022. Fetched and parsed (see data note).

### S5 — SCC Year in Review / statistics — **MOVED**

- Every handoff URL under `/review-revue/…aspx` and `/case-dossier/stat/` now 200-redirects to the
  home page (soft 404). The site was reorganised:
  - Index: `https://www.scc-csc.ca/about-apropos/work-travail/review-retro/`
  - **Statistical summaries (HTML tables):** `…/review-retro/stat-{2020…2025}/`. Each is one
    table "Annual Supreme Court of Canada statistics by category" covering an 11-year window
    (stat-2020 = 2010–2020; stat-2025 = 2016–2025), including the rows
    *Average time lapses (in months)*: leave filing → leave decision; leave granted (or notice of
    appeal as of right) → hearing; hearing → judgment. Also leave counts, appeals heard,
    judgments, "appeals standing for judgment at year end" (a reserve stock).
  - Year in Review narrative: 2021–2023 at `/review-revue/{year}/index-eng.html` (no tables),
    2024–2025 at `…/review-retro/{year}/`; 2020 as PDF `/review-revue/2020/yr-ra2020-eng.pdf`;
    2025 PDF `/pdf/YIR_2025_EN.pdf`.
- Coverage: **2010–2025** from the live HTML pages, extended to **2002** from the Court's former
  `case-dossier/stat/cat5` page as captured by the Internet Archive on 2013-10-01 (see data note).
  1990s PDFs (the handoff mentions 2003–2017 PDFs on the LAC archive) were not pursued.
- Terms: `https://www.scc-csc.ca/resources-ressources/terms-avis/` — standard Government of
  Canada non-commercial reproduction permission. Averages only; no distributions.

### S6 — ONCA Annual Report — **OK (one edition)**

- Current report: `https://www.ontariocourts.ca/coa/files/annual-reports/2023-2024-EN.pdf`
  (92 pages; covers calendar 2023 and 2024). Listed on
  `…/coa/about-the-court/archives/#Annual_Report` alongside 2009–2013 reports (HTML + PDF).
  The handoff's "July 2026, first in over a decade" description does not match what is posted:
  the file is titled 2023-2024. Whether a 2025 report exists is **UNVERIFIED**.
- Page 70 ff: "Appeal Timelines" — average days filing→scheduling readiness, readiness→hearing,
  hearing→decision, by filing year 2014–2024, for Civil, Criminal (excluding inmate) and Inmate
  appeals. The charts on pp. 70–73 have no numbers in the text layer, but the same series are
  printed as tables in the statistical appendix (pp. 88–91) and are parsed from there. Criminal
  tables exist (answering the handoff's question).
- Terms-of-use page linked in the handoff (`/en/terms-of-use/`) is gone ("page has moved");
  no site-wide terms page found yet. Court publications → treat as Crown copyright, non-commercial.

### S7 — OCJ Court Statistics — **PARTIAL (coverage starts 2012)**

- `https://www.ontariocourts.ca/ocj/statistics/` lists Criminal, Family and Provincial Offences
  statistics. File pattern `https://www.ontariocourts.ca/ocj/files/stats/{crim|fam|poa|bail}/{YYYY}/
  {YYYY}-{Offence-Based|Clearance-Rate|Disposition-Rate}-{Criminal|Youth}.{pdf|xlsx}`.
  **2012–2019 are PDF; 2020–2026 are XLSX** (much easier to parse). Periods: calendar years to 2019, April–March fiscal years from 2020; the
  2026 files cover April 2025–March 2026.
  Criminal series: Offence-Based (cases received/disposed, average appearances and days to
  disposition, trial rate), Clearance Rate (two-year files), Disposition Rate (% disposed by
  months elapsed, average appearances/days). Bail 2015–2026. Family and POA counts too.
  100 PDFs + ~100 XLSX in total.
- Pre-2012 (`collections.ola.org` series 283147 and 108774): every URL tried
  (`/ser/283147`, `/ser/283147/2010.pdf`, `/mon/`) redirects to the Legislative Library's
  Primo discovery UI (`librarysearch.ola.org`, JavaScript app, `noindex`). The old static
  collection URLs appear to be gone; **pre-2012 OCJ panel is BLOCKED until a direct document URL
  pattern is found** (possibly via Wayback or the library's permalinks). The handoff's
  "2000–2026 panel" is therefore 2012–2026 for now.
- Disclaimer on the page: data are MAG's; the court disclaims accuracy. Expect definition breaks
  (the page itself warns bookmarks/regions change).

### S8 — Federal court workload tables — **MOVED (all three courts)**

- **FC**: handoff URLs on `fct-cf.gc.ca` 404 or redirect to `www.fct-cf.ca`. Statistics index:
  `https://www.fct-cf.ca/en/pages/about-the-court/reports-and-statistics/statistics`. Quarterly
  "Activity Summary" pages exist for **every quarter 2003–2026** at
  `…/reports-and-statistics/statistics-{march-31|june-30|september-30|december-31}-{YYYY}`
  (one HTML table: subject matter × proceedings commenced, dispositions, pending at quarter end;
  recent pages add pending-share comparisons and leave-granted counts; September 2007 and June
  2021 are missing from the index; 2003 pages label the total "TOTAL TRIAL DIVISION"). Plus a historic workbook `FC-CF_2003-2025_Historic-Stats-Historiques.xlsx`
  (one sheet: new proceedings by year, total/immigration).
- **FCA**: `https://www.fca-caf.ca/en/pages/about-the-court/statistics` works (handoff URL
  correct). One page, ~50 tables: cumulative year-to-date commenced/dispositions/pending by
  subject matter for each quarter from 2019 to Q2 2026.
- **TCC**: `tcc-cci.gc.ca` paths 404; site is `www.tcc-cci.ca`. Statistics at
  `https://www.tcc-cci.ca/en/pages/about/reports-and-statistics`: a single workload table
  (proceedings instituted, judgments processed, files heard, recorded entries, total
  dispositions) for 2018-19 to 2022-23 only. The handoff's **status-at-March-31 table (not
  perfected / perfected / reserved / awaiting timetable / scheduled) was not found** on the site;
  it may live in the Courts Administration Service annual reports. **UNVERIFIED.**
- **CAS**: `cas-satj.gc.ca/en/publications/...shtml` paths 404. Annual reports are now at
  `https://www.cas-satj.gc.ca/en/pages/publications/ar/annual-report-{YYYY}-{YYYY}` (HTML; the
  2022-23 page has a "Part III: The Courts we serve — statistics at a glance" section with 8
  tables for FCA, FC, CMAC, TCC). Older PDF links listed on the TCC page
  (`/en/publications/ar/2013-14/…pdf` etc.) return **404** — the PDFs moved or were removed.
  Coverage of the HTML reports (which years exist) **UNVERIFIED**.
- Terms (FC/FCA/TCC "Important Notices"): Crown copyright; non-commercial reproduction permitted
  without charge; no anti-automation clause found. Fine for Tier 1 statistics pages.

### S9 — Federal judicial complement and vacancies — **OK**

- Live page: `https://www.fja.gc.ca/appointments-nominations/judges-juges-eng.aspx` (also served
  identically from `www.fja-cmf.gc.ca`). Heading "NUMBER OF FEDERALLY APPOINTED JUDGES AS OF
  NOVEMBER 1, 2026"; 15 `<table class="width95">` each with a `<caption>` (Canada, Alberta, …,
  Ontario, …, Total). Columns: Court, Total Number of Judges in Office, Supernumeraries,
  Grand Total, Total Number of Women Judges, Number of Current Vacancies. Canada table rows:
  Supreme Court, Federal Court of Appeal, Federal Court, Tax Court of Canada. Ontario rows:
  Court of Appeal, Superior Court of Justice, Family Court.
- Wayback CDX (`https://web.archive.org/cdx/search/cdx?url=…&output=json&fl=timestamp,original,
  statuscode,digest&collapse=timestamp:6`) works; `collapse=timestamp:6` gives one capture per
  month. Capture counts with status 200:
  - `fja.gc.ca/…/judges-juges-eng.html` (older URL): 46 months, 2009-06 → 2026-05 (sparse
    before 2017).
  - `fja-cmf.gc.ca/…/judges-juges-eng.aspx`: 65 months, 2015-10 → 2026-08.
  - `fja.gc.ca/…/judges-juges-eng.aspx`: 13 months, 2015-08 → 2018-06.
  Union ≈ 100 distinct months over 2009–2026, with real gaps (e.g. 2016 only on fja-cmf; 2021
  thin). Snapshot timestamps are recorded per row. Pre-2015 HTML layout likely differs; parser
  must be caption/heading tolerant.
- Terms: `https://www.fja.gc.ca/notices-avis/index-eng.html` — Government of Canada
  non-commercial reproduction permitted.

---

## Tier 2 (landing and notice pages only; no docket queries made)

### S10 + S11 — Federal Court and FCA dockets — **CENSUS COMPLETE 2026-11-19**

- Landing page `https://www.fct-cf.ca/en/court-files-and-decisions/court-files`. Its scripts
  (`/Content/js/pages/courtfiles.js`, `/Content/js/base/data.js`, read 2026-11-16) call JSON
  endpoints on the same host. One court-number search box serves both courts: `division=t` is the
  Federal Court, `division=a` the Federal Court of Appeal, so **S11 uses the same system as S10**.
  Per file: `GET /CourtFilesAndDecisions/proceedingQueriesAddInfo?division=&courtnumber=` (file
  information) and `GET /CourtFilesAndDecisions/proceedingQueriesRE?division=&courtnumber=`
  (recorded entries): **two requests per file**. Other endpoints exist for party-name search,
  related cases and public party lists; we do not use them.
- robots.txt: none (404). Important Notices: Crown copyright, non-commercial reproduction
  permitted; no clause on automated access. The 2022 online-access notice and user guide concern
  downloadable documents and confidentiality; they set no conditions on automated queries.
  Responses include party names: kept only in the local raw cache, dropped at parse.
- Plan (owner decision 2026-11-16): FCA census, FC general (T-) census, FC immigration sample of
  1,000 per filing year from 2023. At 4 s per request this is roughly: FCA 2010–2026 ≈ 15 h,
  FC general 2018–2026 ≈ 2–3 days, IMM 2023–2026 ≈ 9 h, plus misses at the end of each year.
  Implementation: `sources/s10_fc_fca_dockets.py`.
- **Run log.** 2026-11-16: pilot of 7 files OK. FCA census started 08:28 local; FCA-2010 complete
  (485 files, numbers probed to 694). At 10:20 the site began serving an **expired TLS certificate**
  (subject CN www.cas-satj.gc.ca, Entrust, notAfter 2026-11-02 23:59:59 GMT; the host is behind Azure
  Traffic Manager, so earlier requests were presumably routed to a backend with a valid certificate).
  The crawl stopped at A-193-11; certificate verification is not bypassed. 1,576 requests made,
  5 non-200. Resume once the certificate is renewed; cached files are not re-fetched.
- **Pre-2022 immigration list sample, 2026-11-22** (owner approval the same day, to test whether
  older files closing explain a gap with the Court's late-2025 dispositions). Stratum
  `IMM-PRE2022`: files the Refugee Law Lab dockets show filed before 2022 and without an ending
  in November 2022 (7,498), drawn in seeded order within four filing-year groups; plan in
  `plan_IMM-PRE2022.json`. 660 files fetched 12:33–13:37 UTC at 3 s spacing, single process;
  677 numbers tried, 17 returned no file; no failed request, no 403, 429 or challenge. Parsed to
  `data/processed/s10/imm_pre2022.parquet`, apart from the census and yearly samples. Result in
  `docs/methods.md`.
- **Crawl complete 2026-11-19 06:27** (resumed after the certificate was renewed; 3 s spacing on
  this host by owner approval 2026-11-16; interrupted twice on 2026-11-18 by a low-memory kill and
  a reboot, resumed from cache). No 403, 429 or challenge at any point. Parsed: 34,406 files and
  835,570 recorded entries. FCA `A` 2010–2026: 6,492 files. FC general `T` 2018–2026: 23,886
  files (1,954 / 1,816 / 1,289 / 1,734 / 2,457 / 2,523 / 3,261 / 4,464 / 4,388 by year). FC
  immigration sample 2023–2026: 4,028 files. (Counts before 2026-11-19 07:28, when 2,116 files with a
  confidentiality marker were restored: 36,829 files in all; see `docs/methods.md`.) Cross-check from the decision link:
  of 8,179 in-frame file numbers cited by published decisions, 12 were not found.
- **IMM-2022 overlap sample** (owner approval 2026-11-18): stratum `IMM-2022`, 300 files drawn at
  random, run 2026-11-19 at the same 3 s spacing; finished 07:20, no errors (frame top IMM-13672-22).

### Superior Court of Justice timing: what open data exists (checked 2026-11-19)

- **Civil and family: yes.** Statistics Canada table 35-10-0116 (Civil Court Survey) gives active
  cases by elapsed time from initiation to first disposition, by level of court, for Ontario,
  2005/06 to 2024/25, in five bands (3 months or less, to over 24 months). Table 35-10-0117 gives
  inactive cases by years since initiation. Both now fetched by S2. First look, Ontario superior
  court, general civil: the share over 12 months rose from 15% (2008/09) to 33% (2019/20); family
  stayed near 6%. **Before use:** read the survey's definition of "active" and "first
  disposition"; 2005-2007 look incomplete; active general civil cases double in 2024/25 (133,339
  to 268,178) with 44% over 24 months, which looks like a change in reporting, not in the court.
- **Criminal: no court-level split.** None of the ICCS tables separates superior from provincial
  court (checked the full table list). Table 35-10-0124 has caseload by age of case but ends in
  2018; 35-10-0173 has the share of cases over the Jordan limit, which we already hold.
- **Booking calendars (Tier 3): not available to us.** Calendly's Acceptable Use Policy (effective
  2024-03-08; applies to visitors) prohibits "accessing or searching any part of the Services by
  any means other than our publicly supported interfaces (for example, 'scraping')". Two requests
  made, both to legal pages; no calendar opened. Owner decision 2026-11-19: the only route is
  Courtready agreeing to share its series.

### S13 — Supreme Court of Canada case information — **COLLECTED 2026-11-20 (9,131 files)**

Checked at the owner's request for the leave-application stage of appeal chains. Ten requests in
all (robots, home, the cases landing page, the search page and its script, the access policy, the
terms, two site maps, one case page); nothing parsed or stored beyond the cache.

- **Where the data is.** Each Supreme Court file has a page at
  `https://www.scc-csc.ca/cases-dossiers/search-recherche/{5-digit case number}`: one HTML page
  (about 160 KB for the sample) with a docket table (Date, Proceeding, Filed by), then Parties,
  Counsel, Summary, Filed documents and Webcasts. The docket rows carry the stage events
  ("Hearing of the appeal", "Judgment reserved", "Judgment on the appeal rendered", "Appeal
  closed"). **One request per file.**
- **Listing the files.** `https://www.scc-csc.ca/en/sitemap.xml` lists 42,619 case pages, so the
  frame comes from the court's own site map. The search form on the site is not needed and would
  not be used: it posts to a third-party search service with a site key.
- **Robots** (re-read 2026-11-19): disallows `/*22551`, `/cso-dce/` and two named case
  documents. Case pages are not disallowed. No crawl delay stated.
- **Terms.** Standard Government of Canada non-commercial reproduction. Neither the terms nor the
  Policy for access to Supreme Court of Canada court records mentions automated access. The
  policy says access to a record may be restricted and the restriction recorded on the docket.
- **Not yet verified:** where the page states the court appealed from and the lower-court file
  number (the search form has both fields, so the data exists); how leave-stage events are
  worded; how restricted files appear.
- **Names.** Pages include party and counsel names. As with S10 and S12 they would stay in the
  local raw cache and be dropped at parse.
- **Pilot (owner approval 2026-11-19): 20 random case pages**, no errors. Confirmed: the leave
  stages are standard labels ("Application for leave to appeal", "All materials on application
  for leave submitted to the Judges", "Judgment of the Court on the application for leave to
  appeal", "Close file on Leave"); the leave-judgment entry names the court appealed from, its
  file number, citation and date, and the result; a "Lower court rulings" block gives the same
  for files not yet decided. Leave filing date read for 20 of 20, court appealed from for 20 of
  20, result for all 16 decided. "Certificate (on limitations to public access)" is a routine
  form on every file (60 entries in 20 files) and is counted, not treated as a sealing marker.
  Pages link to other sites, including one we do not use; links are never followed.
- **Full pass** started 2026-11-19 evening: 9,131 case pages (case numbers from 33500, about
  2010 on) at the default 4 s spacing, about 10 hours. Implementation:
  `sources/s13_scc_cases.py`.
- **Full pass finished 2026-11-20 06:06:** 9,131 of 9,131 pages, no failed requests, no
  block or challenge. Backed up. Parse: no page without a docket; leave filing date read
  for 96% of files (the rest are appeals as of right and references), leave result for
  100% of decided files, court appealed from for all but 9 files. Counts of appeals heard
  and judgments match the court's published statistics within one or two a year (see
  `docs/methods.md`). In the weekly refresh from 2026-11-20 (`courtdelay refresh scc`: the
  site map, new case pages, and a quarter of the files still open; about 120 requests).
- **Second, lighter source:** "Judgments on leave applications" and "Bulletins of proceedings"
  at `decisions.scc-csc.ca` (a different host, not checked). They give the leave decision date
  but not the filing date.
- **Size if approved.** Case numbers run at roughly 500 to 600 a year; files from 2010 on are
  about 8,500 pages, around 9 to 10 hours at 4 seconds a request. Restricting to cases from the
  federal courts needs an index of which cases those are, which the pages themselves provide.

### S12 — Tax Court dockets — **ENDPOINTS VERIFIED, PILOTED**

- **Restored 2026-11-24.** Probed with seven requests (search page and two scripts, three
  listings, two entries requests; all cached under `verify`): `finddoc.js` now renders
  `APPELLANT_INITIALS`, the field is back in the listing, prefix `2018-25` returns all 108
  files ever listed under it, and entries are served for a file that had been delisted. A
  full re-listing (`courtdelay refresh tcc --new-only`, 12:47-12:57 UTC) found 29,626 files,
  58 new and 7 with a changed status. The gap below was temporary.
- **Listing shrank 2026-11-19 (found 2026-11-24).** The nine-prefix year listings returned 29,714
  files on 2026-11-16 and 4,721 on 2026-11-19 and 2026-11-23 (e.g. prefix `2018-1`: 1,093 rows,
  then 218; the response also lost its `APPELLANT_INITIALS` field, so the site changed). The
  human search page uses the same endpoint, so the missing files cannot be found there either.
  No pattern found by year, status, procedure, act or representation; applications mostly stayed.
  The refresh overwrote the cached listings (`refresh=True`), so the 16 November responses were
  restored from restic snapshot `f2fe9f86` and `parse()` now keeps `_listing_ledger.json` (every
  row ever listed, with `_last_listed`). Not tested: whether the entries endpoint still answers
  for a file that is no longer listed (no request made). The refresh's `accept=_has_rows` guard
  did not catch a listing that shrinks; since 2026-11-24 a listing with under 80% of the files
  in the cached copy is refused (`refresh._keeps_most`), the cached copy is kept, and five
  refusals in a row stop the run.

- Landing page `https://www.tcc-cci.ca/en/pages/find-a-court-file` (script `/Content/js/base/data.js`,
  read 2026-11-16). File search: `GET /en/tcc/pq/appealnumber/courtnumber?courtnumber=&lang=e`;
  recorded entries: `GET /en/tcc/pq/appealnumberRE?appealnumber=&lang=e`. Other endpoints (party
  search, representatives, related files) are not used.
- **The court-number search is a prefix match**: "2024-1" returned all 1,093 files of 2024 whose
  number starts with 1 in one 1.4 MB response (no cap; `Count` equals rows). A filing year is listed
  with nine queries ("YYYY-1" … "YYYY-9"), then one entries request per file. Listing rows already
  carry procedure (General/Informal), status, disposition text, filing date, nature, act code,
  hearing location, self-represented flag and a confidentiality flag. Entries are short standard
  labels with dates ("Reply to Notice of Appeal", "Appeal Scheduled", "Minutes of Hearing",
  "Judgment", "File Closed", "Adj. …"). Raw responses include appellant, representative and
  Crown counsel names: local cache only, never parsed into outputs.
- robots.txt: none (404). Important Notices: Crown copyright, non-commercial reproduction. Practice
  Note 16 (privacy and public access to court files) sets no conditions on automated access.
  Crawl at the 4 s default, in parallel with the Federal Court crawl (different host; owner
  approval 2026-11-16). Plan: census of filing years 2018–2026, roughly 3,000–5,000 files a year,
  about 4–5 hours per year. Implementation: `sources/s12_tcc_dockets.py`.
- The handoff's TCC status-at-March-31 table remains unfound, but per-file `STATUS` in the listing
  ("Case management in progress", "Ready To Be Scheduled", "Scheduled", "Heard", "Hold", "Closed")
  gives a better pending-stock breakdown at the scrape date.
- **Costs entries (2026-12-01, from the raw cache, no requests).** The parser's entry types
  have none for costs. A separate pass over the cached entries keeps docket, date and kind for
  the 586 entries that concern costs (letters on costs, bills of costs, appointments for
  taxation, certificates of costs, withdrawals, decisions on costs), on 229 files; confidential
  files are skipped as in the parser. They record that a costs step took place, not who was
  awarded costs or how much. Saved as `data/processed/s12/cost_entries.parquet`
  (`estimate/costs.py`).
- **"Notice of withdrawal re: cost" no longer typed `discontinuance` (fixed 2026-12-01).**
  Checked on all 15 entries (15 files) before changing the rule: each comes after the appeal
  had already ended (a judgment, a discontinuance or a closed file earlier in the same file),
  follows a bill of costs, a costs letter or an appointment to assess costs, and is paired
  with "Acknowledgment of Withdrawal of Bill Costs" within days. It withdraws the bill of
  costs, not the appeal. Effect, measured by comparing the parse of 24 November (old
  rule) with a re-parse of the cache as refreshed on 30 November (new rule), for these 15
  files: 6 of the 15 lose a wrong `discontinuance_date` (they ended by judgment or a
  bare outcome entry and had never been discontinued); the other 9 keep theirs, from a real
  earlier discontinuance. `final_disposition_date` changes in none of the 15, because every
  one had an earlier end event, so the duration tables are unaffected; the discontinued
  share falls by 6 files in about 29,800. The other label variants typed `discontinuance`
  were not re-read in this pass.

### Court decision sites (Lexum Decisia) — **CHECKED 2026-12-02; NOT NEEDED; SCC host returned 403**

Owner approval 2026-12-02 to check robots and terms and to compare the sites with A2AJ. Hosts:
`decisions.fct-cf.gc.ca`, `decisions.fca-caf.gc.ca`, `decision.tcc-cci.gc.ca` (not
`decision.tcc-cac.gc.ca`, which does not resolve) and `decisions.scc-csc.ca`. A2AJ's URLs point
to these same hosts, i.e. A2AJ is a copy of them.

- **robots.txt** (all four identical, Lexum platform): `BUbiNG` disallowed; for `*` only four
  `/icm/icm/...` paths (items 120620 and 111322) are disallowed. Decisions are allowed.
- **Terms** (Important Notices pages of the FC, FCA and Tax Court; SCC "Terms and conditions"):
  non-commercial reproduction allowed in whole or in part, without charge or permission, with
  attribution and a statement that it is not an official version; commercial redistribution
  needs written permission. SCC decisions and reasons fall under the Reproduction of Federal Law
  Order (SI/97-5). Nothing in the terms about automated access.
- **Bot protection:** the pages load DataDome (`js.datadome.co/tags.js`).
- **Comparison:** one listing page per court-year (`/{court}/decisions/en/{year}/nav_date.do?
  iframe=true`, which states the year's total), 51 requests at 4 s, 2026 back to 2014. For
  2014–2025 the sites and A2AJ (2026-11-15 snapshot, by decision date) agree to within 0–6
  decisions per court-year: FC 16,435 vs 16,421, FCA 2,682 vs 2,683, TCC 2,168 vs 2,168, SCC
  (2015–2025) 586 vs 586. The 2026 differences (FC 93, FCA 18, TCC 16, SCC 4) are the snapshot's
  age. **Conclusion: for 2014–2025 the court sites hold no meaningful number of decisions A2AJ
  lacks; no crawl of them is planned.** Not checked: 2001–2013 (about 39 more listing requests
  on the FC, FCA and Tax Court hosts), which would cover the 2003–04 dip in S4 immigration
  coverage; left for the owner given the SCC 403. A decision page (`item/<id>/index.do?iframe=true`) carries the full
  text in `#document-content`, if single decisions are ever needed.
- **Why most files have no text (local check, no requests).** Share of files with at least one
  A2AJ decision citing the file number: S10 sample FC immigration 4.2% (n=4,346), FC other
  12.7% (n=25,407), FCA 55.6% (n=7,117); S4 census FC immigration 8.9% (n=218,639); S12 Tax
  Court 3.0% (n=29,832); S13 SCC 10.3% (n=9,134). The project's link tables give the same
  shares. Files ending by discontinuance, leave refusal or consent have text in under 2%; files
  judged after a hearing in 65% (FC other) to 92% (FCA), and in 85–89% of S4 immigration
  cohorts 2016–2021 (before 1999 none, because A2AJ's FC starts in 2001; 2003–04 and 2012–14
  dip to about 47%, not explained). For S10 files ending in a judgment, the registry's last
  judgment entry mentions reasons in 70% (FCA), 81% (FC immigration) and 74% (FC other) of
  files that have text, but in only 3%, 4% and 2% of those that do not (9/321, 1/24, 26/1,258);
  most of the latter read "Judgment dated …". **Correction (2026-12-02, after the recovery
  rules below):** for the FCA that wording did not mean "no reasons": 206 of the FCA gap files
  have their reasons in a consolidated decision (dated the same day or the day before) that names
  them only in its body; one decision, 2013 FCA 264, disposes of 90 files and lists a few in its
  header. With the recovered links, FCA files ending in a judgment have a decision in 97% (3,866
  of 3,985); FC non-immigration 65% (2,360 of 3,615), where the gap does look like judgments
  without published reasons. About 50 gap files
  (36 mentioning reasons, 17 naming another file, i.e. reasons filed in a lead file) are possible
  linking misses. **Checked 2026-12-02 against the refreshed A2AJ texts** (53 candidates: 36
  whose final entry mentions reasons, 17 naming another file): **18 are confirmed linking
  misses**, with a decision dated within 3 days of the file's judgment date: 10 whose reasons
  were issued under a lead file (consolidated FCA appeals, 2011–2012), and 8 named in a decision's
  full text but not in the header our parser reads. (A-9-11, counted as a lead-file case at
  first, was already linked: its decision writes "A-09-11", which the link's normaliser reads.)
  **All 18 are now found by the recovery rules (methods.md, linkage 9), which recover 214 files
  in all (206 FCA, 8 FC), 10 of them by both rules.** Not confirmed: 1 lead-file case (decision 125
  days off) and 2 body-text cases (a later decision). 31 are not found anywhere (26 FC
  non-immigration, 3 IMM, 2 FCA; 10 decided in 2025, so reasons may still be coming). The
  remaining 34 could be checked one by one with the FC/FCA sites' file-number search. **Owner approved that
  lookup (2026-12-02); the first request, for the FC site's search form
  (`/fc-cf/en/d/s/index.do?col=54&iframe=true`), returned HTTP 403.** Stopped at once: no
  further requests to `decisions.fct-cf.gc.ca`, none to `decisions.fca-caf.gc.ca`'s search, no
  retry, User-Agent unchanged. Earlier the same day that host served 13 year-listing pages and
  2 item pages without trouble, so the search path or the day's request count may be what is
  refused; not tested. The 34 remain unchecked. **Retried 2026-12-21 (owner go-ahead):** one
  request, through the project client with the same User-Agent, for a page of the kind served on
  2026-12-02 (the 2013 year listing, `/fc-cf/decisions/en/2013/nav_date.do?iframe=true`) as a
  control: **HTTP 403.** Stopped; the search form was not requested. So the refusal is not tied to
  the search path: the host refuses this client (by User-Agent or this machine's address,
  probably its DataDome bot protection) and has done so for almost three weeks. Item #10 (the
  2001–2013 comparison, about 39 listing requests) cannot be done by request; both wait on a
  reply from the court (owner to-do: contacts). Registry field `CAN_PUBLISH_DOCUMENT` (meaning inferred from its name) is "Y"
  on 4,769 of about 1.04 M S10 entries, all in FC general (T) files: mostly notices of
  appearance, applications, statements of claim and other pleadings, some interlocutory orders;
  judgment entries almost never. Whether and how those documents can be downloaded has not
  been checked.
- **`decisions.scc-csc.ca` returned HTTP 403** on its 2014 listing after 12 good requests
  (2026-12-02). The script stopped at once; no further requests have been made to that host.
  Not retried, User-Agent unchanged. **Not needed for our files (local check, 2026-12-02):** of
  982 S13 files with a hearing, 940 had their decision in the 2026-11-15 A2AJ copy (943 after
  the refresh); 41 had no judgment recorded on the case page, and one was decided from the bench on 2026-05-19 with reasons to follow.
  Leave decisions are, as a rule, given without reasons (not checked against a source this
  session). After the refresh, the 39 heard files without a linked decision are 34 heard in
  2025–2026 with no judgment yet, one bench judgment with reasons to come, and 4 heard 2017–2024
  and closed without a judgment. The certainty rests on our own files plus the exact count
  match for 2015–2025; 2010–2014 and the site's other collections (leave-judgment lists,
  bulletins) were not compared. Owner (2026-12-02): if we are certain there is nothing to find,
  leave the host alone; otherwise a polite retry later. Our reading: nothing to find for our
  files, so no retry is planned. **Link table (built
  2026-12-02):** `links/scc_decision_case.parquet` joins each SCC decision to the S13 case page
  by case number (957 decision x case pairs linked; 2,952 cite cases numbered before the S13
  frame; 3 cite a case with no page); 943 of 982 heard files are linked, and the decision date
  equals the case's judgment or written-reasons date for 94%. Rates:
  `link_scc_decision_case_match_rates`, held back with the other Supreme Court tables.

---

## Tier 3 — not contacted

No request of any kind was made to calendly.com, ontariocourtdates.ca, canlii.org/canlii.ca or
the Ontario Courts Public Portal. The client raises `Tier3Error` for these hosts.

**CanLII (owner, 2026-12-02).** CanLII is the only bulk source of Ontario Superior Court and
Ontario Court of Justice decision texts (A2AJ has neither). The owner has heard second-hand that
CanLII refused A2AJ a similar request. The owner and co-author will approach CanLII themselves
later; a refusal would itself be worth recording. Until then the project makes no request of any
kind to CanLII, and the blocklist stays.

---

## Data notes (one paragraph per source as fetched; vintage = fetch date 2026-11-15/16 UTC)

**S1 (StatCan ICCS).** Six tables downloaded whole and filtered to Canada + Ontario:
35-10-0029 (median elapsed days; 389k rows kept of 3.4M; fiscal years 1994/95–2024/25; dimensions
offences × age × sex × type of case × statistic {Count, Median}), 35-10-0027 (cases/charges by
decision; 1.9M rows kept), 35-10-0173/0174 (adult/youth key indicators, 2005/06–2024/25, 40–56 %
of cells null because many indicators start later), 35-10-0172/0176 (preliminary quarterly
indicators, 2019–2026, 49–65 % null). Headline check: Ontario, Total Criminal Code, all ages/sexes,
total cases, median days to disposition in 2024/25 = **196**. Sparse cells (companies, "age not
applicable") carry medians above 10 years and are legitimate; validation checks the headline series
only. Bias: completed cases; first appearance → final decision; no attribution of delay. Processed:
`data/processed/s1/*.parquet`, release vintage in `tables.parquet` (release 2026-10-01).

**S5 (SCC statistics).** Six HTML pages (stat-2020 … stat-2025), each an 11-year window; 1,199
cells; most-recent page wins where windows overlap (no cross-page conflicts logged this vintage).
Time lapses (months, annual averages) **2010–2025**, latest 2025: leave filing → leave decision
4.4; leave → hearing 9.1; hearing → judgment 5.1. Also leave counts, appeals heard, judgments,
"appeals standing for judgment at year end". Bias: averages, by file number; pre-2010 not yet
captured. Processed: `data/processed/s5/scc_time_lapses.parquet`, `scc_stats.parquet`.

**S8 (federal workload).** FC: 93 quarterly Activity Summary pages, 2003-Q1 … 2026-Q3, 2,204
rows of subject matter × {commenced, dispositions, pending at period end, leave granted}; periods
are year-to-date so quarterly flows need differencing. Latest (2026-09-30 YTD): 30,845 commenced,
15,349 disposed, **43,536 pending** (immigration-driven). FCA: 50 YTD periods 2019–2026-Q2, 450
rows (TOTAL pending 473 at 2026-06-30). TCC: one table, five fiscal years 2018-19…2022-23, 18
metrics incl. proceedings instituted (3,230 in 2022-23) and total dispositions; no pending-status
breakdown. CAS annual report pages cached for 2017-18…2025-26 except 2023-24; not parsed yet.
Bias: counts of proceedings; category definitions change (e.g. 2010 vs 2026 subject lists);
Little's-law durations from these are steady-state approximations. Processed:
`data/processed/s8/{fc_activity,fca_activity,tcc_workload}.parquet`.

**S9 (judicial complement).** 118 captures (117 Wayback + live), 116 parsed, **112 distinct
"as of" dates 2009-06 → 2026-11**; 3,716 rows (jurisdiction × court). Coverage by year:
2009–2014 one or two snapshots each, 2015: 5, 2016–2019: 8–12, 2020: 6, 2021: 7, 2022–2026:
7–11. Two captures failed (error pages, "no tables"); one 2011 capture needed ordinal-date
handling. Federal Court example: 2009-06 27 in office / 6 vacancies; 2026-11 40 in office / 2
vacancies, 3 supernumeraries. Validation: grand_total = in_office + supernumerary holds; Canada
and Ontario tables present in the latest snapshot. Caveats: the "as of" date is the page's own
(first of month), captures are irregular, and pre-2015 page layouts name "Yukon Territory".
Processed: `data/processed/s9/judges_snapshots.parquet`, `parse_failures.parquet`.
**Redirected captures (found 2026-12-28).** The Wayback Machine sometimes answers a capture's address
with a redirect to a neighbouring capture. On 2026-12-14 the captures of 2015-10-23 and 2019-07-22
were answered with those of 2015-11-28 and 2019-08-28, which replaced the cached copies; two
snapshot dates disappeared and the published monthly table filled October 2015 and July 2019 from
the month before (FCA, July 2019: vacancy rate 15.4% instead of 7.7%). Both captures came back on
2026-12-21 and the table with them. Captures are now fetched once and kept (`pinned` in
`common/http.py`): a redirected answer never replaces a held copy, and a held copy that came from a
redirect is asked for again. On 2026-12-28 three held copies were of that kind (2018-07-09,
2024-05-09, 2024-12-03); their "as of" dates are the expected ones.

**S2 (StatCan civil).** 35-10-0112 (1,020 Canada+Ontario rows) and 35-10-0114 (1,800 rows)
downloaded and tidied; counts only, intended as denominators; not yet used in any estimate.

**S3 (A2AJ decisions).** Five parquet files (1.76 GB raw, cached): SCC 10,900 decisions
(1877–2026), FCA 7,838, FC 36,156, TCC 8,149, ONCA 24,298. Derived fields only are stored
(`decisions_meta.parquet`): citation, decision date, URL, upstream licence, text length,
hearing date(s) and mode, file numbers, judges line (header labels only), TCC procedure, ONCA
lower-court date, reserve days. **Hearing-date coverage since 2015, decisions not disposed of in
writing:** FC 97 %, FCA 99.8 %, ONCA 90 %, SCC 99 %, TCC 95 %. SCC before 2016 relies on the
S.C.R. headnote date line and reaches ~84 % for 2005–2015 and ~0 % before 2005. Hearing dates
come from three places: the header ("Heard:", "Appeal heard:", "Audience tenue … le"), the FC
solicitors-of-record block at the end ("DATE OF HEARING:"), or the SCC headnote. "Dealt with in
writing" / "sans comparution" marks `hearing_mode = written` (FCA 12 %, FC 4 %). About 1 % of rows
have a parsed hearing date after the decision date (another date in the window); those keep a
null reserve time and `hearing_after_decision = true`.
Cross-checks: S3 mean hearing→judgment for the SCC tracks the Court's published S5 averages
within ~0.3 months in 13 of 16 years 2010–2025 (e.g. 2024: 6.6 vs 6.3; 2017: 4.6 vs 4.6);
ONCA 2024 mean hearing→decision 60 days (n = 787, median 13, p90 187) against the annual
report's ~65 days for civil appeals. Decision dates match the "Date:" header line on 99.9 % of
rows (no UTC day shift). `upstream_license` is the same CanLII-style notice for all five courts
("Users are responsible for identifying and complying with all legal restrictions on the
reproduction or publication of these documents…"), which does not state a licence; treat as
non-commercial, attribution, not indexable. **Owner's reading (2026-11-16): the notice means no commercial use and no reproduction of full texts; publishing derived aggregates with attribution is consistent with it.**
Bias: published written decisions only; oral rulings and unreported dispositions absent.

**S4 (Refugee Law Lab FC immigration dockets).** 218,639 dockets (filing years 1993–2022, scraped
Nov 2022); 667 dropped for sealing/confidentiality markers; 2.58 M recorded entries classified
(3.1 % unclassified) and stored as type, date and result only — no entry text, no style of cause.
Registry "(Final decision)" / "(Décision finale)" markers give the final disposition; English and
French wording are both handled. 80 % of dockets have a leave decision (grant rate ≈ 20 %: 34,076
granted vs 139,334 dismissed), 94 % a detected final disposition. Weak spots: the 2012 and 2014
cohorts lack a detected terminal event for ~17 % of files (a format not yet recognised), and
hearing entries are under-detected (10 % of dockets vs 16 % granted leave), so the
"leave granted → hearing" estimand is **not reliable yet** and is not charted. Filing → leave
decision KM medians: 104 days (2010 cohort), 98 (2016), 131 (2019), 266 (2020), 224 (2021).

**S5 extension (2002–2009).** The Court's former statistics pages (`/case-dossier/stat/cat1–5`)
were captured by the Internet Archive on 2013-10-01; category 5 holds the three time-lapse series for
2002–2012 as three small tables. They agree with the current pages where windows overlap
(2010–2012; one cell differs across all pages, the newer value is kept). S5 now covers
**2002–2025** for all three stages. Categories 1–4 (filings, leave decisions, appeals by
jurisdiction, judgments) are also archived for 2002–2012 but not yet parsed.

**S6 (ONCA annual report).** The charts on pp. 70–73 have no numbers in the text layer, but the same
series are printed in the statistical appendix (pp. 75–91). 13 tables parsed, 649 cells, 2014–2024:
appeals filed, incoming by subject, motions, leave-motion dispositions, appeal dispositions, merits
hearings, bench vs reserved decisions, and the four timeline tables (filing → ready, ready →
hearing, hearing → decision, filing → decision; civil, criminal excluding inmate, inmate, all).
2024 civil values equal the handoff benchmarks exactly (140.35 / 191.60 / 65.03 / 396.66 days).
Note: on p. 77 (self-represented litigants) the "Civil" and "Criminal" column groups appear swapped
relative to p. 75 (the "Civil" totals equal the criminal filing counts); that table is not parsed.
Earlier reports (2009–2013) exist as HTML and PDF on the archives page; not parsed yet.

**S7 (OCJ).** 90 criminal files (2012–2019 PDF, 2020–2026 XLSX; adult "all" and youth).
Offence-based: 70,964 rows, 72 unit names normalised to stable keys (e.g. "Ontario Overview" =
"Provincial Overview", "North West" = "Northwest"), route totals (before trial + at trial + after
trial) equal cases disposed in every year. Monthly series: disposition rate 18,772 unit-months and
clearance rate 22,942, **2011-01 → 2026-03**, after de-duplicating the two-year overlap between
files (later file kept; revisions counted in the Toronto-break paragraph below). **Layout
breaks:** 2012–2014 disposition files use bands under 8 / 8–12 / over 12 months instead of
10 / 15 / 18; PDF clearance tables add pending (net of bench warrants) and a clearance rate that the
XLSX files dropped; periods are calendar years to 2019 and April–March fiscal years from 2020. Small
courthouse cells (1–30 cases) can show averages of several years; validation checks cells with ≥50
dispositions. **Toronto break:** the 2023 files exclude Toronto entirely (data-integrity problems
after the six Toronto courthouses were amalgamated into 10 Armoury Street) and label the province
"Provincial/Ontario Overview, Less Toronto" (kept as `province_ex_toronto`, never mixed with full
province rows); Toronto resumes in January 2024, and the 2025 and 2026 Toronto sheets report
cumulative periods starting January 2024 rather than the file's own period. The 2020 files' French
headers read October 2019 – September 2020 for some sheets; periods are taken per sheet. Revisions
between overlapping monthly editions (same measure, different non-null value): 2,837 unit-months
(disposition) and 1,597 (clearance); the later edition is kept. The PDF monthly parser drops data
lines whose value count does not match the layout (blank cells in small courthouses) without counting
them. Pre-2012: the Internet Archive has no captures of `/ocj/files/stats/` before 2012
(prefix query, 2026-11-16), so the 2000–2011 panel remains **BLOCKED**. **Four faults
found 2026-12-21 (the first two affect the published monthly tables as well as the held-back event
study; an Antigravity Neon review found the third and fourth).** (1) *Toronto in 2023.* The 2024
edition's rows for January–December 2023 are labelled "province" but equal the 2023 edition's
"Ontario Overview, Less Toronto" rows month for month (cases disposed identical in all 12 months),
and the Toronto region has no rows for 2023. So every 2023 "province" month is Ontario less
Toronto, and counts step up in January 2024 when Toronto returns (cases pending about 120,000 in
December 2023, about 150,000 in January 2024). `estimate/event_study.py` builds Ontario excluding
Toronto from the six other regions for every month; against the court's own less-Toronto rows for
2022–2023 the rebuilt average days differ by under 2 days in all 24 months. (2) *The 2026 edition
of the disposition-rate file.* For the months both editions cover (October 2024–December 2025) the
2026 edition reports average days to disposition about 100 days above the 2025 edition (for example
298 against 177 for the province in October 2024), average appearances about 12 against 9, and the
share over 18 months more than double, in every region, while the clearance-rate file's case counts
agree to within two cases. For the province rows, average days are identical in all 11 earlier
pairs of consecutive editions (2012-13 to 2024-25). The cause is not known and the court has not
been asked. It is not a parsing error (the four bands sum to one and the columns line up), and it
is specific to the disposition-rate file: the court's offence-based file for October 2025–September
2026 gives a disposal-weighted average of about 186 days, in line with about 183 for 2025. Whether
the disposition-rate file now counts something the other does not (for example cases with bench
warrants) or is in error cannot be told from the files. Because `parse()` keeps the later edition,
the processed monthly table and the published `s7_ocj_provincial_disposition_monthly.csv` switch
to the 2026 edition at October 2024 and show a step that is not a change in the courts. (3) *The
2021 edition's regional month labels.* In the 2021 disposition-rate file the region and courthouse
sheets are labelled October 2019–September 2021, while its province sheet and the 2021
clearance-rate file run January 2020–December 2021. All 63 region and 527 courthouse unit-months
shared with the 2020 edition, and all 84 and 708 shared with the 2022 edition, have identical
average days and appearances after adding three months to the 2021 labels; none matches as
labelled. The labels are the court's (the parser takes each row's own month label). (4) *Regional sheets that do not add up to their own province sheet.* For each edition and
calendar year, `event_study.block_validity` weights the regions' average days by their dispositions
and compares the result with the province-level sheet of the same edition (after the 2021 shift).
In 29 of 32 edition-years the two agree within 2 days in every month but at most one. Three blocks fail: the 2022 months of the 2022 edition (3 of 12
months), the 2023 months of the 2023 edition (2 of 12) and the 2025 months of the 2025 edition (5
of 12). In each case it is the newest year of the edition; the same months in the next edition
pass (12 of 12), and most of the failing region sheets match the next edition only after a
one-month shift. Not explained. (A first reading of this fault blamed the whole 2023 edition; the
province-sheet check showed that its 2022 months are right and the 2022 edition's are wrong.)
Consequences: `parse()` keeps the later edition, so the processed monthly table's region and
courthouse rows are wrong for October 2019–September 2020 (2021 labels), for 2023 months that come
from the 2023 edition where a 2024-edition row is missing, and for 2025 months once the 2026
edition supersedes them at a different level; province rows are not affected by the label faults,
and no published table uses the monthly region or courthouse rows (`build_s7` reads the
offence-based file for the courthouse panel and province rows only from the monthly file).
`parse()` now also writes every edition's rows (`*_editions.parquet`);
`event_study.clean_editions` adds the three months to the 2021 edition, drops region and
courthouse rows of the three failing blocks, and reads a blank over-18-month share as zero where
the other bands sum to one (the 2024 edition leaves zeros blank). Regional durations therefore end
in December 2024: 2025 exists only in the failing 2025 block and in the 2026 edition.
`event_study.edition_agreement` and `block_validity` are re-run on every build (after cleaning,
consecutive editions agree on every pair except 2025–2026; the rebuilt less-Toronto average is
within 2 days of the court's own less-Toronto sheets in all 24 months of 2022–2023). The
deduplication in `parse()` itself has not been changed. **Open:** the
published monthly table and the Criminal page's 18-month chart still carry the step. A note on the
page (added 2026-12-21) says so and describes the corrected chart: follow the 2025 edition through
December 2025 (4.3–5.3% over 18 months, against 11.3–14.3% in the 2026 edition), leave out or
separate the 2026-only months, and mark 2023 as Ontario without Toronto. The owner has not yet
decided how to show it. The archive does hold extra
2015–2016 quarterly bail files not on the live page.

**S8 identity check.** FC: of 90 quarter-to-quarter transitions, 76 reconcile within 1 % of the
pending stock (small gaps are expected from reopened and transferred files); 14 do not, including
2015-Q4 (published stock falls 1,246 more than flows imply, ≈20 %) and 2023-Q1 to Q3 (±284 to 710).
September 2007 and June 2021 are missing from the Court's index, so 2007 and 2021 have only three
quarters. FCA: 48 of 49 reconcile. Quarterly Little's-law rows carry `identity_ok`; annual rows carry
`publishable` (four quarters, all reconciling): 13 of 24 FC years qualify (not: 2006, 2007, 2009,
2015, 2016, 2018, 2019, 2021, 2023, 2024, 2026). The site marks failing quarters.

## Working copies of court records for the practitioner (owner decision 2026-11-23)

The courts' file searches cannot be linked per file, and one Tax Court file named in the questions
(2018-2533(IT)) no longer appears in the public search. `scripts/export_review_records.py` renders
the cached records (no new requests) of the Federal Court and Tax Court files named in the current
question list as PDFs, one per file, for the practitioner to read. They reproduce the public record
including names, so they live only in a private shared folder outside the repository and the site;
the questions page links to the folder (link kept in the gitignored question data). Supreme Court
case pages are linked directly. Federal Court links otherwise open the court-number search tab
(`#tab02`); neither court's search page reads a file number from its address (checked 2026-11-23).
