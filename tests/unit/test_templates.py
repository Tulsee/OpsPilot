from opspilot.ingestion.templates import LogTemplater


def test_frozen_vocabulary_groups_variants_and_flags_unseen(tmp_path):
    t = LogTemplater.fit(
        [f"Connection to worker {i} lost after {i * 3} ms" for i in range(20)]
        + [f"Cache refresh finished in {i} ms" for i in range(20)]
    )
    a = t.template_id("Connection to worker 999 lost after 12 ms")
    assert a == t.template_id("Connection to worker 5 lost after 77 ms") != "UNKNOWN"
    assert t.template_id("Kernel panic: something entirely different happened") == "UNKNOWN"
    t.save(tmp_path / "templates.json")
    again = LogTemplater.load(tmp_path / "templates.json")
    assert again.version == t.version
    assert again.template_id("Connection to worker 1 lost after 1 ms") == a


def test_meaningful_status_codes_are_kept():
    t = LogTemplater.fit(["upstream returned HTTP_503"] * 3 + ["upstream returned HTTP_404"] * 3)
    assert "HTTP_503" in " ".join(t.templates.values())
