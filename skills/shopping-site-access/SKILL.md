---
name: shopping-site-access
description: Use when a task needs a price or a product check on a retail site. Try gb shop first; fall back to the real browser, not curl. Amazon is special-cased.
---

# Shopping site access

## 1. Try `gb shop` first

`gb shop` compares prices from free sources and prints one line per offer. It never fetches amazon.com. Amazon prices come from third-party comparison pages (Bing Shopping, Slickdeals) read with the optional `firecrawl-local` binary.

```bash
gb shop search "atomic habits james clear"          # all enabled providers, cheapest first
gb shop search "anker 735 nano ii 65w" --amazon     # only rows sold by Amazon
gb shop price 9780735211292                        # barcode (UPC/EAN/ISBN-13) via UPCitemdb, no key
gb shop providers                                  # what is enabled and how to enable the rest
```

- A site that returns a bot check, captcha or 403 is marked blocked and skipped. Do not retry it with tricks.
- Check the title: a comparison row can be a different variant or bundle. Slickdeals rows are deal posts, not live prices.
- If `gb shop` finds nothing usable (exit 3, no relevant rows, or no Amazon row), go to the browser steps below.

## 2. Amazon (special case)

Amazon refuses AI agents. It shows a page saying so on the checkpoint. **Never** try to get past that page. Do not click through, retry with tricks, or use curl/proxies against Amazon.

For Amazon prices, use only:

1. **CamelCamelCamel** — public product and price-history pages on camelcamelcamel.com. Open them in a real browser; a short Cloudflare check usually clears on its own.
2. **Links the user provides** — product or tracker URLs they paste.

Do not scrape Amazon itself for prices.

## 3. Other retailers (real browser)

For Best Buy, Walmart, Target, B&H, Costco, eBay, and similar retail sites, use the **real browser**, not curl. curl was blocked on Best Buy, Walmart, Target, B&H, and Costco while the real browser loaded them (measured). A 403 from curl is not a verdict about the site. Retry once in the browser.

A normal human check is fine to complete the way a person would: a checkbox, a press-and-hold button, or a puzzle. Do not use evasion tricks: no proxies, VPN, or IP switching, no cookie clearing, and no spoofed identities.

**If the site is still blocked, stop** and say so. Do not escalate.

## Never check out

Do not check out, bid, or send an offer without explicit human approval.

## How to shop the page

- Use filters. A keyword-only search is not enough. On eBay, set the item-specific aspect filters in the category.
- Text first. Read the page text or a snapshot. Take at most one screenshot per page state, and only when appearance is the question.
- Report each candidate with its own product page URL and the price as shown.
