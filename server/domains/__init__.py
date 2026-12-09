"""AVera M3.5 Unified Domain Services (`server/domains/`).

All business logic is centered on `canonical_key` across dual DBs (`catalog.db` + `user.db`).
Both `/api/v1/*` and `/api/user/*` compat endpoints mount thinly onto these shared services.
"""
