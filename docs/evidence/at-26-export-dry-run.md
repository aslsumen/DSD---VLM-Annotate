# AT-26 export dry-run evidence

Date: 2026-12-21  
Commit: `88bd98f`  
Scope: `#/export` (`frontend/src/pages/ExportPage.tsx`) and export artifacts produced by the worker.  
No binary ZIPs or MP4 clips are committed; only this text record is stored.

## 1. Scope tested

| Case | Result |
|---|---|
| Primary OpenLABEL 1.0.0 bundle, "Also include unreviewed candidates" OFF | 3 items: 1 adjusted + accepted, 2 rejected |
| Primary OpenLABEL 1.0.0 bundle, "Also include unreviewed candidates" ON | 5 items: the 3 reviewed items plus 2 unreviewed candidates |
| ActivityNet-style JSON export | 3 items |
| THUMOS-style CSV export | 3 items |
| Empty-review guardrail (dataset with 0 reviewed candidates, unreviewed OFF) | Export refused cleanly with an error; no archive produced |
| Role restriction (`AT-04`) | Annotator has no export creation access and sees view-only behavior; route is manager-only (`MANAGER_ROUTES` in `frontend/src/App.tsx:38`, message at `frontend/src/App.tsx:100`) |

## 2. Archive and clip inspection (`AT-26`, `AT-20`, `AT-04`)

- Unique action identifiers and item counts verified across `manifest.json`, `openlabel.json`, `labels.csv`, `activitynet.json`, and `thumos.csv` (3 items for reviewed-only exports; 5 when unreviewed were included).
- Rejected candidates exported with `label_polarity: "negative"`.
- A candidate reviewed by two reviewers (`annotation_count: 2`) was deduplicated to 1 entry using the latest verdict (`false_positive` / `negative`).
- Unreviewed candidates appeared only when "Also include unreviewed candidates" was toggled ON.
- No PII observed in the tested archives: no `@`, reviewer names, or reviewer emails appeared in the extracted JSON/CSV/TXT files. Free-text reviewer notes are user-provided and were not classified.
- Frame-accurate `.mp4` clip durations matched adjusted review boundaries (`AT-20`), e.g. 190 frames / 6.333 s for a 6.334 s adjusted interval.

## 3. UI text review (`ExportPage.tsx`)

The UI copy was verified as present in `88bd98f` (the commit tested by this dry-run); no copy changes were applied during the dry-run itself. The on-screen labels, role notice, and mock warning were audited and verified:

- Format selector labels and hints: OpenLABEL 1.0.0 default, ActivityNet-style JSON, THUMOS-style CSV (`frontend/src/lib/exportFormats.ts:12-28`, rendered at `frontend/src/pages/ExportPage.tsx:124-142`).
- Unreviewed toggle and polarity explanation: `frontend/src/pages/ExportPage.tsx:150-157`.
- Mock-items warning: `frontend/src/pages/ExportPage.tsx:158-163`.
- Review-consolidation note ("Each candidate is exported once using its latest saved verdict. Multi-reviewer adjudication is not part of this release."): `frontend/src/lib/verifier.ts:8-11`, rendered at `frontend/src/pages/ExportPage.tsx:164-170`.
- Role restriction notice for non-managers: `frontend/src/App.tsx:96-102`.
