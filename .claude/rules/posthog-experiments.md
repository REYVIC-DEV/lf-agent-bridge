# PostHog A/B experiments on TechUnboxed (Lightfunnels) pages

Applies to every PostHog Experiment built for a `pagescore/build_*.py` TechUnboxed
page (a lead-swap, whole-page, or any other V-A/V-B test). Learned building the
sleep-masks lead-swap test (experiment 112990), confirmed against precedent on
`hlth-shopify-frontend`'s own storefront experiments.

## 1. Revenue metrics must be currency-normalised, not raw `order_value`

`checkout_completed.order_value` is the **raw amount in that order's own local
currency** — never converted. The store sells in 29+ markets, so a plain
`sum(order_value)` mixes units: an AUD 154.50 order and a GBP 25.00 order get
summed as if they were the same unit. Confirmed on real order data: AUD/EUR/CAD
amounts sit at local-currency scale, not GBP-equivalent, no normalised revenue
property exists on `checkout_completed` or `order_completed_server`.

**The fix**, for any `mean`-type revenue metric on an experiment:

```json
{
  "metric_type": "mean",
  "source": {
    "kind": "EventsNode",
    "event": "checkout_completed",
    "math": "hogql",
    "math_hogql": "sum(convertCurrency(properties.currency, 'GBP', toFloat64OrNull(toString(properties.order_value))))"
  },
  "value_format": { "type": "currency" }
}
```

⚠️ **Argument order is `convertCurrency(from_currency, to_currency, amount)`**,
not `(amount, from, to)` — the latter fails with a ClickHouse type error
(`Cannot convert string 'USD' to type Float64`) because the first two
positional args are compared to each other, not treated as currency codes.
Verified against live order data before trusting it (GBP passthrough
unchanged, AUD 154.50 → £79.07, EUR 58.14 → £48.43).

Older experiments in this account (before `convertCurrency` was adopted here)
worked around the same problem by filtering the metric to GBP-only orders and
naming it "conversion rate (GBP)". That still under-counts — it throws away
every non-GBP order instead of converting it. Use `convertCurrency` on all
orders; don't filter to GBP-only for a new experiment.

Primary/funnel metrics (conversion rate, CTA click, add-to-cart, checkout
started) are currency-free and need no change — only a `mean` metric that sums
or averages a money property is affected.

## 2. "New customers only" has no native signal on this stack — build the gate yourself

`hlth-shopify-frontend`'s own storefront experiments (warranty gate, hero
image, announcement bar, storefront v2/v3) already restrict to first-time
visitors, bucketed at the edge (`proxy.ts`) off the **owned `hlth_vid`
cookie** — a persistent identifier that belongs to the `hlthtrack.com` domain
family. **That cookie is not reachable from `techunboxed.co`**: different
domain, Lightfunnels, no edge runtime, no shared first-party storage. Do not
assume "we already do this for other tests" ports automatically — it doesn't,
and there is no cross-domain signal available to verify actual Shopify order
history from a TechUnboxed page at all.

What **is** portable is the pattern, implemented locally:

- A long-lived first-party cookie (180 days, matching the storefront
  convention's cookie lifetimes), scoped to `.techunboxed.co` so a future TUB
  page could reuse it, e.g. `tub_sm_seen` per test.
- Checked **before** the flag is ever read, and before any QA `?arm=`
  override is honoured. If already set: return immediately — the visitor is
  excluded from the test entirely, no `getFeatureFlag` call, no exposure
  event, they see the default (control). If absent: mint it, then proceed
  into the normal split.
- Verified end to end by checking raw events, not just by eye: a browser with
  the cookie already set generated three pageviews and zero new
  `$feature_flag_called` / `$experiment_exposure` rows.

⚠️ **State the caveat explicitly wherever this gate is documented.** It proves
"first time on this page", not "never purchased from HLTH" — same caveat the
`hlth_vid` pattern carries upstream. Don't let the experiment description (or
a comment to Joshua/Topi) imply it screens actual customers; it screens
repeat visits to this one funnel.

## 3. Where the router script lives, and why

The V-A/V-B router (whichever flavour: redirect-based lead swap, content
swap, whatever the test needs) goes in the **entry step's own
`custom_html.header`**, never the funnel's `header_scripts`. Funnel-level
scripts run on every step in the funnel; a router that only makes sense on
the ad-facing entry page would otherwise fire on every other page the funnel
ever grows to carry. See `lf-advertorial-pages.md` for the mandatory tracker
header (GTM+PostHog+Lenis), which is the one thing that correctly belongs at
funnel level instead.

Rebuilding the entry step from its `pagescore/build_*.py` script
**overwrites `settings.custom_html.header` from scratch** — it does not know
about a router installed afterwards by a separate one-off script. Redeploying
the page body (a price fix, a copy change, anything that goes through the
builder) and the router living on the same step are two different write
paths against the same field. **Re-run the router-install script immediately
after any builder redeploy of the entry step**, and verify the marker comment
survived before calling the page done.
