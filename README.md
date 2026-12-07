# Common UMS platform frontend

Next.js 16 (App Router, Turbopack) and React 19 with strict TypeScript.

Stack:
- Tailwind CSS 4 with semantic design tokens, a light default and a full
  dark theme;
- Radix primitives in the shadcn/ui pattern, Lucide icons and Geist type;
- TanStack Query, React Hook Form with Zod 4, Apache ECharts (modular) and
  react-grid-layout;
- Vitest with Testing Library, and Playwright.

The browser never sees a token. Server actions keep the JWTs in HttpOnly
cookies. Every browser API call goes through the same-origin proxy
`/api/ums/*`, which:
- allows only listed backend routes;
- requires UUID scope headers;
- requires same-origin requests with an `X-UMS-Request` marker for writes;
- renews the session once on 401.

The backend remains the authorization authority for every read.

```
npm ci
npm run typecheck && npm run lint && npm test   # 73 mocked component/contract tests
npm run build
UMS_BACKEND_URL=https://ums.example npm start
```

Browser qualification (UI-04) against a real isolated backend:
see [e2e/README.md](e2e/README.md). Status and API gaps: [PROJECT_STATE.md](PROJECT_STATE.md).
