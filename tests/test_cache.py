from hevy_substitutes.cache import ExpiringCache


def test_cache_keeps_per_key_until_expiry_or_drop() -> None:
    now = [0.0]
    loads: list[str] = []
    cache: ExpiringCache[str] = ExpiringCache(300, clock=lambda: now[0])

    def get(key: str) -> str:
        return cache.get(key, lambda: loads.append(key) or key)

    assert [get("a"), get("a"), get("b")] == ["a", "a", "b"]
    assert loads == ["a", "b"]
    now[0] = 301
    get("a")
    cache.drop("a")
    get("a")
    assert loads == ["a", "b", "a", "a"]
