module

public import Mathlib.Algebra.Order.Group.Int
public import Init.Data.List.Perm

set_option warningAsError true

@[expose] public section

namespace ContractSelector

variable {Candidate Key : Type*} [LinearOrder Key]

/-- One iteration of the per-slot scan. Exact key ties retain the incumbent. -/
def step (eligible : Candidate → Bool) (key : Candidate → Key)
    (current : Option Candidate) (candidate : Candidate) : Option Candidate :=
  if eligible candidate then
    match current with
    | none => some candidate
    | some winner => if key candidate < key winner then some candidate else current
  else current

/-- The executable one-slot scan, beginning with a missing slot. -/
def select (eligible : Candidate → Bool) (key : Candidate → Key)
    (candidates : List Candidate) : Option Candidate :=
  candidates.foldl (step eligible key) none

/-- A minimum is an eligible member no eligible candidate ranks ahead of. -/
def IsMinimum (eligible : Candidate → Bool) (key : Candidate → Key)
    (candidates : List Candidate) (winner : Candidate) : Prop :=
  winner ∈ candidates ∧ eligible winner = true ∧
    ∀ candidate ∈ candidates, eligible candidate = true → key winner ≤ key candidate

/-- Uniqueness is about the candidate, including its identifier, not only its key. -/
def IsUniqueMinimum (eligible : Candidate → Bool) (key : Candidate → Key)
    (candidates : List Candidate) (winner : Candidate) : Prop :=
  IsMinimum eligible key candidates winner ∧
    ∀ candidate, IsMinimum eligible key candidates candidate → candidate = winner

private def Correct (eligible : Candidate → Bool) (key : Candidate → Key)
    (seen : List Candidate) : Option Candidate → Prop
  | none => ∀ x ∈ seen, eligible x = false
  | some winner => IsMinimum eligible key seen winner

private theorem step_correct (eligible : Candidate → Bool) (key : Candidate → Key)
    (seen : List Candidate) (current : Option Candidate) (candidate : Candidate)
    (h : Correct eligible key seen current) :
    Correct eligible key (seen ++ [candidate]) (step eligible key current candidate) := by
  have mem_append (x : Candidate) : x ∈ seen ++ [candidate] ↔ x ∈ seen ∨ x = candidate := by
    simp
  cases he : eligible candidate with
  | false =>
    have unchanged : step eligible key current candidate = current := by simp [step, he]
    rw [unchanged]
    cases current with
    | none =>
      intro x hx
      rcases (mem_append x).mp hx with hx | rfl
      · exact h x hx
      · exact he
    | some winner =>
      rcases h with ⟨hw, hwₑ, hle⟩
      refine ⟨(mem_append winner).mpr (.inl hw), hwₑ, ?_⟩
      intro x hx hxₑ
      rcases (mem_append x).mp hx with hx | rfl
      · exact hle x hx hxₑ
      · simp [he] at hxₑ
  | true =>
    cases current with
    | none =>
      have first : step eligible key none candidate = some candidate := by simp [step, he]
      rw [first]
      refine ⟨(mem_append candidate).mpr (.inr rfl), he, ?_⟩
      intro x hx hxₑ
      rcases (mem_append x).mp hx with hx | rfl
      · rw [h x hx] at hxₑ
        contradiction
      · exact le_rfl
    | some winner =>
      rcases h with ⟨hw, hwₑ, hle⟩
      by_cases ahead : key candidate < key winner
      · have replaced : step eligible key (some winner) candidate = some candidate := by
          simp [step, he, ahead]
        rw [replaced]
        refine ⟨(mem_append candidate).mpr (.inr rfl), he, ?_⟩
        intro x hx hxₑ
        rcases (mem_append x).mp hx with hx | rfl
        · exact le_trans (le_of_lt ahead) (hle x hx hxₑ)
        · exact le_rfl
      · have retained : step eligible key (some winner) candidate = some winner := by
          simp [step, he, ahead]
        rw [retained]
        refine ⟨(mem_append winner).mpr (.inl hw), hwₑ, ?_⟩
        intro x hx hxₑ
        rcases (mem_append x).mp hx with hx | rfl
        · exact hle x hx hxₑ
        · exact le_of_not_gt ahead

private theorem fold_correct (eligible : Candidate → Bool) (key : Candidate → Key)
    (remaining seen : List Candidate) (current : Option Candidate)
    (h : Correct eligible key seen current) :
    Correct eligible key (seen ++ remaining)
      (remaining.foldl (step eligible key) current) := by
  induction remaining generalizing seen current with
  | nil => simpa using h
  | cons candidate rest ih =>
    simpa [List.append_assoc] using
      ih (seen ++ [candidate]) (step eligible key current candidate)
        (step_correct eligible key seen current candidate h)

private theorem select_correct (eligible : Candidate → Bool) (key : Candidate → Key)
    (candidates : List Candidate) :
    Correct eligible key candidates (select eligible key candidates) := by
  simpa [select] using fold_correct eligible key candidates [] none (by simp [Correct])

/-- Every winner returned by the scan is an eligible minimum. -/
theorem select_some_is_minimum (eligible : Candidate → Bool) (key : Candidate → Key)
    (candidates : List Candidate) (winner : Candidate)
    (h : select eligible key candidates = some winner) :
    IsMinimum eligible key candidates winner := by
  have correct := select_correct eligible key candidates
  rw [h] at correct
  exact correct

/-- The scan omits a slot exactly when every candidate is ineligible for it. -/
theorem select_none_iff (eligible : Candidate → Bool) (key : Candidate → Key)
    (candidates : List Candidate) :
    select eligible key candidates = none ↔ ∀ x ∈ candidates, eligible x = false := by
  cases hs : select eligible key candidates with
  | none =>
    exact ⟨fun _ => by simpa only [hs, Correct] using select_correct eligible key candidates,
      fun _ => rfl⟩
  | some winner =>
    have hw := select_some_is_minimum eligible key candidates winner hs
    constructor
    · intro impossible
      cases impossible
    · intro absent
      have bestEligible := hw.2.1
      rw [absent winner hw.1] at bestEligible
      contradiction

/-- If the eligible minimum is unique, the scan returns that candidate. -/
theorem select_eq_of_unique_minimum (eligible : Candidate → Bool) (key : Candidate → Key)
    (candidates : List Candidate) (winner : Candidate)
    (unique : IsUniqueMinimum eligible key candidates winner) :
    select eligible key candidates = some winner := by
  cases hs : select eligible key candidates with
  | none =>
    have ineligible := (select_none_iff eligible key candidates).mp hs winner unique.1.1
    rw [unique.1.2.1] at ineligible
    contradiction
  | some other =>
    rw [unique.2 other (select_some_is_minimum eligible key candidates other hs)]

/-- A permutation preserves the specification: membership and all eligible comparisons. -/
theorem minimum_perm_iff (eligible : Candidate → Bool) (key : Candidate → Key)
    {xs ys : List Candidate} (p : xs.Perm ys) (winner : Candidate) :
    IsMinimum eligible key xs winner ↔ IsMinimum eligible key ys winner := by
  simp only [IsMinimum, p.mem_iff]

/-- The unique minimum is selected in both the original and permuted input. -/
theorem select_perm_of_unique_minimum (eligible : Candidate → Bool) (key : Candidate → Key)
    {xs ys : List Candidate} (p : xs.Perm ys) (winner : Candidate)
    (unique : IsUniqueMinimum eligible key xs winner) :
    select eligible key xs = some winner ∧ select eligible key ys = some winner := by
  refine ⟨select_eq_of_unique_minimum eligible key xs winner unique,
    select_eq_of_unique_minimum eligible key ys winner ?_⟩
  refine ⟨(minimum_perm_iff eligible key p winner).mp unique.1, ?_⟩
  intro candidate h
  exact unique.2 candidate ((minimum_perm_iff eligible key p candidate).mpr h)

/-- An injective key on eligible candidates makes any eligible minimum unique. -/
theorem unique_minimum_of_injective_key (eligible : Candidate → Bool) (key : Candidate → Key)
    (xs : List Candidate) (winner : Candidate)
    (injective : ∀ x ∈ xs, eligible x = true → ∀ y ∈ xs, eligible y = true →
      key x = key y → x = y)
    (minimum : IsMinimum eligible key xs winner) :
    IsUniqueMinimum eligible key xs winner := by
  refine ⟨minimum, ?_⟩
  intro candidate other
  exact injective candidate other.1 other.2.1 winner minimum.1 minimum.2.1
    (le_antisymm (other.2.2 winner minimum.1 minimum.2.1)
      (minimum.2.2 candidate other.1 other.2.1))

/-- A key that carries the unique identifier of each eligible candidate gives a unique minimum. -/
theorem unique_minimum_of_key_identifier {Id : Type*} (eligible : Candidate → Bool)
    (key : Candidate → Key) (identifier : Candidate → Id) (projectId : Key → Id)
    (xs : List Candidate) (winner : Candidate)
    (projection : ∀ x, projectId (key x) = identifier x)
    (identifiersUnique : ∀ x ∈ xs, eligible x = true → ∀ y ∈ xs, eligible y = true →
      identifier x = identifier y → x = y)
    (minimum : IsMinimum eligible key xs winner) :
    IsUniqueMinimum eligible key xs winner := by
  apply unique_minimum_of_injective_key eligible key xs winner ?_ minimum
  intro x hx hxe y hy hye equalKeys
  apply identifiersUnique x hx hxe y hy hye
  simpa only [projection] using congrArg projectId equalKeys

/-- Without a unique candidate, the stable scan can select different equal-key members. -/
theorem equal_keys_can_depend_on_order :
    ([1, 2] : List Nat).Perm [2, 1] ∧
      select (fun _ => true) (fun _ : Nat => (0 : Nat)) [1, 2] = some 1 ∧
      select (fun _ => true) (fun _ : Nat => (0 : Nat)) [2, 1] = some 2 := by
  exact ⟨List.Perm.swap 2 1 [], rfl, rfl⟩

#print axioms select_some_is_minimum
#print axioms select_none_iff
#print axioms select_eq_of_unique_minimum
#print axioms minimum_perm_iff
#print axioms select_perm_of_unique_minimum
#print axioms unique_minimum_of_injective_key
#print axioms unique_minimum_of_key_identifier
#print axioms equal_keys_can_depend_on_order

end ContractSelector
