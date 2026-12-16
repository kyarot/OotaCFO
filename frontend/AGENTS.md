## Oota CFO

- Network calls live only in `src/lib/import-service.ts` (multipart POST to `${VITE_API_BASE_URL}/api/v1/admin/import`); components never fetch. Why: the FastAPI backend is built separately.
- With no `VITE_API_BASE_URL`, the UI is in preview mode and must never claim data was uploaded or imported; sample values are always labelled as samples.
- File selection rules are pure functions in `src/lib/import-files.ts`, tested in `src/test/import-files.test.ts`.
