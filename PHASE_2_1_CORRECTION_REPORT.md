# Phase 2.1 Correction Report — Security, Financial Mapping and Release Corrections

**Branch:** `arena/188bdcde-govclaim-studio` · **Date:** 2026-12-11
**Status:** all seven audit items addressed; suite green (83 passed). Stopping
after Phase 2.1 — no Phase 3 work started.

Scope discipline: only the reported defects were fixed. The extraction engine,
reconciliation logic, Phase 1 architecture and all previously passing behaviour
were preserved (no rewrites, no restarts).

---

## 1. Patient information in release artifacts (Issue 1)

**Actions**

- The five original bill PDFs remain in the private workspace (extraction
  verification unchanged, private manifest test still enforces their integrity)
  and are **excluded from every distributable ZIP**.
- `PHASE_2_REPORT.md` was scrubbed: bills are now **Bill A … Bill E** only; all
  patient names, UHIDs, IP numbers, phone numbers, addresses, bill numbers and
  per-bill financial figures (totals, deltas, line-item amounts) were removed.
  Exact values live exclusively in the private test suite.
- The distributable input manifest (`tests/input_manifest.sha256`) now contains
  only safe entries (UI starter, public CGHS rates PDF, README) — a regression
  test asserts it can never contain a patient-bill entry again. The full
  9-entry manifest moved to `tests/private/input_manifest_full.sha256`.
- Tests split: **distributable** (`tests/`, synthetic data only) vs
  **private-source** (`tests/private/`, requires the PDFs, skipped honestly when
  absent). Distributable fixtures were rewritten to synthetic values (names,
  UHIDs, bill numbers, per-bill money figures replaced); no black-box redaction
  of real PDF content is used anywhere — distributable fixtures are generated
  synthetically (including a programmatically built test PDF).
- `PROJECT_INPUT_AUDIT.md` contains patient data → excluded from the release ZIP
  (kept in the private workspace).
- The earlier Phase 2 ZIP (which contained the patient PDFs) and its sidecar
  were **deleted**; they are superseded by the sanitized release and were never
  committed to Git (`*.zip` is gitignored).

**Git inspection (reported separately — history NOT rewritten)**

- The five patient PDFs **were tracked and are present in pushed commits**:
  they entered `origin/main` through PR #1 (merge `56c88a9`, 2026-12-11) and
  were also included in this branch’s pushed commit `296f752`.
- Remediation performed (forward-looking only): `git rm --cached` for the five
  patient PDFs (files stay on disk) + explicit `.gitignore` entries so they can
  never be committed again; the same treatment was applied to
  `PROJECT_INPUT_AUDIT.md` (patient-specific report). **Remote history still
  contains them**; per your instruction no history rewrite was performed.
  Removing them from history would require a coordinated rewrite (e.g.
  filter-repo/BFG + force-push) — available on request, deliberately not done.
- The public CGHS rates PDF (government document, no patient data) remains
  tracked.

## 2. Localhost-only binding (Issue 2)

- `app/server.py`: `DEFAULT_HOST = "127.0.0.1"`, **hard-coded** — the
  `GOVCLAIM_HOST` environment override was removed, so no implicit environment
  setting can expose the server on the network. Default port configuration
  unchanged (`GOVCLAIM_PORT`, default 8765).
- Startup banner now comes from `_startup_message(server)` and prints
  `http://127.0.0.1:<port>/ (local only)`.
- Regression tests (distributable, `tests/test_security.py`):
  - `test_default_server_binding_is_localhost` — calls `create_server()` with
    **no host argument** and asserts the actual bound address is `127.0.0.1`.
  - `test_environment_cannot_widen_binding` — sets `GOVCLAIM_HOST=0.0.0.0`,
    reloads the module, and asserts the default and actual bind remain
    `127.0.0.1` (module state restored afterwards).
  - `test_startup_message_shows_local_url`.

## 3. Encrypted claim storage (Issue 3)

**Implementation (`app/crypto.py`, `app/storage.py`)**

- **AES-256-GCM** (`cryptography` library, added to `requirements.txt`) with a
  random 96-bit nonce per record and the 16-byte tag appended to the
  ciphertext.
- **Authenticated metadata binding:** scheme + claim ID are mixed into the AAD
  (`gcs.claim.v1|<scheme>|<claim_id>`), so a record cannot be moved between
  schemes or claim files, nor relabelled, without decryption failing.
- **Windows key protection:** documented, transparent ctypes implementation of
  `CryptProtectData`/`CryptUnprotectData` (CurrentUser scope,
  `CRYPTPROTECT_UI_FORBIDDEN`) — no PowerShell, no ExecutionPolicy changes, no
  hidden execution, no SentinelOne-interfering techniques, no administrator
  rights. The DPAPI-protected blob is stored at
  `%APPDATA%\GovClaimStudio\claim_key.bin` — the current user’s
  application-data directory, **outside** the project and outside
  `data/claims`. No plaintext key is ever written beside encrypted claims.
- Non-Windows (development): key file under
  `~/.config/govclaim-studio/claim_key.bin` (0600), still outside the project.
- Tests inject an explicit key (`set_key()` / `ClaimStore(key=…)`); production
  protection is never weakened for tests.
- Filenames remain random claim IDs (`^[a-f0-9]{6,32}\.json$` — no patient
  identifiers); CGHS/Railway directory separation preserved.
- `save` always encrypts; `load`/`list` decrypt and authenticate; `delete`
  unchanged. Legacy plaintext records (pre-2.1) remain readable and are
  re-encrypted on their next save (documented limitation §7).
- Server GET returns an explicit 500 with an honest message on
  authentication failure (tamper/wrong key) instead of a misleading 404.

**Tests (5 required scenarios + extras, all with injected keys)**

1. save → decrypt round-trip (incl. envelope structure + safe filename);
2. no plaintext identifiers in the stored file (name/UHID/IP/bill/field keys
   absent from file bytes);
3. tamper detection (flipped ciphertext byte → `ClaimCipherError`);
4. wrong-key rejection (32-byte key mismatch → `ClaimCipherError`);
5. CGHS/Railway isolation **and** AAD relabel attack (envelope moved to the
   railway namespace with a forged scheme label → `ClaimCipherError`);
   plus list/delete on encrypted records.

## 4. No temporary disk writes for uploaded PDFs (Issue 4)

- `extract_bill()` now accepts a path, raw `bytes`, or any binary stream
  (`io.BytesIO`); internal streams are closed in a `finally`. SHA-256 is
  computed over the exact bytes; the client filename is preserved; `%PDF`
  signature, size and scheme validation unchanged.
- `_handle_extract` no longer imports `tempfile` at all — the decoded PDF goes
  straight from memory into `extract_bill(io.BytesIO(raw), …)`.
- Tests: `test_extract_bill_accepts_bytes_and_bytesio` (bytes and BytesIO give
  identical sha/results on a synthetic PDF) and
  `test_extract_endpoint_uses_memory_only` (tempfile factories patched to
  raise + temp-dir `.pdf` snapshot before/after a live endpoint extract).

## 5. Financial field mapping (Issue 5)

**Defect confirmed and fixed** in `app/static/index.html`:

| Input | Was mapped to | Now mapped to |
|---|---|---|
| Deposit — Cash | `finance.fields.deposit` (total) | `finance.fields.deposit_cash` |
| To Pay — Cash | `finance.fields.to_pay` (total) | `finance.fields.to_pay_cash` |
| Deposit — NonCash | `deposit_non_cash` ✓ | unchanged |
| To Pay — NonCash | `to_pay_non_cash` ✓ | unchanged |
| Deposit — Total *(new input)* | — | `finance.fields.deposit` → saved as `deposit_total` |
| To Pay — Total *(new input)* | — | `finance.fields.to_pay` → saved as `to_pay_total` |

- Clearly labelled `Deposit — Total (₹)` / `To Pay — Total (₹)` inputs added to
  **both** the CGHS and Railway forms, plus the claim-preview table.
- `saveDraft` sends all six keys separately (`deposit_cash`,
  `deposit_non_cash`, `deposit_total`, `to_pay_cash`, `to_pay_non_cash`,
  `to_pay_total`); `build_claim`/`FinancialSummary` already accepted them and
  receive each in its correct field. **No cash value is ever derived by
  arithmetic** — only exact printed values are used (the parsing regex was
  additionally tolerant of the source’s comma spacing variants).
- Regression tests:
  - distributable `tests/test_finance_mapping.py` (4): pins the six UI mappings
    (the exact confirmed defect), input presence on both schemes, server key
    acceptance, and an end-to-end save/retrieve asserting
    `deposit_total`/`to_pay_total` land in the totals fields — not the cash
    fields;
  - private `tests/private/test_finance_values_private.py` (4): the four
    cash/non-cash fields and the two totals asserted at their **exact printed
    values on all five bills**, raw-line containment (split values come from
    the same printed line), a deposit-line consistency check, and correct
    `FinancialSummary` field population.

## 6. Release packaging (Issue 6)

Fresh distributable: **`GovClaim-Studio-Release-Phase2.1.zip`** with sidecar
**`GovClaim-Studio-Release-Phase2.1.zip.sha256`** (sidecar hashes the exact
delivered bytes).

Excluded: the five patient bill PDFs; `PROJECT_INPUT_AUDIT.md` (patient data);
`tests/private/`; `data/claims/`; encryption keys/keyrings (they live outside
the project anyway); `.venv`, `__pycache__`, `*.pyc`, `.pytest_cache`;
temporary PDFs/logs; the superseded Phase 2 ZIP; all other generated output.

Included: `app/` (sources + UI), `tools/`, distributable `tests/`,
`requirements.txt`, `README.md`, sanitized reports
(`PHASE_1_REPORT.md`, `PHASE_2_REPORT.md`, this report), safe input manifest,
public CGHS rates PDF, and `data/catalogue/` (1,998-record JSON).

## 7. Focused tests and honest counts (Issue 7)

**Single full-suite run after all changes: `83 passed, 0 failed, 0 skipped`**
(`.venv/bin/python -m pytest tests/ -q`; private inputs available, so nothing
skipped). One earlier full run exposed one over-strict test expectation of my
own (see §8.3), which was corrected before the final run.

| Group | Count |
|---|---|
| Distributable — new Phase 2.1 (`test_security` 11 + `test_finance_mapping` 4) | 15 |
| Distributable — Phase 1/2 preserved (catalogue 9, money 7, models 4, navigation 7, screen separation 6, startup 4, preservation 6, extract-api 3) | 46 |
| Private-source (`test_extraction_private` 14, `test_finance_values_private` 4, `test_preservation_private` 3, `test_extract_api_private` 1) | 22 |
| **Total** | **83** |

- Browser visual verification: **did not occur** (no browser in this
  environment) — stated plainly in both reports.
- No lengthy unrelated browser suites were added; tests remain focused.

## 8. Fixes verified (summary)

1. Patient data out of release artifacts: report scrubbed, manifest sanitized
   + regression test, private/distributable test split, old ZIP deleted,
   patient PDFs untracked (history reported, not rewritten). ✔
2. Server binds `127.0.0.1` by default; environment cannot widen it; startup
   shows the local URL — tested against the real default binding. ✔
3. AES-256-GCM at rest with per-record nonce, AAD scheme/claim-ID binding,
   DPAPI CurrentUser key protection on Windows outside the project; five
   required test scenarios pass. ✔
4. Uploads extracted from `io.BytesIO`; SHA-256/filename/validation preserved;
   endpoint proven not to touch tempfile or leave PDFs behind. ✔
5. Deposit/To Pay cash-vs-total mapping corrected with labelled total fields;
   six values verified on all five bills and end-to-end through save/retrieve. ✔
6. Fresh sanitized ZIP + matching checksum sidecar. ✔
7. Focused tests; one full run; counts reported above. ✔

## 9. Remaining limitations

1. **Encryption tested only in this Linux development environment** (Python
   3.11, `cryptography` 51.0.1). The Windows DPAPI path is implemented per the
   documented ctypes API and guarded by `sys.platform`, but has **not been
   executed on Windows here** — a Windows smoke test (first-run key creation,
   save/load, wrong-user denial) is required before hospital deployment.
2. Non-Windows key storage uses a 0600 file in the user config directory —
   acceptable for development; Windows/DPAPI is the production path.
3. Legacy plaintext claim files (written before Phase 2.1) remain readable and
   are re-encrypted only on their next save; they can also be deleted and
   re-created from the UI.
4. Browser visual QA of the UI (including the new total fields) has not been
   performed — no browser available; covered by static mapping tests and
   endpoint tests only.
5. Remote Git history still contains the patient PDFs (reported in §1; rewrite
   deliberately not performed).
6. The extraction engine remains template-driven for the five supplied bills;
   new bill templates may need new label/row patterns (unchanged from Phase 2).
