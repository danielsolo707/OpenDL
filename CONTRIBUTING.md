# Contributing

1. `pip install -e ".[mcp,dev]"`. 
2. `python -m unittest discover -v` (**121 tests**; add tests for new features). 
3. Keep core **pure-stdlib**; optional extras behind `[tui]/[mcp]/[ytdlp]/[all]`. 
4. **No secrets** in code/tests/git; `.gitignore`. token 0600. 
5. **Nothing half-done**: nothing claimed unless tested. Update docs + `FEATURES_PLAN.md` + `HANDOFF.md`. 
6. Style: clear names; honest errors; safe defaults. 
7. `git remote add origin … && git push -u origin main` (you; no secrets). 

**Colab**: `bash scripts/run_colab_tests.sh`.
