# Brand source

`logo-lockup.jpg` — the horizontal lockup, kept so the social card can be
regenerated. Downscaled to 1600px and 78KB from the 2948px/1.7MB original,
which is still well above the 1200px the og:image needs.

Shipped assets live in `frontend/public/` and are derived from this and from
the icon set:

| Asset | Derived how |
|---|---|
| `og-image.jpg` | scaled to 1200px wide, padded to 1200×630 with the artwork's own backdrop (`#0c0f14`) rather than cropping the wordmark |
| `brand-mark.png` | `android-chrome-512x512.png` resized to 96px — 4× the largest on-screen use (26px), 14KB instead of 198KB |

The lockup is **dark-only**: white wordmark on a near-black field. It is not
used in the app chrome for that reason — the app has a real light mode. Only
the square icon, which reads as an app tile on either background, appears in
the header.
