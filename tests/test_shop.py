"""gb shop: parsers on saved public pages, blocked-site handling, provider gating."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from gb import shop
from gb.cli import main

FX = Path(__file__).parent / "fixtures" / "shop"
TODAY = "2026-12-09"


@pytest.fixture(autouse=True)
def _isolated_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GB_SHOP_CACHE", str(tmp_path / "cache"))
    for k in ("EBAY_CLIENT_ID", "EBAY_CLIENT_SECRET", "BESTBUY_API_KEY"):
        monkeypatch.delenv(k, raising=False)


def _fx(name: str) -> str:
    return (FX / name).read_text(encoding="utf-8")


def test_bing_card_layout_amazon_sale_row() -> None:
    offs = shop.parse_bing(_fx("bing-card-atomic.md"), TODAY)
    assert len(offs) >= 8
    amz = [o for o in offs if shop.is_amazon(o)]
    assert amz[0].price == 12.99 and amz[0].was == 27.00
    assert {"Walmart", "Target"} <= {o.site for o in offs}


def test_bing_seller_panel_layout() -> None:
    offs = shop.parse_bing(_fx("bing-panel-lodge.md"), TODAY)
    assert len(offs) == 1
    assert offs[0].price == 24.90 and offs[0].site == "Abt.com"
    assert offs[0].title == 'Lodge 10.25" Cast Iron Skillet'


def test_slickdeals_titles_prices_and_old_flag() -> None:
    offs = shop.parse_slickdeals(_fx("slickdeals-lodge.md"), TODAY)
    assert len(offs) == 5
    first = offs[0]
    assert first.price == 24.90 and first.was == 30.00  # glued "$25$3016% off" unglued
    assert first.site == "Amazon" and "old" in first.note
    # Image-wrapped thread whose alt text starts with "$19.99 |" keeps its title.
    assert "Lid" in offs[1].title and offs[1].price == 19.99
    assert not any(o.title in {"user1", "user2"} for o in offs)  # not a commenter name
    assert any("expired" in o.note for o in offs)


class _Proc:
    def __init__(self, out: str = "", err: str = "", code: int = 0) -> None:
        self.stdout, self.stderr, self.returncode = out, err, code


def test_blocked_page_is_remembered_and_not_refetched(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        assert "--public-only" not in cmd
        assert kw["env"]["FIRECRAWL_CLOUD"] == "off"
        return _Proc("", "warning: This site did not serve the page to this machine (status 403)")

    monkeypatch.setattr(shop.shutil, "which", lambda name: "/usr/bin/firecrawl-local")
    monkeypatch.setattr(shop.subprocess, "run", fake_run)
    with pytest.raises(shop.Blocked):
        shop.fc_scrape("https://blocked.example/search?q=x")
    with pytest.raises(shop.Blocked, match="remembered"):
        shop.fc_scrape("https://blocked.example/other")
    assert len(calls) == 1


def test_challenge_text_in_short_body_is_blocked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shop.shutil, "which", lambda name: "/usr/bin/firecrawl-local")
    monkeypatch.setattr(
        shop.subprocess, "run",
        lambda cmd, **kw: _Proc("Our systems have detected unusual traffic from your computer"),
    )
    with pytest.raises(shop.Blocked):
        shop.fc_scrape("https://challenge.example/")


def test_one_blocked_provider_does_not_fail_others(monkeypatch: pytest.MonkeyPatch) -> None:
    def blocked(q, today):
        raise shop.Blocked("challenge/403 from www.bing.com")

    monkeypatch.setitem(shop.PROVIDERS, "bing", (blocked, lambda: True, ""))
    monkeypatch.setitem(
        shop.PROVIDERS, "slickdeals",
        (lambda q, today: shop.parse_slickdeals(_fx("slickdeals-lodge.md"), today), lambda: True, ""),
    )
    res = shop.run("lodge skillet", ["bing", "slickdeals"])
    assert res.status["bing"].startswith("blocked")
    assert res.status["slickdeals"].startswith("ok")
    assert res.offers


def test_keyed_providers_off_without_env() -> None:
    assert shop.PROVIDERS["ebay"][1]() is False
    assert shop.PROVIDERS["bestbuy"][1]() is False


def test_upcitemdb_parses_offers_and_marks_stale(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = {"items": [{"title": "Example Book", "offers": [
        {"merchant": "Books-A-Million", "price": 21.56, "condition": "New", "updated_t": 4102444800},
        {"merchant": "Old Shop", "price": 9.0, "condition": "New", "updated_t": 1500000000},
        {"merchant": "No Price", "price": 0},
    ]}]}
    monkeypatch.setattr(shop, "_http_json", lambda url, **k: payload)
    offs = shop.p_upcitemdb("978-0-7352-1129-2", TODAY)
    assert [o.site for o in offs] == ["Books-A-Million", "Old Shop"]
    assert offs[0].note == "" and offs[1].note == "stale"
    with pytest.raises(shop.Skipped):
        shop.p_upcitemdb("lodge skillet", TODAY)


def test_cli_search_json_and_amazon_filter(monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    monkeypatch.setitem(
        shop.PROVIDERS, "bing",
        (lambda q, today: shop.parse_bing(_fx("bing-card-atomic.md"), today), lambda: True, ""),
    )
    code = main(["shop", "search", "atomic", "habits", "--sites", "bing", "--amazon", "--json"])
    data = json.loads(capsys.readouterr().out)
    assert code == 0
    assert data["query"] == "atomic habits"
    assert data["offers"] and all(o["site"].startswith("Amazon") for o in data["offers"])
    assert data["offers"][0]["price"] == 12.99


def test_cli_no_provider_exit_3(monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    monkeypatch.setattr(shop, "firecrawl_available", lambda: False)
    code = main(["shop", "price", "kindle", "paperwhite"])
    err = capsys.readouterr().err
    assert code == shop.EXIT_NO_PROVIDER == 3
    assert "no provider could answer" in err and "EBAY_CLIENT_ID" in err


def test_cli_providers(capsys) -> None:
    assert main(["shop", "providers"]) == 0
    out = capsys.readouterr().out
    assert "upcitemdb" in out and "ebay" in out

_SD_BRACKET_TITLE = """- Popular

  [![[NEW] $14.90 | Lodge Wanderlust Series Cast Iron Tent Skillet at Amazon](img)](https://slickdeals.net/f/20480325-new-lodge-tent-skillet)

  [[NEW] $14.90 | Lodge Wanderlust Series Cast Iron Tent Skillet at Amazon](https://slickdeals.net/f/20480325-new-lodge-tent-skillet?src=x)

  Found by user1 • Dec 5, 2026 12:04 PM

  [$15$2025% off](https://slickdeals.net/f/20480325-new-lodge-tent-skillet?src=x)

  \\+ Free S&Hat Amazon

  [2](https://slickdeals.net/f/20480325-new-lodge-tent-skillet?src=x#commentsSection)

  Last Comment by:

  [user2](https://slickdeals.net/f/20480325-new-lodge-tent-skillet?src=x&p=1#post1)
"""


def test_slickdeals_bracketed_title_not_commenter_and_glued_store() -> None:
    offs = shop.parse_slickdeals(_SD_BRACKET_TITLE, TODAY)
    assert len(offs) == 1
    o = offs[0]
    # Title has "[NEW]"; the last-commenter username must never become the title.
    assert o.title == "[NEW] $14.90 | Lodge Wanderlust Series Cast Iron Tent Skillet at Amazon"
    assert o.price == 14.90 and o.was == 20.00
    # "+ Free S&H" glued to "at Amazon" still yields the store.
    assert o.site == "Amazon" and shop.is_amazon(o)
    assert shop.relevant(o, "lodge skillet")
