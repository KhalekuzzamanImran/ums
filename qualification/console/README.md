# Console browser qualification (LIC-A05)

Production-mode browser pass over the real `vendor.settings`: DEBUG off, Secure and
HttpOnly session cookies, Secure CSRF cookie, `X-Frame-Options: DENY`, nosniff.
Synthetic operators only. No signing key is configured, so no license is signed.

1. Create an empty disposable PostgreSQL database and a disposable loopback CA plus
   `tls.pem`/`tls-key.pem` (SAN `127.0.0.1`) in a directory outside the repository.
2. Set `VENDOR_CONSOLE_STATE`, `VENDOR_CONSOLE_TLS` and `POSTGRES_*`, then run
   `uv run --locked python qualification/console/serve.py prepare`, then `... serve`.
3. From a checkout with `@playwright/test` installed (the platform frontend):

   ```
   NODE_PATH=<frontend>/node_modules NODE_EXTRA_CA_CERTS=<tls dir>/ca.pem \
   VENDOR_CONSOLE_STATE=<state dir> npx playwright test --config <this dir>/playwright.config.ts
   ```

TLS trust: verify the chain against the disposable CA, for example with Python's
`ssl.create_default_context(cafile=ca.pem)`. Chromium accepts only the disposable leaf
key (`--ignore-certificate-errors-spki-list` with the pin from `prepare`).
Playwright's request client uses `NODE_EXTRA_CA_CERTS`. Tracing, screenshots and video
are off, so passwords and one-time tokens are not recorded.
