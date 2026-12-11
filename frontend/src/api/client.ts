/// <reference types="vite/client" />
import axios, { AxiosError, type AxiosRequestConfig } from "axios";

// Use environment variable or fallback to localhost for development
const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || "http://localhost:8000/api";

// Create axios instance with base configuration
export const api = axios.create({
  baseURL: `${API_BASE_URL}/v1`,
  timeout: 120000,
  headers: {
    "Content-Type": "application/json",
  },
});

// ---------------------------------------------------------------------------
// Retrying transient capacity failures
//
// The hosted backend runs on one small instance. When it is saturated the
// caller sees a 503 from our own concurrency gate, and when the platform sheds
// the request first they see a 502 or 503 that never reached our code at all.
// Both are transient and both used to end the same way: the candidate was
// bounced out of the interview and told the server could not be reached.
//
// Measured in production before this existed: three failures in seven calls to
// /questions/generate over ten minutes, every one of which succeeded on a
// later attempt. A single retry turns most of those into a slower success.
//
// What is NOT retried matters as much. Only paths on RETRYABLE_POSTS are
// repeated, because retrying a POST means doing it twice. Those compute a
// result from their request body and create nothing a second run would
// duplicate -- unlike signup, attempt submission or a recruiter decision,
// which write records and send email, and must happen exactly once. GET is
// retried generally, being safe by definition.
// ---------------------------------------------------------------------------

const RETRYABLE_STATUS = new Set([502, 503, 504]);

/** POSTs that are safe to send twice: they compute, they do not create. */
const RETRYABLE_POSTS = [
  "/questions/generate",
  "/questions/generate-adaptive",
  "/evaluation/evaluate",
];

const MAX_RETRIES = 1;
const FALLBACK_BACKOFF_MS = 2500;
/** Never wait longer than this on a server's Retry-After, however large. */
const MAX_BACKOFF_MS = 10_000;

type RetryConfig = AxiosRequestConfig & { _retryCount?: number };

function isRetryable(error: AxiosError): boolean {
  const config = error.config as RetryConfig | undefined;
  if (!config) return false;

  const method = (config.method ?? "get").toLowerCase();
  const url = config.url ?? "";
  const methodAllows =
    method === "get" || (method === "post" && RETRYABLE_POSTS.some((p) => url.startsWith(p)));
  if (!methodAllows) return false;

  // A timeout is not retried: the request already consumed the full 120s
  // budget, and a second one would leave someone staring at a spinner for
  // four minutes. Better to hand them the form back with their text intact.
  if (error.code === "ECONNABORTED") return false;

  // No response at all. Either the network dropped or a platform error page
  // arrived without CORS headers, which the browser reports as a CORS failure
  // rather than as the 502 it actually was.
  if (!error.response) return true;

  return RETRYABLE_STATUS.has(error.response.status);
}

/** Honour the server's own Retry-After when it sends one. */
function backoffMs(error: AxiosError): number {
  const header = error.response?.headers?.["retry-after"];
  if (typeof header === "string") {
    const seconds = Number(header);
    if (Number.isFinite(seconds) && seconds > 0) {
      return Math.min(seconds * 1000, MAX_BACKOFF_MS);
    }
  }
  return FALLBACK_BACKOFF_MS;
}

// Add request interceptor for logging
api.interceptors.request.use(
  (config) => {
    console.log(`→ ${config.method?.toUpperCase()} ${config.url}`);
    return config;
  },
  (error) => {
    console.error("Request error:", error);
    return Promise.reject(error);
  }
);

// Add response interceptor for error handling
api.interceptors.response.use(
  (response) => {
    console.log(`← ${response.status} ${response.config.url}`);
    return response;
  },
  async (error: AxiosError) => {
    const config = error.config as RetryConfig | undefined;

    if (config && isRetryable(error)) {
      const attempted = config._retryCount ?? 0;
      if (attempted < MAX_RETRIES) {
        config._retryCount = attempted + 1;
        const wait = backoffMs(error);
        console.warn(
          `↻ retrying ${config.method?.toUpperCase()} ${config.url} in ${wait}ms ` +
            `(attempt ${config._retryCount + 1}, after ${error.response?.status ?? "no response"})`
        );
        await new Promise((resolve) => setTimeout(resolve, wait));
        return api.request(config);
      }
    }

    if (error.response) {
      console.error("Response error:", error.response.status, error.response.data);
    } else if (error.request) {
      console.error("No response received:", error.message);
    } else {
      console.error("Request setup error:", error.message);
    }
    return Promise.reject(error);
  }
);

/**
 * Turn a failed request into something worth showing a person.
 *
 * Kept here rather than at each call site so every screen explains the same
 * failure the same way. The distinction that matters is between "the server is
 * busy" (wait a moment, your request was fine) and "the server is broken"
 * (nothing you do will help) -- they send the reader to different places, and
 * before this they were both reported as "couldn't reach the server".
 */
export function describeRequestFailure(error: unknown, keptNote = ""): string {
  const err = error as AxiosError<{ detail?: string }> | undefined;
  const suffix = keptNote ? ` ${keptNote}` : "";

  if (err?.code === "ECONNABORTED" || /timeout/i.test(String(error))) {
    return (
      "The AI took too long to respond. This usually means the model provider is busy." + suffix
    );
  }

  const status = err?.response?.status;

  if (status === 503 || status === 429) {
    // Our own gate sends a detail written for a candidate to read; prefer it.
    const detail = err?.response?.data?.detail;
    return (detail || "The server is busy right now. Try again in a few seconds.") + suffix;
  }

  if (status === 502 || status === 504) {
    return (
      "The server was too busy to answer and gave up. This is usually brief — try again." + suffix
    );
  }

  if (status) {
    return `The server returned an error (${status}).` + suffix;
  }

  return "Couldn't reach the server." + suffix;
}
