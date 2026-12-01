import GQ.Spec.Eval

/-!
Running a read: its parameters bound at their declared types, its term
evaluated on one snapshot, its rows read through its result columns.
-/

namespace GQ

def ScalarType.isFloat : ScalarType → Bool
  | .f32 | .f64 | .vector _ => true
  | _ => false

def ScalarType.isSingle : ScalarType → Bool
  | .f32 | .vector _ => true
  | _ => false

/-- An atom at a parameter's declared scalar type, or the reason it is
refused: a number its type does not hold, or a value of another kind. -/
def bindAtom (kernels : Kernels) (name : String) (scalar : ScalarType) (a : Atom) :
    Except Error Atom :=
  let outside := Error.input s!"param '{name}': a value outside its declared type"
  let within (lo hi : Int) (i : Int) : Except Error Atom :=
    if lo ≤ i ∧ i ≤ hi then pure (.int i) else .error outside
  let float (bits : UInt64) : Except Error Atom := do
    let bits ← if scalar.isSingle then kernels.floatToSingle bits else pure bits
    if Bits.isFinite bits then pure (.float bits) else .error outside
  match a, scalar with
  | .null, _ => pure .null
  | .int i, .i32 => within (-(2 ^ 31)) (2 ^ 31 - 1) i
  | .int i, .i64 => within (-(2 ^ 63)) (2 ^ 63 - 1) i
  | .int i, .u32 => within 0 (2 ^ 32 - 1) i
  | .int i, .u64 => within 0 (2 ^ 64 - 1) i
  | .int i, .f32 | .int i, .f64 | .int i, .vector _ => do
    float (← kernels.floatOfInt false i)
  | .float bits, .f32 | .float bits, .f64 | .float bits, .vector _ => float bits
  | .bool b, .bool => pure (.bool b)
  | .str s, .string => pure (.str s)
  | .date days, .date => pure (.date days)
  | .dateTime millis, .dateTime => pure (.dateTime millis)
  | _, _ => .error (.input s!"param '{name}': a value that is not a {repr scalar}")

/-- A parameter's value at its declared type. A null is refused for a
non-nullable declaration. -/
def bindParam (kernels : Kernels) (name : String) (ty : PropType) (v : Value) :
    Except Error Value :=
  match v with
  | .null =>
    if ty.nullable then pure .null
    else .error (.input s!"param '{name}': null for a non-nullable parameter")
  | .atom a =>
    if ty.list then .error (.input s!"param '{name}': a value that is not a list")
    else do pure (.atom (← bindAtom kernels name ty.scalar a))
  | .list items =>
    if ty.list || ty.scalar.isFloat then do
      pure (.list (← mapExcept (bindAtom kernels name ty.scalar) items))
    else .error (.input s!"param '{name}': a list for a parameter that is not one")

/-- Every declared parameter's value: the caller's, else the declared
default, else null where the declaration is nullable; a required parameter
with neither is refused. The clock's reserved name cannot be bound. -/
def bindParams (kernels : Kernels) (clock : String) (read : Read)
    (args : List (String × Literal)) : Except Error (List (String × Value)) := do
  if args.any (·.1 == clock) then
    throw (.input s!"param '{clock}': reserved for now() and cannot be bound")
  mapExcept (fun (p : String × PropType) => do
    let written := (args.find? (·.1 == p.1)).orElse fun _ => read.defaults.find? (·.1 == p.1)
    match written with
    | some (_, lit) =>
      let v ← literalValue kernels lit (.value p.2.scalar p.2.list p.2.nullable)
      pure (p.1, ← bindParam kernels p.1 p.2 v)
    | none =>
      if p.2.nullable then pure (p.1, Value.null)
      else throw (.input s!"parameter '{p.1}' not provided")) read.params

/-- A read's answer: its rows, each the cells of the result columns in
order, and whether their order is the read's (`Term.ordered`). -/
def run (kernels : Kernels) (snap : Snapshot) (clock : String) (read : Read)
    (args : List (String × Literal)) : Except Error (List (List Value) × Bool) := do
  let params ← bindParams kernels clock read args
  let scope : Scope := { snap, kernels, params, clock }
  let rows ← eval { scope, recs := [] } [] read.term
  pure (rows.map fun row => read.result.cols.map fun c => (row.get? c.name).getD .null,
    read.term.ordered)

end GQ
