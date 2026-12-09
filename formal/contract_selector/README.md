# Contract selection proof in Lean Mathlib

For a fixed grid slot, the scan returns an eligible candidate with minimum key or leaves the slot
empty when no candidate is eligible. If a unique eligible candidate has the minimum key, any
permutation selects that same candidate. The module also proves that putting an injective identifier
in the ranking key makes an eligible minimum unique.
[Proof source](ContractSelector.lean)

## Build and audit

Install [elan](https://lean-lang.org/install/) and run these commands from this directory.
The project fixes Lean 4.36.0 and the Mathlib revision
`fc4f59e577feb1a4956671bc04ac18aaaf8cd842`. The cache command fetches the compiled files for the
single Mathlib import and its dependencies from the upstream master cache.
[Mathlib cache documentation at the pinned revision](https://github.com/leanprover-community/mathlib4/blob/fc4f59e577feb1a4956671bc04ac18aaaf8cd842/Cache/README.md)

```sh
export MATHLIB_NO_CACHE_ON_UPDATE=1
lake exe cache get Mathlib.Algebra.Order.Group.Int --cache-from=master
lake build
lake env lean -DwarningAsError=true ContractSelector.lean
```

In PowerShell, set `$env:MATHLIB_NO_CACHE_ON_UPDATE = '1'` in place of the `export` line.

The last command prints the transitive axioms of all eight theorems. The expected output lists
`propext` and sometimes `Quot.sound`, with no `sorryAx`. The selector proof is a separate
target and takes no market inputs. [Lean proof validation guide](https://lean-lang.org/doc/reference/latest/ValidatingProofs/#printing-axioms)

## From the code to the statement

1. In [the Python reference](../../src/mds650/massive_contract_selection_v1.py), fix a DTE bucket,
   target moneyness and option type. Let `eligible candidate` encode the corresponding predicates.
   Let `key candidate` give the lexicographic rank
   `(moneyness distance, midpoint distance, expiry, strike, contract_id)`.
2. Specify success with `IsMinimum`. The winner must occur in the list, be eligible and have a
   key no greater than any other eligible key. The definition leaves the method of selection open.
3. Model the implementation with `step` and `List.foldl`. The incumbent stays unless an eligible
   candidate has a strictly smaller key. When no incumbent exists, the first eligible candidate
   fills the slot. The lemma `step_correct` proves that the invariant survives one candidate.
   The lemma `fold_correct` extends it to the full list by induction.
4. A permutation preserves membership. It therefore preserves the minimum predicate, and
   `select_perm_of_unique_minimum` gives the same winner for both lists. The last coordinate
   resolves ties because duplicate identifiers have already been deduplicated or rejected by
   the selector. In Lean, `unique_minimum_of_key_identifier` gives the corresponding result.

For example, take the ATM slot of the medium bucket, a spot of 100 and two call options with
strike 100. Options at DTE 44 and 46 tie on moneyness and midpoint distance, and the earlier
expiry wins. If both expire at DTE 44, comparing their identifiers decides the winner.
The example `equal_keys_can_depend_on_order` shows why uniqueness matters when a scan keeps
the incumbent for equal keys.

The proof starts with a fixed eligibility predicate and a computed key in a total order.
Binary64 division and subtraction, date operations, input parsing, errors and the final
tuple are checked by the [differential tests](../../tests/unit/test_massive_contract_selection_rust.py).
