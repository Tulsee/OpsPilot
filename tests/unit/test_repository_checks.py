from scripts.check_repository import committed_junk, contract_drift, migration_drift


def test_models_match_migrations_and_contract():
    assert migration_drift() == []
    assert contract_drift() == []


def test_junk_is_reported(tmp_path):
    (tmp_path / "a.txt").write_text("key AKIA" + "ABCDEFGHIJKLMNOP")
    (tmp_path / ".env").write_text("X=1")
    (tmp_path / "ok.md").write_text("fine")
    found = committed_junk(sorted(tmp_path.iterdir()))
    assert len(found) == 2 and "credential" in found[1]
