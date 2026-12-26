---
title: Data storage
---

# Data storage

This page shows how much space the project's data takes up on the owner's computer, by source. Raw files are the responses as they were fetched, and processed files are the tables that the pipeline builds from them.

```js
const rows = await FileAttachment("review-data/storage_inventory.csv").csv({typed: true});
```

```js
const bytes = (d) => d.raw_bytes + d.processed_bytes + d.other_bytes;
const files = (d) => d.raw_files + d.processed_files + d.other_files;
const size = (b) => b === 0 ? "–" : b >= 1e9 ? `${(b / 1e9).toFixed(2)} GB` : b >= 1e6 ? `${(b / 1e6).toFixed(1)} MB` : b >= 1e3 ? `${(b / 1e3).toFixed(1)} kB` : `${b} B`;
const count = (n) => n.toLocaleString("en-CA");
const total = (list, f) => d3.sum(list, f);
const day = rows[0].measured_on;
const measured = new Date(day).toLocaleDateString("en-CA", {year: "numeric", month: "long", day: "numeric", timeZone: "UTC"});
```

The data folder held **${size(total(rows, bytes))}** in ${count(total(rows, files))} files when it was measured on ${measured}.

## By source

```js
const sources = rows.filter(d => d.kind === "source");
display(Inputs.table(sources.map(d => ({
  Source: d.label, "Raw files": d.raw_files, "Raw size": d.raw_bytes, "Processed size": d.processed_bytes, Total: bytes(d)
})), {
  format: {"Raw files": count, "Raw size": size, "Processed size": size, Total: size},
  rows: sources.length + 1, select: false, layout: "auto"
}));
```

## Other files

```js
const other = rows.filter(d => d.kind === "other");
display(Inputs.table(other.map(d => ({Item: d.label, Files: files(d), Size: bytes(d)})), {
  format: {Files: count, Size: size}, rows: other.length + 1, select: false, layout: "auto"
}));
```

<p class="muted">Sizes are sums of file sizes in decimal units (1 GB is 1,000 million bytes), so they are not the space used on disk or in the backups. File counts include the small metadata file saved beside each fetched response, and therefore they are not counts of court files or decisions. The code repository and installed software are not included.</p>
