# Console browser qualification (LIC-A05)

Production-mode browser pass over the real `vendor.settings`: DEBUG off, Secure and
HttpOnly session cookies, Secure CSRF cookie, `X-Frame-Options: DENY`, nosniff.
Synthetic operators only. `prepare` generates a disposable signing key and a separate
disposable trust root inside `VENDOR_CONSOLE_STATE` (never in the repository), registers the
signing key, and creates two fresh installations per run whose first trust snapshot activates it.
Production signing keys are never used.

- `console.spec.ts`: sign-in, cookies, CSRF, customer administration, operator credentials,
  role-limited navigation, admin refusal.
- `licensing.spec.ts`: customer and installation selection, a plan with the protocol features
  (`bms.edge`, `edge.modbus`, `edge.snmp`, `edge.snmp.events`, `edge.mqtt`), offline signing,
  export with signature verification against the registered public key, renewal and stale-renewal
  refusal, revocation and reinstatement through signed trust snapshots, online request rejection
  and approval, signing-key registration, refusal of an operator without signing grants and of a
  viewer holding a valid CSRF token, and the audit history.

Run `prepare` again before each full pass so the licensing spec gets unused installations.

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
