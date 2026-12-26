import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "storage_inventory", Path(__file__).parent.parent / "scripts" / "storage_inventory.py"
)
storage_inventory = importlib.util.module_from_spec(spec)
spec.loader.exec_module(storage_inventory)


def test_rows_add_up_and_folders_are_labelled(tmp_path):
    for name, size in [
        ("raw/s10_fc_fca_dockets/a.json", 3),
        ("raw/s3/b.json", 5),
        ("processed/s3/c.parquet", 7),
        ("processed/links/d.parquet", 11),
        ("manifest.jsonl", 13),
        ("raw/new_folder/e.txt", 17),
    ]:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * size)
    rows = {r["label"]: r for r in storage_inventory.inventory(tmp_path)}
    a2aj = rows["S3 A2AJ decisions"]
    assert (a2aj["raw_bytes"], a2aj["processed_bytes"]) == (5, 7)
    assert rows["S10 and S11 Federal Court and FCA dockets"]["raw_files"] == 1
    assert rows["Linked records (across sources)"]["processed_bytes"] == 11
    assert rows["Request log"]["other_bytes"] == 13
    assert rows["Unclassified"]["raw_bytes"] == 17
    total = sum(v for r in rows.values() for k, v in r.items() if k.endswith("_bytes"))
    assert total == 56
