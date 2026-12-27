//! Decimal numbers. Always `rust_decimal`, never f64: money must not pick up binary rounding.

use rust_decimal::Decimal;

#[derive(Debug, PartialEq)]
pub enum NumberError {
    Invalid,
    /// "28.370" is 28370 in one file and 28.37 in another.
    Ambiguous,
}

/// For columns where thousands are plausible: refuses to guess what a lone separator means.
pub fn parse_amount(value: &str) -> Result<Decimal, NumberError> {
    if is_ambiguous(value) {
        return Err(NumberError::Ambiguous);
    }
    parse_decimal(value).ok_or(NumberError::Invalid)
}

/// One separator with exactly three digits after it, and before it a group that could precede thousands:
/// one to three digits without a leading zero. "0.185" and "1234.567" can only be decimals.
fn is_ambiguous(value: &str) -> bool {
    let digits = |part: &str| part.bytes().all(|b| b.is_ascii_digit());
    let body = value.strip_prefix(['-', '+']).unwrap_or(value);
    body.split_once([',', '.']).is_some_and(|(integer, rest)| {
        rest.len() == 3
            && (1..=3).contains(&integer.len())
            && !integer.starts_with('0')
            && digits(integer)
            && digits(rest)
    })
}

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
    fn refuses_to_guess_a_lone_thousands_separator() {
        for input in ["28.370", "28,370", "1.000", "999,999", "-28.370", "+1,234"] {
            assert_eq!(parse_amount(input), Err(NumberError::Ambiguous), "{input}");
        }
        for (input, expected) in [
            ("0.185", "0.185"),
            ("0,185", "0.185"),
            ("785.08", "785.08"),
            ("1.2345", "1.2345"),
            ("1234.567", "1234.567"),
            ("1.234,56", "1234.56"),
            ("1,234.567", "1234.567"),
            ("1.234.567", "1234567"),
            ("28370", "28370"),
        ] {
            assert_eq!(parse_amount(input).map(|d| d.to_string()), Ok(expected.to_owned()), "{input}");
        }
        for input in ["1.23a", "a.123", ".123", "1.", "1.٣٣", ""] {
            assert_eq!(parse_amount(input), Err(NumberError::Invalid), "{input}");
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
