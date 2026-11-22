//! Shortest paths on the road graph. Free-flow costs only for now; congestion and perception
//! costs are added by the assignment engine.

use std::cmp::Ordering;
use std::collections::BinaryHeap;

use crate::graph::{Graph, Link, Mode};

/// Seconds lost per signalised intersection passed (average red wait), free flow.
const SIGNAL_DELAY_S: f32 = 12.0;

/// Share of the speed limit driven on a residential, unclassified, living-street or service road in
/// the city: parked cars, narrow lanes, junctions without priority. 0.45 fits the counts as well as
/// 0.4 or 0.5 and clearly better than 0.65. DEOROADANT_LOCAL_FACTOR overrides it for calibration runs.
pub fn local_factor() -> f32 {
    static F: std::sync::OnceLock<f32> = std::sync::OnceLock::new();
    *F.get_or_init(|| std::env::var("DEOROADANT_LOCAL_FACTOR").ok().and_then(|v| v.parse().ok()).unwrap_or(0.45))
}

/// Free-flow travel time of a link for a mode, in seconds.
pub fn free_flow_time(link: &Link, mode: Mode) -> f32 {
    let speed_kmh = match mode {
        Mode::Car | Mode::Truck => {
            // Urban streets are driven below the limit (junctions, parking, pedestrians).
            let factor = match (link.in_city, link.highway.as_str()) {
                (_, "motorway" | "motorway_link" | "trunk") => 0.9,
                (true, "primary" | "secondary") => 0.75,
                (true, "residential" | "unclassified" | "living_street" | "service") => local_factor(),
                (true, _) => 0.65,
                (false, _) => 0.85,
            };
            let limit = if mode == Mode::Truck { link.maxspeed_kmh.min(80.0) } else { link.maxspeed_kmh };
            (limit * factor).max(5.0)
        }
        Mode::Bike => 16.0,
        Mode::Walk => 4.8,
    };
    let mut t = link.length_m / (speed_kmh / 3.6);
    if matches!(mode, Mode::Car | Mode::Truck | Mode::Bike) {
        t += SIGNAL_DELAY_S * link.signals as f32;
    }
    if mode == Mode::Truck && link.truck_destination_only {
        t *= 3.0; // allowed only for access; discourage through traffic
    }
    t
}

#[derive(Copy, Clone, PartialEq)]
struct State {
    cost: f32,
    node: u32,
}
impl Eq for State {}
impl Ord for State {
    fn cmp(&self, other: &Self) -> Ordering {
        other.cost.partial_cmp(&self.cost).unwrap_or(Ordering::Equal).then(self.node.cmp(&other.node))
    }
}
impl PartialOrd for State {
    fn partial_cmp(&self, other: &Self) -> Option<Ordering> {
        Some(self.cmp(other))
    }
}

pub struct Path {
    pub cost: f32,
    pub links: Vec<u32>,
}

/// Dijkstra from `src` to `dst` with a caller-supplied link cost (None = link unusable).
pub fn shortest_path<F>(g: &Graph, src: u32, dst: u32, cost: F) -> Option<Path>
where
    F: Fn(&Link) -> Option<f32>,
{
    let n = g.node_ids.len();
    let mut dist = vec![f32::INFINITY; n];
    let mut prev_link = vec![u32::MAX; n];
    let mut heap = BinaryHeap::new();
    dist[src as usize] = 0.0;
    heap.push(State { cost: 0.0, node: src });
    while let Some(State { cost: d, node }) = heap.pop() {
        if node == dst {
            break;
        }
        if d > dist[node as usize] {
            continue;
        }
        for &lid in g.outgoing(node) {
            let link = &g.links[lid as usize];
            let Some(c) = cost(link) else { continue };
            let nd = d + c;
            if nd < dist[link.to as usize] {
                dist[link.to as usize] = nd;
                prev_link[link.to as usize] = lid;
                heap.push(State { cost: nd, node: link.to });
            }
        }
    }
    if !dist[dst as usize].is_finite() {
        return None;
    }
    let mut links = Vec::new();
    let mut cur = dst;
    while cur != src {
        let lid = prev_link[cur as usize];
        links.push(lid);
        cur = g.links[lid as usize].from;
    }
    links.reverse();
    Some(Path { cost: dist[dst as usize], links })
}
