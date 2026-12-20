import base64
import os

from importlib import import_module

main = import_module("deja_undo.main")


def test_reference_cache_refreshes_and_preserves_order(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "ASSETS_DIR", tmp_path)
    main._encode_reference_image.cache_clear()
    open_path = tmp_path / "bread_boxes_open.jpg"
    closed_path = tmp_path / "bread_boxes_closed.jpg"
    open_path.write_bytes(b"first")
    first = main._load_reference_images_b64()
    assert first == [base64.b64encode(b"first").decode("ascii")]
    first.clear()
    assert main._load_reference_images_b64() == [base64.b64encode(b"first").decode("ascii")]
    info = main._encode_reference_image.cache_info()
    assert (info.hits, info.misses) == (1, 1)

    previous = open_path.stat()
    open_path.write_bytes(b"other")
    os.utime(open_path, ns=(previous.st_atime_ns, previous.st_mtime_ns + 1_000_000_000))
    closed_path.write_bytes(b"closed")
    assert main._load_reference_images_b64() == [
        base64.b64encode(b"other").decode("ascii"),
        base64.b64encode(b"closed").decode("ascii"),
    ]
    open_path.unlink()
    assert main._load_reference_images_b64() == [base64.b64encode(b"closed").decode("ascii")]
    closed_path.unlink()
    assert main._load_reference_images_b64() == []
