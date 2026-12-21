---
title: Research passes
---

# Research passes: first drafts for discussion

<div class="warning" label="Not for citation">
First passes of five analyses made with data the project already holds, built on 21 December 2026 to seed a discussion between the project lead and the co-author. Nothing here has been reviewed by a person. Each pass was read once by a second AI model. What it found was fixed where the fix was clear; the larger design questions it raised are in each section's limits and list for discussion, and in full in the review notes kept with the project. The tables are shown only on this restricted preview.
</div>

There are five passes. The first three follow the handoff's plan (vacancies and delay, criminal delay around three dates, a judge's caseload and reserve time). The fourth uses courts of appeal outside Ontario as a benchmark. The fifth is the pilot on delay attributed to the court itself in Charter delay rulings. Each section states the question, the estimator, what the first pass shows and what it cannot show. The labels R1 to R5 are those of the project lead's to-do list.

```js
const panel = FileAttachment("review-data/link_vacancy_delay_panel_quarterly.csv").csv({typed: true});
const lags = FileAttachment("review-data/link_vacancy_delay_lag_profile.csv").csv({typed: true});
const bins = FileAttachment("review-data/link_reserve_vs_caseload_bins.csv").csv({typed: true});
const within = FileAttachment("review-data/link_reserve_vs_caseload_within_judge.csv").csv({typed: true});
const ocj = FileAttachment("review-data/link_ocj_ex_toronto_monthly.csv").csv({typed: true});
const events = FileAttachment("review-data/link_ocj_event_study.csv").csv({typed: true});
const spread = FileAttachment("review-data/link_ocj_event_study_courthouses.csv").csv({typed: true});
const editions = FileAttachment("review-data/link_ocj_edition_break.csv").csv({typed: true});
const appeal = FileAttachment("review-data/link_appeal_courts_reserve_by_year.csv").csv({typed: true});
const s11b = FileAttachment("review-data/link_s11b_delay_attribution_pilot.csv").csv({typed: true});
```

```js
const pct = d3.format(".0%");
const pct1 = d3.format(".1%");
const num = d3.format(",.0f");
const r2 = d3.format("+.2f");
const asDate = v => v instanceof Date ? v : new Date(v);
```

## 1. Does delay rise when vacancies rise? (R1)

This is the project's headline question. The first pass asks something narrower: across quarters, does a court's delay move with its vacancy rate, at any lag up to two years?

**Measures.** The vacancy rate is vacant positions divided by judges in office plus vacancies, from the federal judicial affairs snapshots. Delay is measured three ways: reserve time (days from the last hearing day to the decision, by quarter of decision, from published decisions); the court's own dispositions and filings per quarter; and the implied time in the system from the court's workload tables. The Federal Court is also split into immigration and other files, since the mix of its work has shifted. Filings, dispositions and the count of judges enter in logs. The quarter in progress when the decisions were fetched is left out.

**Estimator.** For a court, a vacancy series *x* and a delay series *y*, the correlation at lag *k* quarters is *r<sub>k</sub>* = corr(*x<sub>t−k</sub>*, *y<sub>t</sub>*). In the "year-over-year change" view both series are first replaced by their four-quarter differences, which removes the trend and the seasonal pattern that two unrelated series can share. The interval is a moving-block bootstrap (blocks of four quarters), because neighbouring quarters are not independent. The pooled row standardizes each court's series before stacking them, so that only movement within a court counts; its interval treats the four courts as independent, which they are not (they share appointment cycles), so it is likely too narrow.

```js
const courtsShown = ["FC", "FCA", "TCC", "ONCA"];
const pq = panel.filter(d => courtsShown.includes(d.court_series)).map(d => ({...d, date: asDate(d.quarter)}));
display(Plot.plot({
  height: 420, marginLeft: 50,
  fy: {label: null}, x: {label: null},
  y: {label: "vacancy rate (%)", percent: true, grid: true},
  marks: [
    Plot.lineY(pq.filter(d => d.vacancy_rate != null), {fy: "court_series", x: "date", y: "vacancy_rate", curve: "step-after", strokeOpacity: 0.35}),
    Plot.dot(pq.filter(d => d.vacancy_fresh && d.vacancy_rate != null), {fy: "court_series", x: "date", y: "vacancy_rate", r: 2, tip: {channels: {"judges in office": "judges_in_office", vacancies: "vacancies"}}}),
    Plot.frame({strokeOpacity: 0.15})
  ]
}));
```

```js
display(Plot.plot({
  height: 420, marginLeft: 50,
  fy: {label: null}, x: {label: null},
  y: {label: "median days, hearing to decision", grid: true},
  marks: [
    Plot.lineY(pq.filter(d => d.reserve_p50_days != null), {fy: "court_series", x: "date", y: "reserve_p50_days", tip: {channels: {decisions: "reserve_n", "75th percentile": "reserve_p75_days"}}}),
    Plot.frame({strokeOpacity: 0.15})
  ]
}));
```

<div class="chart-note"><p>Top: vacancy rate by quarter. Dots are quarters with a snapshot of their own; the faint line carries the last snapshot forward and is not used in the correlations. Bottom: median reserve time by quarter of decision, quarters with at least 20 decisions. Courts: Federal Court (FC), Federal Court of Appeal (FCA), Tax Court (TCC), Court of Appeal for Ontario (ONCA). Sources: Commissioner for Federal Judicial Affairs snapshots through the Internet Archive; A2AJ decision texts. Bias: judges are counted as persons, and supernumerary judges carry reduced loads; published decisions only.</p></div>

```js
const lagMeasure = view(Inputs.select(new Map([...new Set(lags.map(d => d.measure))].map(m => [lags.find(d => d.measure === m).measure_label, m])), {label: "Delay measure"}));
const lagTransform = view(Inputs.radio(new Map([["year-over-year change", "change"], ["level", "level"]]), {label: "Series", value: "change"}));
const lagResource = view(Inputs.radio(new Map([["vacancy rate", "vacancy_rate"], ["judges in office (log)", "judges_in_office"]]), {label: "Resource", value: "vacancy_rate"}));
```

```js
const shortSeries = s => s.startsWith("Pooled") ? "Pooled" : s.replace("FC: immigration", "FC imm.").replace("FC: other", "FC other");
const lp = lags.filter(d => d.measure === lagMeasure && d.transform === lagTransform && d.resource === lagResource && d.r != null)
  .map(d => ({...d, series: shortSeries(d.court_series)}));
const lpSeries = [...new Set(lp.map(d => d.series))];
display(lp.length ? Plot.plot({
  height: 300, marginLeft: 50,
  fx: {label: null, domain: lpSeries},
  x: {label: "lag (quarters)", ticks: [0, 4, 8]},
  y: {label: "correlation (95% interval)", domain: [-1, 1], grid: true},
  marks: [
    Plot.ruleY([0]),
    Plot.ruleX(lp, {fx: "series", x: "lag_quarters", y1: "r_lo", y2: "r_hi", strokeOpacity: 0.5}),
    Plot.dot(lp, {fx: "series", x: "lag_quarters", y: "r", r: 3, fill: "currentColor", tip: {channels: {pairs: "n_pairs"}}})
  ]
}) : html`<p class="muted">Too few usable quarters for this combination (fewer than 16 pairs).</p>`);
```

<p class="muted">Each panel is one court; "Pooled" stacks the Federal Court, Federal Court of Appeal, Tax Court and Court of Appeal for Ontario after standardizing each. A point is the correlation between the resource measure that many quarters earlier and the delay measure now.</p>

```js
const headline = lags.filter(d => d.resource === "vacancy_rate" && d.transform === "change" && d.measure === "reserve_p50_days" && d.r != null);
const perCourt = headline.filter(d => courtsShown.includes(d.court_series));
const pairRange = d3.extent(perCourt, d => d.n_pairs);
const pooledRows = headline.filter(d => d.court_series.startsWith("Pooled"));
const excl = rows => rows.filter(d => d.r_lo != null && (d.r_lo > 0 || d.r_hi < 0));
const exclPos = rows => rows.filter(d => d.r_lo != null && d.r_lo > 0);
const placebo = lags.filter(d => d.resource === "vacancy_rate" && d.transform === "change" && d.measure === "commenced" && d.r != null && courtsShown.includes(d.court_series));
```

<div class="chart-note"><p><strong>What the first pass shows.</strong> For median reserve time against the vacancy rate, in year-over-year changes, ${perCourt.length} court-by-lag correlations could be computed for the four courts (the Federal Court counted once, not also by its two parts). The interval excludes zero in ${excl(perCourt).length} of them: ${exclPos(perCourt).length} with the sign that "vacancies cause delay" would predict and ${excl(perCourt).length - exclPos(perCourt).length} with the opposite sign. In the pooled series the interval excludes zero at ${excl(pooledRows).length} of ${pooledRows.length} lags. With intervals at the 95% level, about one in twenty would exclude zero by chance alone, and these intervals are likely somewhat too narrow (neighbouring lags and overlapping year-over-year changes are not independent). No lag stands out across courts.</p>
<p><strong>The placebo matters.</strong> Filings should not respond to vacancies. Yet the correlation between the vacancy rate and filings excludes zero at ${excl(placebo).length} of ${placebo.length} court-by-lag points (select "proceedings commenced" above). The Federal Court's filings surged from 2024 while its vacancies were being filled, so any correlation in those years may be driven by that coincidence and not by capacity.</p>
<p><strong>What it cannot show.</strong> Vacancies are not assigned at random: appointments may follow backlogs, which would hide or reverse the relationship. Each court has only ${pairRange[0]} to ${pairRange[1]} usable pairs of quarters in changes, and the vacancy rate moves in steps of one or two judges. The implied time in the system could not be used in changes: too few quarters are both near steady state and backed by a snapshot of their own. Reserve time is dated by the quarter of the decision, so a burst of decisions after a recess moves the median; dating by the quarter of the hearing would be cleaner. A flat profile is therefore weak evidence of no effect. It may only mean that these series cannot answer the question.</p></div>

**For discussion.** (1) Whether to move from the vacancy rate to appointment events, where each appointment or retirement is dated and the comparison is before and after, or to a panel model with court and quarter effects and a control for filings in place of lag-by-lag correlations. (2) Whether the right outcome is the time to a hearing date, which the court files hold, and not reserve time. (3) Whether the Federal Court's 2024–2026 surge should be handled by restricting to non-immigration files.

## 2. Reserve time and the judge's caseload (R4)

When a judge has more on their desk on the day of a hearing, does the decision take longer? The pass covers the Federal Court and the Tax Court, where one judge decides, and uses published decisions.

**Measures.** Three caseload measures, all fixed on the hearing day so that none can be a result of the reserve time it is compared with. The first is the number of matters the same judge heard in the 365 days before the hearing: work coming in. The second is the number of decisions the judge issued in those 365 days: work going out. The third is the number of the judge's matters heard earlier and not yet decided on that day: the queue. Judges are matched by surname from the decision header. A judge's first twelve months are left out, since the look-back is incomplete there, and so are each court's latest twelve months of hearings, since a recent hearing is in the data only if it was decided quickly.

**Estimator.** The bins below sort decisions by caseload and report the median reserve time in each, with an interval from a bootstrap that resamples judges. Some judges are both busier and quicker, so the bins mix differences between judges with the effect of load. The within-judge estimate compares a judge with themself: log(1 + *R<sub>ij</sub>*) = *a<sub>j</sub>* + *g<sub>year</sub>* + *b*·*L<sub>ij</sub>* + *e<sub>ij</sub>*, where *R* is reserve days, *L* the caseload measure, *a<sub>j</sub>* a judge effect and *g* an effect for the year of the hearing. The table reports 100·(exp(*b*·*u*) − 1), the per cent change in 1 + *R* for *u* more units of caseload.

```js
const loadNames = new Map([["heard12m", "matters heard in the prior 12 months"], ["prior12m", "decisions issued in the prior 12 months"], ["under_reserve", "matters heard and awaiting decision"]]);
const loadMeasure = view(Inputs.radio(new Map([...loadNames].map(([k, v]) => [v, k])), {label: "Caseload measure", value: "heard12m"}));
```

```js
const rangeLabel = d => d.load_to == null ? `${d.load_from}+` : d.load_from === d.load_to ? `${d.load_from}` : `${d.load_from}–${d.load_to}`;
const fifths = ["lowest fifth", "2nd", "3rd", "4th", "highest fifth"];
const bb = bins.filter(d => d.load_measure === loadMeasure && d.reserve_p50_days != null)
  .map(d => ({...d, range: rangeLabel(d), label: loadMeasure === "under_reserve" ? rangeLabel(d) : fifths[d.bin - 1]}));
const bbDomain = [...new Map(bb.slice().sort((a, b) => a.bin - b.bin).map(d => [d.label, d.bin])).keys()];
display(Plot.plot({
  height: 300, marginLeft: 50,
  fx: {label: null},
  x: {label: loadMeasure === "under_reserve" ? "matters awaiting decision on the hearing day" : `${loadNames.get(loadMeasure)} (fifths within each court; hover for the range)`, type: "point", domain: bbDomain, tickRotate: -30},
  y: {label: "median days, hearing to decision (95% interval)", grid: true},
  marginBottom: 80,
  marks: [
    Plot.ruleX(bb, {fx: "court_series", x: "label", y1: "reserve_p50_lo", y2: "reserve_p50_hi", strokeOpacity: 0.5}),
    Plot.dot(bb, {fx: "court_series", x: "label", y: "reserve_p50_days", r: 3, fill: "currentColor", tip: {channels: {caseload: "range", decisions: "n_decisions", judges: "n_judges", "share over 180 days": d => pct(d.reserve_share_over_180d)}}})
  ]
}));
```

```js
display(Inputs.table(within, {
  columns: ["court_series", "load_measure", "unit", "n_decisions", "n_judges", "pct_change_per_unit", "pct_lo", "pct_hi", "judge_corr_p50", "judge_corr_share_positive"],
  header: {court_series: "Court", load_measure: "Caseload measure", unit: "Per", n_decisions: "Decisions", n_judges: "Judges", pct_change_per_unit: "Change in 1 + reserve days (%)", pct_lo: "95% low", pct_hi: "95% high", judge_corr_p50: "Median judge's rank correlation", judge_corr_share_positive: "Judges with a positive one"},
  format: {load_measure: d => loadNames.get(d), pct_change_per_unit: d3.format("+.1f"), pct_lo: d3.format("+.1f"), pct_hi: d3.format("+.1f"), judge_corr_p50: r2, judge_corr_share_positive: pct},
  layout: "auto"
}));
```

```js
const wOf = m => within.filter(d => d.load_measure === m);
const posExcl = rows => rows.filter(d => d.pct_lo > 0).length;
const negExcl = rows => rows.filter(d => d.pct_hi < 0).length;
const verdict = m => html`above zero in ${posExcl(wOf(m))} of ${wOf(m).length} court groups and below zero in ${negExcl(wOf(m))}`;
```

<div class="chart-note"><p><strong>What the first pass shows.</strong> The three measures do not agree, and the reason matters more than the count. Within judge, the 95% interval is: for matters heard, ${verdict("heard12m")}; for decisions issued, ${verdict("prior12m")}; for matters awaiting decision, ${verdict("under_reserve")}.</p>
<p><strong>How to read the difference.</strong> None of the three is a clean measure of load. The queue of matters awaiting decision is partly a result of the judge's own recent pace: a judge in a slow spell (a long trial, leave, illness) has more matters waiting and takes longer on the next one, with no change in what arrives. Its estimate is therefore pushed up, and shows that slow spells persist at least as much as it shows that load slows decisions. The count of decisions issued is pushed the other way: the same slow spell lowers it while reserve times lengthen. The count of matters heard is work coming in and is the least affected, so it is the one to read first.</p>
<p>Published decisions of the Federal Court and Tax Court (A2AJ); associate judges and prothonotaries excluded; judges with at least 30 decisions in the within-judge rows; intervals from 500 resamples of judges. Hearings with no published decision are missing from every count. Surname matching can merge two judges of the same name; a check that dropped surnames active for 20 years or more did not change the direction of any estimate, and is not tabulated because the difference from this table would describe fewer than five judges. No individual is identified: bins and distributions over fewer than five judges are withheld. Association only: hard files may be assigned to particular judges at busy times.</p></div>

**For discussion.** (1) Whether a sitting schedule or a count of hearing days, which the Tax Court files hold, would measure load better than published decisions. (2) Whether to separate short matters from trials before comparing.

## 3. Ontario criminal cases around three dates (R3)

The handoff asks for an event-study view of the Ontario Court of Justice series around *R. v. Jordan* (8 July 2016), the COVID-19 emergency (declared in Ontario on 17 March 2020) and the federal bail reform (Bill C-48, Royal Assent 5 December 2023). The pass is descriptive: nothing here separates an event from whatever else changed in those months.

**Four faults in the court's files had to be handled first.** The first two affect what the public Criminal page shows as well.

1. **Toronto is missing from every 2023 month.** The province rows for 2023 are Ontario less Toronto, whatever their label, and Toronto returns in January 2024: one month after the bail-reform date. A province-wide comparison across that month would mostly measure Toronto's return. The series below is Ontario excluding Toronto throughout, built from the six other regions.
2. **The 2026 edition of one file disagrees with the 2025 edition.** Each yearly file covers two years of months, so most months appear in two editions. For October 2024 to December 2025 the 2026 edition of the disposition-rate file reports average days to disposition, appearances and the share over 18 months far above the 2025 edition for the same months, with case counts that agree to within two. The chart below shows the overlap. The cause is not known. It appears to be specific to that file: the court's annual file by offence for October 2025 to September 2026 is in line with earlier years. The duration measures here therefore use the 2025 and earlier editions.
3. **The 2021 edition labels its regional sheets three months early.** Its region and courthouse sheets run October 2019 to September 2021, while its province sheet runs January 2020 to December 2021. Every figure those sheets share with the 2020 and 2022 editions matches after adding three months, and none matches before. We add the three months. Left alone, the fall of April 2020 would have appeared in January 2020, before the event.
4. **In three editions the newest year of the regional sheets does not add up.** For each edition and year we weight the regions' average days by their dispositions and compare the result with the edition's own province sheet. In 29 of 32 edition-years the two agree within two days in every month but at most one. In the 2022 months of the 2022 edition, the 2023 months of the 2023 edition and the 2025 months of the 2025 edition they agree in five months or fewer, and most region sheets match the next edition only after a one-month shift. Those three blocks are not used. The next edition supplies 2022 and 2023. For 2025 the next edition is the 2026 one, so the duration measures below stop in December 2024.

```js
const edDays = editions.filter(d => d.measure === "avg_days_all").flatMap(d => [
  {date: asDate(d.month), edition: "2025 edition", value: d.edition_2025},
  {date: asDate(d.month), edition: "2026 edition", value: d.edition_2026}
]);
display(Plot.plot({
  height: 240, marginLeft: 50,
  x: {label: null}, y: {label: "average days to disposition", grid: true, zero: true},
  color: {legend: true, domain: ["2025 edition", "2026 edition"]},
  marks: [
    Plot.lineY(edDays, {x: "date", y: "value", stroke: "edition", marker: "dot", tip: true}),
    Plot.text(edDays.filter(d => d.date.getTime() === d3.max(edDays, e => e.date.getTime())), {x: "date", y: "value", text: "edition", dx: 6, textAnchor: "start"})
  ],
  marginRight: 90
}));
```

```js
const edMean = d3.mean(editions.filter(d => d.measure === "avg_days_all"), d => d.ratio_2026_to_2025);
```

<div class="chart-note"><p>The same months in two editions of the court's disposition-rate file, from each edition's sheet for the whole province. On average the 2026 edition is ${d3.format(".0%")(edMean - 1)} higher. On their province sheets, every earlier pair of consecutive editions reports the same average days for the months they share, so a revision of any size is new. The court has not published a reason that we have found, and it has not been asked. Until the cause is known, figures from the 2026 edition should not be joined to earlier ones.</p></div>

```js
const eventPick = view(Inputs.radio(new Map([["Jordan (July 2016)", "jordan"], ["COVID-19 (March 2020)", "covid"], ["Bail reform (December 2023)", "bail"]]), {label: "Event", value: "covid"}));
```

```js
const evMeasures = [["avg_days_all", "Average days to disposition", "days"], ["pct_over_18m", "Share disposed after more than 18 months", "percentage points"], ["disposed", "Cases disposed", "cases"], ["pending", "Cases pending", "cases"]];
const evPlots = evMeasures.map(([m, title, unit]) => {
  const rows = events.filter(d => d.event === eventPick && d.measure === m && d.diff_same_month != null)
    .map(d => ({...d, shown: m === "pct_over_18m" ? 100 * d.diff_same_month : d.diff_same_month}));
  return resize(width => Plot.plot({
    title, subtitle: `Difference from the same month in the year before (${unit})`, width, height: 240, marginLeft: 60,
    x: {label: "months from the event", ticks: [-24, -12, 0, 12, 24]},
    y: {label: null, grid: true},
    marks: [
      Plot.ruleY([0]), Plot.ruleX([0], {strokeDasharray: "3,3"}),
      Plot.lineY(rows, {x: "offset_months", y: "shown"}),
      Plot.dot(rows, {x: "offset_months", y: "shown", r: 2, fill: "currentColor", tip: {channels: {month: d => d3.utcFormat("%b %Y")(asDate(d.month)), value: "value"}}})
    ]
  }));
});
display(html`<div class="grid grid-cols-2">${evPlots.map(p => html`<div class="card">${p}</div>`)}</div>`);
```

<div class="chart-note"><p>Each point is a month's value less the value in the same calendar month of the year before the event, which removes the court's seasonal pattern. The twelve months before the event are zero by construction; the year before that shows the trend the series was already on. Ontario excluding Toronto, adult and youth cases together. The two duration panels end in December 2024, which is twelve months after the bail-reform date; the counts run to September 2026. Durations are averages over the cases disposed in the month: they fall when only quick matters are being heard, as in spring 2020, and rise when old cases are cleared. They are shown beside dispositions and pending cases for that reason. Regional averages are combined using each region's dispositions as weights, which reproduces the court's own totals to within about two days.</p></div>

```js
display(Inputs.table(spread.filter(d => d.event === eventPick), {
  columns: ["window", "measure_label", "change", "n_courthouses", "p10", "p50", "p90", "share_of_courthouses_up"],
  header: {window: "Window", measure_label: "Measure", change: "Change", n_courthouses: "Courthouses", p10: "10th percentile", p50: "Median", p90: "90th percentile", share_of_courthouses_up: "Courthouses with an increase"},
  format: Object.fromEntries([...["p10", "p50", "p90"].map(c => [c, (v, i, rows) => rows[i].change === "ratio" ? d3.format(".2f")(v) : d3.format("+.3~g")(v)]), ["share_of_courthouses_up", pct]]),
  layout: "auto"
}));
```

<div class="chart-note"><p>How widely the change differs across courthouses: the change in each courthouse's 12-month average from the year before the event, for courthouses outside Toronto with at least 30 dispositions a month. Differences are in days or in share; the ratio for cases disposed is after ÷ before. The figures are censuses published by the court, so there is no sampling interval; the spread across courthouses is the range shown.</p>
<p><strong>What it cannot show.</strong> These are before-and-after comparisons with no control group. <em>Jordan</em> changed the legal test for every court at once, COVID-19 changed everything at once, and the bail reform came into effect while the backlog from 2020 was still being cleared. The bail reform acts on who is detained before trial, and no series here measures that directly. Source: Ontario Court of Justice criminal statistics, which use Ministry of the Attorney General data and carry the court's disclaimer.</p></div>

**For discussion.** (1) The 2026 edition's figures need an answer from the court or the ministry before the recent months can be used, and the label faults in the regional sheets are worth reporting to them at the same time. (2) Whether a comparison group exists for *Jordan*: the 18-month ceiling binds some offence groups far more than others. (3) Whether the bail files (2015 to 2026), not yet read, are the right source for the bail reform.

## 4. Reserve time at other courts of appeal (R5)

The decision collection taken on 2 December includes four more courts of appeal: British Columbia, Nova Scotia, Newfoundland and Labrador, and Yukon. Their reserve times give the Court of Appeal for Ontario a benchmark without any new collection.

**Comparability comes first.** Courts differ in what they publish. British Columbia publishes many oral reasons given from the bench; Ontario publishes many short endorsements released within days. The comparison below is therefore among reserved decisions only, that is, decisions released at least one day after the hearing, and the share released the same day is shown separately. Matters decided in writing are left out. A court-year is shown only where at least 80% of decisions gave a hearing date and no more than 5% of those dates had to be rejected. This cut does not make the courts alike: it removes a fifth or more of British Columbia's decisions and about one in a hundred of Ontario's, so Ontario's endorsements released within days remain and pull its figures down.

```js
const apRows = appeal.filter(d => d.usable && d.reserved_p50_days != null && d.court !== "YKCA" && d.year >= 2005);
// a year that is missing or not usable breaks the line instead of being bridged
const ap = d3.groups(apRows, d => d.court_name).flatMap(([name, rows]) => {
  const byYear = new Map(rows.map(d => [d.year, d]));
  const [y0, y1] = d3.extent(rows, d => d.year);
  return d3.range(y0, y1 + 1).map(y => byYear.get(y) ?? {court_name: name, year: y, reserved_p50_days: null});
});
display(Plot.plot({
  height: 320, marginLeft: 50, marginRight: 150,
  x: {label: null, tickFormat: "d"},
  y: {label: "median days, hearing to decision, reserved decisions (95% interval)", grid: true},
  color: {legend: true},
  marks: [
    Plot.ruleX(apRows, {x: "year", y1: "reserved_p50_lo", y2: "reserved_p50_hi", stroke: "court_name", strokeOpacity: 0.35}),
    Plot.lineY(ap, {x: "year", y: "reserved_p50_days", stroke: "court_name"}),
    Plot.dot(apRows, {x: "year", y: "reserved_p50_days", stroke: "court_name", r: 2.5, tip: {channels: {"reserved decisions": "n_reserved", "75th percentile": "reserved_p75_days", "90th percentile": "reserved_p90_days", "released the same day": d => pct(d.same_day_share)}}}),
    Plot.text(apRows, Plot.selectLast({x: "year", y: "reserved_p50_days", z: "court_name", text: "court_name", dx: 8, textAnchor: "start"}))
  ]
}));
```

```js
const apLatest = d3.max(appeal, d => d.year) - 1;
display(Inputs.table(appeal.filter(d => d.year === apLatest), {
  columns: ["court_name", "n_decisions", "hearing_date_read_share", "misread_share", "same_day_share", "n_reserved", "reserved_p50_days", "reserved_p75_days", "reserved_p90_days", "reserved_share_over_180d"],
  header: {court_name: `Court of appeal, ${apLatest}`, n_decisions: "Decisions", hearing_date_read_share: "Hearing date read", misread_share: "Dates rejected", same_day_share: "Released same day", n_reserved: "Reserved", reserved_p50_days: "Median days", reserved_p75_days: "75th pct", reserved_p90_days: "90th pct", reserved_share_over_180d: "Over 180 days"},
  format: {hearing_date_read_share: pct, misread_share: pct1, same_day_share: pct, reserved_share_over_180d: pct, reserved_p50_days: num, reserved_p75_days: num, reserved_p90_days: num},
  layout: "auto"
}));
```

<div class="chart-note"><p>Published decisions (A2AJ, unofficial texts). British Columbia and Yukon state the hearing in a labelled block of the header; for Nova Scotia and Newfoundland and Labrador the date is found by rule in the opening of the decision, which is less exact. The last hearing day is used. A gap in a line is a year that is missing or did not meet the two conditions above: British Columbia to 2008 (an older header layout), about half of Nova Scotia's years (too many rejected dates) and British Columbia's 2011, for which the collection holds no decisions. Yukon has too few decisions a year for a yearly median. The last year shown is partial. "Dates rejected" are hearing dates that fall after the decision or more than ten years before it; a wrong date that falls before the decision is not caught. Intervals: bootstrap, 95%. No adjustment is made for the mix of appeals.</p>
<p><strong>What it cannot show yet.</strong> Whether Ontario decides reserved appeals faster than the other courts. Its median here mostly reflects the short endorsements it publishes and the others do not. A like-for-like comparison would keep only full panel reasons in every court.</p></div>

**For discussion.** (1) Whether to restrict every court to decisions with full written reasons, for example by length, before comparing. (2) Whether to add the complement of each court, which the judicial affairs snapshots hold for every province, and ask the first question again across five appeal courts.

## 5. Delay attributed to the court itself (pilot, R2)

Charter s. 11(b) rulings are the one place where a court states, case by case, how much of the time to trial was the institution's own. The pilot covers Court of Appeal for Ontario decisions that deal with s. 11(b). Decisions under a publication ban or sealing notice are left out before anything is read.

**The two legal frameworks do not record the same thing.** Before discussing a share of institutional delay, it is necessary to make clear what the decisions hold. Under *Morin* (to July 2016) a court sorted the time to trial into inherent, Crown, defence, institutional and neutral periods, so institutional delay is itemized. *Jordan* (from 8 July 2016) dropped that sorting: a court computes total delay and subtracts defence delay to get net delay. Net delay is everything the defence did not cause: the time any case needs, Crown delay, institutional delay and discrete exceptional events such as the pandemic closures. Delay from exceptional events is then deducted before the result is compared with a ceiling of 18 months in the provincial court or 30 months in the superior court, which is why net delay can be over the ceiling without a stay. Institutional delay is not itemized, so net delay is only a loose upper bound on it.

```js
display(Inputs.table(s11b, {
  columns: ["period", "n_decisions", "n_restricted_dropped", "n_open", "says_institutional_delay_share", "says_net_delay_share", "n_read", "n_rulings", "n_total_stated", "total_p25", "total_p50", "total_p75", "n_defence_stated", "defence_share_p50", "n_net_stated", "net_p50", "n_net_and_ceiling_stated", "net_over_ceiling_share", "n_institutional_stated", "n_institutional_combined_or_partial", "institutional_share_p50", "n_outcome_known", "stay_share"],
  header: {period: "Decisions dated", n_decisions: "Decisions", n_restricted_dropped: "Left out (ban or seal)", n_open: "Not under a ban or seal", says_institutional_delay_share: "Use the words \"institutional delay\"", says_net_delay_share: "Use \"net delay\"", n_read: "Read by the AI", n_rulings: "Rule on s. 11(b)", n_total_stated: "State total delay", total_p25: "Total, 25th pct (months)", total_p50: "Total, median", total_p75: "Total, 75th pct", n_defence_stated: "State defence delay", defence_share_p50: "Median defence share", n_net_stated: "State net delay", net_p50: "Median net (months)", n_net_and_ceiling_stated: "State net delay and a ceiling", net_over_ceiling_share: "Net delay over the ceiling", n_institutional_stated: "State total and a clean institutional figure", n_institutional_combined_or_partial: "Combined or partial figure only", institutional_share_p50: "Median institutional share", n_outcome_known: "Result shown in the excerpt", stay_share: "Ended in a stay"},
  format: {says_institutional_delay_share: pct, says_net_delay_share: pct, defence_share_p50: pct, net_over_ceiling_share: pct, institutional_share_p50: pct, stay_share: pct, total_p25: d3.format(".1f"), total_p50: d3.format(".1f"), total_p75: d3.format(".1f"), net_p50: d3.format(".1f")},
  layout: "auto"
}));
```

```js
const s11bRead = d3.sum(s11b, d => d.n_read ?? 0);
const s11bShare = s11b.filter(d => d.institutional_share_p50 != null).length;
const s11bClean = d3.sum(s11b, d => d.n_institutional_stated ?? 0);
```

<div class="chart-note"><p><span class="status">Not validated</span> ${s11bRead ? html`The delay figures were read by an AI assistant from the paragraphs of each decision that state the delay arithmetic. They have not been checked by a person.` : html`The AI reading of the delay figures is not loaded in this build, so only the counts are shown.`} A blank reading sheet for 60 decisions, spread over the three periods and carrying none of the AI's readings, has been prepared for hand-coding; agreement will be reported before any figure is used. A distribution is shown only where at least 10 decisions state the figure. The reader saw the paragraphs that carry the delay arithmetic and not whole decisions, so the result of the appeal is often missing, and the share ending in a stay is likely too high (the rule that picks paragraphs looks for the word "stay" and not for a dismissal); an institutional figure that combines Crown and institutional delay, or covers one stage of the case only, is counted separately and kept out of the share.</p>
<p><strong>The pilot's own target is not yet measurable.</strong> ${s11bRead ? html`A median institutional share can be shown for ${s11bShare} of the ${s11b.length} periods: only ${s11bClean} decisions in all state both a total and a clean institutional figure.` : ""} The share a court attributes to the institution can be read from a small number of older decisions, and a first pass cannot say more than that.</p>
<p><strong>This is a selected sample.</strong> These are cases where delay was litigated at trial and then appealed, in one appeal court. They say how the Court of Appeal for Ontario divided the delay in contested cases, and nothing about delay in ordinary cases. Further selection comes from the rules: English texts only; decisions that mention s. 11(b) fewer than three times are missed, which leaves out short endorsements; the oldest decisions have no numbered paragraphs and gave the reader nothing; and decisions under a publication ban, which sexual-offence and youth cases often are, are left out. The rule that detects a ban is cautious and probably drops some decisions that carry none. Source: A2AJ decision texts.</p></div>

**For discussion.** (1) Whether the institutional share is still the right target, given that *Jordan* stopped recording it, or whether net delay against the ceiling is the measure to build from 2016 on. (2) Whether trial-level s. 11(b) rulings, where most of these decisions are made, can be obtained; they are not in the collection we use. (3) Who hand-codes the validation set.
