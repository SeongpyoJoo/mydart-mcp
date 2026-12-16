import pytest


@pytest.fixture(autouse=True)
def _isolated_cache(tmp_path, monkeypatch):
    """테스트가 실제 캐시 폴더(~/.cache/mydart-mcp)를 읽거나 쓰지 않게 한다."""
    monkeypatch.setenv("MYDART_CACHE_DIR", str(tmp_path / "cache"))
