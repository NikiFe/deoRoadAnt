//! HTTP API.

use std::sync::Arc;

use axum::extract::{Path, Query, State};
use axum::http::StatusCode;
use axum::routing::get;
use axum::{Json, Router};
use serde::{Deserialize, Serialize};
use serde_json::json;

use crate::assign::{Baseline, Engine, Scenario};
use crate::facts::Facts;
use crate::graph::{Graph, Mode};
use crate::routing::{free_flow_time, shortest_path};

pub type SharedBaseline = Arc<std::sync::RwLock<Option<Arc<Baseline>>>>;

#[derive(Clone)]
pub struct AppState {
    pub graph: Arc<Graph>,
    pub facts: Arc<Facts>,
    pub engine: Arc<Engine>,
    pub baseline: SharedBaseline,
}

pub fn router(state: AppState) -> Router {
    Router::new()
        .route("/api/health", get(|| async { Json(json!({"ok": true})) }))
        .route("/api/graph/stats", get(graph_stats))
        .route("/api/route", get(route))
        .route("/api/facts/edge/{id}", get(edge_facts))
        .route("/api/sim/status", get(sim_status))
        .route("/api/scenario", axum::routing::post(scenario))
        .with_state(state)
}

async fn edge_facts(
    State(s): State<AppState>,
    Path(id): Path<String>,
) -> Result<Json<serde_json::Value>, (StatusCode, String)> {
    match s.facts.edges.get(&id) {
        Some(edge) => Ok(Json(json!({ "city": s.facts.city, "edge": edge }))),
        None => Err((StatusCode::NOT_FOUND, format!("no facts for edge {id}"))),
    }
}

async fn sim_status(State(s): State<AppState>) -> Json<serde_json::Value> {
    let b = s.baseline.read().unwrap().clone();
    Json(match b {
        Some(b) => json!({"ready": true, "fit": b.fit}),
        None => json!({"ready": false}),
    })
}

#[derive(Deserialize)]
pub struct ScenarioReq {
    #[serde(default)]
    closed: Vec<i64>,
    #[serde(default)]
    narrowed: Vec<i64>,
    #[serde(default)]
    detail: bool,
}

async fn scenario(
    State(s): State<AppState>,
    Json(req): Json<ScenarioReq>,
) -> Result<Json<crate::assign::ScenarioResult>, (StatusCode, String)> {
    let Some(base) = s.baseline.read().unwrap().clone() else {
        return Err((StatusCode::SERVICE_UNAVAILABLE, "simulation baseline is still being computed".into()));
    };
    let sc = Scenario {
        closed: req.closed.into_iter().collect(),
        narrowed: req.narrowed.into_iter().collect(),
        detail: req.detail,
        ..Default::default()
    };
    let (g, e) = (s.graph.clone(), s.engine.clone());
    let r = tokio::task::spawn_blocking(move || e.run(&g, &base, &sc))
        .await
        .map_err(|e| (StatusCode::INTERNAL_SERVER_ERROR, e.to_string()))?;
    Ok(Json(r))
}

async fn graph_stats(State(s): State<AppState>) -> Json<serde_json::Value> {
    let g = &s.graph;
    let count = |m: Mode| g.links.iter().filter(|l| l.allows(m)).count();
    Json(json!({
        "nodes": g.node_ids.len(),
        "links": g.links.len(),
        "car_links": count(Mode::Car),
        "truck_links": count(Mode::Truck),
        "bike_links": count(Mode::Bike),
        "walk_links": count(Mode::Walk),
        "signal_nodes": g.node_signals.iter().filter(|s| **s).count(),
    }))
}

#[derive(Deserialize)]
pub struct RouteParams {
    /// "lon,lat"
    from: String,
    to: String,
    #[serde(default = "default_mode")]
    mode: Mode,
}
fn default_mode() -> Mode {
    Mode::Car
}

#[derive(Serialize)]
pub struct RouteResponse {
    mode: Mode,
    time_s: f32,
    length_m: f32,
    edge_ids: Vec<i64>,
    coordinates: Vec<[f64; 2]>,
}

fn parse_lonlat(s: &str) -> Option<(f64, f64)> {
    let mut it = s.split(',').map(|p| p.trim().parse::<f64>());
    match (it.next(), it.next()) {
        (Some(Ok(lon)), Some(Ok(lat))) => Some((lon, lat)),
        _ => None,
    }
}

async fn route(
    State(s): State<AppState>,
    Query(p): Query<RouteParams>,
) -> Result<Json<RouteResponse>, (StatusCode, String)> {
    let bad = |m: &str| (StatusCode::BAD_REQUEST, m.to_string());
    let (flon, flat) = parse_lonlat(&p.from).ok_or_else(|| bad("from must be 'lon,lat'"))?;
    let (tlon, tlat) = parse_lonlat(&p.to).ok_or_else(|| bad("to must be 'lon,lat'"))?;
    let g = s.graph.clone();
    let mode = p.mode;
    let res = tokio::task::spawn_blocking(move || {
        let src = g.nearest_node(flon, flat, mode)?;
        let dst = g.nearest_node(tlon, tlat, mode)?;
        let path = shortest_path(&g, src, dst, |l| l.allows(mode).then(|| free_flow_time(l, mode)))?;
        let mut coords = vec![[g.node_lon[src as usize], g.node_lat[src as usize]]];
        let mut length = 0.0;
        let mut edges = Vec::with_capacity(path.links.len());
        for &lid in &path.links {
            let l = &g.links[lid as usize];
            length += l.length_m;
            edges.push(l.edge_id);
            coords.push([g.node_lon[l.to as usize], g.node_lat[l.to as usize]]);
        }
        Some(RouteResponse { mode, time_s: path.cost, length_m: length, edge_ids: edges, coordinates: coords })
    })
    .await
    .map_err(|e| (StatusCode::INTERNAL_SERVER_ERROR, e.to_string()))?;
    res.map(Json).ok_or((StatusCode::NOT_FOUND, "no route".into()))
}
