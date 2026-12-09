/**
 * Load test.
 * Location: perf/load-test.js
 *
 * Run:
 *   k6 run -e BASE_URL=http://127.0.0.1:8000 perf/load-test.js
 *
 * Thresholds come from perf/slo.md. They are pass/fail, not advisory: k6 exits
 * non-zero when one is breached, so this is a gate rather than a report nobody
 * reads.
 *
 * **This targets a locally booted instance, never production.** Load-testing
 * the deployed API would burn the Gemini and Groq free-tier quotas that real
 * users share, and would trip the rate limiter -- turning the test into a
 * measurement of the rate limiter rather than of the server. CI starts its own
 * uvicorn for this.
 *
 * **Model-backed endpoints are deliberately absent.** Question generation waits
 * on Gemini, whose latency this project does not control and has been measured
 * between 1.3 s and 109 s. Including it would make the test a measurement of
 * Google's week, and it would cost real quota per iteration.
 *
 * The arrival-rate executor is used rather than a fixed pool of virtual users.
 * With a VU pool, a slow server causes each VU to issue fewer requests, so
 * offered load quietly falls as the server degrades and the test reports a
 * latency figure that was never measured under the load it claims. That is
 * coordinated omission. `constant-arrival-rate` keeps sending at the stated
 * rate regardless.
 */
import http from "k6/http";
import { check, group } from "k6";
import { Trend, Rate } from "k6/metrics";

const BASE = __ENV.BASE_URL || "http://127.0.0.1:8000";

// Separate trends per endpoint class, because one aggregate p95 across a
// health probe and a database read says nothing about either.
const probeLatency = new Trend("probe_latency", true);
const configLatency = new Trend("config_latency", true);
const notFoundRate = new Rate("unexpected_status");

export const options = {
  scenarios: {
    // Sustained load at the documented capacity.
    sustained: {
      executor: "constant-arrival-rate",
      rate: 20,
      timeUnit: "1s",
      duration: "30s",
      preAllocatedVUs: 20,
      maxVUs: 100,
    },
    // A burst on top, starting once the sustained phase has settled.
    peak: {
      executor: "constant-arrival-rate",
      rate: 50,
      timeUnit: "1s",
      duration: "15s",
      startTime: "35s",
      preAllocatedVUs: 50,
      maxVUs: 200,
    },
  },
  thresholds: {
    // Availability: the SLO is 99.0%, but a local instance with no cold start
    // and no third party in the path should be far better. A failure here is a
    // real defect, not free-tier weather.
    http_req_failed: ["rate<0.01"],
    unexpected_status: ["rate<0.01"],

    // Latency, from perf/slo.md.
    "probe_latency": ["p(95)<150", "p(99)<400"],
    "config_latency": ["p(95)<400", "p(99)<1000"],

    // A blunt overall ceiling so a pathological tail fails the run even if the
    // per-class trends happen to pass.
    http_req_duration: ["p(99)<2000"],
  },
};

export default function () {
  group("liveness", () => {
    const res = http.get(`${BASE}/livez`, { tags: { name: "livez" } });
    probeLatency.add(res.timings.duration);
    const ok = check(res, {
      "livez is 200": (r) => r.status === 200,
      "livez says alive": (r) => (r.json() || {}).status === "alive",
    });
    notFoundRate.add(!ok);
  });

  group("readiness", () => {
    const res = http.get(`${BASE}/readyz`, { tags: { name: "readyz" } });
    probeLatency.add(res.timings.duration);
    // 503 is a legitimate answer from a readiness probe -- it means "do not
    // route to me", not "this request failed". Treating it as an error would
    // make the test fail for the one case readiness exists to express.
    const ok = check(res, {
      "readyz answers 200 or 503": (r) => r.status === 200 || r.status === 503,
    });
    notFoundRate.add(!ok);
  });

  group("config", () => {
    const res = http.get(`${BASE}/api/v1/config`, { tags: { name: "config" } });
    configLatency.add(res.timings.duration);
    const ok = check(res, {
      "config is 200": (r) => r.status === 200,
      "config names a deployment tier": (r) =>
        typeof (r.json() || {}).deployment_tier === "string",
    });
    notFoundRate.add(!ok);
  });
}

export function handleSummary(data) {
  const m = data.metrics;
  const line = (label, metric, unit = "ms") => {
    const v = m[metric] && m[metric].values;
    if (!v) return `  ${label}: not measured`;
    const p95 = v["p(95)"];
    const p99 = v["p(99)"];
    if (p95 === undefined) return `  ${label}: ${JSON.stringify(v).slice(0, 60)}`;
    return `  ${label}: p95 ${p95.toFixed(0)}${unit}  p99 ${p99.toFixed(0)}${unit}`;
  };

  const failed = m.http_req_failed && m.http_req_failed.values.rate;
  const summary = [
    "",
    "Load test against " + BASE,
    "  requests: " + (m.http_reqs ? m.http_reqs.values.count : "?"),
    "  failed:   " + (failed === undefined ? "?" : (failed * 100).toFixed(2) + "%"),
    line("probes ", "probe_latency"),
    line("config ", "config_latency"),
    line("overall", "http_req_duration"),
    "",
    "Thresholds are from perf/slo.md; a breach exits non-zero.",
    "",
  ].join("\n");

  return {
    stdout: summary,
    "perf/last-run.json": JSON.stringify(data, null, 2),
  };
}
