"""Only synthetic HTTP substitutes; these are not public-API receipts."""
import json

import pytest

from fetch_human_preflight_s2_metadata import fetch
from prepare_human_preflight_s2 import evidence_keys, validate_metadata_only


def test_s2_metadata_declaration_requires_checked_nested_fields():
    original = {"paperId": "external-paper", "title": "Published title", "abstract": "Published abstract",
                "authors": [{"authorId": "123", "name": "Author"}], "externalIds": {"CorpusId": 77},
                "openAccessPdf": {"url": "", "status": None, "license": None, "disclaimer": "Notice"}, "year": 2025}
    validate_metadata_only(original)
    for modified in ({**original, "review": "human original"},
                     {**original, "authors": [{"name": "A", "review": "hidden human original"}]},
                     {**original, "externalIds": {"DOI": {"review": "hidden"}}},
                     {**original, "year": True}):
        with pytest.raises(ValueError):
            validate_metadata_only(modified)


def test_s2_identity_filter_includes_external_versions_and_canonical_title():
    keys = evidence_keys({"paperId": "s2-id", "externalIds": {"ArXiv": "2501.00001"}, "title": "Original Title"})
    assert ("id", "2501.00001") in keys and ("id", "arxiv:2501.00001") in keys
    assert ("title", "original title") in keys


def test_public_s2_rate_limit_stops_without_retry_or_key(tmp_path, monkeypatch):
    import requests
    calls = []

    class Response:
        status_code = 429
        content = b'{"message":"test-only rate limit"}'
        headers = {"Content-Type": "application/json", "Retry-After": "60"}

    class Session:
        auth = None
        def mount(self, *args): pass
        def get(self, endpoint, **kwargs):
            calls.append((endpoint, kwargs))
            assert kwargs["timeout"] == 20 and kwargs["allow_redirects"] is False
            assert "x-api-key" not in kwargs["headers"]
            return Response()

    monkeypatch.setattr(requests, "Session", Session)
    source = tmp_path / "synthetic-pending.json"
    source.write_text(json.dumps({"partitions": {
        "static": {"missing": [{"paper_id": "s1", "title": "Synthetic title"}]},
        "rotating": {"missing": [{"paper_id": "r1", "title": "Synthetic title2"}]}}}))
    receipt_path = fetch(preparation_receipt=source, output_root=tmp_path / "synthetic-capture")
    receipt = json.loads(receipt_path.read_text())
    assert len(calls) == receipt["request_count"] == 1
    assert receipt["records"][1]["status"] == "not_attempted_batch_stopped"
    assert receipt["formal_s2_ready"] is False
    assert receipt["api_key_used"] is False
    assert receipt["model_calls"] == {"generative": 0, "embedding": 0}


def test_public_s2_rejects_path_escape_before_writing_or_requesting(tmp_path, monkeypatch):
    import requests
    monkeypatch.setattr(requests, "Session", lambda: pytest.fail("No HTTP client may be created"))
    source = tmp_path / "synthetic-pending.json"
    source.write_text(json.dumps({"partitions": {"static": {"missing": [
        {"paper_id": "../../escape", "title": "Synthetic title"}]}, "rotating": {"missing": []}}}))
    output = tmp_path / "capture"
    with pytest.raises(ValueError, match="paper_id"):
        fetch(preparation_receipt=source, output_root=output)
    assert not output.exists()
    assert not (tmp_path / "escape").exists()


def test_public_s2_rejects_symlink_output_parent_before_writing_or_requesting(tmp_path, monkeypatch):
    import requests
    monkeypatch.setattr(requests, "Session", lambda: pytest.fail("No HTTP client may be created"))
    source = tmp_path / "synthetic-pending.json"
    source.write_text(json.dumps({"partitions": {"static": {"missing": [
        {"paper_id": "safe-id", "title": "Synthetic title"}]}, "rotating": {"missing": []}}}))
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises(ValueError, match="canonical"):
        fetch(preparation_receipt=source, output_root=link / "capture")
    assert not (real / "capture").exists()
