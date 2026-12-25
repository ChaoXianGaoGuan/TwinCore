from twin_app.runtime.footprint import footprint


def test_storage_footprint_counts_files_separately_without_touching_them(tmp_path):
    path = tmp_path / "case.db"
    path.write_bytes(b"one")
    assert footprint(":memory:") is None
    assert footprint(path)["database_bytes"] == 3
    objects = tmp_path / "case.db.objects"
    datasets = tmp_path / "case.db.datasets"
    staging = datasets / "build-ready"
    staging.mkdir(parents=True)
    objects.mkdir()
    (objects / "1.bin").write_bytes(b"11")
    (objects / "2.part").write_bytes(b"123")
    (datasets / "z.zip").write_bytes(b"123456")
    (datasets / "z.csv").write_bytes(b"01")
    (staging / "data.csv").write_bytes(b"1234")
    assert footprint(path) == dict(database_bytes=3, objects_bytes=2, staging_bytes=7, datasets_bytes=8, partial=False)
    assert footprint(path, budget_s=0)["partial"]
    assert (objects / "2.part").read_bytes() == b"123"
