"""Mid-run intent checks: an intent card per question, a checker run after every agent step, and
warnings delivered in the same session (spec docs/superpowers/specs/2026-11-30-midrun-intent-checks-design.md).

Modules: card (card builder), mongo_schema (MongoDB field names), steps (step text and operations),
check (verdicts), warn (templates and delivery state), ledger (per-question budget), hook (PostToolUse
script, always exits 0), replay (offline checks over recorded events)."""
