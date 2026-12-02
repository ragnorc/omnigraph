use omnigraph::{
    Session,
    db::{Omnigraph, ReadTarget},
    settings::SessionSettings,
};
use omnigraph_compiler::{ir::ParamMap, query::ast::Literal};
use omnigraph_allocator as _;
use std::{sync::Arc, time::Instant};

fn params(v: i64) -> ParamMap {
    let mut m = ParamMap::new();
    m.insert("p".to_string(), Literal::Integer(v as i128));
    m
}

// ogh DB GQFILE QNAME VALSFILE REPS THREADS [flame.svg]
#[tokio::main]
async fn main() {
    let a: Vec<String> = std::env::args().collect();
    let db = Omnigraph::open(&a[1]).await.unwrap();
    let sess = Arc::new(Session::from_defaults(
        Arc::new(db),
        SessionSettings::default(),
    ));
    let src = Arc::new(std::fs::read_to_string(&a[2]).unwrap());
    let qn = Arc::new(a[3].clone());
    let vals: Arc<Vec<i64>> = Arc::new(
        std::fs::read_to_string(&a[4])
            .unwrap()
            .lines()
            .filter(|l| !l.is_empty())
            .map(|l| l.parse().unwrap())
            .collect(),
    );
    let reps: usize = a[5].parse().unwrap();
    let threads: usize = a[6].parse().unwrap();
    for i in 0..50 {
        let _ = sess
            .query(ReadTarget::branch("main"), &src, &qn, &params(vals[i]))
            .await
            .unwrap();
    }
    let wall = Instant::now();
    let mut hs = vec![];
    for t in 0..threads {
        let (sess, src, qn, vals) = (sess.clone(), src.clone(), qn.clone(), vals.clone());
        hs.push(tokio::spawn(async move {
            let mut lat = vec![];
            let mut cs = 0usize;
            let per = reps / threads;
            for i in 0..per {
                let v = vals[(t * per + i) % vals.len()];
                let s = Instant::now();
                let r = sess
                    .query(ReadTarget::branch("main"), &src, &qn, &params(v))
                    .await
                    .unwrap();
                lat.push(s.elapsed().as_micros() as u64);
                cs += r.num_rows();
            }
            (lat, cs)
        }));
    }
    let mut lat = vec![];
    let mut cs = 0;
    for h in hs {
        let (l, c) = h.await.unwrap();
        lat.extend(l);
        cs += c;
    }
    let w = wall.elapsed().as_secs_f64();
    lat.sort();
    let p = |q: f64| lat[((lat.len() as f64 * q) as usize).min(lat.len() - 1)];
    println!(
        "{{\"alloc\":\"{}\",\"rss_mb\":{},\"q\":\"{}\",\"threads\":{},\"n\":{},\"qps\":{:.0},\"p50_us\":{},\"p95_us\":{},\"p99_us\":{},\"rows\":{}}}",
        omnigraph_allocator::NAME,
        maxrss_mb(),
        a[3],
        threads,
        lat.len(),
        lat.len() as f64 / w,
        p(0.5),
        p(0.95),
        p(0.99),
        cs
    );
}

fn maxrss_mb() -> u64 {
    let mut u: libc::rusage = unsafe { std::mem::zeroed() };
    unsafe { libc::getrusage(libc::RUSAGE_SELF, &mut u) };
    u.ru_maxrss as u64 / 1024
}
