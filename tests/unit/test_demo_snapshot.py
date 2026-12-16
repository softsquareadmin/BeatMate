import json

import pytest

from scripts import demo_snapshot


def test_demo_snapshot_is_validated_before_replacing_the_existing_file(tmp_path, monkeypatch):
    path = tmp_path / "dataset.json"
    old = {"version": "old", "visits": []}
    new = {"version": "new", "visits": [{"name": "Praveen Raj"}]}
    path.write_text(json.dumps(old), encoding="utf-8")
    replace = demo_snapshot.os.replace

    def checked_replace(source, destination):
        assert source.parent == path.parent
        assert json.loads(source.read_text(encoding="utf-8")) == new
        assert json.loads(path.read_text(encoding="utf-8")) == old
        replace(source, destination)

    monkeypatch.setattr(demo_snapshot.os, "replace", checked_replace)
    demo_snapshot.write_snapshot(path, new)
    assert json.loads(path.read_text(encoding="utf-8")) == new
    assert list(tmp_path.iterdir()) == [path]


def test_interrupted_demo_write_preserves_the_valid_snapshot(tmp_path, monkeypatch):
    path = tmp_path / "dataset.json"
    old = {"version": "old", "visits": []}
    path.write_text(json.dumps(old), encoding="utf-8")

    def interrupted_write(data, stream, **kwargs):
        stream.write('{"version":')
        raise RuntimeError("Interrupted update")

    monkeypatch.setattr(demo_snapshot.json, "dump", interrupted_write)
    with pytest.raises(RuntimeError, match="Interrupted update"):
        demo_snapshot.write_snapshot(path, {"version": "new", "visits": []})
    assert json.loads(path.read_text(encoding="utf-8")) == old
    assert list(tmp_path.iterdir()) == [path]
