//! Per-street fact packets (traffic, perception scores, evidence, top factors) exported by the
//! pipeline (data/processed/web/facts.json). They feed the street panel and, later, the AI prompts.

use std::collections::HashMap;
use std::fs::File;
use std::io::BufReader;
use std::path::Path;

use anyhow::{Context, Result};
use serde_json::Value;

pub struct Facts {
    pub city: Value,
    pub edges: HashMap<String, Value>,
}

impl Facts {
    pub fn load(data_dir: &Path) -> Result<Self> {
        let path = data_dir.join("web").join("facts.json");
        let file = File::open(&path).with_context(|| format!("opening {}", path.display()))?;
        let mut root: Value = serde_json::from_reader(BufReader::new(file))?;
        let city = root.get("city").cloned().unwrap_or(Value::Null);
        let edges = match root.get_mut("edges").map(Value::take) {
            Some(Value::Object(map)) => map.into_iter().collect(),
            _ => HashMap::new(),
        };
        Ok(Self { city, edges })
    }
}
