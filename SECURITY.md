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

### Temporary isolation of native training

[GHSA-fhjh-xqqj-cjf5](https://github.com/advisories/GHSA-fhjh-xqqj-cjf5)
affects LightGBM through 4.7.0 when computing contributions for a manipulated
model. The pinned training package is **still affected**. Keep its alert open.
Do not import external models, request SHAP contributions or install the
training group in the main environment.

Run `uv sync --locked` after upgrading. It removes stale native installations
from the project environment. Scoring, imports and non-boosted fits run
without LightGBM. Outside the frozen RP2 ladder, fresh boosted fits start a separate temporary interpreter
on demand via `uv run --locked --isolated --only-group native-training --no-build`.
Keep uv on PATH. The first fit needs access to the locked binary packages or
a populated uv cache. If unavailable, the fit fails explicitly.

The worker receives numeric samples and allowlisted settings through pipes.
It supports fitting, live predictions, gain and split importances and one-way
export of freshly trained trees. Handles expire with the worker. The process
has a separate environment and a reduced set of environment variables.
It runs under the current OS user and can still reach that user's files.
Only run a reviewed checkout or wheel and trusted training inputs.

#### Reproducing the registered RP2 study

The registered RP2 ladder is itself a hash-bound scientific input. It still
imports LightGBM directly, and only when retraining boosted models. Run
trusted research entry points that use that branch (including regeneration
of frozen models), the complete test suite and strict type checking in a
fresh, disposable training environment. For example:

    uv run --locked --isolated --group native-training pytest
    uv run --locked --isolated --group native-training mypy src scripts

Use the same prefix before a trusted research command instead of installing
LightGBM in the default environment. This profile runs the original research
code with direct native access. The worker protocol above does not restrict
arbitrary Python code in that profile. Use only reviewed code and numerical
inputs. Never give the profile external models or request contributions.
Normal locked scoring and the default installation do not need this profile.
The ordinary test command without this prefix cannot retrain the RP2 ladder.

#### Checking the optional dependency

Audit the training group separately from the standard runtime. A finding
here remains actionable even when the standard runtime audit is clean.

```sh
uv export --locked --only-group native-training --no-emit-project --output-file training-requirements.txt
uvx pip-audit --strict --disable-pip --requirement training-requirements.txt
```

Require an upstream fix, an updated lock, clean audits and numerical
agreement with the sealed forecasters before lifting these restrictions.

## Non-goals

The scientific methodology itself is documented and audited in-repo
(`docs/methodology_decisions.md`); disagreements with it are research
discussions, not vulnerabilities.
