# Security policy

This is a research repository. It publishes code, tests,
aggregate results and hash pointers only; licensed granular market data is never
committed (see `data/DATA_ACCESS.md`).

## Reporting a vulnerability

Open a private security advisory on GitHub (Security → Advisories → Report a
vulnerability), which reaches the maintainer directly. Please do not open
a public issue for anything that could expose licensed data or credentials.

Scope of interest, in order:
1. Anything that could leak licensed granular data to the public mirror
   (the gated-publish and mirror contracts in `tests/` are the reference).
2. Anything that could compromise the sealed research programme (look counter,
   frozen artifacts, preregistration integrity).
3. Credential handling in provider scripts (`docs/reference/provider_http_reference.md`).

## Loading the sealed RP3 models

Run scoring from a reviewed checkout. The default loader verifies the RP3 manifest
against a digest pinned in the source and checks both model files before parsing
either one. A fresh freeze uses its own in-memory digest for the round trip.
Never copy an expected digest from a downloaded model directory. If verification
fails, stop and restore the reviewed artifacts. Changing the seal requires review
of the underlying research decision.

[GHSA-fhjh-xqqj-cjf5](https://github.com/advisories/GHSA-fhjh-xqqj-cjf5)
affects LightGBM through 4.7.0. Keep scoring on ordinary predictions and do not
compute SHAP contributions from external model files. The integrity check limits
the inputs accepted here. The library advisory remains open until a fixed release
can be locked, audited and tested against the sealed predictions.

## Non-goals

The scientific methodology itself is documented and audited in-repo
(`docs/methodology_decisions.md`); disagreements with it are research
discussions, not vulnerabilities.
