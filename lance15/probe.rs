use arrow_array::{Array, RecordBatch, RecordBatchIterator, StringArray, UInt64Array};
use arrow_schema::{DataType, Field, Schema};
use lance::Dataset;
use lance::dataset::transaction::{Operation, Transaction};
use lance::dataset::{CommitBuilder, InsertBuilder, NewColumnTransform, WriteMode, WriteParams};
use lance::dataset::{MergeInsertBuilder, MergeInsertWriteMode, WhenMatched, WhenNotMatched};
use lance::index::DatasetIndexExt;
use lance_file::version::LanceFileVersion;
use lance_index::{IndexType, scalar::ScalarIndexParams};
use std::sync::Arc;

fn input(start: u64, n: u64) -> RecordBatch {
    let schema = Arc::new(Schema::new(vec![
        Field::new("source", DataType::Utf8, false),
        Field::new("v", DataType::UInt64, false),
    ]));
    RecordBatch::try_new(
        schema,
        vec![
            Arc::new(StringArray::from_iter_values(
                (start..start + n).map(|id| id.to_string()),
            )),
            Arc::new(UInt64Array::from(vec![42; n as usize])),
        ],
    )
    .unwrap()
}

async fn attempt(
    d: &Dataset,
    key: u64,
    update: bool,
    patch: bool,
    indexed: bool,
) -> lance::Result<Dataset> {
    let mut m = MergeInsertBuilder::try_new(Arc::new(d.clone()), vec!["source".to_string()])?;
    m.when_matched(WhenMatched::UpdateAll)
        .when_not_matched(if update {
            WhenNotMatched::DoNothing
        } else {
            WhenNotMatched::InsertAll
        })
        .use_index(indexed);
    if patch {
        m.write_mode(MergeInsertWriteMode::RewriteColumns);
    }
    let before = input(key, 1);
    let b = RecordBatch::try_new(
        before.schema(),
        vec![
            before.column(0).clone(),
            Arc::new(UInt64Array::from(vec![777])),
        ],
    )?;
    let tx = m.try_build()?.execute_uncommitted_batches(vec![b]).await?;
    CommitBuilder::new(Arc::new(d.clone()))
        .with_detached(true)
        .with_skip_auto_cleanup(true)
        .execute(tx.transaction)
        .await
}

fn params(mode: WriteMode) -> WriteParams {
    WriteParams {
        mode,
        enable_stable_row_ids: true,
        data_storage_version: Some(LanceFileVersion::V2_2),
        max_rows_per_file: 2048,
        ..Default::default()
    }
}

async fn stage(ds: &Dataset, nullable: bool) -> lance::Result<Dataset> {
    let mut fragments = vec![];
    // Never clean up files on an ambiguous commit error. The fixture owns the whole directory.
    let mut tokens = vec![];
    let mut schema = None;
    for f in ds.get_fragments() {
        // Only this probe has a small, fixed fragment size. Stream bounded batches in a real migration.
        let n = f.fast_logical_rows()?;
        let arrow = Arc::new(Schema::new(vec![Field::new(
            "kind",
            DataType::UInt64,
            nullable,
        )]));
        let b = RecordBatch::try_new(
            arrow.clone(),
            vec![Arc::new(UInt64Array::from(vec![79; n]))],
        )?;
        let transform =
            NewColumnTransform::Reader(Box::new(RecordBatchIterator::new(vec![Ok(b)], arrow)));
        let staged = f
            .add_columns_with_cleanup(transform, None, Some(256))
            .await?;
        assert_eq!(staged.fragment.id, f.metadata().id);
        assert!(staged.fragment.files.starts_with(&f.metadata().files));
        assert_eq!(staged.fragment.files.len(), f.metadata().files.len() + 1);
        assert_eq!(staged.fragment.row_id_meta, f.metadata().row_id_meta);
        let new_file = staged.fragment.files.last().unwrap();
        let base = &f.metadata().files[0];
        assert_eq!(
            (new_file.file_major_version, new_file.file_minor_version),
            (base.file_major_version, base.file_minor_version)
        );
        assert_eq!(
            new_file.fields.as_ref(),
            vec![staged.schema.field("kind").unwrap().id]
        );
        assert_eq!(f.metadata().deletion_file, staged.fragment.deletion_file);
        if let Some(ref s) = schema {
            assert_eq!(s, &staged.schema);
        }
        schema = Some(staged.schema);
        fragments.push(staged.fragment);
        tokens.push(staged.cleanup);
    }
    let op = Operation::Merge {
        schema: schema.unwrap(),
        fragments,
        preserves_nullability: nullable,
    };
    CommitBuilder::new(Arc::new(ds.clone()))
        .with_detached(true)
        .with_skip_auto_cleanup(true)
        .execute(Transaction::new(ds.version().version, op, None))
        .await
}

async fn probe(uri: &str) -> lance::Result<()> {
    let b = input(0, 8192);
    let schema = b.schema();
    let mut ds = Dataset::write(
        RecordBatchIterator::new(vec![Ok(b)], schema),
        uri,
        Some(params(WriteMode::Create)),
    )
    .await?;
    ds.delete("source = '2123'").await?;
    ds.create_index_builder(&["source"], IndexType::BTree, &ScalarIndexParams::default())
        .replace(true)
        .await?;
    let head = ds.version().version;
    let mut orig = ds.scan();
    orig.with_row_id();
    let orig = orig.try_into_batch().await?;
    for nullable in [true, false] {
        let d = stage(&ds, nullable).await?;
        let persisted = ds.checkout_version(d.version().version).await?;
        assert_eq!(persisted.schema(), d.schema());
        assert_eq!(persisted.count_rows(None).await?, 8191);
        assert_eq!(persisted.schema().field("kind").unwrap().nullable, nullable);
        println!(
            "reopened_detached=true kept_format=true retained_deletions=true new_file_only_kind=true"
        );
        let mut scan = persisted.scan();
        scan.with_row_id();
        let data = scan.try_into_batch().await?;
        assert_eq!(data.num_rows(), 8191);
        for col in ["source", "_rowid"] {
            assert_eq!(orig.column_by_name(col), data.column_by_name(col));
        }
        let tags = data
            .column_by_name("kind")
            .unwrap()
            .as_any()
            .downcast_ref::<UInt64Array>()
            .unwrap();
        assert_eq!(tags.null_count(), 0);
        assert!(tags.values().iter().all(|v| *v == 79));
        let mut physical = d.scan();
        physical.include_deleted_rows().with_row_id();
        let physical = physical.try_into_batch().await?;
        assert_eq!(physical.num_rows(), 8192);
        let all = physical
            .column_by_name("kind")
            .unwrap()
            .as_any()
            .downcast_ref::<UInt64Array>()
            .unwrap();
        println!(
            "physical_rows={} deleted={} kind_nulls={} non79={}",
            physical.num_rows(),
            physical.column_by_name("_rowid").unwrap().null_count(),
            all.null_count(),
            all.values().iter().filter(|v| **v != 79).count()
        );
        assert_eq!(all.null_count(), 0);
        assert_eq!(physical.column_by_name("_rowid").unwrap().null_count(), 1);
        assert!(all.values().iter().all(|v| *v == 79));
        let mut lookup = d.scan();
        lookup.filter("source = '7777' AND kind = 79")?;
        let plan = lookup.explain_plan(true).await?;
        assert!(plan.contains("ScalarIndex") || plan.contains("MaterializeIndex"));
        let mut deleted = d.scan();
        deleted.filter("source = '2123' AND kind = 79")?;
        assert_eq!(deleted.count_rows().await?, 0);
        let mut negative = d.scan();
        negative.filter("source = '7777' AND kind = 80")?;
        assert_eq!(negative.count_rows().await?, 0);
        let mut scalar = d.scan();
        scalar.project(&["source"])?;
        assert_eq!(scalar.count_rows().await?, 8191);
        let mut wrong = d.scan();
        wrong.filter("kind = 0")?;
        assert_eq!(wrong.count_rows().await?, 0);
        assert_eq!(lookup.try_into_batch().await?.num_rows(), 1);
        let mut plain = lookup.clone();
        plain.use_scalar_index(false);
        assert_eq!(
            lookup.try_into_batch().await?,
            plain.try_into_batch().await?
        );
        println!(
            "nullable={nullable} fragments={} kept_original_files_and_ids=true live_rows={} tags_match=true indexed={} indexed_eq_scan=true",
            d.fragments().len(),
            data.num_rows(),
            plan.contains("ScalarIndex") || plan.contains("MaterializeIndex")
        );
        for (key, update, patch) in [
            (8192, false, false),
            (7777, true, false),
            (7777, true, true),
        ] {
            for indexed in [true, false] {
                print!(
                    "nullable={nullable} update={update} patch={patch} indexed_requested={indexed} "
                );
                match attempt(&d, key, update, patch, indexed).await {
                    Ok(ds) => {
                        let mut r = ds.scan();
                        r.filter("v = 777")?;
                        let b = r.try_into_batch().await?;
                        assert_eq!(b.num_rows(), 1);
                        let a = b
                            .column_by_name("kind")
                            .unwrap()
                            .as_any()
                            .downcast_ref::<UInt64Array>()
                            .unwrap();
                        println!("accepted kind={:?}", a.iter().next().unwrap());
                        assert!(update || nullable);
                        assert_eq!(a.iter().next().unwrap(), update.then_some(79));
                    }
                    Err(e) => {
                        assert!(
                            !nullable
                                && !update
                                && e.to_string().contains("non-nullable")
                                && e.to_string().contains("kind"),
                            "{e}"
                        );
                        println!("refused missing required kind");
                    }
                }
            }
        }
        // Separate detached siblings isolate each control. These are raw Lance writes
        // on a throwaway dataset, never a way to mutate an Omnigraph graph.
        let unknown = RecordBatch::try_new(
            Arc::new(Schema::new(vec![
                Field::new("source", DataType::Utf8, false),
                Field::new("v", DataType::UInt64, false),
                Field::new("kind", DataType::UInt64, nullable),
            ])),
            vec![
                Arc::new(StringArray::from(vec!["7777"])),
                Arc::new(UInt64Array::from(vec![42])),
                Arc::new(UInt64Array::from(vec![9999])),
            ],
        )?;
        let tx = InsertBuilder::new(Arc::new(d.clone()))
            .with_params(&params(WriteMode::Append))
            .execute_uncommitted(vec![unknown])
            .await?;
        let next = CommitBuilder::new(Arc::new(d.clone()))
            .with_detached(true)
            .with_skip_auto_cleanup(true)
            .execute(tx)
            .await?;
        let mut both = next.scan();
        both.filter("source = '7777'")?;
        assert_eq!(both.try_into_batch().await?.num_rows(), 2);
        let mut typed = next.scan();
        typed.filter("source = '7777' AND kind = 9999")?;
        assert_eq!(typed.try_into_batch().await?.num_rows(), 1);
        typed.use_scalar_index(false);
        assert_eq!(typed.try_into_batch().await?.num_rows(), 1);
        println!("unknown_type=9999 accepted, mixed coverage candidate_rows=2 typed_rows=1");
        let add = InsertBuilder::new(Arc::new(d.clone()))
            .with_params(&params(WriteMode::Append))
            .execute_uncommitted(vec![input(8192, 1)])
            .await;
        let result = match add {
            Ok(tx) => {
                CommitBuilder::new(Arc::new(d))
                    .with_detached(true)
                    .with_skip_auto_cleanup(true)
                    .execute(tx)
                    .await
            }
            Err(e) => Err(e),
        };
        match result {
            Ok(a) => {
                let b = a.scan().try_into_batch().await?;
                println!(
                    "omitted_tag accepted nulls={}",
                    b.column_by_name("kind").unwrap().null_count()
                );
                assert_eq!(b.column_by_name("kind").unwrap().null_count(), 1);
                assert!(nullable)
            }
            Err(e) => {
                println!(
                    "omitted_tag refused {}",
                    e.to_string().split(", location:").next().unwrap()
                );
                assert!(e.to_string().contains("missing=[kind]"));
                assert!(!nullable)
            }
        }
        let old = Dataset::open(uri).await?;
        assert_eq!(old.version().version, head);
        assert!(old.schema().field("kind").is_none());
        println!("head unchanged and old schema readable");
    }
    Ok(())
}

fn main() {
    tokio::runtime::Runtime::new()
        .unwrap()
        .block_on(probe(&std::env::args().nth(1).unwrap()))
        .unwrap()
}
