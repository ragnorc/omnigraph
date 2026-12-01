//! Decision instrument for nested results (the GQ 3 RFC, Designs for later
//! stages, nested results): the wall time, the rows every operator emits and
//! the bytes of the JSON answer of one nested read against the flat join
//! read it flattens to, and of a nested read with a block's own `order` and
//! `limit`. The graph is synthetic: 2,000 people, each knowing 10 others
//! (20,000 edges), loaded in 8 commits with no indexes. Each read runs five
//! times on one warm handle; the median is printed.

use std::time::{Duration, Instant};

use omnigraph::db::Omnigraph;
use omnigraph::loader::LoadMode;
use omnigraph_compiler::ir::ParamMap;

use crate::helpers::*;

const SCHEMA: &str = r#"
node Person { handle: String @key  name: String  age: I32? }
edge Knows: Person -> Person
"#;

const PEOPLE: usize = 2_000;
const FRIENDS: usize = 10;

fn batches(commits: usize) -> Vec<String> {
    let mut lines = Vec::new();
    for p in 0..PEOPLE {
        lines.push(format!(
            r#"{{"type":"Person","data":{{"handle":"p{p}","name":"Person {p}","age":{}}}}}"#,
            20 + (p * 7) % 50
        ));
    }
    for p in 0..PEOPLE {
        for i in 1..=FRIENDS {
            let f = (p * 31 + i * 97) % PEOPLE;
            lines.push(format!(r#"{{"edge":"Knows","from":"p{p}","to":"p{f}"}}"#));
        }
    }
    lines
        .chunks(lines.len().div_ceil(commits))
        .map(|chunk| chunk.join("\n"))
        .collect()
}

const READS: [(&str, &str); 3] = [
    (
        "flat join",
        "query q() { match { $p: Person, $f: Person, $p knows $f } return { $p.handle, $f.name, $f.age } }",
    ),
    (
        "nested",
        "query q() { match { $p: Person } return { $p.handle, collect({ name: $f.name, age: $f.age }) { $f: Person, $p knows $f } as friends } }",
    ),
    (
        "nested top 3",
        "query q() { match { $p: Person } return { $p.handle, collect({ name: $f.name, age: $f.age }) { $f: Person, $p knows $f order { $f.age desc } limit 3 } as friends } }",
    ),
];

/// The rows every operator of a run's plan emitted, by its report.
fn rows_through(plan: &omnigraph_planner::PhysicalPlan, report: &serde_json::Value) -> u64 {
    plan.live()
        .map(|(id, _)| {
            report["rows"]
                .as_array()
                .unwrap()
                .iter()
                .find(|row| row["id"] == serde_json::json!(id))
                .and_then(|row| row["attempts"].as_array()?.last()?["actual_rows"].as_u64())
                .unwrap_or(0)
        })
        .sum()
}

#[tokio::test]
#[ignore = "instrument: wall time, operator rows and answer bytes of a nested read against its flat join over 2,000 people knowing 10 each"]
async fn nested_read_against_its_flat_join() {
    let dir = tempfile::tempdir().unwrap();
    let uri = dir.path().to_str().unwrap().to_string();
    let db = session(Omnigraph::init(&uri, SCHEMA).await.unwrap());
    for batch in batches(8) {
        db.load_jsonl(&batch, LoadMode::Insert).await.unwrap();
    }
    let db = session(Omnigraph::open(&uri).await.unwrap());
    let params = ParamMap::new();
    let mut answers = Vec::new();
    for (label, query) in READS {
        let mut times: Vec<Duration> = Vec::new();
        let mut last = None;
        for _ in 0..5 {
            let started = Instant::now();
            let executed = db
                .query_inspected("main", query, "q", &params)
                .await
                .unwrap();
            times.push(started.elapsed());
            last = Some(executed);
        }
        times.sort();
        let executed = last.unwrap();
        let report = serde_json::to_value(&executed.report).unwrap();
        let rows = rows_through(&executed.plan.plan, &report);
        let json = executed.result.to_rust_json().unwrap();
        let bytes = serde_json::to_vec(&json).unwrap().len();
        println!(
            "{label:>13}: median {:.2?} (min {:.2?}), {} result rows, {rows} rows through operators, {bytes} answer bytes",
            times[2],
            times[0],
            executed.result.num_rows(),
        );
        answers.push(json);
    }
    // The nested answer flattens to the flat one: one element per joined row.
    let flat = answers[0].as_array().unwrap().len();
    let elements: usize = answers[1]
        .as_array()
        .unwrap()
        .iter()
        .map(|row| row["friends"].as_array().unwrap().len())
        .sum();
    assert_eq!(
        flat, elements,
        "flattening the nested answer gives the join"
    );
}
