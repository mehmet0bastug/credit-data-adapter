//! The column contract, read from contracts/*.toml.

use crate::category::{Aliases, build_aliases};
use rust_decimal::Decimal;
use serde::Deserialize;
use std::collections::HashMap;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Kind {
    Text,
    Category,
    Boolean,
    Integer,
    Money,
    RatePercent,
    Fraction,
    Date,
}

#[derive(Debug, Deserialize)]
pub struct Column {
    pub name: String,
    #[serde(rename = "type")]
    pub kind: Kind,
    pub required: bool,
    pub min: Option<Decimal>,
    pub max: Option<Decimal>,
    pub max_length: Option<usize>,
    #[serde(skip)]
    pub aliases: Aliases,
}

#[derive(Debug, Deserialize)]
pub struct Contract {
    pub dataset: String,
    pub columns: Vec<Column>,
    #[serde(default)]
    categories: HashMap<String, HashMap<String, Vec<String>>>,
}

/// column name -> folded value -> code; resolved outside the rules (LLM step).
pub type ExtraMappings = HashMap<String, HashMap<String, String>>;

impl Contract {
    pub fn parse(source: &str, extra: &ExtraMappings) -> Result<Self, String> {
        let mut contract: Contract = toml::from_str(source).map_err(|e| format!("invalid contract: {e}"))?;
        for column in &mut contract.columns {
            if let Some(codes) = contract.categories.get(&column.name) {
                column.aliases = build_aliases(codes);
            }
            if let Some(mappings) = extra.get(&column.name) {
                for (folded, code) in mappings {
                    column.aliases.entry(folded.clone()).or_insert_with(|| code.clone());
                }
            }
        }
        Ok(contract)
    }

    pub fn position(&self, name: &str) -> Result<usize, String> {
        let found = self.columns.iter().position(|c| c.name == name);
        found.ok_or_else(|| format!("contract for {} has no column {name}", self.dataset))
    }
}
