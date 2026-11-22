//! deoRoadAnt backend: road graph, traffic assignment, scenarios, replay.

mod api;
mod assign;
mod centrality;
mod facts;
mod graph;
mod routing;

use std::net::SocketAddr;
use std::path::PathBuf;
use std::sync::Arc;
use std::time::Instant;

use anyhow::Result;
use clap::Parser;
use tower_http::cors::CorsLayer;
use tower_http::services::ServeDir;

#[derive(Parser)]
#[command(about = "deoRoadAnt backend")]
struct Args {
    /// Directory with the pipeline exports (net_links.parquet, net_nodes.parquet, web/).
    #[arg(long, default_value = "data/processed")]
    data_dir: PathBuf,
    /// Built web app to serve at / (optional; use the Vite dev server during development).
    #[arg(long, default_value = "web/dist")]
    web_dir: PathBuf,
    #[arg(long, default_value_t = 8787)]
    port: u16,
    /// Compute road importance (sampled betweenness) into <data-dir>/link_centrality.parquet and exit.
    #[arg(long)]
    centrality: bool,
    /// Number of sampled origins for --centrality.
    #[arg(long, default_value_t = 3000)]
    samples: usize,
    /// Run the traffic simulation baseline and one test closure (edge ids, comma separated), print, exit.
    #[arg(long)]
    simulate: Option<String>,
}

#[tokio::main]
async fn main() -> Result<()> {
    tracing_subscriber::fmt().with_env_filter(
        tracing_subscriber::EnvFilter::try_from_default_env().unwrap_or_else(|_| "info".into()),
    )
    .init();
    let args = Args::parse();

    let t = Instant::now();
    let graph = Arc::new(graph::Graph::load(&args.data_dir)?);
    tracing::info!(
        nodes = graph.node_ids.len(),
        links = graph.links.len(),
        ms = t.elapsed().as_millis() as u64,
        "graph loaded"
    );

    if args.centrality {
        let t = Instant::now();
        let mut cols = Vec::new();
        for (name, mode) in [
            ("betweenness_car", graph::Mode::Car),
            ("betweenness_truck", graph::Mode::Truck),
            ("betweenness_bike", graph::Mode::Bike),
            ("betweenness_walk", graph::Mode::Walk),
        ] {
            cols.push((name, centrality::compute(&graph, mode, args.samples)));
            tracing::info!(name, s = t.elapsed().as_secs_f32(), "computed");
        }
        let out = args.data_dir.join("link_centrality.parquet");
        centrality::write(&graph, &out, &cols)?;
        tracing::info!(path = %out.display(), "written");
        return Ok(());
    }

    let t = Instant::now();
    let engine = Arc::new(assign::Engine::load(&graph, &args.data_dir)?);
    let (cells, gateways) = assign::describe_points(&engine);
    tracing::info!(cells, gateways, ms = t.elapsed().as_millis() as u64, "demand loaded");

    if let Some(ids) = &args.simulate {
        let base = engine.baseline(&graph);
        println!("fit: {}", base.fit);
        let mut sc = assign::Scenario::default();
        sc.closed = ids.split(',').filter_map(|x| x.trim().parse().ok()).collect();
        let r = engine.run(&graph, &base, &sc);
        println!(
            "scenario {:.1}s: vkm {} -> {}, vh {} -> {}, shifted {}, unserved {}, changed edges {}",
            r.seconds, r.vehicle_km_base, r.vehicle_km_new, r.vehicle_hours_base, r.vehicle_hours_new,
            r.trips_shifted, r.trips_unserved, r.edges.len()
        );
        for e in r.edges.iter().take(15) {
            println!("  {} {} -> {} (trucks {} -> {}){}", e.id, e.base, e.new, e.truck_base, e.truck_new, if e.closed { " closed" } else { "" });
        }
        return Ok(());
    }

    // the baseline takes a while; the server answers meanwhile and /api/scenario waits for it
    let baseline: api::SharedBaseline = Arc::new(std::sync::RwLock::new(None));
    {
        let (graph, engine, baseline) = (graph.clone(), engine.clone(), baseline.clone());
        tokio::task::spawn_blocking(move || {
            let b = engine.baseline(&graph);
            *baseline.write().unwrap() = Some(Arc::new(b));
        });
    }

    let t = Instant::now();
    let facts = Arc::new(facts::Facts::load(&args.data_dir)?);
    tracing::info!(edges = facts.edges.len(), ms = t.elapsed().as_millis() as u64, "facts loaded");

    let app = api::router(api::AppState { graph, facts, engine, baseline })
        .nest_service("/data", ServeDir::new(args.data_dir.join("web")))
        .fallback_service(ServeDir::new(&args.web_dir))
        .layer(CorsLayer::permissive());

    let addr = SocketAddr::from(([127, 0, 0, 1], args.port));
    tracing::info!("listening on http://{addr}");
    let listener = tokio::net::TcpListener::bind(addr).await?;
    axum::serve(listener, app).await?;
    Ok(())
}
