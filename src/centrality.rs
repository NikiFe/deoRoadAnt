//! Road importance: sampled link betweenness on free-flow travel times.
//!
//! For each sampled origin, a shortest-path tree is grown over the city; every link is credited
//! with the number of in-city destinations whose shortest path uses it. Summed over origins and
//! scaled to "share of origin-destination pairs", this is the spec's "road importance for the
//! overall structure". Computed in Rust so it uses exactly the simulator's cost function.

use std::cmp::Ordering;
use std::collections::BinaryHeap;
use std::fs::File;
use std::path::Path;
use std::sync::Arc;

use anyhow::Result;
use arrow::array::{Float64Array, Int32Array, Int64Array, Int8Array, RecordBatch};
use arrow::datatypes::{DataType, Field, Schema};
use parquet::arrow::ArrowWriter;
use rayon::prelude::*;

use crate::graph::{Graph, Mode};
use crate::routing::free_flow_time;

#[derive(Copy, Clone, PartialEq)]
struct Item(f32, u32);
impl Eq for Item {}
impl Ord for Item {
    fn cmp(&self, o: &Self) -> Ordering {
        o.0.partial_cmp(&self.0).unwrap_or(Ordering::Equal).then(self.1.cmp(&o.1))
    }
}
impl PartialOrd for Item {
    fn partial_cmp(&self, o: &Self) -> Option<Ordering> {
        Some(self.cmp(o))
    }
}

/// Shortest-path tree from `src`: settle order and the link used to reach each node.
fn spt(g: &Graph, src: u32, mode: Mode, cost: &[f32]) -> (Vec<u32>, Vec<u32>) {
    let n = g.node_ids.len();
    let mut dist = vec![f32::INFINITY; n];
    let mut parent = vec![u32::MAX; n];
    let mut order = Vec::with_capacity(n / 2);
    let mut heap = BinaryHeap::new();
    dist[src as usize] = 0.0;
    heap.push(Item(0.0, src));
    while let Some(Item(d, v)) = heap.pop() {
        if d > dist[v as usize] {
            continue;
        }
        order.push(v);
        for &lid in g.outgoing(v) {
            let l = &g.links[lid as usize];
            if !l.allows(mode) {
                continue;
            }
            let nd = d + cost[lid as usize];
            if nd < dist[l.to as usize] {
                dist[l.to as usize] = nd;
                parent[l.to as usize] = lid;
                heap.push(Item(nd, l.to));
            }
        }
    }
    (order, parent)
}

pub fn compute(g: &Graph, mode: Mode, samples: usize) -> Vec<f64> {
    let comp = &g.main_component[mode.idx()];
    // in-city nodes of the main component are both origins (sampled) and destinations (all)
    let in_city_node: Vec<bool> = {
        let mut v = vec![false; g.node_ids.len()];
        for l in &g.links {
            if l.in_city && l.allows(mode) {
                v[l.from as usize] = true;
                v[l.to as usize] = true;
            }
        }
        v.iter().zip(comp).map(|(a, b)| *a && *b).collect()
    };
    let eligible: Vec<u32> = (0..g.node_ids.len() as u32).filter(|&i| in_city_node[i as usize]).collect();
    let step = (eligible.len() / samples.max(1)).max(1);
    let sources: Vec<u32> = eligible.iter().step_by(step).copied().take(samples).collect();
    let cost: Vec<f32> = g.links.iter().map(|l| free_flow_time(l, mode)).collect();

    let total = sources
        .par_iter()
        .fold(
            || vec![0f64; g.links.len()],
            |mut acc, &s| {
                let (order, parent) = spt(g, s, mode, &cost);
                let mut delta = vec![0f64; g.node_ids.len()];
                for &v in order.iter().rev() {
                    if in_city_node[v as usize] && v != s {
                        delta[v as usize] += 1.0;
                    }
                    let p = parent[v as usize];
                    if p != u32::MAX {
                        acc[p as usize] += delta[v as usize];
                        let from = g.links[p as usize].from;
                        delta[from as usize] += delta[v as usize];
                    }
                }
                acc
            },
        )
        .reduce(
            || vec![0f64; g.links.len()],
            |mut a, b| {
                for (x, y) in a.iter_mut().zip(b) {
                    *x += y;
                }
                a
            },
        );
    // share of sampled origin-destination pairs that use the link
    let pairs = sources.len() as f64 * eligible.len() as f64;
    total.into_iter().map(|x| x / pairs).collect()
}

pub fn write(g: &Graph, path: &Path, columns: &[(&str, Vec<f64>)]) -> Result<()> {
    let mut fields = vec![
        Field::new("link_id", DataType::Int32, false),
        Field::new("edge_id", DataType::Int64, false),
        Field::new("dir", DataType::Int8, false),
    ];
    let mut arrays: Vec<Arc<dyn arrow::array::Array>> = vec![
        Arc::new(Int32Array::from_iter_values(g.links.iter().map(|l| l.link_id as i32))),
        Arc::new(Int64Array::from_iter_values(g.links.iter().map(|l| l.edge_id))),
        Arc::new(Int8Array::from_iter_values(g.links.iter().map(|l| l.dir))),
    ];
    for (name, values) in columns {
        fields.push(Field::new(*name, DataType::Float64, false));
        arrays.push(Arc::new(Float64Array::from(values.clone())));
    }
    let batch = RecordBatch::try_new(Arc::new(Schema::new(fields)), arrays)?;
    let mut w = ArrowWriter::try_new(File::create(path)?, batch.schema(), None)?;
    w.write(&batch)?;
    w.close()?;
    Ok(())
}
