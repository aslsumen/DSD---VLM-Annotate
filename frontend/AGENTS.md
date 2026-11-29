# frontend/ — review workbench (React SPA)

React 19 + TypeScript ~5.9 + Vite 7 + vitest 3, Node ≥20.19. No router library (hand-written hash routing), no UI/CSS library. The build output `dist/` is served by the backend at `/`. For the full UI description (screens, shortcuts, account state machine) see `frontend/README.md`; this file covers only development essentials.

## Commands (under `frontend/`; source `package.json`)

```bash
npm ci
npm run dev            # 5173, /api proxied to 127.0.0.1:8000 (vite.config.ts; preview has its own proxy config too)
npm run build          # tsc --noEmit && vite build
npm test               # vitest run, node environment, only src/**/*.test.ts (pure logic, no DOM)
npm run test:browser   # after build, runs qa/integration.cjs + qa/session-recovery.mjs (Playwright, heavy; not actually run this time — Unverified)
```

## Key files

| Path | Role |
|---|---|
| `src/App.tsx` | Session provider, route table, role guards (admin routes newSearch/export/users are administrator/dataset_admin only) |
| `src/types.ts` | Hand-written mirror of the backend `app/schemas.py` (keep in sync on contract changes) |
| `src/lib/api.ts` | Typed fetch/XHR client, `ApiError`, session token (`localStorage` key `vlm-annotate.api-token`) |
| `src/lib/session.tsx` + `sessionLifecycle.ts` | Sign-in state: signed-in / development / signed-out / unavailable; `/auth/me` is re-validated every 30 s; token synced across tabs |
| `src/lib/search.ts` | **Client-side aggregation** of search status (takes each video's latest job), review counts, titles, browser-side JSON export |
| `src/lib/router.ts` | Hash route parsing (old links `#/projects/:id` still work) |
| `src/lib/{operations,polling,reviewBounds,format,hooks}.ts` | Long operations, polling (`useSearchPolling`), review-boundary constraints, formatting, data loading |
| `src/pages/*.tsx` | 8 pages: Auth, Datasets, Dataset, NewSearch, Search, Review, Export, Users |
| `qa/` | Browser integration scripts and `verify-openlabel.py` (export validation) |

## Relationship to the backend (the biggest pitfall)

- **The UI's "Dataset" = the backend's `Project`**. `api.ts` calls the old routes `/projects`, `/actions`, `/videos`, `/jobs`, `/candidates`, `/projects/{id}/exports`; only `/auth/*` and the anonymous-access check `GET /datasets` use the new API. The backend `Dataset/Search` API exists and is tested, but the frontend has **not switched over yet** (mapping table in `frontend/README.md` and `docs/project_to_dataset_mapping.md`).
- One "Search" = one action + one job per video; status and progress (the mean of each video's job progress) are aggregated in `search.ts`.
- Accept/reject goes through `PUT /candidates/{id}/annotation`; "decisions are immutable" (REV-3) and "one reviewer per video" (REV-5) are enforced only in the frontend.
- JSON export is assembled in the browser from reviewed candidates (Design 4.3 proposal format); the backend ZIP export (including `openlabel.json`) can still be downloaded from the Export page.
- With `VLM_API_TOKEN` enabled, `<video>` cannot send Authorization, so protected media returns 401 (R-18).

## Conventions

- Changes touching sign-in state must preserve: the protected URL stays in the address bar, unsaved time/note drafts are recoverable after re-authenticating as the same account, and switching account / explicit sign-out / refresh clears them (covered by `qa/session-recovery.mjs`).
- Keyboard shortcuts are disabled inside input fields.
- `NewSearchPage.tsx` uses `useStatusPolling(data, !settled, 3000)`: while an upload is in flight the backend has no Video row yet (it is created as `ready` only when the POST finishes), so it refreshes every 3 s while there is "no ready video or any `uploaded` video", keeping form state.
