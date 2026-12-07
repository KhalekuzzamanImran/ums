# Platform frontend state

| Requirement | Implementation | Evidence |
| --- | --- | --- |
| UI-01 Session lifecycle | Server-side login, explicit renewal and logout with HttpOnly cookies | Strict TypeScript and local contract tests passed |
| UI-02 Workspace foundation | Scoped navigation, dashboard metadata and telemetry read | Browser-to-backend verification pending |
| UI-03 Dashboard and module catalog | In progress | Hierarchical workspace selection is built from the readable organizations, units, sites and nested locations (`hierarchy.ts`); orphans are promoted and cycles ignored, and the selected site or location narrows every read. A widget renderer registry (`widgets.tsx`) shows null as "No data available", reports partial completeness, and refuses unknown kinds or unexpected payloads. 12 Vitest tests pass and strict typecheck is clean. `next build` succeeds; the browser run is pending. Tenant discovery needs a backend endpoint (UI-05) |
| UI-05 Tenant discovery | Requires backend contract | v1 has no endpoint listing the user's tenants, so the tenant ID is entered once. Propose an authenticated identity-scoped tenant list in a new backend OpenAPI candidate |
| UI-04 Browser qualification | Pending | Qualify auth, scope changes, permission revocation and private exports |

The server forwards tenant and organization context for scoped reads. The backend
remains the authorization authority. This foundation targets the frozen v1 API.
Run `npm ci`, `npm run typecheck` and `npm test`. Production deployment requires
a trusted HTTPS backend origin.
