import React from "react";
import ReactDOM from "react-dom/client";

// Self-hosted fonts. These are imported here rather than from index.css
// because Vite only rewrites and emits font assets for imports it resolves
// through the bundler — a bare-package @import inside CSS leaves the
// package-relative ./files/*.woff2 URLs untouched, so nothing ships and every
// face 404s into a system fallback.
//
// Sans is variable (one file covers 100–700, which the extreme weight contrast
// needs). Mono has no variable build, so only the two weights in use load.
import "@fontsource-variable/ibm-plex-sans";
import "@fontsource/ibm-plex-mono/400.css";
import "@fontsource/ibm-plex-mono/600.css";

import App from "./App";
import "./index.css";

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>
);