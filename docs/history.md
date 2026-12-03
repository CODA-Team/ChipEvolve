# Historical Archives & Pre-Release Records

This branch tracks the clean, modular ChipEvolve backend. Historical slice audit
logs (`archive/`, `docs/release/`) and the pre-R1 monolith (`discarded/`) are
preserved permanently in Git history under the `archive-2026-12-03` tag.

Inspect historical files without cluttering the active working tree:

```bash
# List archived slice reports
git ls-tree -r --name-only archive-2026-12-03 archive/

# Read a specific historical document
git show archive-2026-12-03:archive/README.md
```
