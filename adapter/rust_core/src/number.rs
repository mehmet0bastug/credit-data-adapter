//! Decimal numbers. Always `rust_decimal`, never f64: money must not pick up binary rounding.

use rust_decimal::Decimal;

/// A single comma or dot is the decimal separator; with both, the last one is.
/// Thousands separators must split the integer part into groups of three.
pub fn parse_decimal(value: &str) -> Option<Decimal> {
    let (negative, body) = match value.strip_prefix('-') {
        Some(rest) => (true, rest),
        None => (false, value.strip_prefix('+').unwrap_or(value)),
    };
    if !body.starts_with(|c: char| c.is_ascii_digit()) || !body.ends_with(|c: char| c.is_ascii_digit()) {
        return None;
    }
    let commas = body.matches(',').count();
    let dots = body.matches('.').count();
    let (integer, fraction, thousands) = match (commas, dots) {
        (0, 0) => (body, "", None),
        (1, 0) => split(body, ',', None)?,
        (0, 1) => split(body, '.', None)?,
        (_, 0) => (body, "", Some(',')),
        (0, _) => (body, "", Some('.')),
        _ if body.rfind(',') > body.rfind('.') => split(body, ',', Some('.'))?,
        _ => split(body, '.', Some(','))?,
    };
    let integer = match thousands {
        Some(separator) => ungroup(integer, separator)?,
        None => integer.to_owned(),
    };
    let all_digits = integer.bytes().chain(fraction.bytes()).all(|b| b.is_ascii_digit());
    if !all_digits {
        return None;
    }
    // `from_str_exact` fails instead of rounding when the value does not fit.
    let mut number = Decimal::from_str_exact(&format!("{integer}.{fraction}0")).ok()?.normalize();
    number.set_sign_negative(negative && !number.is_zero());
    Some(number)
}

type Parts<'a> = (&'a str, &'a str, Option<char>);

fn split(body: &str, decimal: char, thousands: Option<char>) -> Option<Parts<'_>> {
    let (integer, fraction) = body.rsplit_once(decimal)?;
    Some((integer, fraction, thousands))
}

fn ungroup(integer: &str, separator: char) -> Option<String> {
    let mut groups = integer.split(separator);
    let first = groups.next()?;
    let valid = (1..=3).contains(&first.len()) && groups.all(|group| group.len() == 3);
    valid.then(|| integer.replace(separator, ""))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_separators() {
        for (input, expected) in [
            ("0", "0"),
            ("-0", "0"),
            ("28370", "28370"),
            ("785.08", "785.08"),
            ("785,08", "785.08"),
            ("1.234,56", "1234.56"),
            ("1,234.56", "1234.56"),
            ("1.234.567", "1234567"),
            ("1,234,567.8", "1234567.8"),
            ("1,234", "1.234"),
            ("-12,5", "-12.5"),
            ("+7", "7"),
            ("12345678901234567890.12", "12345678901234567890.12"),
        ] {
            assert_eq!(parse_decimal(input).map(|d| d.to_string()).as_deref(), Some(expected), "{input}");
        }
    }

    #[test]
    fn rejects_garbage() {
        for input in [
            "",
            "-",
            ".",
            "1.",
            ".5",
            "1e5",
            "NaN",
            "inf",
            "12 345",
            "1.23,456.7",
            "12.34,5",
            "1,23,456",
            "₺5",
            "--1",
            "٣",
            "1.2.3",
            "99999999999999999999999999999999",
        ] {
            assert_eq!(parse_decimal(input), None, "{input}");
        }
    }
}
