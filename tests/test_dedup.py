"""
Unit tests for sha256_bytes and write_original — no HTTP layer.
"""
import hashlib
from pathlib import Path

import pytest

from photo_service.services.hasher import sha256_bytes, sha256_file
from photo_service.services.storage import write_original

KNOWN_INPUT = b"hello world"
KNOWN_SHA256 = hashlib.sha256(KNOWN_INPUT).hexdigest()


def test_sha256_bytes_known_input():
    assert sha256_bytes(KNOWN_INPUT) == KNOWN_SHA256


def test_sha256_bytes_returns_lowercase_hex():
    result = sha256_bytes(b"test data")
    assert result == result.lower()
    assert all(c in "0123456789abcdef" for c in result)
    assert len(result) == 64


def test_sha256_file_delegates_to_bytes(tmp_path):
    f = tmp_path / "test.txt"
    f.write_bytes(KNOWN_INPUT)
    assert sha256_file(f) == KNOWN_SHA256


def test_write_original_creates_file_at_expected_path(tmp_path):
    data = b"image bytes"
    hash_val = sha256_bytes(data)
    relative = write_original(data, hash_val, ".jpg", tmp_path)
    assert relative == f"originals/{hash_val}.jpg"
    dest = tmp_path / "originals" / f"{hash_val}.jpg"
    assert dest.exists()
    assert dest.read_bytes() == data


def test_write_original_creates_originals_subdir(tmp_path):
    data = b"test"
    hash_val = sha256_bytes(data)
    write_original(data, hash_val, ".png", tmp_path)
    assert (tmp_path / "originals").is_dir()


def test_write_original_idempotent_does_not_raise(tmp_path):
    data = b"image bytes"
    hash_val = sha256_bytes(data)
    write_original(data, hash_val, ".jpg", tmp_path)
    write_original(data, hash_val, ".jpg", tmp_path)  # second call must not raise
    assert (tmp_path / "originals" / f"{hash_val}.jpg").exists()


def test_write_original_no_extension(tmp_path):
    data = b"no extension file"
    hash_val = sha256_bytes(data)
    relative = write_original(data, hash_val, "", tmp_path)
    assert relative == f"originals/{hash_val}"
    assert (tmp_path / "originals" / hash_val).exists()
