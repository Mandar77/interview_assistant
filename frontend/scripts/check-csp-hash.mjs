// Verify the CSP hash in public/_headers still matches the inline script that
// Vite emits into dist/index.html.
//
// The no-FOUC theme script must run before first paint, so it stays inline.
// Static hosting cannot generate a per-request nonce, which leaves a hash --
// and a hash silently stops matching the moment anyone edits the script. The
// failure is quiet and cosmetic (a flash of the wrong theme), so it would
// survive review. This makes it loud instead.
//
// Run after `npm run build`.
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";

const html = readFileSync("dist/index.html", "utf8");
const headers = readFileSync("public/_headers", "utf8");

// Case-insensitive, and tolerant of attributes on the opening tag.
// CodeQL (js/bad-tag-filter) flagged the original /<script>/ as not matching
// <SCRIPT>, then that the end-tag half missed </script bar>. HTML5 allows
// attributes in an end tag and ignores them, so that really is a valid close.
// Vite emits neither form today, so this was not broken -- but a tag
// matcher that silently finds nothing is the wrong failure mode for a check
// whose whole job is noticing that something changed.
const inline = [...html.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script\b[^>]*>/gi)]
  // Only truly inline scripts: one with a src= has no body to hash.
  .filter((m) => !/\bsrc\s*=/i.test(m[0].slice(0, m[0].indexOf(">"))))
  .map((m) => m[1]);
if (inline.length !== 1) {
  console.error(`Expected exactly 1 inline script in dist/index.html, found ${inline.length}.`);
  console.error("If that is intentional, add each one's hash to public/_headers.");
  process.exit(1);
}

const digest = "sha256-" + createHash("sha256").update(inline[0], "utf8").digest("base64");

if (!headers.includes(digest)) {
  const present = [...headers.matchAll(/'sha256-[A-Za-z0-9+/=]+'/g)].map((m) => m[0]);
  console.error("CSP hash mismatch.\n");
  console.error(`  dist/index.html needs : '${digest}'`);
  console.error(`  public/_headers has   : ${present.join(", ") || "(none)"}\n`);
  console.error("The inline theme script changed. Replace the hash in public/_headers");
  console.error("with the value above, or the theme will flash on every page load.");
  process.exit(1);
}

console.log(`CSP hash OK: ${digest}`);
