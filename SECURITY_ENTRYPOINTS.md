# Supported entrypoints and authentication boundary (Phase 3.5)

## Supported launch paths (all enforce Owner/Admin auth + CSRF)

| Command | Port | Implementation | Auth |
|---|---|---|---|
| `python app.py` | `127.0.0.1:8765` | root launcher → `app.server.main()` | Yes |
| `python -m app.server` | `127.0.0.1:8765` | `app.server.main()` → `AppContext(auth=OwnerAuth())` | Yes |
| `python packaging/windows/entry.py` (with repo root on `PYTHONPATH`) | `127.0.0.1:8765` | `packaging/windows/entry.py` → `app.server.main()` | Yes |
| `START_GOVCLAIM_STUDIO.bat` → `GovClaimStudio.exe` (Windows portable) | `127.0.0.1:8765` | PyInstaller `GovClaimStudio.spec` → `entry.py` → `app.server.main()` | Yes |

All four share the exact same `app.server.main()` bootstrap and
`app.entry_guard.verify_entrypoint_boundary()` check. The packaged spec bundles
`app.auth` and `app.entry_guard` explicitly. `GOVCLAIM_PORT` may override the
loopback port; the host is always `127.0.0.1`.

## Preserved legacy source — historical archive only, NEVER extract or execute

The original unauthenticated root `app.py` (2,801 bytes, SHA-256
`550d20f3e533b2c67272ac95341974009b0a6e54b6143b4d035a814ecce527d4`) is
preserved byte-for-byte as the sole member `original_legacy_app.py.txt` inside
`reference/original_legacy_app.zip` (1,319 bytes, SHA-256
`0249b1e40bc4fc62f76ef27b77c66148d20e40906cd3c7ecc363301316b4dc40`). A
plain `.py.txt` copy was removed in Phase 3.6 because Python executes files
passed explicitly regardless of extension; in Phase 3.7 the ZIP member was
renamed to `.py.txt` so `zipimport` cannot import it either. The ZIP contains
no `.py`, `.pyc` or `__main__.py` member, so both
`python reference/original_legacy_app.zip` and
`PYTHONPATH=reference/original_legacy_app.zip python -m original_legacy_app`
fail without starting a server. A person who deliberately extracts, renames
and executes the source can still run it — this archive prevents direct ZIP and
module-import execution, not deliberate source reconstruction.

Root `app.py` is now a minimal secure launcher (879 bytes, SHA-256
`854bf8a4082e30d24aaad41022fb2739ba163b79ddb6f3a20005363628367b75`) that
calls `app.server.main()`. Root `index.html` (221,019 bytes, SHA-256
`3f8b78867c1906a10037ecc029b1ab190fa426e41c0e772b3f566c6a090db39b`) remains
the immutable original UI input; the active UI is `app/static/index.html`.

The archived legacy artifact was a standalone stdlib-only SQLite server that
served patient data without authentication and wrote plaintext `name`, `ip`,
`ward`, `total`, `data` and settings to `claims.db`. It must never be extracted
and launched, copied to a `.py` launcher, or used as a startup path. All
supported launchers refuse to start if the archive, its preserved member, the
secure root launcher checksum, or the loopback-only host check fails, or if a
non-empty plaintext `claims.db` exists in the repository root.

## Plaintext `claims.db` handling

`app.entry_guard.verify_entrypoint_boundary()` opens any root `claims.db`
read-only solely to detect non-empty data and fail closed. It never deletes,
overwrites, or imports legacy records. If a legacy database is discovered, move
it out of the repository for safe offline review; no automatic migration is
provided. The secure API never reads or serves `claims.db`.

## Owner credential initialization

Set `GOVCLAIM_OWNER_PASSPHRASE` to a non-weak passphrase (≥ 8 characters, not a
common default). If unset or empty, `OwnerAuth` generates a fresh random
passphrase in memory on each start and prints it once to the local console
only — never via HTTP, settings, HTML or error responses. Sessions are
in-memory, `HttpOnly; SameSite=Strict`, with 30-minute idle and 8-hour absolute
expiry, logout revocation, and a per-process login attempt throttle.
