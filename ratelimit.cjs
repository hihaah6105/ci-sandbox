// Free-tier pacing for the Pi starter, loaded with `node --require`.
//
// Why: Google AI Studio's free tier allows ~15 requests and 250K tokens a
// minute. Pi does not pace itself, and Pi treats Gemini's 429 text ("You
// exceeded your current quota ... billing") as a permanent error, so run 30
// stopped after 14 calls in 37 seconds. This file only adds waiting: it spaces
// requests to the model host and, on a per-minute 429 or a 503, waits as long
// as Google asks and sends the same request again. Pi never sees those errors.
// It changes nothing about what Pi sends or how it reasons.
//
// Active only when PLE_RATE_RPM > 0. A daily-quota 429 is passed through
// unchanged, since waiting cannot fix it.
"use strict";
const RPM = Number(process.env.PLE_RATE_RPM || 0);
const HOST = "generativelanguage.googleapis.com";
const MAX_WAITS = 10;
if (RPM > 0 && typeof globalThis.fetch === "function") {
  const realFetch = globalThis.fetch;
  const gap = 60000 / RPM;
  let next = 0;
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const log = (m) => process.stderr.write(`[ratelimit] ${m}\n`);
  const urlOf = (input) =>
    typeof input === "string" ? input : input && (input.url || String(input));
  async function slot() {
    const now = Date.now();
    const at = Math.max(now, next);
    next = at + gap;
    if (at > now) await sleep(at - now);
  }
  function retryDelayMs(text) {
    const m = /"retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s"/.exec(text);
    return m ? Math.ceil(parseFloat(m[1]) * 1000) + 1000 : 60000;
  }
  globalThis.fetch = async function pacedFetch(input, init) {
    if (!String(urlOf(input) || "").includes(HOST)) return realFetch(input, init);
    // a Request body can be read once; keep a pristine copy for re-sends
    const base = input instanceof Request ? input.clone() : input;
    for (let attempt = 0; ; attempt++) {
      await slot();
      const req = base instanceof Request ? base.clone() : base;
      const res = await realFetch(req, init);
      if ((res.status !== 429 && res.status !== 503) || attempt >= MAX_WAITS) return res;
      const text = await res.clone().text().catch(() => "");
      if (res.status === 429 && /PerDay/i.test(text)) {
        log("daily quota exhausted; passing the 429 through");
        return res;
      }
      const wait = res.status === 503 ? 15000 * (attempt + 1) : retryDelayMs(text);
      log(`HTTP ${res.status}; waiting ${Math.round(wait / 1000)}s (attempt ${attempt + 1}/${MAX_WAITS})`);
      next = Math.max(next, Date.now() + wait);
    }
  };
  log(`pacing ${HOST} to ${RPM}/min`);
}
