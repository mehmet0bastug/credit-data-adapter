//! Both files of one version: row checks, key checks and cross-file checks.

use crate::contract::{Contract, ExtraMappings};
use crate::field::Value;
use crate::issues::{At, Code, Count, Issue, Issues};
use crate::scan::{Target, UnknownValue, scan};
use rust_decimal::Decimal;
use rust_decimal::prelude::ToPrimitive;
use serde::{Deserialize, Serialize};
use std::collections::{BTreeSet, HashMap, HashSet};
use std::path::PathBuf;

#[derive(Deserialize)]
pub struct Request {
    pub tenant_id: String,
    pub loan_type: String,
    pub version: i64,
    pub credits: Files,
    pub payments: Files,
    #[serde(default)]
    pub extra_mappings: ExtraMappings,
}

#[derive(Deserialize)]
pub struct Files {
    /// Text of the TOML contract.
    pub contract: String,
    pub input: PathBuf,
    pub output: PathBuf,
}

#[derive(Serialize)]
pub struct Report {
    pub credit_rows: u64,
    pub payment_rows: u64,
    pub has_errors: bool,
    pub counts: Vec<Count>,
    pub issues: Vec<Issue>,
    pub unknown_values: BTreeSet<UnknownValue>,
}

/// What stays in memory per credit.
struct Credit {
    line: u64,
    total: Option<Decimal>,
    paid: Option<Decimal>,
    plan_rows: u32,
    closed_rows: u32,
}

pub fn process(request: &Request) -> Result<Report, String> {
    let mut issues = Issues::default();
    let mut unknown = BTreeSet::new();
    let prefix = format!("{}\t{}\t{}", request.tenant_id, request.loan_type, request.version);
    let mut credits: Vec<Credit> = Vec::new();
    let mut index: HashMap<Box<str>, u32> = HashMap::new();

    let contract = Contract::parse(&request.credits.contract, &request.extra_mappings)?;
    let loan = contract.position("loan_account_number")?;
    let total = contract.position("total_installment_count")?;
    let outstanding = contract.position("outstanding_installment_count")?;
    let paid = contract.position("paid_installment_count")?;
    let original = contract.position("original_loan_amount")?;
    let balance = contract.position("outstanding_principal_balance")?;
    let start = contract.position("loan_start_date")?;
    let maturity = contract.position("final_maturity_date")?;
    let target = Target { dataset: "credits", contract: &contract, prefix: &prefix };
    let files = &request.credits;
    let credit_scan = scan(&target, &files.input, &files.output, &mut issues, &mut unknown, |issues, line, row| {
        let number = |position: usize| row.get(position).and_then(Value::number);
        let date = |position: usize| row.get(position).and_then(Value::date);

        if let (Some(start), Some(maturity)) = (date(start), date(maturity))
            && maturity < start
        {
            let raw = maturity.to_string();
            issues.add(Code::MaturityBeforeStart, At::cell("credits", line, "final_maturity_date", Some(&raw)), || {
                format!("maturity is before the loan start date {start}")
            });
        }
        if let (Some(total), Some(outstanding), Some(paid)) = (number(total), number(outstanding), number(paid)) {
            let raw = total.to_string();
            let at_total = At::cell("credits", line, "total_installment_count", Some(&raw));
            if total != outstanding + paid {
                issues.add(Code::InstallmentCountMismatch, at_total, || {
                    format!("total {total} is not outstanding {outstanding} + paid {paid}")
                });
            }
            if outstanding > total {
                let raw = outstanding.to_string();
                issues.add(
                    Code::OutstandingGtTotal,
                    At::cell("credits", line, "outstanding_installment_count", Some(&raw)),
                    || format!("outstanding {outstanding} is more than total {total}"),
                );
            }
            if total.is_zero() {
                issues.add(Code::ZeroTotalInstallments, at_total, || "total installment count is 0".to_owned());
            }
        }
        if let (Some(original), Some(balance)) = (number(original), number(balance))
            && balance > original
        {
            let raw = balance.to_string();
            issues.add(
                Code::BalanceGtOriginal,
                At::cell("credits", line, "outstanding_principal_balance", Some(&raw)),
                || format!("balance {balance} is more than the original amount {original}"),
            );
        }
        // Rows with bad fields are indexed too; otherwise their payments would look like orphans.
        if let Some(key) = row.get(loan).and_then(Value::text) {
            if index.contains_key(key) {
                let at = At::cell("credits", line, "loan_account_number", Some(key));
                issues.add(Code::DuplicateLoan, at, || "loan number appears more than once".to_owned());
            } else {
                index.insert(key.into(), credits.len() as u32);
                credits.push(Credit { line, total: number(total), paid: number(paid), plan_rows: 0, closed_rows: 0 });
            }
        }
    })?;

    let contract = Contract::parse(&request.payments.contract, &request.extra_mappings)?;
    let loan = contract.position("loan_account_number")?;
    let installment = contract.position("installment_number")?;
    let status = contract.position("installment_status")?;
    let principal = contract.position("remaining_principal")?;
    let target = Target { dataset: "payments", contract: &contract, prefix: &prefix };
    let files = &request.payments;
    let mut seen: HashSet<(u32, u32)> = HashSet::new();
    let payment_scan = scan(&target, &files.input, &files.output, &mut issues, &mut unknown, |issues, line, row| {
        let status = row.get(status).and_then(Value::text);
        let principal = row.get(principal).and_then(Value::number);
        if status == Some("ACTIVE") && principal.is_some_and(|p| p.is_zero()) {
            issues.add(
                Code::ActiveWithZeroPrincipal,
                At::cell("payments", line, "remaining_principal", Some("0")),
                || "installment is ACTIVE but no principal remains".to_owned(),
            );
        }
        let Some(key) = row.get(loan).and_then(Value::text).filter(|_| credit_scan.usable) else {
            return;
        };
        let found = index.get(key).copied();
        let Some((position, credit)) = found.and_then(|p| credits.get_mut(p as usize).map(|credit| (p, credit))) else {
            issues.add(Code::OrphanPayment, At::cell("payments", line, "loan_account_number", Some(key)), || {
                "payment belongs to no credit in this version".to_owned()
            });
            return;
        };
        credit.plan_rows += 1;
        credit.closed_rows += u32::from(status == Some("CLOSED"));
        let number = row.get(installment).and_then(Value::number).and_then(|n| n.to_u32());
        if let Some(number) = number.filter(|&number| !seen.insert((position, number))) {
            let raw = number.to_string();
            issues.add(
                Code::DuplicateInstallment,
                At::cell("payments", line, "installment_number", Some(&raw)),
                || "this installment of the loan appears more than once".to_owned(),
            );
        }
    })?;

    if credit_scan.usable && payment_scan.usable {
        for credit in &credits {
            check_plan(credit, &mut issues);
        }
    }
    Ok(Report {
        credit_rows: credit_scan.rows,
        payment_rows: payment_scan.rows,
        has_errors: issues.has_errors,
        counts: issues.counts(),
        issues: issues.details(),
        unknown_values: unknown,
    })
}

fn check_plan(credit: &Credit, issues: &mut Issues) {
    let at = At { dataset: "credits", line: Some(credit.line), column: None, raw: None };
    if credit.plan_rows == 0 {
        issues.add(Code::CreditWithoutPlan, at, || "credit has no row in the payment plan".to_owned());
        return;
    }
    if let Some(total) = credit.total.filter(|&total| total != Decimal::from(credit.plan_rows)) {
        let raw = total.to_string();
        let at = At { column: Some("total_installment_count"), raw: Some(&raw), ..at };
        issues.add(Code::PlanRowsMismatch, at, || {
            format!("payment plan has {} rows, total installment count is {total}", credit.plan_rows)
        });
    }
    if let Some(paid) = credit.paid.filter(|&paid| paid != Decimal::from(credit.closed_rows)) {
        let raw = paid.to_string();
        let at = At { column: Some("paid_installment_count"), raw: Some(&raw), ..at };
        issues.add(Code::PaidCountMismatch, at, || {
            format!("payment plan has {} CLOSED rows, paid installment count is {paid}", credit.closed_rows)
        });
    }
}
