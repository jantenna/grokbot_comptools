"""JavaScript-shell HTML fixtures for the never-silent tests (synthetic, no real data)."""

from __future__ import annotations

import json
import random


def build_html_js_shell() -> tuple[str, str]:
    rng = random.Random(31)
    products = [
        {"name": f"Item {i}", "price": round(rng.uniform(10, 90), 2)} for i in range(40)
    ]
    products[17] = {"name": "Alpine Trail Jacket", "price": 189.0}
    html = (
        '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>Shop</title>'
        '<link rel="stylesheet" href="/static/app.css"></head><body>'
        '<div id="root"></div>'
        "<noscript>You need to enable JavaScript to run this app.</noscript>"
        f"<script>window.__DATA__ = {json.dumps({'products': products})};</script>"
        '<script src="/static/bundle.js"></script></body></html>'
    )
    return html, "https://shop.example.com/catalog"



def build_html_js_catalog() -> tuple[str, str]:
    rng = random.Random(131)
    items = [{"sku": f"SKU-{i:03d}", "name": f"Item {i}", "price": i + 3} for i in range(30)]
    items[4] = {"sku": "CKM-24", "name": "Cedar Kiln Mug", "price": 24}
    css = "\n".join(
        f".c{i}{{margin:{i % 9}px;color:#{rng.randint(0, 0xFFFFFF):06x}}}" for i in range(80)
    )
    html = (
        '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>Catalog</title>'
        f"<style>{css}</style></head><body>"
        '<div id="root"></div>'
        "<noscript>You need to enable JavaScript to run this app.</noscript>"
        f"<script>window.__DATA__ = {json.dumps({'items': items})};</script>"
        '<script src="/static/catalog.js"></script></body></html>'
    )
    return html, "https://shop.example.com/mugs"



def build_html_js_board() -> tuple[str, str]:
    rng = random.Random(137)
    padding = "".join(f"/* tile {i} */.t{i}{{width:{i % 40}px}}" for i in range(100))
    state = {
        "status": "queue depth is 417",
        "rows": [{"id": i, "n": rng.randint(0, 50)} for i in range(40)],
    }
    html = (
        '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>Board</title>'
        f"<style>{padding}</style></head><body>"
        '<div id="__next"></div><p>Loading the board.</p>'
        f"<script>window.__STATE__ = {json.dumps(state)};</script>"
        '<script src="/static/board.js"></script></body></html>'
    )
    return html, "https://status.example.com/board"

