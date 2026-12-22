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

### Inference without LightGBM

For ordinary scoring of the two sealed RP3 forecasters, use the isolated
inference group from a reviewed checkout. Run this at the repository root.
It uses the lockfile, binary distributions and a temporary environment. It
leaves the research environment intact.

```sh
uv run --locked --isolated --only-group rp3-score --no-build --python 3.12 python -I -B scripts/rp3_score_isolated.py --self-check
uv run --locked --isolated --only-group rp3-score --no-build --python 3.12 python -I -B scripts/rp3_score_isolated.py --help
```

The first command checks the seal and predicts on synthetic inputs. The second
lists the original batch options. Replace `--help` with the approved batch
arguments only when authorized by the RP3 runbook. All look-counter, date,
storage, input and duplicate checks remain in the original batch command.
The launcher stops if LightGBM is present or Python isolation is disabled.

The NumPy reader supports the reviewed numerical, scalar v4 trees only. It
preserves the dense zero cutoff, split boundaries, leaf weights, summation
order and frozen preprocessing. It never loads native model code or falls
back to another parser. It does not accept arbitrary new model families.
This profile excludes training, model explanations and other experiments.

[GHSA-fhjh-xqqj-cjf5](https://github.com/advisories/GHSA-fhjh-xqqj-cjf5)
affects LightGBM through 4.7.0. The full research environment still declares
that dependency. Treat it as affected, avoid external models and defer work
that needs the affected functionality. Keep the full dependency audit in
place. Before resuming those uses, require a reviewed fixed release, an
updated lock, clean audits and verification against the frozen predictions.

## Non-goals

The scientific methodology itself is documented and audited in-repo
(`docs/methodology_decisions.md`); disagreements with it are research
discussions, not vulnerabilities.
