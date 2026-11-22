//! Traffic simulation: daily (average weekday) car and truck assignment on the road graph.
//!
//! Demand comes from `demand_points.parquet` (pipeline/features/demand.py): a 400 m grid of trip ends
//! (residents, daytime population, large halls for trucks) plus gateways where main roads cross the city
//! boundary. Trips are spread between points with a gravity model on free-flow travel time.
//!
//! Assignment is the "ants" scheme from the plan: in every iteration each origin sends its trips along the
//! shortest paths of a randomly perturbed, congestion-dependent cost (BPR curve), and link flows are averaged
//! over iterations (method of successive averages). The noise spreads trips over near-equal routes the way
//! drivers do; the averaging converges to a stochastic user equilibrium.
//!
//! Scenarios (closures, lane cuts) move only the trips whose baseline route used a changed road: each goes to
//! the same destination by the way of least resistance on the changed network, seen through a few noisy
//! views (drivers judge times differently) and with the detours' congestion fed back. All other trips stay,
//! so changes appear only where the closure sends traffic. Results are pivoted onto the traffic model
//! (volume_v1): new volume = model volume + the model trips moved. A simulated trip stands for
//! model / simulated volume trips on the changed roads it used (the lowest ratio on its route, cars and
//! trucks apart), so no closed road loses more than the model has on it.

use std::collections::{HashMap, HashSet};
use std::path::Path;
use std::time::Instant;

use anyhow::Result;
use rayon::prelude::*;
use serde::Serialize;

use crate::graph::{col_f64, col_i64, col_str, read_parquet, Graph, Mode};
use crate::routing::free_flow_time;

const BPR_ALPHA: f32 = 0.15;
const BPR_BETA: i32 = 4;
/// Daily capacity = hourly capacity × this (peak hour carries about a tenth of the day).
const DAY_FACTOR: f32 = 10.0;
const TRUCK_PCU: f32 = 2.5;
const NOISE: f32 = 0.15;
/// Gravity deterrence per minute: trips inside the city, and trips entering from outside.
const BETA_INT: f32 = 0.10;
const BETA_EXT: f32 = 0.04;
/// Internal truck trips (deliveries) as a share of internal car trips.
const TRUCK_INT_SHARE: f32 = 0.03;
/// Mode shift when car trips get slower (incremental logit): car share of trips (city mobility survey 2026)
/// and sensitivity per minute of extra travel time.
const CAR_SHARE: f32 = 0.27;
const SHIFT_PER_MIN: f32 = 0.05;
/// A scenario reroutes only the trips whose route used a changed road, to the same destination. Each of
/// these noisy views of the network stands for drivers who judge travel times a little differently, so
/// the trips spread over near-equal detours instead of all taking the single fastest one.
const DRAWS: u32 = 4;
/// Rounds in which the congestion the detours build up feeds back into the choice of detour.
const PASSES: usize = 2;

/// A trip group whose route used a changed road: destination point, access node, trips, old minutes.
#[derive(Clone, Copy)]
struct Aff {
    d: u32,
    dn: u32,
    v: f32,
    t0: f32,
    /// Model trips per simulated trip: the lowest model / simulated volume among the changed roads on
    /// its baseline route (at most 1 for a trip to or from the closed street itself).
    s: f32,
}

#[derive(Clone)]
struct Point {
    gateway: bool,
    name: String,
    res: f32,
    day: f32,
    truck: f32,
    vol: f32,
    heavy: f32,
    through: f32,
    /// Where the point's trips enter the network: up to four access nodes with their share of the trips.
    car_acc: Vec<(u32, f32)>,
    trk_acc: Vec<(u32, f32)>,
}

/// Street classes a 400 m cell's homes and workplaces are reached from. A service road (a car park, a
/// driveway) or a footway would funnel a whole neighbourhood through one point; motorways have no doors.
fn is_access(highway: &str) -> bool {
    matches!(highway, "residential" | "unclassified" | "tertiary" | "secondary" | "primary" | "living_street")
}

/// Access nodes of a cell: the nearest suitable node to each quadrant of the 400 m square (100 m off the
/// centre), each within 250 m of its quadrant, equal shares. A gateway keeps its one node on the main road.
fn access_nodes(g: &Graph, cand: &[u32], lon: f64, lat: f64) -> Vec<(u32, f32)> {
    let k = lat.to_radians().cos();
    let (mx, my) = (1.0 / (111_320.0 * k), 1.0 / 111_320.0); // degrees per metre
    let mut out: Vec<u32> = Vec::new();
    for (dx, dy) in [(-100.0, -100.0), (100.0, -100.0), (-100.0, 100.0), (100.0, 100.0)] {
        let (tx, ty) = (lon + dx * mx, lat + dy * my);
        let best = cand.iter().map(|&n| {
            let ex = (g.node_lon[n as usize] - tx) * k * 111_320.0;
            let ey = (g.node_lat[n as usize] - ty) * 111_320.0;
            (ex * ex + ey * ey, n)
        }).min_by(|a, b| a.0.partial_cmp(&b.0).unwrap());
        if let Some((d2, n)) = best {
            if d2 <= 250.0 * 250.0 && !out.contains(&n) {
                out.push(n);
            }
        }
    }
    let w = 1.0 / out.len().max(1) as f32;
    out.into_iter().map(|n| (n, w)).collect()
}

/// Link flows by class (vehicles per weekday).
#[derive(Clone, Default)]
pub struct Flows {
    pub car_int: Vec<f32>,
    pub car_ext: Vec<f32>,
    pub truck: Vec<f32>,
}

impl Flows {
    fn zeros(n: usize) -> Self {
        Self { car_int: vec![0.0; n], car_ext: vec![0.0; n], truck: vec![0.0; n] }
    }
    fn pcu(&self, l: usize) -> f32 {
        self.car_int[l] + self.car_ext[l] + TRUCK_PCU * self.truck[l]
    }
    fn blend(&mut self, y: &Flows, step: f32) {
        for (x, y) in [(&mut self.car_int, &y.car_int), (&mut self.car_ext, &y.car_ext), (&mut self.truck, &y.truck)] {
            x.par_iter_mut().zip(y.par_iter()).for_each(|(a, b)| *a += step * (*b - *a));
        }
    }
    fn add(mut self, o: Flows) -> Flows {
        for (x, y) in [(&mut self.car_int, &o.car_int), (&mut self.car_ext, &o.car_ext), (&mut self.truck, &o.truck)] {
            x.iter_mut().zip(y.iter()).for_each(|(a, b)| *a += *b);
        }
        self
    }
}

#[derive(Default, Clone)]
pub struct Scenario {
    pub closed: HashSet<i64>,
    pub narrowed: HashSet<i64>,
    /// Report every changed segment (validation), not only noticeable changes.
    pub detail: bool,
    /// Links where a stretch cut to one alternating lane begins: the wait for the green is paid there once,
    /// not on every short piece of the stretch (set in `run`).
    pub alt_entry: HashSet<u32>,
}

pub struct Baseline {
    /// Equilibrium flows; scenarios start from here.
    pub flows: Flows,
    pub skim: Vec<f32>, // car minutes between points (P×P), no noise
    pub k_int: f32,
    pub fit: serde_json::Value,
    /// Kept for the cache layout; scenarios no longer need a reference run.
    reference: Run,
}

struct Run {
    flows: Flows,
    times: Vec<f32>,
    unserved: f32,
    shifted: f32,
}

pub struct Engine {
    points: Vec<Point>,
    t0_car: Vec<f32>,
    t0_truck: Vec<f32>,
    cap: Vec<f32>,
    /// Unit internal car OD (sums to 1), scaled by k_int.
    od_int: Vec<f32>,
    od_ext: Vec<f32>,
    od_truck_ext: Vec<f32>,
    /// Unit internal truck OD (sums to 1), scaled by k_int × TRUCK_INT_SHARE.
    od_truck_int: Vec<f32>,
    /// Traffic model per OSM edge: vehicles per weekday and truck share; labels from counts for calibration.
    pub model: HashMap<i64, (f32, f32)>,
    labels: Vec<(i64, f32, f32)>,
    /// Links of each OSM edge.
    pub edge_links: HashMap<i64, Vec<u32>>,
    /// Street name of each OSM edge (empty when unnamed).
    edge_name: HashMap<i64, String>,
    /// Outgoing links per node that cars (0) and trucks (1) may use, CSR layout.
    adj: [(Vec<u32>, Vec<u32>); 2],
    /// Baseline cache file and the key that must match to reuse it.
    cache: std::path::PathBuf,
    cache_key: String,
}

const CACHE_VERSION: &str = "sim-v5";

fn put_f32s(w: &mut Vec<u8>, v: &[f32]) {
    w.extend((v.len() as u64).to_le_bytes());
    for x in v {
        w.extend(x.to_le_bytes());
    }
}

fn get_f32s(b: &[u8], pos: &mut usize) -> Option<Vec<f32>> {
    let n = u64::from_le_bytes(b.get(*pos..*pos + 8)?.try_into().ok()?) as usize;
    *pos += 8;
    let bytes = b.get(*pos..*pos + 4 * n)?;
    *pos += 4 * n;
    Some(bytes.chunks_exact(4).map(|c| f32::from_le_bytes(c.try_into().unwrap())).collect())
}

fn mode_adjacency(g: &Graph, ok: impl Fn(&crate::graph::Link) -> bool) -> (Vec<u32>, Vec<u32>) {
    let n = g.node_ids.len();
    let mut start = vec![0u32; n + 1];
    let mut out = Vec::new();
    for node in 0..n {
        for &l in g.outgoing(node as u32) {
            if ok(&g.links[l as usize]) {
                out.push(l);
            }
        }
        start[node + 1] = out.len() as u32;
    }
    (start, out)
}

struct Tree {
    dist: Vec<f32>,
    pred: Vec<u32>,
    order: Vec<u32>,
    heap: std::collections::BinaryHeap<(std::cmp::Reverse<OrdF32>, u32)>,
    load: Vec<f32>,
}

#[derive(Copy, Clone, PartialEq, PartialOrd)]
struct OrdF32(f32);
impl Eq for OrdF32 {}
impl Ord for OrdF32 {
    fn cmp(&self, o: &Self) -> std::cmp::Ordering {
        self.0.partial_cmp(&o.0).unwrap_or(std::cmp::Ordering::Equal)
    }
}

impl Tree {
    fn new(n: usize) -> Self {
        Self {
            dist: vec![f32::INFINITY; n],
            pred: vec![u32::MAX; n],
            order: Vec::with_capacity(n),
            heap: Default::default(),
            load: vec![0.0; n],
        }
    }

    /// Shortest-path tree from `src` over the mode's links with finite cost.
    fn build(&mut self, g: &Graph, adj: &(Vec<u32>, Vec<u32>), src: u32, cost: &[f32]) {
        for &n in &self.order {
            self.dist[n as usize] = f32::INFINITY;
            self.pred[n as usize] = u32::MAX;
        }
        self.order.clear();
        self.heap.clear();
        self.dist[src as usize] = 0.0;
        self.heap.push((std::cmp::Reverse(OrdF32(0.0)), src));
        while let Some((std::cmp::Reverse(OrdF32(d)), n)) = self.heap.pop() {
            if d > self.dist[n as usize] {
                continue;
            }
            self.order.push(n);
            let (a, b) = (adj.0[n as usize] as usize, adj.0[n as usize + 1] as usize);
            for &l in &adj.1[a..b] {
                let c = cost[l as usize];
                if !c.is_finite() {
                    continue;
                }
                let to = g.links[l as usize].to as usize;
                let nd = d + c;
                if nd < self.dist[to] {
                    self.dist[to] = nd;
                    self.pred[to] = l;
                    self.heap.push((std::cmp::Reverse(OrdF32(nd)), to as u32));
                }
            }
        }
        // `order` can hold a node twice if it was settled late; harmless for loading (load is zeroed)
    }

    /// Shortest-path tree from all of a point's access nodes at once: each destination is reached from the
    /// side of the place that suits it.
    fn build_multi(&mut self, g: &Graph, adj: &(Vec<u32>, Vec<u32>), srcs: &[(u32, f32)], cost: &[f32]) {
        self.build(g, adj, srcs[0].0, cost);
        if srcs.len() == 1 {
            return;
        }
        for &n in &self.order {
            self.dist[n as usize] = f32::INFINITY;
            self.pred[n as usize] = u32::MAX;
        }
        self.order.clear();
        self.heap.clear();
        for &(s, _) in srcs {
            self.dist[s as usize] = 0.0;
            self.heap.push((std::cmp::Reverse(OrdF32(0.0)), s));
        }
        while let Some((std::cmp::Reverse(OrdF32(d)), n)) = self.heap.pop() {
            if d > self.dist[n as usize] {
                continue;
            }
            self.order.push(n);
            let (a, b) = (adj.0[n as usize] as usize, adj.0[n as usize + 1] as usize);
            for &l in &adj.1[a..b] {
                let c = cost[l as usize];
                if !c.is_finite() {
                    continue;
                }
                let to = g.links[l as usize].to as usize;
                let nd = d + c;
                if nd < self.dist[to] {
                    self.dist[to] = nd;
                    self.pred[to] = l;
                    self.heap.push((std::cmp::Reverse(OrdF32(nd)), to as u32));
                }
            }
        }
    }

    /// For every reached node: does its path from the source use one of the changed links, and the
    /// lowest `scale` among those links (infinite when it uses none).
    fn uses(&self, g: &Graph, changed: &[bool], scale: &[f32], flag: &mut [bool], smin: &mut [f32]) {
        for &n in &self.order {
            let l = self.pred[n as usize];
            if l == u32::MAX {
                flag[n as usize] = false;
                smin[n as usize] = f32::INFINITY;
                continue;
            }
            let from = g.links[l as usize].from as usize;
            let own = if changed[l as usize] { scale[l as usize] } else { f32::INFINITY };
            smin[n as usize] = smin[from].min(own);
            flag[n as usize] = changed[l as usize] || flag[from];
        }
    }

    /// Push the loads placed on destination nodes back along the tree onto links. Returns unserved trips.
    fn unload(&mut self, g: &Graph, y: &mut [f32]) -> f32 {
        for &n in self.order.iter().rev() {
            let ld = self.load[n as usize];
            if ld == 0.0 {
                continue;
            }
            self.load[n as usize] = 0.0;
            let l = self.pred[n as usize];
            if l == u32::MAX {
                continue;
            }
            y[l as usize] += ld;
            let from = g.links[l as usize].from as usize;
            self.load[from] += ld;
        }
        0.0
    }
}

/// Link loads summed per worker thread: simulated cars, simulated trucks, model cars, model trucks.
/// Summing in place keeps memory at a few arrays per thread instead of several per origin.
struct Loads([Vec<f32>; 4]);

impl Loads {
    fn new(n: usize) -> Self {
        Loads([vec![0.0; n], vec![0.0; n], vec![0.0; n], vec![0.0; n]])
    }

    fn add(mut self, other: Loads) -> Self {
        for (a, b) in self.0.iter_mut().zip(other.0) {
            a.iter_mut().zip(b).for_each(|(x, y)| *x += y);
        }
        self
    }
}

fn noise(l: usize, k: u32) -> f32 {
    let mut x = (l as u64).wrapping_mul(0x9E37_79B9_7F4A_7C15) ^ (k as u64 + 1).wrapping_mul(0xBF58_476D_1CE4_E5B9);
    x ^= x >> 31;
    x = x.wrapping_mul(0x94D0_49BB_1331_11EB);
    x ^= x >> 29;
    let u = (x >> 11) as f32 / (1u64 << 53) as f32;
    1.0 + NOISE * 1.732 * (2.0 * u - 1.0)
}

impl Engine {
    pub fn load(g: &Graph, data_dir: &Path) -> Result<Self> {
        // nodes on a street a cell can be reached from, per mode, in the mode's main component
        let cand = |mode: Mode| -> Vec<u32> {
            (0..g.node_ids.len() as u32)
                .filter(|&n| g.main_component[mode.idx()][n as usize])
                .filter(|&n| {
                    let outs = &g.out_links[g.out_start[n as usize] as usize..g.out_start[n as usize + 1] as usize];
                    let ins = &g.in_links[g.in_start[n as usize] as usize..g.in_start[n as usize + 1] as usize];
                    let ok = |l: &u32| {
                        let l = &g.links[*l as usize];
                        l.allows(mode) && (is_access(&l.highway) || (mode == Mode::Truck && l.highway == "service"))
                    };
                    outs.iter().any(ok) && ins.iter().any(ok)
                })
                .collect()
        };
        let (cand_car, cand_truck) = (cand(Mode::Car), cand(Mode::Truck));
        let mut points = Vec::new();
        for b in read_parquet(&data_dir.join("demand_points.parquet"))? {
            let kind = col_str(&b, "kind")?;
            let name = col_str(&b, "name")?;
            let lon = col_f64(&b, "lon")?;
            let lat = col_f64(&b, "lat")?;
            let f = |c: &str| -> Result<Vec<f64>> { col_f64(&b, c) };
            let (res, day, truck, vol, heavy, through) = (f("res")?, f("day")?, f("truck")?, f("vol")?, f("heavy")?, f("through")?);
            for i in 0..b.num_rows() {
                let (Some(cn), Some(tn)) = (g.nearest_node(lon[i], lat[i], Mode::Car), g.nearest_node(lon[i], lat[i], Mode::Truck))
                else {
                    continue;
                };
                let gateway = kind[i] == "gateway";
                let car_acc = if gateway { vec![(cn, 1.0)] } else { access_nodes(g, &cand_car, lon[i], lat[i]) };
                let trk_acc = if gateway { vec![(tn, 1.0)] } else { access_nodes(g, &cand_truck, lon[i], lat[i]) };
                let car_acc = if car_acc.is_empty() { vec![(cn, 1.0)] } else { car_acc };
                let trk_acc = if trk_acc.is_empty() { vec![(tn, 1.0)] } else { trk_acc };
                points.push(Point {
                    gateway,
                    name: name[i].clone(),
                    res: res[i] as f32,
                    day: day[i] as f32,
                    truck: truck[i] as f32,
                    vol: vol[i] as f32,
                    heavy: heavy[i] as f32,
                    through: through[i] as f32,
                    car_acc,
                    trk_acc,
                });
            }
        }
        let n = g.links.len();
        let t0_car: Vec<f32> = g.links.iter().map(|l| if l.car_ok { free_flow_time(l, Mode::Car) } else { f32::INFINITY }).collect();
        let t0_truck: Vec<f32> =
            g.links.iter().map(|l| if l.truck_ok { free_flow_time(l, Mode::Truck) } else { f32::INFINITY }).collect();
        let cap: Vec<f32> = g.links.iter().map(|l| l.cap_per_lane_vph.max(250.0) * l.lanes as f32 * DAY_FACTOR).collect();
        let mut edge_links: HashMap<i64, Vec<u32>> = HashMap::new();
        for l in &g.links {
            edge_links.entry(l.edge_id).or_default().push(l.link_id);
        }

        let mut edge_name = HashMap::new();
        for b in read_parquet(&data_dir.join("graph_edges.parquet"))? {
            let (id, nm) = (col_i64(&b, "edge_id")?, col_str(&b, "name")?);
            for i in 0..b.num_rows() {
                edge_name.insert(id[i], nm[i].clone());
            }
        }
        let mut model = HashMap::new();
        let mut labels = Vec::new();
        for b in read_parquet(&data_dir.join("volume_v1.parquet"))? {
            let id = col_i64(&b, "edge_id")?;
            let a = col_f64(&b, "aadt_est")?;
            let h = col_f64(&b, "heavy_share_est")?;
            let ld = col_f64(&b, "label_daily")?;
            let lw = col_f64(&b, "label_weight")?;
            for i in 0..b.num_rows() {
                model.insert(id[i], (a[i] as f32, h[i] as f32));
                if ld[i] > 0.0 && lw[i] > 0.0 {
                    labels.push((id[i], ld[i] as f32, lw[i] as f32));
                }
            }
        }
        let mut e = Self {
            points,
            t0_car,
            t0_truck,
            cap,
            od_int: vec![],
            od_ext: vec![],
            od_truck_ext: vec![],
            od_truck_int: vec![],
            model,
            labels,
            edge_links,
            edge_name,
            adj: [mode_adjacency(g, |l| l.car_ok), mode_adjacency(g, |l| l.truck_ok)],
            cache: data_dir.join("sim_baseline.bin"),
            cache_key: String::new(),
        };
        let mtime = |f: &str| {
            std::fs::metadata(data_dir.join(f)).and_then(|m| m.modified()).ok()
                .and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok()).map_or(0, |d| d.as_secs())
        };
        e.cache_key = format!(
            "{CACHE_VERSION}|{}|{}|{}|{}|{}|{}",
            crate::routing::local_factor(),
            g.links.len(), e.points.len(), mtime("demand_points.parquet"), mtime("volume_v1.parquet"), mtime("net_links.parquet")
        );
        let _ = n;
        e.build_od(g);
        Ok(e)
    }

    fn p(&self) -> usize {
        self.points.len()
    }

    /// Travel time matrix (minutes) between points for a mode and link costs.
    fn access(&self, i: usize, truck: bool) -> &[(u32, f32)] {
        if truck { &self.points[i].trk_acc } else { &self.points[i].car_acc }
    }

    /// Travel time matrix (minutes) between points: the mean over their access nodes, by share.
    fn skim(&self, g: &Graph, cost: &[f32], truck: bool) -> Vec<f32> {
        let p = self.p();
        let rows: Vec<Vec<f32>> = (0..p)
            .into_par_iter()
            .map_init(
                || Tree::new(g.node_ids.len()),
                |t, o| {
                    let mut sum = vec![0.0f32; p];
                    let mut wsum = vec![0.0f32; p];
                    for &(on, ow) in self.access(o, truck) {
                        t.build(g, &self.adj[truck as usize], on, cost);
                        for d in 0..p {
                            for &(dn, dw) in self.access(d, truck) {
                                let x = t.dist[dn as usize];
                                if x.is_finite() {
                                    sum[d] += ow * dw * x;
                                    wsum[d] += ow * dw;
                                }
                            }
                        }
                    }
                    (0..p).map(|d| if wsum[d] > 0.0 { sum[d] / wsum[d] / 60.0 } else { f32::INFINITY }).collect()
                },
            )
            .collect();
        rows.concat()
    }

    fn build_od(&mut self, g: &Graph) {
        let p = self.p();
        let car = self.skim(g, &self.t0_car, false);
        let trk = self.skim(g, &self.t0_truck, true);
        let cells: Vec<usize> = (0..p).filter(|&i| !self.points[i].gateway).collect();
        let gws: Vec<usize> = (0..p).filter(|&i| self.points[i].gateway).collect();
        let sres: f32 = cells.iter().map(|&i| self.points[i].res).sum();
        let sday: f32 = cells.iter().map(|&i| self.points[i].day).sum();
        let w: Vec<f32> =
            (0..p).map(|i| if self.points[i].gateway { 0.0 } else { 0.5 * self.points[i].res / sres + 0.5 * self.points[i].day / sday }).collect();
        let wt: Vec<f32> = (0..p).map(|i| if self.points[i].gateway { 0.0 } else { self.points[i].truck + 30.0 * self.points[i].day }).collect();

        // internal car trips: singly constrained gravity from every cell, unit total
        let mut od_int = vec![0.0f32; p * p];
        for &i in &cells {
            let f: Vec<(usize, f32)> = cells
                .iter()
                .filter(|&&j| j != i && car[i * p + j].is_finite())
                .map(|&j| (j, w[j] * (-BETA_INT * car[i * p + j]).exp()))
                .collect();
            let s: f32 = f.iter().map(|x| x.1).sum();
            if s > 0.0 {
                for (j, v) in f {
                    od_int[i * p + j] = w[i] * v / s;
                }
            }
        }
        // internal truck trips
        let mut od_truck_int = vec![0.0f32; p * p];
        let swt: f32 = cells.iter().map(|&i| wt[i]).sum();
        for &i in &cells {
            let f: Vec<(usize, f32)> = cells
                .iter()
                .filter(|&&j| j != i && trk[i * p + j].is_finite())
                .map(|&j| (j, wt[j] * (-BETA_INT * trk[i * p + j]).exp()))
                .collect();
            let s: f32 = f.iter().map(|x| x.1).sum();
            if s > 0.0 {
                for (j, v) in f {
                    od_truck_int[i * p + j] = wt[i] / swt * v / s;
                }
            }
        }

        // gateways: local trips in and out, through trips between gateways
        let mut od_ext = vec![0.0f32; p * p];
        let mut od_truck_ext = vec![0.0f32; p * p];
        let local = |m: &mut Vec<f32>, skim: &[f32], weights: &[f32], g_: usize, amount: f32| {
            let f: Vec<(usize, f32)> = cells
                .iter()
                .filter(|&&j| skim[g_ * p + j].is_finite())
                .map(|&j| (j, weights[j] * (-BETA_EXT * skim[g_ * p + j]).exp()))
                .collect();
            let s: f32 = f.iter().map(|x| x.1).sum();
            if s > 0.0 {
                for (j, v) in f {
                    m[g_ * p + j] += amount * v / s; // in
                    m[j * p + g_] += amount * v / s; // out
                }
            }
        };
        let through = |m: &mut Vec<f32>, skim: &[f32], target: &[f32]| {
            // symmetric Furness between gateways at least 4 minutes apart
            let mut seed = vec![0.0f32; p * p];
            for &a in &gws {
                for &b in &gws {
                    if a != b && skim[a * p + b].is_finite() && skim[a * p + b] > 4.0 {
                        seed[a * p + b] = target[a] * target[b];
                    }
                }
            }
            for _ in 0..30 {
                for &a in &gws {
                    let s: f32 = gws.iter().map(|&b| seed[a * p + b]).sum();
                    if s > 0.0 {
                        let f = target[a] / s;
                        gws.iter().for_each(|&b| seed[a * p + b] *= f);
                    }
                }
                for &b in &gws {
                    let s: f32 = gws.iter().map(|&a| seed[a * p + b]).sum();
                    if s > 0.0 {
                        let f = target[b] / s;
                        gws.iter().for_each(|&a| seed[a * p + b] *= f);
                    }
                }
            }
            for i in 0..p * p {
                m[i] += seed[i];
            }
        };
        let mut t_car = vec![0.0f32; p];
        let mut t_trk = vec![0.0f32; p];
        for &gi in &gws {
            let q = &self.points[gi];
            let cars = q.vol * (1.0 - q.heavy);
            let trucks = q.vol * q.heavy;
            let st = (q.through + 0.2).min(0.9);
            local(&mut od_ext, &car, &w, gi, cars * (1.0 - q.through) / 2.0);
            local(&mut od_truck_ext, &trk, &wt, gi, trucks * (1.0 - st) / 2.0);
            t_car[gi] = cars * q.through / 2.0;
            t_trk[gi] = trucks * st / 2.0;
        }
        through(&mut od_ext, &car, &t_car);
        through(&mut od_truck_ext, &trk, &t_trk);

        self.od_int = od_int;
        self.od_truck_int = od_truck_int;
        self.od_ext = od_ext;
        self.od_truck_ext = od_truck_ext;
    }

    fn costs(&self, g: &Graph, x: &Flows, sc: &Scenario, k: Option<u32>) -> (Vec<f32>, Vec<f32>) {
        let n = g.links.len();
        let mut car = vec![0.0f32; n];
        let mut trk = vec![0.0f32; n];
        car.par_iter_mut().zip(trk.par_iter_mut()).enumerate().for_each(|(l, (c, t))| {
            let link = &g.links[l];
            if sc.closed.contains(&link.edge_id) {
                *c = f32::INFINITY;
                *t = f32::INFINITY;
                return;
            }
            let mut cap = self.cap[l];
            let mut extra = 0.0;
            if sc.narrowed.contains(&link.edge_id) {
                if link.lanes > 1 {
                    cap *= (link.lanes - 1) as f32 / link.lanes as f32;
                } else {
                    cap *= 0.5; // one lane for both directions, alternating
                    if sc.alt_entry.contains(&(l as u32)) {
                        extra = 30.0;
                    }
                }
            }
            let r = x.pcu(l) / cap;
            let f = 1.0 + BPR_ALPHA * r.powi(BPR_BETA);
            let z = k.map_or(1.0, |k| noise(l, k));
            *c = (self.t0_car[l] * f + extra) * z;
            *t = (self.t0_truck[l] * f + extra) * z;
        });
        (car, trk)
    }

    /// One all-or-nothing loading of every class on the given costs. A point's trips leave from each of its
    /// access nodes and arrive at each of the destination's, by their shares.
    fn load_all(&self, g: &Graph, car: &[f32], trk: &[f32], k_int: f32, car_factor: Option<&[f32]>) -> (Flows, f32) {
        let p = self.p();
        let n = g.links.len();
        let (flows, unserved) = (0..p)
            .into_par_iter()
            .fold(
                || (Flows::zeros(n), 0.0f32, Tree::new(g.node_ids.len())),
                |(mut y, mut un, mut t), o| {
                    // cars: internal and external classes share one tree per access node
                    for &(on, ow) in &self.points[o].car_acc {
                        t.build(g, &self.adj[0], on, car);
                        for (cls, od, scale) in [(0, &self.od_int, k_int), (1, &self.od_ext, 1.0)] {
                            let mut any = false;
                            for d in 0..p {
                                let mut v = od[o * p + d] * scale * ow;
                                if v <= 0.0 {
                                    continue;
                                }
                                if let Some(f) = car_factor {
                                    v *= f[o * p + d];
                                }
                                for &(dn, dw) in &self.points[d].car_acc {
                                    if t.dist[dn as usize].is_finite() {
                                        t.load[dn as usize] += v * dw;
                                        any = true;
                                    } else {
                                        un += v * dw;
                                    }
                                }
                            }
                            if any {
                                let target = if cls == 0 { &mut y.car_int } else { &mut y.car_ext };
                                t.unload(g, target);
                            }
                        }
                    }
                    // trucks
                    for &(on, ow) in &self.points[o].trk_acc {
                        t.build(g, &self.adj[1], on, trk);
                        let mut any = false;
                        for d in 0..p {
                            let v = (self.od_truck_ext[o * p + d] + self.od_truck_int[o * p + d] * k_int * TRUCK_INT_SHARE) * ow;
                            if v <= 0.0 {
                                continue;
                            }
                            for &(dn, dw) in &self.points[d].trk_acc {
                                if t.dist[dn as usize].is_finite() {
                                    t.load[dn as usize] += v * dw;
                                    any = true;
                                } else {
                                    un += v * dw;
                                }
                            }
                        }
                        if any {
                            t.unload(g, &mut y.truck);
                        }
                    }
                    (y, un, t)
                },
            )
            .map(|(y, un, _)| (y, un))
            .reduce(|| (Flows::zeros(n), 0.0), |a, b| (a.0.add(b.0), a.1 + b.1));
        (flows, unserved)
    }

    fn equilibrate(
        &self,
        g: &Graph,
        mut x: Flows,
        sc: &Scenario,
        k_int: f32,
        iters: u32,
        first_k: u32,
        car_factor: Option<&[f32]>,
    ) -> (Flows, f32) {
        let mut unserved = 0.0;
        for i in 0..iters {
            let k = first_k + i;
            let (car, trk) = self.costs(g, &x, sc, Some(k));
            let (y, un) = self.load_all(g, &car, &trk, k_int, car_factor);
            unserved = un;
            if k == 0 {
                x = y;
            } else {
                x.blend(&y, 1.0 / (k as f32 + 1.0));
            }
        }
        (x, unserved)
    }

    fn edge_volume(&self, x: &Flows, id: i64) -> (f32, f32) {
        let mut cars = 0.0;
        let mut trucks = 0.0;
        if let Some(ls) = self.edge_links.get(&id) {
            for &l in ls {
                cars += x.car_int[l as usize] + x.car_ext[l as usize];
                trucks += x.truck[l as usize];
            }
        }
        (cars + trucks, trucks)
    }

    /// Baseline from the disk cache when the inputs have not changed, else computed and cached.
    pub fn baseline(&self, g: &Graph) -> Baseline {
        if let Some(b) = self.read_cache() {
            tracing::info!("baseline loaded from cache");
            return b;
        }
        let b = self.compute_baseline(g);
        if let Err(e) = self.write_cache(&b) {
            tracing::warn!(%e, "could not write the baseline cache");
        }
        b
    }

    fn write_cache(&self, b: &Baseline) -> std::io::Result<()> {
        let mut w = Vec::new();
        let key = self.cache_key.as_bytes();
        w.extend((key.len() as u64).to_le_bytes());
        w.extend(key);
        let fit = b.fit.to_string();
        w.extend((fit.len() as u64).to_le_bytes());
        w.extend(fit.as_bytes());
        put_f32s(&mut w, &[b.k_int, b.reference.unserved, b.reference.shifted]);
        for v in [&b.flows.car_int, &b.flows.car_ext, &b.flows.truck, &b.skim, &b.reference.flows.car_int,
                  &b.reference.flows.car_ext, &b.reference.flows.truck, &b.reference.times] {
            put_f32s(&mut w, v);
        }
        std::fs::write(&self.cache, w)
    }

    fn read_cache(&self) -> Option<Baseline> {
        let b = std::fs::read(&self.cache).ok()?;
        let mut pos = 0usize;
        let take = |pos: &mut usize| -> Option<String> {
            let n = u64::from_le_bytes(b.get(*pos..*pos + 8)?.try_into().ok()?) as usize;
            *pos += 8;
            let s = String::from_utf8(b.get(*pos..*pos + n)?.to_vec()).ok()?;
            *pos += n;
            Some(s)
        };
        if take(&mut pos)? != self.cache_key {
            return None;
        }
        let fit: serde_json::Value = serde_json::from_str(&take(&mut pos)?).ok()?;
        let head = get_f32s(&b, &mut pos)?;
        let mut v: Vec<Vec<f32>> = Vec::new();
        for _ in 0..8 {
            v.push(get_f32s(&b, &mut pos)?);
        }
        let mut it = v.into_iter();
        let flows = Flows { car_int: it.next()?, car_ext: it.next()?, truck: it.next()? };
        let skim = it.next()?;
        let rflows = Flows { car_int: it.next()?, car_ext: it.next()?, truck: it.next()? };
        let times = it.next()?;
        Some(Baseline {
            flows,
            skim,
            k_int: head[0],
            fit,
            reference: Run { flows: rflows, times, unserved: head[1], shifted: head[2] },
        })
    }

    /// Baseline: assign, fit the internal trip total to the counts, assign again.
    fn compute_baseline(&self, g: &Graph) -> Baseline {
        let t = Instant::now();
        let sc = Scenario::default();
        let k0 = 60_000.0;
        let (x0, _) = self.equilibrate(g, Flows::zeros(g.links.len()), &sc, k0, 10, 0, None);
        // least squares for the internal scale: count ≈ k/k0 × internal + external
        let (mut num, mut den) = (0.0f64, 0.0f64);
        for &(id, lab, w) in &self.labels {
            let Some(ls) = self.edge_links.get(&id) else { continue };
            let a: f32 = ls.iter().map(|&l| x0.car_int[l as usize]).sum::<f32>() / k0;
            let b: f32 = ls.iter().map(|&l| x0.car_ext[l as usize] + x0.truck[l as usize]).sum();
            num += (w * a * (lab - b)) as f64;
            den += (w * a * a) as f64;
        }
        let k_int = if den > 0.0 { (num / den).clamp(20_000.0, 400_000.0) as f32 } else { k0 };
        tracing::info!(k_int, s = t.elapsed().as_secs_f32(), "baseline scale fitted");
        let mut x1 = x0;
        let f = k_int / k0;
        x1.car_int.iter_mut().for_each(|v| *v *= f);
        let (x, _) = self.equilibrate(g, x1, &sc, k_int, 16, 4, None);
        let (car, _) = self.costs(g, &x, &sc, None);
        let skim = self.skim(g, &car, false);

        // fit against counts
        let mut errs = Vec::new();
        let mut geh5 = 0usize;
        let (mut sl, mut ss, mut sll, mut sss, mut sls, mut nn) = (0f64, 0f64, 0f64, 0f64, 0f64, 0f64);
        for &(id, lab, _) in &self.labels {
            let (v, _) = self.edge_volume(&x, id);
            if !self.edge_links.contains_key(&id) {
                continue;
            }
            errs.push(((v - lab) / lab).abs());
            let (vh, lh) = (v / DAY_FACTOR, lab / DAY_FACTOR);
            if ((2.0 * (vh - lh).powi(2)) / (vh + lh).max(1.0)).sqrt() < 5.0 {
                geh5 += 1;
            }
            let (a, b) = ((lab as f64 + 1.0).ln(), (v as f64 + 1.0).ln());
            sl += a;
            ss += b;
            sll += a * a;
            sss += b * b;
            sls += a * b;
            nn += 1.0;
        }
        errs.sort_by(|a, b| a.partial_cmp(b).unwrap());
        let r = (nn * sls - sl * ss) / ((nn * sll - sl * sl).sqrt() * (nn * sss - ss * ss).sqrt());
        let fit = serde_json::json!({
            "counted_edges": errs.len(),
            "median_abs_pct_err": errs.get(errs.len() / 2).copied().unwrap_or(f32::NAN),
            "share_geh_below_5_peak_hour": geh5 as f32 / errs.len().max(1) as f32,
            "r2_log": r * r,
            "k_int_trips_per_day": k_int,
            "seconds": t.elapsed().as_secs_f32(),
        });
        tracing::info!(%fit, "baseline ready");
        Baseline { flows: x, skim, k_int, fit, reference: Run { flows: Flows::default(), times: vec![], unserved: 0.0, shifted: 0.0 } }
    }

    /// The trips (cars, then trucks) whose route under baseline costs uses a changed link, per draw and origin,
    /// with the links they used added to `before` (simulated trips) and to `before_s` / `before_ts` (model
    /// trips: all classes / trucks).
    #[allow(clippy::too_many_arguments)]
    fn affected(&self, g: &Graph, base: &Baseline, changed: &[bool], scale: &[Vec<f32>; 2], cut: &HashSet<u32>, k: u32,
                before: &mut [f32], before_t: &mut [f32], before_s: &mut [f32], before_ts: &mut [f32]) -> Vec<(Vec<Aff>, Vec<Aff>)> {
        let p = self.p();
        let n = g.links.len();
        let (c0, tc0) = self.costs(g, &base.flows, &Scenario::default(), Some(k));
        let at_cut = |i: usize, truck: bool| self.access(i, truck).iter().any(|x| cut.contains(&x.0));
        let nn = g.node_ids.len();
        let (mut found, loads) = (0..p)
            .into_par_iter()
            .fold(
                || (Tree::new(nn), vec![false; nn], vec![f32::INFINITY; nn], Vec::new(), Loads::new(n)),
                |(mut t, mut flag, mut smin, mut found, mut ld), o| {
                    let mut out = (Vec::new(), Vec::new());
                    for truck in [false, true] {
                        let (acc, cost) = (self.access(o, truck), if truck { &tc0 } else { &c0 });
                        t.build_multi(g, &self.adj[truck as usize], acc, cost);
                        t.uses(g, changed, &scale[truck as usize], &mut flag, &mut smin);
                        let mut list = Vec::new();
                        for d in 0..p {
                            let v = if truck {
                                self.od_truck_ext[o * p + d] + self.od_truck_int[o * p + d] * base.k_int * TRUCK_INT_SHARE
                            } else {
                                self.od_int[o * p + d] * base.k_int + self.od_ext[o * p + d]
                            };
                            if v <= 0.0 {
                                continue;
                            }
                            let acc = at_cut(o, truck) || at_cut(d, truck);
                            for &(dn, dw) in self.access(d, truck) {
                                if t.dist[dn as usize].is_finite() && flag[dn as usize] {
                                    let s = if acc { smin[dn as usize].min(1.0) } else { smin[dn as usize] };
                                    list.push(Aff { d: d as u32, dn, v: v * dw / DRAWS as f32, t0: t.dist[dn as usize], s });
                                }
                            }
                        }
                        if !list.is_empty() {
                            // the simulated trips, then the model trips they stand for (same tree, same paths)
                            for f in &list {
                                t.load[f.dn as usize] += f.v;
                            }
                            t.unload(g, &mut ld.0[truck as usize]);
                            for f in &list {
                                t.load[f.dn as usize] += f.v * f.s;
                            }
                            t.unload(g, &mut ld.0[2 + truck as usize]);
                        }
                        if truck { out.1 = list } else { out.0 = list }
                    }
                    found.push((o, out));
                    (t, flag, smin, found, ld)
                },
            )
            .map(|(_, _, _, found, ld)| (found, ld))
            .reduce(|| (Vec::new(), Loads::new(n)), |(mut fa, la), (fb, lb)| {
                fa.extend(fb);
                (fa, la.add(lb))
            });
        let [car, truck, car_s, truck_s] = &loads.0;
        for i in 0..n {
            before[i] += car[i];
            before_t[i] += truck[i];
            before_s[i] += car_s[i] + truck_s[i];
            before_ts[i] += truck_s[i];
        }
        found.sort_by_key(|x| x.0);
        found.into_iter().map(|x| x.1).collect()
    }

    /// A closed street stays crossable: a short piece of it (under 40 m) with the same other street on both
    /// ends is that street's way through the junction (17. listopadu crosses tř. Kosmonautů over such a
    /// piece), so it stays open. Closing every edge with the street's name would cut the crossing street too.
    /// Only pieces inside a longer closed run qualify: a piece closed on its own was picked on purpose.
    fn crossable(&self, g: &Graph, closed: &HashSet<i64>) -> HashSet<i64> {
        let names_at = |node: u32| -> HashSet<&str> {
            let n = node as usize;
            let outs = &g.out_links[g.out_start[n] as usize..g.out_start[n + 1] as usize];
            let ins = &g.in_links[g.in_start[n] as usize..g.in_start[n + 1] as usize];
            outs.iter().chain(ins.iter())
                .map(|&l| g.links[l as usize].edge_id)
                .filter(|id| !closed.contains(id))
                .filter_map(|id| self.edge_name.get(&id).map(|s| s.as_str()))
                .filter(|s| !s.is_empty())
                .collect()
        };
        let closed_next = |node: u32, own: i64| -> bool {
            let n = node as usize;
            let outs = &g.out_links[g.out_start[n] as usize..g.out_start[n + 1] as usize];
            let ins = &g.in_links[g.in_start[n] as usize..g.in_start[n + 1] as usize];
            outs.iter().chain(ins.iter()).map(|&l| g.links[l as usize].edge_id).any(|id| id != own && closed.contains(&id))
        };
        closed.iter().copied().filter(|id| {
            let Some(ls) = self.edge_links.get(id) else { return true };
            let l = &g.links[ls[0] as usize];
            if l.length_m >= 40.0 || !(closed_next(l.from, *id) || closed_next(l.to, *id)) {
                return true;
            }
            let own = self.edge_name.get(id).map_or("", |s| s.as_str());
            let (a, b) = (names_at(l.from), names_at(l.to));
            !a.intersection(&b).any(|n| *n != own)
        }).collect()
    }

    /// The scenario: only the trips whose route used a changed road move, each to the same destination by
    /// the way of least resistance on the changed network (car trips that got clearly slower may switch to
    /// other modes). Everything else stays where the baseline has it, so a change shows up only where the
    /// closure sends traffic. The simulated change is pivoted onto the traffic model per road.
    pub fn run(&self, g: &Graph, base: &Baseline, sc: &Scenario) -> ScenarioResult {
        let t = Instant::now();
        let alt = |l: &crate::graph::Link| sc.narrowed.contains(&l.edge_id) && l.lanes <= 1;
        // nodes where an alternating piece ends, with the edge it belongs to
        let alt_ends: HashMap<u32, Vec<i64>> = g.links.iter().filter(|l| alt(l)).fold(HashMap::new(), |mut m, l| {
            m.entry(l.to).or_default().push(l.edge_id);
            m
        });
        let alt_entry: HashSet<u32> = g.links.iter().enumerate()
            .filter(|(_, l)| alt(l) && !alt_ends.get(&l.from).is_some_and(|v| v.iter().any(|&e| e != l.edge_id)))
            .map(|(i, _)| i as u32).collect();
        let sc = &Scenario { closed: self.crossable(g, &sc.closed), narrowed: sc.narrowed.clone(), detail: sc.detail, alt_entry };
        let n = g.links.len();
        let changed: Vec<bool> = g.links.iter().map(|l| sc.closed.contains(&l.edge_id) || sc.narrowed.contains(&l.edge_id)).collect();
        let draws: Vec<u32> = (0..DRAWS).map(|i| 7_000 + i).collect();
        // nodes of the closed roads: a place reached there is on the closed street itself
        let cut: HashSet<u32> = g.links.iter().filter(|l| sc.closed.contains(&l.edge_id)).flat_map(|l| [l.from, l.to]).collect();
        // The traffic model (calibrated on counts) and the simulation disagree on how much a changed road
        // carries. A simulated trip through it stands for model / simulated trips there; a trip through
        // several changed roads takes the lowest of their ratios, so no road loses more than the model has
        // on it. Trips to and from the closed street itself keep at most their simulated volume.
        // Cars and trucks each get their own ratio: the simulation's truck routes and the model's truck
        // shares differ more than the totals do.
        let ratio = |model: f32, sim: f32| -> f32 {
            if sim > 1.0 {
                (model.max(0.0) / sim).clamp(0.1, 8.0)
            } else if model > 0.0 {
                8.0
            } else {
                1.0
            }
        };
        // model and simulated volume of an edge, (cars, trucks)
        let volumes = |id: &i64| -> ((f32, f32), (f32, f32)) {
            let (sim, sim_t) = self.edge_volume(&base.flows, *id);
            let (m, h) = self.model.get(id).copied().unwrap_or((sim, if sim > 0.0 { sim_t / sim } else { 0.0 }));
            let (m, h) = (m.max(0.0), h.clamp(0.0, 1.0));
            ((m * (1.0 - h), m * h), (sim - sim_t, sim_t))
        };
        let mut scale = [vec![1.0f32; n], vec![1.0f32; n]];
        for id in sc.closed.iter().chain(sc.narrowed.iter()) {
            let ((mc, mt), (sc_, st)) = volumes(id);
            for &l in self.edge_links.get(id).map_or(&[][..], |v| v.as_slice()) {
                scale[0][l as usize] = ratio(mc, sc_);
                scale[1][l as usize] = ratio(mt, st);
            }
        }
        type Lists = Vec<Vec<(Vec<Aff>, Vec<Aff>)>>;
        let collect = |scale: &[Vec<f32>; 2], ks: &[u32]| -> (Lists, [Vec<f32>; 4]) {
            let (mut b, mut bt, mut bs, mut bts) = (vec![0.0f32; n], vec![0.0f32; n], vec![0.0f32; n], vec![0.0f32; n]);
            let aff = if changed.iter().any(|c| *c) {
                ks.iter().map(|&k| self.affected(g, base, &changed, scale, &cut, k, &mut b, &mut bt, &mut bs, &mut bts)).collect()
            } else {
                vec![]
            };
            (aff, [b, bt, bs, bts])
        };
        let (aff, arrays) = collect(&scale, &draws);
        let t_aff = t.elapsed().as_secs_f32();
        let [before, before_t, before_s, before_ts] = arrays;

        // the detours, with their congestion fed back over a few passes (averaged)
        let (mut after, mut after_t) = (vec![0.0f32; n], vec![0.0f32; n]);
        let (mut after_s, mut after_ts) = (vec![0.0f32; n], vec![0.0f32; n]);
        let (mut shifted, mut unserved, mut slower, mut delay) = (0f32, 0f32, 0f32, 0f32);
        let mut x = base.flows.clone();
        let passes = if aff.is_empty() { 0 } else { PASSES };
        for pass in 0..passes {
            let mut sum = Loads::new(n);
            let mut st = [0f32; 4];
            for (di, &k) in draws.iter().enumerate() {
                let (c1, tc1) = self.costs(g, &x, sc, Some(k));
                let (ld, sd) = (0..self.p())
                    .into_par_iter()
                    .filter(|&o| !aff[di][o].0.is_empty() || !aff[di][o].1.is_empty())
                    .fold(
                        || (Tree::new(g.node_ids.len()), Loads::new(n), [0f32; 4]),
                        |(mut t, mut ld, mut st), o| {
                            for truck in [false, true] {
                                let list = if truck { &aff[di][o].1 } else { &aff[di][o].0 };
                                if list.is_empty() {
                                    continue;
                                }
                                t.build_multi(g, &self.adj[truck as usize], self.access(o, truck), if truck { &tc1 } else { &c1 });
                                let mut scaled: Vec<(u32, f32)> = Vec::new();
                                for f in list {
                                    // the same destination; an access node cut off by the change gives way to
                                    // the nearest one of the same place that can still be reached
                                    let dn = if t.dist[f.dn as usize].is_finite() {
                                        Some(f.dn)
                                    } else {
                                        self.access(f.d as usize, truck).iter().map(|x| x.0)
                                            .filter(|&m| t.dist[m as usize].is_finite())
                                            .min_by(|a, b| t.dist[*a as usize].partial_cmp(&t.dist[*b as usize]).unwrap())
                                    };
                                    let Some(dn) = dn else {
                                        st[1] += f.v * f.s;
                                        continue;
                                    };
                                    let dt = (t.dist[dn as usize] - f.t0) / 60.0;
                                    let keep = if !truck && dt > 0.2 {
                                        let e = (-SHIFT_PER_MIN * dt).exp();
                                        e / (CAR_SHARE * e + (1.0 - CAR_SHARE))
                                    } else {
                                        1.0
                                    };
                                    st[0] += f.v * f.s * (1.0 - keep);
                                    if dt > 0.2 {
                                        st[2] += f.v * f.s * keep;
                                        st[3] += f.v * f.s * keep * dt;
                                    }
                                    t.load[dn as usize] += f.v * keep;
                                    scaled.push((dn, f.v * keep * f.s));
                                }
                                t.unload(g, &mut ld.0[truck as usize]);
                                // the same routes carrying the model trips the simulated ones stand for
                                for (dn, v) in scaled.drain(..) {
                                    t.load[dn as usize] += v;
                                }
                                t.unload(g, &mut ld.0[2 + truck as usize]);
                            }
                            (t, ld, st)
                        },
                    )
                    .map(|(_, ld, st)| (ld, st))
                    .reduce(|| (Loads::new(n), [0f32; 4]), |(la, sa), (lb, sb)| {
                        (la.add(lb), [sa[0] + sb[0], sa[1] + sb[1], sa[2] + sb[2], sa[3] + sb[3]])
                    });
                sum = sum.add(ld);
                (0..4).for_each(|i| st[i] += sd[i]);
            }
            let [a, at, a_c, a_ts] = &sum.0;
            let a_s: Vec<f32> = a_c.iter().zip(a_ts).map(|(c, t)| c + t).collect();
            let (sh, un, sl, de) = (st[0], st[1], st[2], st[3]);
            let w = 1.0 / passes as f32;
            a.iter().enumerate().for_each(|(i, v)| after[i] += w * v);
            at.iter().enumerate().for_each(|(i, v)| after_t[i] += w * v);
            a_s.iter().enumerate().for_each(|(i, v)| after_s[i] += w * v);
            a_ts.iter().enumerate().for_each(|(i, v)| after_ts[i] += w * v);
            (shifted, unserved, slower, delay) = (shifted + w * sh, unserved + w * un, slower + w * sl, delay + w * de);
            // the network the next pass sees: baseline with these trips moved
            if pass + 1 < passes {
                x = base.flows.clone();
                for i in 0..n {
                    x.car_int[i] = (x.car_int[i] + x.car_ext[i] - before[i] + a[i]).max(0.0);
                    x.car_ext[i] = 0.0;
                    x.truck[i] = (x.truck[i] - before_t[i] + at[i]).max(0.0);
                }
            }
        }

        tracing::info!(affected_s = t_aff, detours_s = t.elapsed().as_secs_f32() - t_aff, "scenario timing");
        // vehicle-km and vehicle-hours on the whole network (simulation, before pivoting)
        let (c_base, _) = self.costs(g, &base.flows, &Scenario::default(), None);
        let mut moved = base.flows.clone();
        for i in 0..n {
            moved.car_int[i] = (moved.car_int[i] + moved.car_ext[i] - before[i] + after[i]).max(0.0);
            moved.car_ext[i] = 0.0;
            moved.truck[i] = (moved.truck[i] - before_t[i] + after_t[i]).max(0.0);
        }
        let (c_new, _) = self.costs(g, &moved, sc, None);
        let (mut vkt0, mut vkt1, mut vht0, mut vht1) = (0f64, 0f64, 0f64, 0f64);
        for (l, link) in g.links.iter().enumerate() {
            let v0 = (base.flows.car_int[l] + base.flows.car_ext[l] + base.flows.truck[l]) as f64;
            let v1 = (moved.car_int[l] + moved.car_ext[l] + moved.truck[l]) as f64;
            vkt0 += v0 * link.length_m as f64 / 1000.0;
            vkt1 += v1 * link.length_m as f64 / 1000.0;
            if c_base[l].is_finite() {
                vht0 += v0 * c_base[l] as f64 / 3600.0;
            }
            if c_new[l].is_finite() {
                vht1 += v1 * c_new[l] as f64 / 3600.0;
            }
        }

        // one figure for the trip counts and network totals: model trips per simulated trip, over all moved trips
        let (raw, model_trips) = (before.iter().zip(&before_t).map(|(a, b)| a + b).sum::<f32>(), before_s.iter().sum::<f32>());
        let mean_scale = if raw > 1.0 { model_trips / raw } else { 1.0 };

        // pivot onto the traffic model, per OSM edge: the model trips that left and the ones that arrived
        let mut edges = Vec::new();
        let mut kept = Vec::new();
        for (&id, ls) in &self.edge_links {
            let d_sim: f32 = ls.iter().map(|&l| after_s[l as usize] - before_s[l as usize]).sum();
            let dt_sim: f32 = ls.iter().map(|&l| after_ts[l as usize] - before_ts[l as usize]).sum();
            let closed = sc.closed.contains(&id);
            if closed {
                let ((mc, mt), _) = volumes(&id);
                let moved = |v: &[f32]| ls.iter().map(|&l| v[l as usize]).sum::<f32>();
                kept.push((id, moved(&before_s), mc + mt, moved(&before_ts), mt));
            }
            if !closed && d_sim.abs() < 0.5 {
                continue;
            }
            let (b_sim, bt_sim) = self.edge_volume(&base.flows, id);
            let (m, h) = self.model.get(&id).copied().unwrap_or((b_sim, if b_sim > 0.0 { bt_sim / b_sim } else { 0.0 }));
            let base_v = m.max(0.0);
            let base_t = base_v * h.max(0.0);
            let (new_v, new_t) = if closed { (0.0, 0.0) } else { ((base_v + d_sim).max(0.0), (base_t + dt_sim).max(0.0)) };
            let d = new_v - base_v;
            let noticeable = if sc.detail { d.abs() >= 1.0 } else { d.abs() >= 150.0_f32.max(0.08 * base_v) };
            if closed || noticeable {
                edges.push(EdgeChange { id, base: base_v.round(), new: new_v.round(), truck_base: base_t.round(), truck_new: new_t.round(), closed });
            }
        }
        edges.sort_by(|a, b| (b.new - b.base).abs().partial_cmp(&(a.new - a.base).abs()).unwrap());
        let sd = mean_scale as f64;
        ScenarioResult {
            edges,
            vehicle_km_base: vkt0.round(),
            vehicle_km_new: (vkt0 + sd * (vkt1 - vkt0)).round(),
            vehicle_hours_base: vht0.round(),
            vehicle_hours_new: (vht0 + sd * (vht1 - vht0)).round(),
            trips_shifted: shifted.round(),
            trips_unserved: unserved.round(),
            trips_slower: slower.round(),
            model_to_sim: (mean_scale * 100.0).round() / 100.0,
            placed_share: {
                let (moved, had) = kept.iter().fold((0.0f32, 0.0f32), |a, x| (a.0 + x.1, a.1 + x.2));
                (had > 0.0).then(|| ((moved / had).min(1.0) * 100.0).round() / 100.0)
            },
            closed_kept: kept,
            avg_delay_min: if slower > 0.0 { (delay / slower * 10.0).round() / 10.0 } else { 0.0 },
            seconds: t.elapsed().as_secs_f32(),
        }
    }
}

#[derive(Serialize)]
pub struct EdgeChange {
    pub id: i64,
    pub base: f32,
    pub new: f32,
    pub truck_base: f32,
    pub truck_new: f32,
    pub closed: bool,
}

#[derive(Serialize)]
pub struct ScenarioResult {
    pub edges: Vec<EdgeChange>,
    pub vehicle_km_base: f64,
    pub vehicle_km_new: f64,
    pub vehicle_hours_base: f64,
    pub vehicle_hours_new: f64,
    pub trips_shifted: f32,
    pub trips_unserved: f32,
    /// Car trips that still drive but take longer, and their average extra minutes.
    pub trips_slower: f32,
    /// Model trips per simulated trip, averaged over the moved trips; the network totals are scaled by it.
    pub model_to_sim: f32,
    pub avg_delay_min: f32,
    pub seconds: f32,
    /// Share of the model's traffic on the closed roads that the detours account for (none without a
    /// closure). Trips the simulation cannot trace through a closed road are left out, never invented.
    pub placed_share: Option<f32>,
    /// Per closed edge: model vehicles the scenario moved off it and the model volume it had, then the same
    /// for trucks.
    #[serde(skip)]
    #[cfg_attr(not(test), allow(dead_code))]
    pub closed_kept: Vec<(i64, f32, f32, f32, f32)>,
}

#[allow(dead_code)]
pub fn describe_points(e: &Engine) -> (usize, usize) {
    let g = e.points.iter().filter(|p| p.gateway).count();
    (e.points.len() - g, g)
}

#[allow(dead_code)]
fn _names(e: &Engine) -> Vec<&str> {
    e.points.iter().map(|p| p.name.as_str()).collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::graph::{Graph, Link};

    fn link(id: u32, from: u32, to: u32, len: f32) -> Link {
        Link {
            link_id: id,
            edge_id: id as i64,
            dir: 0,
            from,
            to,
            length_m: len,
            maxspeed_kmh: 50.0,
            lanes: 1,
            cap_per_lane_vph: 800.0,
            highway: "residential".into(),
            in_city: true,
            car_ok: true,
            truck_ok: true,
            truck_destination_only: false,
            bike_ok: true,
            walk_ok: true,
            signals: 0,
        }
    }

    /// 0 → 1 → 3 (short) and 0 → 2 → 3 (long).
    fn diamond() -> Graph {
        let links = vec![link(0, 0, 1, 100.0), link(1, 1, 3, 100.0), link(2, 0, 2, 300.0), link(3, 2, 3, 300.0)];
        let n = 4;
        let mut out_start = vec![0u32; n + 1];
        for l in &links {
            out_start[l.from as usize + 1] += 1;
        }
        for i in 0..n {
            out_start[i + 1] += out_start[i];
        }
        let mut cur = out_start.clone();
        let mut out_links = vec![0u32; links.len()];
        for l in &links {
            out_links[cur[l.from as usize] as usize] = l.link_id;
            cur[l.from as usize] += 1;
        }
        Graph {
            node_ids: (0..n as i64).collect(),
            node_lon: vec![0.0; n],
            node_lat: vec![0.0; n],
            node_signals: vec![false; n],
            node_index: (0..n as i64).map(|i| (i, i as u32)).collect(),
            links,
            out_start: out_start.clone(),
            out_links: out_links.clone(),
            in_start: out_start,
            in_links: out_links,
            main_component: [vec![true; n], vec![true; n], vec![true; n], vec![true; n]],
        }
    }

    #[test]
    fn tree_takes_the_short_branch_and_conserves_flow() {
        let g = diamond();
        let adj = mode_adjacency(&g, |l| l.car_ok);
        let cost: Vec<f32> = g.links.iter().map(|l| l.length_m).collect();
        let mut t = Tree::new(4);
        t.build(&g, &adj, 0, &cost);
        assert_eq!(t.dist[3], 200.0);
        t.load[3] = 50.0;
        let mut y = vec![0.0; 4];
        t.unload(&g, &mut y);
        assert_eq!(y, vec![50.0, 50.0, 0.0, 0.0]);
        assert!(t.load.iter().all(|v| *v == 0.0), "loads are cleared for the next origin");
    }

    #[test]
    fn closed_link_reroutes() {
        let g = diamond();
        let adj = mode_adjacency(&g, |l| l.car_ok);
        let mut cost: Vec<f32> = g.links.iter().map(|l| l.length_m).collect();
        cost[1] = f32::INFINITY;
        let mut t = Tree::new(4);
        t.build(&g, &adj, 0, &cost);
        t.load[3] = 10.0;
        let mut y = vec![0.0; 4];
        t.unload(&g, &mut y);
        assert_eq!(y, vec![0.0, 0.0, 10.0, 10.0]);
    }

    #[test]
    fn unreachable_destination_gets_no_flow() {
        let g = diamond();
        let adj = mode_adjacency(&g, |l| l.car_ok);
        let cost = vec![f32::INFINITY; 4];
        let mut t = Tree::new(4);
        t.build(&g, &adj, 0, &cost);
        assert!(!t.dist[3].is_finite());
    }

    #[test]
    fn noise_is_deterministic_and_bounded() {
        for l in 0..1000 {
            let a = noise(l, 3);
            assert_eq!(a, noise(l, 3));
            assert!((1.0 - NOISE * 1.74..=1.0 + NOISE * 1.74).contains(&a));
        }
        assert_ne!(noise(5, 1), noise(5, 2));
    }

    #[test]
    fn cache_round_trip_of_float_arrays() {
        let mut w = Vec::new();
        put_f32s(&mut w, &[1.5, -2.0, f32::INFINITY]);
        put_f32s(&mut w, &[]);
        let mut pos = 0;
        assert_eq!(get_f32s(&w, &mut pos).unwrap(), vec![1.5, -2.0, f32::INFINITY]);
        assert_eq!(get_f32s(&w, &mut pos).unwrap(), Vec::<f32>::new());
        assert!(get_f32s(&w, &mut pos).is_none());
    }

    /// Simulated against model volume per street (diagnostics, run by hand): DIAG_NAMES = a,b,... prints the
    /// median over each street's edges.
    #[test]
    #[ignore]
    fn diag_sim_vs_model() {
        let dir = std::path::Path::new("data/processed");
        let g = Graph::load(dir).unwrap();
        let e = Engine::load(&g, dir).unwrap();
        let b = e.baseline(&g);
        for name in std::env::var("DIAG_NAMES").unwrap().split(',') {
            let mut rows: Vec<(f32, f32)> = e.edge_name.iter().filter(|(_, n)| n.as_str() == name)
                .map(|(id, _)| (e.edge_volume(&b.flows, *id).0, e.model.get(id).map_or(-1.0, |m| m.0))).collect();
            rows.sort_by(|a, b| b.1.partial_cmp(&a.1).unwrap());
            let med = |v: &mut Vec<f32>| { v.sort_by(|a, b| a.partial_cmp(b).unwrap()); v.get(v.len() / 2).copied().unwrap_or(0.0) };
            let (mut sv, mut mv): (Vec<f32>, Vec<f32>) = rows.iter().cloned().unzip();
            println!("{name}: edges {} median sim {:.0} model {:.0}", rows.len(), med(&mut sv), med(&mut mv));
        }
    }

    /// Select-link trace for a closure (diagnostics, run by hand): the trips whose free-of-noise baseline path
    /// uses the closed edges, their volume against the traffic model, and the edges they use before and after.
    /// DIAG_CLOSED = a JSON file with the closed edge ids, DIAG_OUT = where to write the trace.
    #[test]
    #[ignore]
    fn diag_select_link() {
        let dir = std::path::Path::new("data/processed");
        let ids: Vec<i64> = serde_json::from_str(&std::fs::read_to_string(std::env::var("DIAG_CLOSED").unwrap()).unwrap()).unwrap();
        let g = Graph::load(dir).unwrap();
        let e = Engine::load(&g, dir).unwrap();
        let b = e.baseline(&g);
        let closed: HashSet<i64> = e.crossable(&g, &ids.iter().copied().collect());
        let sc = Scenario { closed: closed.clone(), ..Default::default() };
        let (c0, _) = e.costs(&g, &b.flows, &Scenario::default(), None);
        let (c1, _) = e.costs(&g, &b.flows, &sc, None);
        let p = e.p();
        let is_closed: Vec<bool> = g.links.iter().map(|l| closed.contains(&l.edge_id)).collect();
        let closed_nodes: HashSet<u32> = g.links.iter().filter(|l| closed.contains(&l.edge_id)).flat_map(|l| [l.from, l.to]).collect();
        let on_closed = |i: usize| e.points[i].car_acc.iter().any(|x| closed_nodes.contains(&x.0));
        let (mut access_trips, mut pass_trips) = (0f32, 0f32);
        let mut before = vec![0.0f32; g.links.len()];
        let mut after = vec![0.0f32; g.links.len()];
        let mut after_pass = vec![0.0f32; g.links.len()];
        let mut through = 0.0f32;
        let mut pairs: HashMap<(usize, usize), (f32, f32, f32)> = HashMap::new();
        let (mut t0, mut t1) = (Tree::new(g.node_ids.len()), Tree::new(g.node_ids.len()));
        for o in 0..p {
            for &(on, ow) in &e.points[o].car_acc {
                t0.build(&g, &e.adj[0], on, &c0);
                t1.build(&g, &e.adj[0], on, &c1);
                for d in 0..p {
                    let v0 = (e.od_int[o * p + d] * b.k_int + e.od_ext[o * p + d]) * ow;
                    if v0 <= 0.0 {
                        continue;
                    }
                    for &(dn, dw) in &e.points[d].car_acc {
                        let v = v0 * dw;
                        if !t0.dist[dn as usize].is_finite() {
                            continue;
                        }
                        // walk the baseline path back from the destination: does it use a closed link?
                        let (mut n, mut uses, mut path) = (dn as usize, false, Vec::new());
                        while t0.pred[n] != u32::MAX {
                            let l = t0.pred[n] as usize;
                            uses |= is_closed[l];
                            path.push(l);
                            n = g.links[l].from as usize;
                        }
                        if !uses {
                            continue;
                        }
                        through += v;
                        if on_closed(o) || on_closed(d) { access_trips += v } else { pass_trips += v }
                        path.iter().for_each(|&l| before[l] += v);
                        let pass_trip = !(on_closed(o) || on_closed(d));
                        let mut n = dn as usize;
                        while t1.pred[n] != u32::MAX {
                            let l = t1.pred[n] as usize;
                            after[l] += v;
                            if pass_trip {
                                after_pass[l] += v;
                            }
                            n = g.links[l].from as usize;
                        }
                        let x = pairs.entry((o, d)).or_default();
                        x.0 += v;
                        x.1 += v * t0.dist[dn as usize] / 60.0;
                        x.2 += v * t1.dist[dn as usize].min(1e6) / 60.0;
                    }
                }
            }
        }
        let mut pairs: Vec<(String, String, f32, f32, f32)> = pairs.into_iter()
            .map(|((o, d), (v, a, b))| (e.points[o].name.clone(), e.points[d].name.clone(), v, a / v, b / v)).collect();
        // the simulation's own flow on the closed edges against the traffic model
        let sim: Vec<(i64, f32, f32)> = ids.iter().map(|&id| (id, e.edge_volume(&b.flows, id).0, e.model.get(&id).map_or(-1.0, |m| m.0))).collect();
        let edge_of = |v: &[f32]| -> HashMap<i64, f32> {
            let mut m: HashMap<i64, f32> = HashMap::new();
            for (l, x) in v.iter().enumerate() {
                if *x > 0.0 {
                    let e = m.entry(g.links[l].edge_id).or_default();
                    *e = e.max(*x); // one direction's flow, or the larger one
                }
            }
            m
        };
        pairs.sort_by(|a, b| b.2.partial_cmp(&a.2).unwrap());
        pairs.truncate(60);
        // the routes of the largest trip groups, before and after, as edge sequences (no noise)
        let idx: HashMap<&str, usize> = e.points.iter().enumerate().map(|(i, q)| (q.name.as_str(), i)).collect();
        let route = |t: &Tree, dn: u32| -> Vec<i64> {
            let (mut n, mut out) = (dn as usize, Vec::new());
            while t.pred[n] != u32::MAX {
                let l = t.pred[n] as usize;
                if out.last() != Some(&g.links[l].edge_id) {
                    out.push(g.links[l].edge_id);
                }
                n = g.links[l].from as usize;
            }
            out.reverse();
            out
        };
        let routes: Vec<serde_json::Value> = pairs.iter().take(12).map(|x| {
            let (o, d) = (idx[x.0.as_str()], idx[x.1.as_str()]);
            let (mut a, mut b2) = (Tree::new(g.node_ids.len()), Tree::new(g.node_ids.len()));
            a.build_multi(&g, &e.adj[0], &e.points[o].car_acc, &c0);
            b2.build_multi(&g, &e.adj[0], &e.points[o].car_acc, &c1);
            let best = |t: &Tree| e.points[d].car_acc.iter().map(|y| y.0).filter(|&m| t.dist[m as usize].is_finite())
                .min_by(|p, q| t.dist[*p as usize].partial_cmp(&t.dist[*q as usize]).unwrap());
            let (ra, rb) = (best(&a).map_or(vec![], |m| route(&a, m)), best(&b2).map_or(vec![], |m| route(&b2, m)));
            serde_json::json!({"o": x.0, "d": x.1, "trips": x.2, "before": ra, "after": rb,
                "min_before": best(&a).map(|m| a.dist[m as usize] / 60.0), "min_after": best(&b2).map(|m| b2.dist[m as usize] / 60.0)})
        }).collect();
        let out = serde_json::json!({
            "through_trips": through, "access_trips": access_trips, "pass_trips": pass_trips, "closed_edges": sim, "before": edge_of(&before), "after": edge_of(&after), "after_pass": edge_of(&after_pass),
            "top_pairs": pairs.iter().map(|x| serde_json::json!({"o": x.0, "d": x.1, "trips": x.2, "min_before": x.3, "min_after": x.4})).collect::<Vec<_>>(),
            "points": e.points.len(),
            "routes": routes,
            "fit": b.fit,
            // where each point enters the network: the edges at its node
            "connectors": e.points.iter().map(|q| {
                let ns: Vec<usize> = q.car_acc.iter().map(|x| x.0 as usize).collect();
                let es: Vec<i64> = g.links.iter().filter(|l| ns.contains(&(l.from as usize)) || ns.contains(&(l.to as usize))).map(|l| l.edge_id).collect();
                serde_json::json!({"name": q.name, "gateway": q.gateway, "res": q.res, "day": q.day, "edges": es})
            }).collect::<Vec<_>>(),
        });
        std::fs::write(std::env::var("DIAG_OUT").unwrap(), out.to_string()).unwrap();
    }

    /// Whole-city run on the real data: a closed street carries nothing and the procedure without changes
    /// reproduces the reference run. Uses the cached baseline when present.
    #[test]
    fn real_city_closure() {
        let dir = std::path::Path::new("data/processed");
        if !dir.join("demand_points.parquet").exists() {
            return;
        }
        let g = Graph::load(dir).unwrap();
        let e = Engine::load(&g, dir).unwrap();
        let b = e.baseline(&g);
        let none = e.run(&g, &b, &Scenario::default());
        assert!(none.edges.iter().all(|x| (x.new - x.base).abs() < 1.0), "no change without a scenario");
        let target = b.flows.car_int.iter().enumerate()
            .max_by(|a, b| a.1.partial_cmp(b.1).unwrap()).map(|(i, _)| i as u32).unwrap();
        let edge = g.links[target as usize].edge_id;
        let sc = Scenario { closed: [edge].into_iter().collect(), ..Default::default() };
        let r = e.run(&g, &b, &sc);
        let closed = r.edges.iter().find(|x| x.id == edge).expect("closed edge reported");
        assert!(closed.closed && closed.new == 0.0);
        assert!(r.edges.iter().any(|x| !x.closed && x.new > x.base), "traffic moves somewhere else");

        // closing a whole street leaves the crossing streets their way through its junctions
        let kos: HashSet<i64> = e.edge_name.iter().filter(|(_, n)| n.as_str() == "tř. Kosmonautů").map(|(id, _)| *id).collect();
        if !kos.is_empty() {
            let kept_open = kos.len() - e.crossable(&g, &kos).len();
            assert!((1..=8).contains(&kept_open), "junction pieces kept open: {kept_open}");
            let r = e.run(&g, &b, &Scenario { closed: kos.clone(), ..Default::default() });
            let gained: f32 = r.edges.iter().filter(|x| !x.closed && x.new > x.base).map(|x| x.new - x.base).sum();
            assert!(gained > 0.0 && r.model_to_sim > 0.0);
            // the detour runs on the main roads around it, not through the side streets (vehicle-km gained)
            let link_of: HashMap<i64, (&str, f32)> = g.links.iter().map(|l| (l.edge_id, (l.highway.as_str(), l.length_m))).collect();
            let gain_km = |classes: &[&str]| -> f32 {
                r.edges.iter().filter(|x| !x.closed && x.new > x.base)
                    .filter_map(|x| link_of.get(&x.id).filter(|(h, _)| classes.contains(h)).map(|(_, len)| (x.new - x.base) * len / 1000.0))
                    .sum()
            };
            let main = gain_km(&["primary", "primary_link", "secondary", "secondary_link", "tertiary", "tertiary_link"]);
            let local = gain_km(&["residential", "unclassified", "living_street", "service"]);
            let (moved, had): (f32, f32) = r.closed_kept.iter().fold((0.0, 0.0), |a, x| (a.0 + x.1, a.1 + x.2));
            for &(id, _, _, t_moved, t) in &r.closed_kept {
                assert!(t_moved <= 1.3 * t + 20.0, "edge {id}: moved {t_moved:.0} model trucks off a road that carries {t:.0}");
            }
            println!("Kosmonautů detour: main roads +{main:.0} vehicle-km, local streets +{local:.0}, scale {:.2}, moved {:.0}% of the closed road's traffic",
                     r.model_to_sim, 100.0 * moved / had);
            for &(id, m_moved, m, _, _) in &r.closed_kept {
                assert!(m_moved <= 1.3 * m + 50.0, "edge {id}: moved {m_moved:.0} model trips off a road that carries {m:.0}");
            }
            assert!(main > 2.0 * local, "detour on main roads {main:.0} vs local streets {local:.0} vehicle-km");
        }

        // a detour carries no more trucks than the closed road had (Jižní, closed in autumn 2026)
        let jizni: HashSet<i64> = e.edge_name.iter().filter(|(_, n)| n.as_str() == "Jižní").map(|(id, _)| *id).collect();
        if !jizni.is_empty() {
            let r = e.run(&g, &b, &Scenario { closed: jizni, ..Default::default() });
            let had = r.edges.iter().filter(|x| x.closed).map(|x| x.truck_base).fold(0.0f32, f32::max);
            let most = r.edges.iter().filter(|x| !x.closed).map(|x| x.truck_new - x.truck_base).fold(0.0f32, f32::max);
            println!("Jižní: closed road up to {had:.0} trucks, largest truck gain elsewhere {most:.0}");
            assert!(most <= 1.5 * had + 50.0, "trucks on a detour {most:.0} against {had:.0} on the closed road");
        }

        // a street cut to one alternating lane pays the wait once per stretch, not on each of its short pieces,
        // so it keeps a good part of its traffic (Masarykova: 47 pieces of about 19 m)
        let masaryk: HashSet<i64> = e.edge_name.iter().filter(|(_, n)| n.as_str() == "Masarykova třída").map(|(id, _)| *id).collect();
        if !masaryk.is_empty() {
            let r = e.run(&g, &b, &Scenario { narrowed: masaryk.clone(), ..Default::default() });
            let len: HashMap<i64, f32> = g.links.iter().map(|l| (l.edge_id, l.length_m)).collect();
            let (now, was) = r.edges.iter().filter(|x| masaryk.contains(&x.id))
                .fold((0.0f32, 0.0f32), |a, x| (a.0 + x.new * len[&x.id], a.1 + x.base * len[&x.id]));
            let kept = if was > 0.0 { now / was } else { 1.0 };
            println!("Masarykova in one lane keeps {:.0}% of its vehicle-km", 100.0 * kept);
            assert!(kept >= 0.4, "a one-lane Masarykova keeps only {:.0}% of its vehicle-km", 100.0 * kept);
        }
    }
}
