# Platform frontend state

| Requirement | Implementation | Evidence |
| --- | --- | --- |
| UI-01 Session lifecycle | Server-side login, explicit renewal and logout with HttpOnly cookies | Strict TypeScript and local contract tests passed |
| UI-02 Workspace foundation | Scoped navigation, dashboard metadata and telemetry read | Browser-to-backend verification pending |
| UI-03 Dashboard and module catalog | Initial dashboard telemetry view | Add hierarchical workspace selection and registered data renderers |
| UI-04 Browser qualification | Pending | Qualify auth, scope changes, permission revocation and private exports |

The server forwards tenant and organization context for scoped reads. The backend
remains the authorization authority. This foundation targets the frozen v1 API.
Run `npm ci`, `npm run typecheck` and `npm test`. Production deployment requires
a trusted HTTPS backend origin.
