//! Issue collection: exact totals per code, a bounded number of details.

use serde::Serialize;
use std::collections::BTreeMap;

pub const MAX_DETAILS: usize = 1000;
const MAX_RAW_CHARS: usize = 200;

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize)]
#[serde(rename_all = "UPPERCASE")]
pub enum Severity {
    Error,
    Warning,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum Code {
    MissingColumn,
    RowWidthMismatch,
    EmptyDataset,
    RequiredEmpty,
    InvalidDate,
    InvalidNumber,
    AmbiguousNumber,
    OutOfRange,
    UnknownCategory,
    DuplicateLoan,
    DuplicateInstallment,
    OrphanPayment,
    MaturityBeforeStart,
    InstallmentCountMismatch,
    OutstandingGtTotal,
    ZeroTotalInstallments,
    BalanceGtOriginal,
    PlanRowsMismatch,
    PaidCountMismatch,
    ActiveWithZeroPrincipal,
    CreditWithoutPlan,
    UnexpectedColumn,
    RateAssumedFraction,
}

impl Code {
    pub fn severity(self) -> Severity {
        if self < Code::InstallmentCountMismatch { Severity::Error } else { Severity::Warning }
    }
}

#[derive(Debug, Clone, Serialize)]
pub struct Issue {
    pub dataset: &'static str,
    pub severity: Severity,
    pub code: Code,
    pub line: Option<u64>,
    pub column: Option<String>,
    pub raw_value: Option<String>,
    /// Shown to bank staff in the web app, therefore in Turkish. Code is what programs should use.
    pub message: String,
}

#[derive(Debug, Serialize)]
pub struct Count {
    pub dataset: &'static str,
    pub severity: Severity,
    pub code: Code,
    pub total: u64,
}

#[derive(Default)]
pub struct Issues {
    // Ordered by severity first, so errors get their details before warnings.
    buckets: BTreeMap<(Severity, &'static str, Code), (u64, Vec<Issue>)>,
    pub has_errors: bool,
}

/// Where an issue was seen.
#[derive(Clone, Copy)]
pub struct At<'a> {
    pub dataset: &'static str,
    pub line: Option<u64>,
    pub column: Option<&'a str>,
    pub raw: Option<&'a str>,
}

impl<'a> At<'a> {
    pub fn cell(dataset: &'static str, line: u64, column: &'a str, raw: Option<&'a str>) -> Self {
        At { dataset, line: Some(line), column: Some(column), raw }
    }
}

impl Issues {
    pub fn add(&mut self, code: Code, at: At<'_>, message: impl FnOnce() -> String) {
        let severity = code.severity();
        self.has_errors |= severity == Severity::Error;
        let (total, details) = self.buckets.entry((severity, at.dataset, code)).or_default();
        *total += 1;
        if details.len() < MAX_DETAILS {
            details.push(Issue {
                dataset: at.dataset,
                severity,
                code,
                line: at.line,
                column: at.column.map(str::to_owned),
                raw_value: at.raw.map(printable),
                message: message(),
            });
        }
    }

    pub fn counts(&self) -> Vec<Count> {
        let entries = self.buckets.iter();
        entries.map(|(&(severity, dataset, code), &(total, _))| Count { dataset, severity, code, total }).collect()
    }

    /// Errors first, then warnings; within a severity the codes take turns, so one
    /// noisy code cannot hide the examples of all the others.
    pub fn details(&self) -> Vec<Issue> {
        let mut selected = Vec::new();
        for severity in [Severity::Error, Severity::Warning] {
            let buckets: Vec<_> = self.buckets.iter().filter(|(key, _)| key.0 == severity).collect();
            for turn in 0..MAX_DETAILS {
                for (_, (_, details)) in &buckets {
                    if selected.len() < MAX_DETAILS {
                        selected.extend(details.get(turn).cloned());
                    }
                }
            }
        }
        selected
    }
}

/// Raw values are stored and shown to people: bounded, and without control characters (Postgres rejects NUL).
fn printable(raw: &str) -> String {
    raw.chars().take(MAX_RAW_CHARS).map(|c| if c.is_control() { '\u{fffd}' } else { c }).collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn totals_are_exact_and_details_are_shared() {
        let mut issues = Issues::default();
        let at = At { dataset: "credits", line: None, column: None, raw: Some("a\0b") };
        for _ in 0..5000 {
            issues.add(Code::BalanceGtOriginal, at, String::new);
        }
        issues.add(Code::OutstandingGtTotal, at, String::new);
        assert!(!issues.has_errors);
        issues.add(Code::InvalidDate, at, String::new);
        assert!(issues.has_errors);
        assert_eq!(issues.counts().iter().map(|c| c.total).sum::<u64>(), 5002);
        let details = issues.details();
        assert_eq!(details.len(), MAX_DETAILS);
        assert_eq!(details.first().map(|i| i.code), Some(Code::InvalidDate));
        assert!(details.iter().any(|i| i.code == Code::OutstandingGtTotal));
        assert_eq!(details.first().and_then(|i| i.raw_value.as_deref()), Some("a\u{fffd}b"));
    }
}
