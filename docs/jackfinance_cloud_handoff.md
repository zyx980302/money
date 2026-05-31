# Jackfinance Cloud Handoff

Date: 2026-03-24

## Project Goal

This project was adapted to run an English-language X account focused on beginner-friendly finance education with monetization in mind.

Core positioning:
- explain finance in simple English
- cover stocks, futures, options, Bitcoin, Ethereum, macro, earnings, and risk
- optimize for monetization and traffic conversion
- append a bilingual moomoo SG CTA to published content

## Main Product Decisions

- X is the primary publishing platform.
- Threads is not currently active.
- Short posts should be clear, useful, and beginner-friendly.
- Long-form content should be published as X Articles through the article composer, not as normal posts.
- Long-form content should include a cover image and multiple inline images.
- CTA should appear only once and only at the end, with extra spacing before it.
- The long-form button should generate a fresh article whenever possible instead of relying on a fixed stock of prewritten articles.

## Implemented Work

- Added bilingual CTA support in configuration helpers.
- Updated X posting flow to sanitize AI wrapper text.
- Added queue-based short-post publishing from the project scheduler.
- Built a long-running scheduler service and a Chinese desktop control panel.
- Added immediate short-post and immediate long-article actions.
- Added fresh long-article generation logic for finance topics.
- Added article image generation hooks for cover and inline visuals.
- Updated article publishing logic to use the X Article composer flow.

## Content Direction

Recommended recurring themes:
- how to read a stock like a business
- how to read earnings and forward guidance
- covered calls, cash-secured puts, protective puts, collars, spreads, and the wheel
- macro through growth, inflation, rates, and liquidity
- Bitcoin ETF flows, liquidity, and Ethereum use-case framing
- position sizing and beginner risk control

## Important Safety Note

The local files below were intentionally not included in cloud handoff because they may contain private machine paths, browser sessions, or local secrets:
- `config.json`
- `.mp/`
- browser profile paths
- local session caches

If cloud deployment needs runtime credentials, add them separately in a secure way.
