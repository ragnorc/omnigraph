//! The nesting law (the GQ 3 RFC, Designs for later stages, nested
//! results): a nested read is grouping plus a value, so flattening its
//! result gives the flat join read's rows, except for the outer rows whose
//! group is empty, which the join drops. Over generated schemas and graphs,
//! for an edge `e: A -> B` and a property `p` of `B`:
//!
//! ```text
//! nested: match { $x: A } return { $x.k as x, collect({ y: $y.k, v: $y.p }) { $y: B, $x e $y } as ys }
//! flat:   match { $x: A, $y: B, $x e $y } return { $x.k as x, $y.k as y, $y.p as v }
//! ```
//!
//! each nested row's list, one flat row per element, is the flat read's rows
//! of that `x`, as bags; an `x` with an empty list has no flat row; and the
//! same holds with the block's own `order` and `limit` against the flat read
//! cut per `x` to the same rows. Both reads are also judged against the
//! reference interpreter.

use std::collections::BTreeMap;

use omnigraph_compiler::arbitrary::{PropTy, ReadOptions, choices};
use proptest::test_runner::TestCaseError;
use serde_json::Value;

use super::law_engine_reference::{Sample, law_runner, load, sample};

const CASES: u32 = 64;
const NIGHTLY: u32 = 2_000;

/// The rows of `source` on the sample's graph, judged against the
/// reference.
async fn rows(
    session: &omnigraph::Session,
    sample: &Sample,
    source: &str,
) -> Result<Vec<Value>, String> {
    let judgment = omnigraph_gqt::judge_read_against_reference(
        session,
        source,
        "q",
        &Default::default(),
        false,
    )
    .await
    .map_err(|e| format!("{e}\n{}\n{source}", sample.describe()))?;
    judgment
        .verdict
        .map_err(|e| format!("{e}\n{}\n{source}", sample.describe()))?;
    serde_json::from_str::<Vec<Value>>(&judgment.engine).map_err(|e| {
        format!(
            "engine rows are not a JSON array ({e}): {}",
            judgment.engine
        )
    })
}

/// A row's field as text, null when absent (a null cell is left out).
fn field(row: &Value, name: &str) -> String {
    row.get(name).cloned().unwrap_or(Value::Null).to_string()
}

async fn check(sample: &Sample) -> Result<(), String> {
    let schema = &sample.schema;
    let Some(edge) = schema.edges.first() else {
        return Ok(());
    };
    let (a, b) = (&schema.nodes[edge.from].name, &schema.nodes[edge.to].name);
    let e = edge.surface();
    // The first scalar property of `B`, else its key again.
    let p = schema.nodes[edge.to]
        .props
        .iter()
        .find(|p| matches!(p.ty, PropTy::Scalar(_)))
        .map_or("k".to_string(), |p| p.name.clone());
    let (_dir, session) = load(sample).await?;
    for tail in ["", " order { $y.k desc } limit 2"] {
        let nested = format!(
            "query q() {{ match {{ $x: {a} }} return {{ $x.k as x, collect({{ y: $y.k, v: $y.{p} }}) {{ $y: {b}, $x {e} $y{tail} }} as ys }} }}"
        );
        let flat = format!(
            "query q() {{ match {{ $x: {a}, $y: {b}, $x {e} $y }} return {{ $x.k as x, $y.k as y, $y.{p} as v }} }}"
        );
        let nested_rows = rows(&session, sample, &nested).await?;
        let flat_rows = rows(&session, sample, &flat).await?;
        // The flat rows of each `x`, as a bag of `(y, v)`, cut as the block
        // cuts them: `y` descending, the first two.
        let mut expected: BTreeMap<String, Vec<(String, String)>> = BTreeMap::new();
        for row in &flat_rows {
            expected
                .entry(field(row, "x"))
                .or_default()
                .push((field(row, "y"), field(row, "v")));
        }
        if !tail.is_empty() {
            for pairs in expected.values_mut() {
                pairs.sort_by(|l, r| r.0.cmp(&l.0));
                pairs.truncate(2);
            }
        }
        let mut seen = 0;
        for row in &nested_rows {
            let x = field(row, "x");
            let mut got: Vec<(String, String)> = row
                .get("ys")
                .and_then(Value::as_array)
                .ok_or_else(|| format!("`ys` is not a list in {row}\n{nested}"))?
                .iter()
                .map(|element| (field(element, "y"), field(element, "v")))
                .collect();
            let mut want = expected.get(&x).cloned().unwrap_or_default();
            if !want.is_empty() {
                seen += 1;
            }
            got.sort();
            want.sort();
            if got != want {
                return Err(format!(
                    "flattening `{x}`'s list gives {got:?}, the flat read {want:?}\n{}\n--- nested\n{nested}\n--- flat\n{flat}",
                    sample.describe()
                ));
            }
        }
        // Every `x` the flat read holds is an outer row of the nested one.
        if seen != expected.len() {
            return Err(format!(
                "the flat read holds {} outer values, the nested read lists {seen} of them\n{}",
                expected.len(),
                sample.describe()
            ));
        }
    }
    Ok(())
}

fn run(cases: u32) {
    let rt = tokio::runtime::Runtime::new().unwrap();
    let mut runner = law_runner(cases, "tests/regressions/law_nesting_flattens.txt");
    let result = runner.run(&(choices(64), choices(1024), choices(8)), |(s, g, q)| {
        let sample = sample(&s, &g, &q, ReadOptions::default());
        rt.block_on(check(&sample)).map_err(TestCaseError::fail)
    });
    if let Err(e) = result {
        panic!("{e}");
    }
}

#[test]
fn flattening_a_nested_result_gives_the_flat_join() {
    run(CASES);
}

#[test]
#[ignore = "nightly: 2,000 generated graphs; the gate runs 64"]
fn flattening_a_nested_result_gives_the_flat_join_at_nightly_breadth() {
    run(NIGHTLY);
}
