# Rate Overrides & Local Rates Guide (Phase 9.5)

Two independent rate-configuration features, both Admin-gated for
mutations, both scheme-isolated, both keeping originals beside every
change. **No automatic increase of any kind exists** — a rate changes only
when an operator types the exact new value and (for overrides) an approval
step locks it.

---

## 1. Master rate overrides (`data/rate_overrides.json`)

Overrides sit **on top of** the read-only rate catalogue
(`data/catalogue/cghs_rates.json` / the Railway catalogue). The catalogue
file itself is never opened for writing — its bytes stay identical
before/after any override operation (asserted by SHA-256 in tests).

### Record shape

```json
{
  "scheme": "cghs",
  "code": "CN001",
  "override_rate": "250.00",          // exactly what the operator typed
  "original_rates": {                 // snapshot taken at add-time
    "rate_non_nabh": "350.00",
    "rate_nabh": "420.00",
    "rate_super_speciality": "560.00"
  },
  "status": "pending",                // pending → approved (locked) / revoked
  "reason": "owner-approved adjustment",
  "history": [ {"action": "add", ...}, {"action": "approve", ...} ],
  "approval_date": "..."
}
```

* **`effective_override` = approved records only.** Pending and revoked
  records never affect any calculation.
* **Approved = locked.** Editing an approved override returns
  `400 … locked` — revoke first, then add a new one (full history kept).
* **No percentage math:** `override_rate` is stored verbatim; there is no
  `× 1.05`, no “5 %”, no blanket-increase helper anywhere in
  `app/overrides.py` (a test greps the module for those strings).

### API (mutations require `X-Admin-Token`, else `403 admin_required`)

```
GET  /api/rate-overrides?scheme=cghs&q=<code>   → list + admin_active
POST /api/rate-overrides/add      {scheme, code, override_rate, reason}
POST /api/rate-overrides/approve  {scheme, override_id}
POST /api/rate-overrides/update   {scheme, override_id, override_rate, reason}
POST /api/rate-overrides/revoke   {scheme, override_id, reason}
```

The Settings → **Rate overrides** card lists Original catalogue rate /
Approved override rate / Approval status / Lock status side by side, with
scheme filter and code search.

---

## 2. Local rates (`data/local_rates.json`)

Hospital-local codes that exist in **neither** scheme catalogue. The book
**starts empty** — no example codes are shipped.

### Semantics

| Entered rate | `rate_type` | Behaviour |
|---|---|---|
| `0` | `pass_through` | Source rate and amount carry through unchanged; difference `0.00` |
| `> 0` | `fixed` | `qty × rate` with exact Decimal/integer-paise arithmetic |
| `< 0` | — | **Rejected** (`LocalRateError`) — never clamped silently |

Every decision record keeps, side by side:

* `original_source_rate` / `original_source_amount` — exactly what the
  hospital source said, never overwritten
* `applied_rate`, `calculated_amount`, `difference` — the local-rate
  outcome, explicitly reconciled

### Scheme isolation

`cghs` and `railway` are **separate books**: a code added to one scheme is
invisible to the other (lookup returns `found: false`), and duplicate
codes are refused *within* a scheme but allowed *across* schemes.

### Lifecycle

* **Add / update** → `POST /api/local-rates/add|update` (Admin token)
* **Deactivate** → `POST /api/local-rates/deactivate {confirm: true}` —
  deactivation requires explicit confirmation; the record stays with
  `status: inactive` and full history (no deletes)
* **Reactivate** → same route with `{confirm: true, activate: true}`
* `GET /api/local-rates?scheme=&q=` lists the book (readable without
  Admin Mode)

Inactive codes no longer match (`active: false` in the decision), so they
stop affecting new calculations while history remains auditable.

---

## 3. Environment variables

| Variable | Default (dev) | Purpose |
|---|---|---|
| `GOVCLAIM_OVERRIDES_PATH` | `data/rate_overrides.json` | Override store |
| `GOVCLAIM_LOCAL_RATES_PATH` | `data/local_rates.json` | Local-rates books |

Both files are git-ignored runtime state (`data/*.json`).
