//! Streams one NDJSON file: maps columns by name, normalizes each row, writes COPY text.

use crate::contract::{Contract, Kind};
use crate::field::{Value, normalize};
use crate::issues::{At, Code, Issues};
use serde::{Deserialize, Serialize};
use std::collections::BTreeSet;
use std::fs::File;
use std::io::{BufRead, BufReader, BufWriter, Write};
use std::path::Path;

const MAX_UNKNOWN_VALUES: usize = 100;

#[derive(Deserialize)]
struct Header {
    columns: Vec<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, PartialOrd, Ord, Serialize)]
pub struct UnknownValue {
    pub dataset: &'static str,
    pub column: String,
    pub folded: String,
    pub raw: String,
}

pub struct Scan {
    pub rows: u64,
    /// False when the header is unusable; cross-file checks would only add noise then.
    pub usable: bool,
}

pub struct Target<'a> {
    pub dataset: &'static str,
    pub contract: &'a Contract,
    /// Constant leading COPY fields: tenant, loan type, version.
    pub prefix: &'a str,
}

pub fn scan(
    target: &Target<'_>,
    input: &Path,
    output: &Path,
    issues: &mut Issues,
    unknown: &mut BTreeSet<UnknownValue>,
    mut on_row: impl FnMut(&mut Issues, u64, &[Value]),
) -> Result<Scan, String> {
    let Target { dataset, contract, prefix } = *target;
    let io = |e: std::io::Error| format!("{dataset}: {e}");
    let mut reader = BufReader::with_capacity(1 << 20, File::open(input).map_err(io)?);
    let mut writer = BufWriter::with_capacity(1 << 20, File::create(output).map_err(io)?);
    let mut buffer = String::new();

    reader.read_line(&mut buffer).map_err(io)?;
    let header: Header = serde_json::from_str(&buffer).map_err(|e| format!("{dataset}: bad header: {e}"))?;
    let Some(positions) = map_columns(target, &header.columns, issues) else {
        return Ok(Scan { rows: 0, usable: false });
    };

    let mut rows = 0;
    let mut values = Vec::with_capacity(contract.columns.len());
    loop {
        buffer.clear();
        // The client has already checked the trailer and the row count.
        if reader.read_line(&mut buffer).map_err(io)? == 0 || buffer.starts_with('{') {
            break;
        }
        let cells: Vec<String> = serde_json::from_str(&buffer).map_err(|e| format!("{dataset}: bad row: {e}"))?;
        rows += 1;
        let line = rows + 1; // line 1 of the bank's file is the header
        let at = At { dataset, line: Some(line), column: None, raw: None };
        if cells.len() != header.columns.len() {
            issues.add(Code::RowWidthMismatch, at, || {
                format!("satırda {} alan, başlıkta {} alan var", cells.len(), header.columns.len())
            });
            continue;
        }
        values.clear();
        for (column, &position) in contract.columns.iter().zip(&positions) {
            let raw = cells.get(position).map_or("", String::as_str);
            let (value, problem) = normalize(column, raw);
            if let Some((code, message)) = problem {
                issues.add(code, At { column: Some(&column.name), raw: Some(raw), ..at }, || message);
                if code == Code::UnknownCategory && column.kind == Kind::Category && unknown.len() < MAX_UNKNOWN_VALUES
                {
                    unknown.insert(UnknownValue {
                        dataset,
                        column: column.name.clone(),
                        folded: crate::category::fold(raw),
                        raw: raw.trim().to_owned(),
                    });
                }
            }
            values.push(value);
        }
        on_row(issues, line, &values);
        // One error rejects the whole version, so there is no point in writing further rows.
        if !issues.has_errors {
            write_row(&mut writer, prefix, &values).map_err(io)?;
        }
    }
    writer.flush().map_err(io)?;
    if rows == 0 {
        let at = At { dataset, line: None, column: None, raw: None };
        issues.add(Code::EmptyDataset, at, || "dosyada başlık var ama satır yok".to_owned());
    }
    Ok(Scan { rows, usable: rows > 0 })
}

/// For every contract column its position in the file, or None if the file cannot be read.
fn map_columns(target: &Target<'_>, header: &[String], issues: &mut Issues) -> Option<Vec<usize>> {
    let names: Vec<String> = header.iter().map(|name| name.trim().to_lowercase()).collect();
    let at = |column| At { dataset: target.dataset, line: Some(1), column: Some(column), raw: None };
    let mut positions = Vec::new();
    for column in &target.contract.columns {
        let mut found = names.iter().enumerate().filter(|(_, name)| **name == column.name).map(|(i, _)| i);
        match (found.next(), found.next()) {
            (Some(position), None) => positions.push(position),
            (None, _) => issues.add(Code::MissingColumn, at(&column.name), || "kolon dosyada yok".to_owned()),
            _ => issues.add(Code::MissingColumn, at(&column.name), || "kolon birden fazla kez geçiyor".to_owned()),
        }
    }
    for name in &names {
        if !target.contract.columns.iter().any(|column| column.name == *name) {
            issues.add(Code::UnexpectedColumn, at(name), || "kolon sözleşmede yok, yok sayıldı".to_owned());
        }
    }
    (positions.len() == target.contract.columns.len()).then_some(positions)
}

/// Postgres COPY text format.
fn write_row(out: &mut impl Write, prefix: &str, values: &[Value]) -> std::io::Result<()> {
    out.write_all(prefix.as_bytes())?;
    for value in values {
        match value {
            Value::Null | Value::Invalid => out.write_all(b"\t\\N")?,
            Value::Number(number) => write!(out, "\t{number}")?,
            Value::Date(date) => write!(out, "\t{date}")?,
            // Control characters were rejected by `normalize`, so only the backslash is special.
            Value::Text(text) => write!(out, "\t{}", text.replace('\\', "\\\\"))?,
        }
    }
    out.write_all(b"\n")
}
