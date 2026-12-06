## Summary
<!-- Provide a concise overview of the changes in this PR. -->

## Type of Change
<!-- Select all that apply: -->
- [ ] Bug Fix (`fix`)
- [ ] New Feature (`feat`)
- [ ] Documentation / Diagram Update (`docs`)
- [ ] Security Hardening (`fix(security)` / `ci`)
- [ ] Refactor (`refactor`)
- [ ] Test Improvement (`test`)

## Description
<!-- Explain what changed and why. Link any related issues or ADRs. -->

## Security Impact
- [ ] No hardcoded secrets, tokens, or credentials introduced
- [ ] No `shell=True` or `os.system()` calls introduced
- [ ] Any new/updated GitHub Actions are pinned to 40-character commit SHAs with least-privilege `permissions:`

## Testing Performed
<!-- List the local verification commands executed and their results. -->
- [ ] `python3 -m compileall -q run_demo.py run_demo_v2.py update_continue_prompt.py scripts tests`
- [ ] `python3 -m unittest discover -s tests -v`
- [ ] `bandit -r run_demo.py run_demo_v2.py update_continue_prompt.py scripts -ll -ii`
- [ ] `bash -n scripts/generate_boms.sh scripts/test_boms.sh scripts/attach_oci_bom.sh`

## Checklist
- [ ] Commit messages follow Conventional Commits
- [ ] Documentation (`README.md`, `docs/ARCHITECTURE.md`, `docs/adr/`) updated if applicable
- [ ] Regression tests added/updated for behavioral or governance changes
