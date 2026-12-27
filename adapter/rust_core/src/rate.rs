//! Rates become decimal fractions: 18.5% = 0.185.

use crate::number::parse_decimal;
use rust_decimal::Decimal;

#[derive(Debug, PartialEq)]
pub struct Rate {
    pub value: Decimal,
    /// The input had no unit and was read as a fraction; reported as a warning.
    pub assumed_fraction: bool,
}

pub fn parse_rate(value: &str) -> Option<Rate> {
    let explicit = |number: &str, scale: u32| {
        let value = shift(parse_decimal(number.trim())?, scale)?;
        Some(Rate { value, assumed_fraction: false })
    };
    let lower = value.to_ascii_lowercase();
    if let Some(number) = lower.strip_suffix("bps") {
        return explicit(number, 4);
    }
    if let Some(number) = lower.strip_suffix('%').or_else(|| lower.strip_prefix('%')) {
        return explicit(number, 2);
    }
    // No unit: from 1 upwards it is percentage points, between 0 and 1 it is already a fraction.
    let number = parse_decimal(value)?;
    if number > Decimal::ZERO && number < Decimal::ONE {
        return Some(Rate { value: number, assumed_fraction: true });
    }
    Some(Rate { value: shift(number, 2)?, assumed_fraction: false })
}

/// Exact division by 10^places.
fn shift(mut number: Decimal, places: u32) -> Option<Decimal> {
    number.set_scale(number.scale() + places).ok()?;
    Some(number.normalize())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn converts_every_notation() {
        for (input, expected, assumed) in [
            ("18.5%", "0.185", false),
            ("%18,5", "0.185", false),
            ("18,5 %", "0.185", false),
            ("1850 bps", "0.185", false),
            ("1850BPS", "0.185", false),
            ("18.5", "0.185", false),
            ("0.185", "0.185", true),
            ("0,185", "0.185", true),
            ("0.5%", "0.005", false),
            ("0.9999", "0.9999", true),
            ("1", "0.01", false),
            ("1.0", "0.01", false),
            ("0", "0", false),
            ("100", "1", false),
            ("-5", "-0.05", false),
        ] {
            let rate = parse_rate(input);
            let got = rate.as_ref().map(|r| (r.value.to_string(), r.assumed_fraction));
            assert_eq!(got, Some((expected.to_owned(), assumed)), "{input}");
        }
    }

    #[test]
    fn rejects_garbage() {
        for input in ["", "%", "bps", "%5%", "18.5 pct", "18.5%%", "abc", "1850 bps%"] {
            assert_eq!(parse_rate(input), None, "{input}");
        }
    }
}
