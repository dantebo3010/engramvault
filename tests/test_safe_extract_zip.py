"""Tests for ZIP extraction bounds in safe_extract_zip."""

import io
import zipfile

import pytest

from engramvault.adapters.base import safe_extract_zip


def _zip(entries):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries:
            zf.writestr(name, data)
    buffer.seek(0)
    return zipfile.ZipFile(buffer)


def test_rejects_total_uncompressed_size_over_limit(tmp_path):
    with _zip([("a.txt", b"x" * 100), ("b.txt", b"y" * 100)]) as zf:
        with pytest.raises(ValueError, match="dimensione decompressa"):
            safe_extract_zip(zf, tmp_path, max_total_bytes=150)
    assert list(tmp_path.iterdir()) == []


def test_rejects_too_many_members(tmp_path):
    with _zip([("a.txt", b"x"), ("b.txt", b"y")]) as zf:
        with pytest.raises(ValueError, match="troppi file"):
            safe_extract_zip(zf, tmp_path, max_members=1)
    assert list(tmp_path.iterdir()) == []


def test_rejects_high_compression_ratio(tmp_path):
    with _zip([("big.txt", bytes(11 * 1024 * 1024))]) as zf:
        with pytest.raises(ValueError, match="rapporto di compressione"):
            safe_extract_zip(zf, tmp_path, max_ratio=10)
    assert list(tmp_path.iterdir()) == []


def test_extracts_archive_within_limits(tmp_path):
    with _zip([("a.txt", b"hello")]) as zf:
        safe_extract_zip(zf, tmp_path, max_total_bytes=10, max_members=1)
    assert (tmp_path / "a.txt").read_bytes() == b"hello"
