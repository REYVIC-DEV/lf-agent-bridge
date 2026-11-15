#!/usr/bin/env python3
"""Install the V-A/V-B router on the sleep-mask comparison ENTRY step.

CONTEXT
    PostHog experiment 112990 "TUB - Sleep mask V-A vs V-B (lead swap: first-
    person vs editorial)" was created as a DRAFT -- ClickUp CRO task
    z941abzpe2. Feature flag: tub-sleepmasks-va-vb (Native project 194985,
    control/vb 50/50, 100% rollout). The experiment is NOT launched yet; this
    script only wires up the mechanism so it is ready to launch.

    Pattern copied from the TUB - Over-60s V-A vs V-B experiment (flag
    tub-over60-va-vb), which runs the identical shape on a sibling funnel:
    router lives in the ENTRY step's own custom_html.header, NOT in the
    funnel's header_scripts, so a future second advertorial in this funnel
    never inherits it by accident.

WHY THE STEP HEADER AND NOT FUNNEL header_scripts
    Same reasoning as over-60s: the router must only run on the page ads
    actually point at (the entry/control page). Funnel-level scripts run on
    every step in the funnel.

MECHANISM
    - `?arm=a` / `?arm=b` query override for QA, checked BEFORE the flag is
      read (so looking at the page with an override never enrols the visitor
      in the experiment -- getFeatureFlag is what emits the exposure event).
    - Otherwise: wait for posthog.onFeatureFlags, read the flag, and only a
      "vb" value redirects (control falls through and stays on this page).
    - 400ms setTimeout before navigating, matching the over-60s router, so the
      $feature_flag_called exposure has time to send under request_batching:
      false (set in the Meta tracker header already installed on this funnel,
      commit 6f3fb79) before the page navigates away.
    - location.replace (not .href) so Back does not re-enter the router.
    - Query string + hash carried over so fbclid/utm_* survive the hop.

REQUIRES
    The funnel's Meta tracker header (snippets/tracker-header-meta-block.html,
    installed at funnel level) must still have request_batching:false, or the
    vb arm's exposure under-counts against the 400ms redirect.

SAFETY
    - Refuses to run twice (checks for the marker comment already present).
    - Full prior header is written to steps/ first.
    - Only the one entry step is sent; the v2 step is untouched.
    - body is read back unchanged (LF's StepBody scalar round-trips as an
      object -- never json.dumps it).
    - --dry-run prints the new header and writes the backup without calling
      the API.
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
VB_PATH = "/sleep-masks/best-sleep-masks-side-sleepers-v2"
FLAG = "tub-sleepmasks-va-vb"
MARKER_START = "<!-- sleep-masks-va-vb-router:start -->"
MARKER_END = "<!-- sleep-masks-va-vb-router:end -->"
STAMP = "2026-11-13"
BACKUP_DIR = os.path.join(HERE, "..", "steps")

DRY = "--dry-run" in sys.argv

ROUTER_BLOCK = """%(start)s
<script>
(function(){
  var FLAG = "%(flag)s";
  var VB   = "%(vb)s";
  var gone = false;
  function leave(){
    if (gone) return; gone = true;
    window.location.replace(VB + window.location.search + window.location.hash);
  }

  // Override, checked BEFORE the flag is read. getFeatureFlag is what emits
  // the exposure event, so an early return here means looking at a page never
  // enrols the viewer in the test.
  // The parameter is `arm`, deliberately not `preview` (Lightfunnels owns
  // that one) and not `v` (a common cache-buster that something else could
  // already be setting).
  var m = /[?&]arm=([^&#]*)/.exec(window.location.search);
  var force = m ? decodeURIComponent(m[1]).toLowerCase() : "";
  if (force === "a") return;                 // stay on V-A
  if (force === "b") { leave(); return; }    // straight to V-B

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
""" % {"start": MARKER_START, "end": MARKER_END, "flag": FLAG, "vb": VB_PATH}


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

if MARKER_START in old_header:
    sys.exit("Router already installed (marker present) -- refusing to double-install.")

new_header = old_header.rstrip("\n") + "\n" + ROUTER_BLOCK

os.makedirs(BACKUP_DIR, exist_ok=True)
hdr_path = os.path.join(BACKUP_DIR, "%s.custom_html_header.pre-router-%s.html" % (ENTRY_SLUG, STAMP))
with open(hdr_path, "w", encoding="utf-8") as fh:
    fh.write(old_header)
print("backed up header -> %s  (%d chars)" % (os.path.relpath(hdr_path, ROOT), len(old_header)))

print("\n--- appending %d chars (old %d -> new %d) ---" % (
    len(new_header) - len(old_header), len(old_header), len(new_header)))

if DRY:
    print("\n--- ROUTER BLOCK ---")
    print(ROUTER_BLOCK)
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
print("read-back: header==written %s | marker present %s | body unchanged %s" % (
    h2 == new_header, MARKER_START in h2, body_same))
assert h2 == new_header
assert body_same, "step body changed - investigate before trusting this write"
print("\nDone. Verify in a browser:")
print("  https://www.techunboxed.co/sleep-masks/best-sleep-masks-side-sleepers?arm=b   (should redirect to -v2)")
print("  https://www.techunboxed.co/sleep-masks/best-sleep-masks-side-sleepers?arm=a   (should stay)")
print("  https://www.techunboxed.co/sleep-masks/best-sleep-masks-side-sleepers         (50/50 once launched)")
