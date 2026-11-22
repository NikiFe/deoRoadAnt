//! In-memory road graph loaded from the Python export (data/processed/net_*.parquet).

use std::collections::HashMap;
use std::fs::File;
use std::path::Path;

use anyhow::{anyhow, Context, Result};
use arrow::array::{Array, AsArray, RecordBatch};
use arrow::compute::cast;
use arrow::datatypes::{DataType, Float32Type, Float64Type, Int64Type};
use parquet::arrow::arrow_reader::ParquetRecordBatchReaderBuilder;

#[derive(Debug, Clone)]
pub struct Link {
    pub link_id: u32,
    pub edge_id: i64,
    pub dir: i8,
    pub from: u32,
    pub to: u32,
    pub length_m: f32,
    pub maxspeed_kmh: f32,
    pub lanes: u16,
    pub cap_per_lane_vph: f32,
    pub highway: String,
    pub in_city: bool,
    pub car_ok: bool,
    pub truck_ok: bool,
    pub truck_destination_only: bool,
    pub bike_ok: bool,
    pub walk_ok: bool,
    pub signals: u16,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Deserialize, serde::Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Mode {
    Car = 0,
    Truck = 1,
    Bike = 2,
    Walk = 3,
}

impl Mode {
    pub const ALL: [Mode; 4] = [Mode::Car, Mode::Truck, Mode::Bike, Mode::Walk];
    pub fn idx(self) -> usize {
        self as usize
    }
}

/// City centre (Horní náměstí), used to pick the main network component per mode.
const CENTRE: (f64, f64) = (17.2509, 49.5939);

impl Link {
    pub fn allows(&self, mode: Mode) -> bool {
        match mode {
            Mode::Car => self.car_ok,
            Mode::Truck => self.truck_ok,
            Mode::Bike => self.bike_ok,
            Mode::Walk => self.walk_ok,
        }
    }
}

pub struct Graph {
    pub node_ids: Vec<i64>,
    pub node_lon: Vec<f64>,
    pub node_lat: Vec<f64>,
    pub node_signals: Vec<bool>,
    #[allow(dead_code)] // kept for lookups by OSM node id
    pub node_index: HashMap<i64, u32>,
    pub links: Vec<Link>,
    /// CSR adjacency: outgoing links of node n are out_links[out_start[n]..out_start[n+1]].
    pub out_start: Vec<u32>,
    pub out_links: Vec<u32>,
    /// Incoming links, same layout.
    pub in_start: Vec<u32>,
    pub in_links: Vec<u32>,
    /// Per mode: node is in the main strongly connected component (origins/destinations snap only here).
    pub main_component: [Vec<bool>; 4],
}

fn csr(n: usize, links: &[Link], key: impl Fn(&Link) -> u32) -> (Vec<u32>, Vec<u32>) {
    let mut start = vec![0u32; n + 1];
    for l in links {
        start[key(l) as usize + 1] += 1;
    }
    for i in 0..n {
        start[i + 1] += start[i];
    }
    let mut cursor = start.clone();
    let mut out = vec![0u32; links.len()];
    for l in links {
        let k = key(l) as usize;
        out[cursor[k] as usize] = l.link_id;
        cursor[k] += 1;
    }
    (start, out)
}

impl Graph {
    pub fn load(data_dir: &Path) -> Result<Self> {
        let nodes = read_parquet(&data_dir.join("net_nodes.parquet"))?;
        let mut node_ids = Vec::new();
        let mut node_lon = Vec::new();
        let mut node_lat = Vec::new();
        let mut node_signals = Vec::new();
        for b in &nodes {
            node_ids.extend(col_i64(b, "node_id")?);
            node_lon.extend(col_f64(b, "lon")?);
            node_lat.extend(col_f64(b, "lat")?);
            node_signals.extend(col_bool(b, "traffic_signals")?);
        }
        let node_index: HashMap<i64, u32> =
            node_ids.iter().enumerate().map(|(i, id)| (*id, i as u32)).collect();

        let batches = read_parquet(&data_dir.join("net_links.parquet"))?;
        let mut links = Vec::new();
        for b in &batches {
            let link_id = col_i64(b, "link_id")?;
            let edge_id = col_i64(b, "edge_id")?;
            let dir = col_i64(b, "dir")?;
            let from = col_i64(b, "from_node")?;
            let to = col_i64(b, "to_node")?;
            let lanes = col_i64(b, "lanes")?;
            let length = col_f32(b, "length_m")?;
            let maxspeed = col_f32(b, "maxspeed_kmh")?;
            let cap = col_f32(b, "cap_per_lane_vph")?;
            let highway = col_str(b, "highway")?;
            let in_city = col_bool(b, "in_city")?;
            let car = col_bool(b, "car_ok")?;
            let truck = col_bool(b, "truck_ok")?;
            let truck_dest = col_bool(b, "truck_destination_only")?;
            let bike = col_bool(b, "bike_ok")?;
            let walk = col_bool(b, "walk_ok")?;
            let signals = col_i64(b, "signals")?;
            for i in 0..b.num_rows() {
                let f = *node_index
                    .get(&from[i])
                    .ok_or_else(|| anyhow!("unknown from_node {}", from[i]))?;
                let t = *node_index
                    .get(&to[i])
                    .ok_or_else(|| anyhow!("unknown to_node {}", to[i]))?;
                links.push(Link {
                    link_id: link_id[i] as u32,
                    edge_id: edge_id[i],
                    dir: dir[i] as i8,
                    from: f,
                    to: t,
                    length_m: length[i],
                    maxspeed_kmh: maxspeed[i],
                    lanes: lanes[i].max(1) as u16,
                    cap_per_lane_vph: cap[i],
                    highway: highway[i].clone(),
                    in_city: in_city[i],
                    car_ok: car[i],
                    truck_ok: truck[i],
                    truck_destination_only: truck_dest[i],
                    bike_ok: bike[i],
                    walk_ok: walk[i],
                    signals: signals[i].max(0) as u16,
                });
            }
        }
        links.sort_by_key(|l| l.link_id);
        for (i, l) in links.iter().enumerate() {
            if l.link_id as usize != i {
                return Err(anyhow!("link ids are not dense 0..n"));
            }
        }

        let n = node_ids.len();
        let (out_start, out_links) = csr(n, &links, |l| l.from);
        let (in_start, in_links) = csr(n, &links, |l| l.to);

        let mut g = Self {
            node_ids,
            node_lon,
            node_lat,
            node_signals,
            node_index,
            links,
            out_start,
            out_links,
            in_start,
            in_links,
            main_component: [vec![], vec![], vec![], vec![]],
        };
        for mode in Mode::ALL {
            g.main_component[mode.idx()] = g.find_main_component(mode);
        }
        Ok(g)
    }

    pub fn outgoing(&self, node: u32) -> &[u32] {
        let s = self.out_start[node as usize] as usize;
        let e = self.out_start[node as usize + 1] as usize;
        &self.out_links[s..e]
    }

    pub fn incoming(&self, node: u32) -> &[u32] {
        let s = self.in_start[node as usize] as usize;
        let e = self.in_start[node as usize + 1] as usize;
        &self.in_links[s..e]
    }

    /// Nodes reachable from `start` (forward) or that can reach it (reverse) using `mode`.
    fn reach(&self, start: u32, mode: Mode, reverse: bool) -> Vec<bool> {
        let mut seen = vec![false; self.node_ids.len()];
        let mut stack = vec![start];
        seen[start as usize] = true;
        while let Some(n) = stack.pop() {
            let adj = if reverse { self.incoming(n) } else { self.outgoing(n) };
            for &lid in adj {
                let l = &self.links[lid as usize];
                if !l.allows(mode) {
                    continue;
                }
                let next = if reverse { l.from } else { l.to };
                if !seen[next as usize] {
                    seen[next as usize] = true;
                    stack.push(next);
                }
            }
        }
        seen
    }

    /// Strongly connected component around the city centre. Nodes nearest the centre can sit on
    /// isolated stubs (e.g. paths ending at a square mapped as an area), so hubs are tried in order
    /// of distance until one yields a component covering at least half of the mode's nodes.
    fn find_main_component(&self, mode: Mode) -> Vec<bool> {
        let mut candidates: Vec<(f64, u32)> = (0..self.node_ids.len() as u32)
            .filter(|&i| self.outgoing(i).iter().any(|&l| self.links[l as usize].allows(mode)))
            .map(|i| (self.dist2(i, CENTRE.0, CENTRE.1), i))
            .collect();
        candidates.sort_by(|a, b| a.0.total_cmp(&b.0));
        let target = candidates.len() / 2;
        let mut explored = vec![false; self.node_ids.len()];
        let mut best: Vec<bool> = vec![false; self.node_ids.len()];
        let mut best_n = 0;
        for &(_, hub) in candidates.iter().take(500) {
            if explored[hub as usize] {
                continue;
            }
            let f = self.reach(hub, mode, false);
            let b = self.reach(hub, mode, true);
            let comp: Vec<bool> = f.iter().zip(&b).map(|(x, y)| *x && *y).collect();
            let size = comp.iter().filter(|x| **x).count();
            for (e, c) in explored.iter_mut().zip(&comp) {
                *e |= *c;
            }
            if size > best_n {
                best_n = size;
                best = comp;
            }
            if best_n >= target {
                break;
            }
        }
        tracing::info!(?mode, nodes = best_n, "main component");
        best
    }

    fn dist2(&self, i: u32, lon: f64, lat: f64) -> f64 {
        let k = lat.to_radians().cos();
        let dx = (self.node_lon[i as usize] - lon) * k;
        let dy = self.node_lat[i as usize] - lat;
        dx * dx + dy * dy
    }

    /// Nearest node in the main network component of `mode`.
    pub fn nearest_node(&self, lon: f64, lat: f64, mode: Mode) -> Option<u32> {
        let k = lat.to_radians().cos();
        let comp = &self.main_component[mode.idx()];
        let mut best: Option<(f64, u32)> = None;
        for i in 0..self.node_ids.len() {
            if !comp[i] {
                continue;
            }
            let dx = (self.node_lon[i] - lon) * k;
            let dy = self.node_lat[i] - lat;
            let d = dx * dx + dy * dy;
            if best.map_or(true, |(bd, _)| d < bd) {
                best = Some((d, i as u32));
            }
        }
        best.map(|(_, i)| i)
    }
}

// ----------------------------------------------------------------------------- parquet helpers

pub(crate) fn read_parquet(path: &Path) -> Result<Vec<RecordBatch>> {
    let file = File::open(path).with_context(|| format!("opening {}", path.display()))?;
    let reader = ParquetRecordBatchReaderBuilder::try_new(file)?.with_batch_size(65_536).build()?;
    Ok(reader.collect::<std::result::Result<Vec<_>, _>>()?)
}

fn column(b: &RecordBatch, name: &str, to: &DataType) -> Result<std::sync::Arc<dyn Array>> {
    let col = b.column_by_name(name).ok_or_else(|| anyhow!("missing column {name}"))?;
    Ok(cast(col, to)?)
}

pub(crate) fn col_i64(b: &RecordBatch, name: &str) -> Result<Vec<i64>> {
    let a = column(b, name, &DataType::Int64)?;
    Ok(a.as_primitive::<Int64Type>().iter().map(|v| v.unwrap_or(0)).collect())
}

pub(crate) fn col_f32(b: &RecordBatch, name: &str) -> Result<Vec<f32>> {
    let a = column(b, name, &DataType::Float32)?;
    Ok(a.as_primitive::<Float32Type>().iter().map(|v| v.unwrap_or(0.0)).collect())
}

pub(crate) fn col_f64(b: &RecordBatch, name: &str) -> Result<Vec<f64>> {
    let a = column(b, name, &DataType::Float64)?;
    Ok(a.as_primitive::<Float64Type>().iter().map(|v| v.unwrap_or(0.0)).collect())
}

pub(crate) fn col_bool(b: &RecordBatch, name: &str) -> Result<Vec<bool>> {
    let a = column(b, name, &DataType::Boolean)?;
    Ok(a.as_boolean().iter().map(|v| v.unwrap_or(false)).collect())
}

pub(crate) fn col_str(b: &RecordBatch, name: &str) -> Result<Vec<String>> {
    let a = column(b, name, &DataType::Utf8)?;
    Ok(a.as_string::<i32>().iter().map(|v| v.unwrap_or("").to_string()).collect())
}
