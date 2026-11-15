#!/usr/bin/env python3
"""Add a returning-visitor gate to the sleep-mask V-A/V-B router.

CONTEXT
    Joshua, 2026-11-16: only NEW customers should count in experiment 112990
    (TUB - Sleep mask V-A vs V-B), in case an existing HLTH customer stumbles
    onto the Meta ad. "We already do this for previous tests" -- true, but
    those are hlth-shopify-frontend storefront experiments (warranty gate,
    hero image, announcement bar, storefront v2/v3): they bucket at the EDGE
    (proxy.ts) off the owned `hlth_vid` cookie, which belongs to the
    hlthtrack.com domain family. techunboxed.co is a different domain on a
    different stack (Lightfunnels, client-side only, no edge runtime), so
    hlth_vid is not readable here -- there is no shared identity between the
    two domains to check "is this person an existing customer" against.

    What IS portable is the PATTERN those tests use: a visitor is "new" only
    the first time they are ever seen, verified with a long-lived first-party
    cookie, and a returning visitor is excluded from the test ENTIRELY --
    no flag call, no exposure event, they just see the default (here, V-A,
    which is already the page they would have landed on). This script adds
    that same pattern locally for techunboxed.co, since nothing else here
    can reach hlth_vid.

    This is a "seen this page before" signal, not a verified "has purchased
    before" signal -- same caveat the hlth_vid pattern carries (it also only
    proves "has visited the site before", not "has an order history"). Said
    plainly in the experiment description so nobody reads it as stronger
    than it is.

MECHANISM ADDED
    - Cookie `tub_sm_seen`, 180 days (matches the storefront convention's
      cookie lifetimes), domain=.techunboxed.co so a future TUB page could
      reuse it.
    - Checked BEFORE the `?arm=` override and BEFORE getFeatureFlag: if
      already set, return immediately -- stays on V-A, flag is never called,
      no $experiment_exposure fires. If not set, mint it, then proceed to
      the existing flag-based routing unchanged.
    - QA escape hatches (`?arm=a` / `?arm=b`) still work regardless of the
      cookie, for review purposes.

SAFETY
    - Refuses to run if the gate is already installed (marker check).
    - Full prior header backed up to steps/ first.
    - Only the entry step is touched; body left unchanged (verified by
      read-back, as in the sibling router-install script).
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", "..", ".."))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
import lf_api  # noqa: E402

FUNNEL = "fun_lqsXwH8BnCdqs44RJzEEf"          # TUB - Sleep mask comparison - Meta
ENTRY = "step_snIohAjWBhUMFbuHr2n5M"           # best-sleep-masks-side-sleepers (V-A, control)
ENTRY_SLUG = "best-sleep-masks-side-sleepers"
ROUTER_START = "<!-- sleep-masks-va-vb-router:start -->"
ROUTER_END = "<!-- sleep-masks-va-vb-router:end -->"
STAMP = "2026-11-16"
BACKUP_DIR = os.path.join(HERE, "..", "steps")

DRY = "--dry-run" in sys.argv

NEW_ROUTER_BLOCK = """%(start)s
<script>
(function(){
  var FLAG = "tub-sleepmasks-va-vb";
  var VB   = "/sleep-masks/best-sleep-masks-side-sleepers-v2";
  var SEEN_COOKIE = "tub_sm_seen";
  var gone = false;
  function leave(){
    if (gone) return; gone = true;
    window.location.replace(VB + window.location.search + window.location.hash);
  }
  function getCookie(name){
    var m = document.cookie.match(new RegExp("(?:^|; )" + name + "=([^;]*)"));
    return m ? decodeURIComponent(m[1]) : null;
  }
  function setCookie(name, value, days){
    var d = new Date(); d.setTime(d.getTime() + days * 24 * 60 * 60 * 1000);
    document.cookie = name + "=" + value + ";expires=" + d.toUTCString() +
      ";path=/;domain=.techunboxed.co;SameSite=Lax";
  }

  // Override, checked BEFORE the flag is read AND before the returning-
  // visitor gate, so a review link always works regardless of cookie state.
  // getFeatureFlag is what emits the exposure event, so an early return here
  // means looking at a page never enrols the viewer in the test.
  // The parameter is `arm`, deliberately not `preview` (Lightfunnels owns
  // that one) and not `v` (a common cache-buster that something else could
  // already be setting).
  var m = /[?&]arm=([^&#]*)/.exec(window.location.search);
  var force = m ? decodeURIComponent(m[1]).toLowerCase() : "";
  if (force === "a") return;                 // stay on V-A
  if (force === "b") { leave(); return; }    // straight to V-B

  // NEW-CUSTOMERS-ONLY GATE. A returning visitor (this cookie already set)
  // is excluded from the test entirely: no flag call, no exposure, they
  // just see V-A, same as the hlth_vid-based gate every "first-time
  // visitors only" storefront experiment uses -- ported locally because
  // that cookie belongs to hlthtrack.com, not this domain. First-ever visit
  // mints the cookie and proceeds into the normal split below.
  if (getCookie(SEEN_COOKIE)) return;
  setCookie(SEEN_COOKIE, "1", 180);

  if (!window.posthog || !posthog.onFeatureFlags) return;
  posthog.onFeatureFlags(function(){
    var v;
    try { v = posthog.getFeatureFlag(FLAG); } catch (e) { return; }
    if (v !== "vb") return;
    setTimeout(leave, 400);
  });
})();
</script>
%(end)s
""" % {"start": ROUTER_START, "end": ROUTER_END}


def go(fn, tries=8):
    delay = 45
    for _ in range(tries):
        try:
            return fn()
        except Exception as e:
            m = str(e)
            if "expired" in m.lower():
                sys.exit("Session expired. Run: python3 lf.py login")
            if "rate_limit" in m or "Rate limit" in m:
                print("    rate limited, waiting %ds" % delay, flush=True)
                time.sleep(delay)
                delay = min(delay * 2, 300)
                continue
            if "502" in m or "Bad Gateway" in m:
                print("    502, backing off 70s", flush=True)
                time.sleep(70)
                continue
            raise
    raise RuntimeError("gave up")


tok = open(".session_token").read().strip()
acct = open(".lf_account").read().strip()
h = lf_api.session_headers(acct)

FQ = """query($id:ID!){node(id:$id){... on Funnel{
  name slug published starting_step_id steps{uid}}}}"""

pre = go(lambda: lf_api.gql(tok, FQ, {"id": FUNNEL}, extra_headers=h))["node"]
nsteps = len(pre["steps"])
print("funnel: %s | slug=%s | published=%s | steps=%d" % (
    pre["name"], pre["slug"], pre["published"], nsteps))

node = go(lambda: lf_api.get_funnel_steps(tok, FUNNEL, extra_headers=h))
step = next((s for s in node["steps"] if s["uid"] == ENTRY), None)
assert step is not None, "entry step %s not found" % ENTRY
assert step["slug"] == ENTRY_SLUG, "entry slug changed: %s" % step["slug"]

settings = step.get("settings") or {}
ch = settings.get("custom_html") or {}
old_header = ch.get("header") or ""

start_i = old_header.find(ROUTER_START)
end_i = old_header.find(ROUTER_END)
assert start_i != -1 and end_i != -1, (
    "router markers not found -- run install_va_vb_router-2026-11-13.py first")
end_i += len(ROUTER_END)

if "tub_sm_seen" in old_header:
    sys.exit("Returning-visitor gate already installed (tub_sm_seen present) -- refusing to double-install.")

new_header = old_header[:start_i] + NEW_ROUTER_BLOCK.strip() + "\n" + old_header[end_i:]

os.makedirs(BACKUP_DIR, exist_ok=True)
hdr_path = os.path.join(BACKUP_DIR, "%s.custom_html_header.pre-newcust-gate-%s.html" % (ENTRY_SLUG, STAMP))
with open(hdr_path, "w", encoding="utf-8") as fh:
    fh.write(old_header)
print("backed up header -> %s  (%d chars)" % (os.path.relpath(hdr_path, ROOT), len(old_header)))

print("\n--- replacing router block: %d chars -> %d chars (total header %d -> %d) ---" % (
    end_i - start_i, len(NEW_ROUTER_BLOCK.strip()) + 1, len(old_header), len(new_header)))

if DRY:
    print("\n--- NEW ROUTER BLOCK ---")
    print(NEW_ROUTER_BLOCK)
    sys.exit("\nDRY RUN - nothing written to Lightfunnels.")

ch["header"] = new_header
settings["custom_html"] = ch

go(lambda: lf_api.gql(
    tok, "mutation($id:ID!,$node:InputFunnel!){updateFunnel(id:$id,node:$node){id}}",
    {"id": FUNNEL, "node": {"steps": [{
        "id": step["uid"],
        "slug": step["slug"],
        "title": step["title"],
        "type": step["type"],
        "settings": settings,
        "visual": step.get("visual"),
        "body": step.get("body"),      # unchanged; StepBody scalar, send the object
    }]}}, extra_headers=h))
print("\nWRITTEN.")

time.sleep(2)
post = go(lambda: lf_api.gql(tok, FQ, {"id": FUNNEL}, extra_headers=h))["node"]
print("funnel invariants: steps %s" % (
    "OK" if len(post["steps"]) == nsteps else "CHANGED %d -> %d" % (nsteps, len(post["steps"]))))
assert len(post["steps"]) == nsteps

node2 = go(lambda: lf_api.get_funnel_steps(tok, FUNNEL, extra_headers=h))
s2 = next(s for s in node2["steps"] if s["uid"] == ENTRY)
h2 = ((s2.get("settings") or {}).get("custom_html") or {}).get("header") or ""
import json as _json
body_same = _json.dumps(s2.get("body")) == _json.dumps(step.get("body"))
print("read-back: header==written %s | gate present %s | body unchanged %s" % (
    h2 == new_header, "tub_sm_seen" in h2, body_same))
assert h2 == new_header
assert body_same, "step body changed - investigate before trusting this write"
print("\nDone. Verify in a browser:")
print("  First visit (clear cookies) -> enters the split as before.")
print("  Reload -> tub_sm_seen is set, stays on V-A, no $experiment_exposure.")
print("  ?arm=a / ?arm=b still override regardless of the cookie.")
