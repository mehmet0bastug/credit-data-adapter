//! One raw cell -> one typed value, according to its column contract.

use crate::category::fold;
use crate::contract::{Column, Kind};
use crate::date::{Date, parse_date};
use crate::issues::Code;
use crate::number::parse_decimal;
use crate::rate::parse_rate;
use rust_decimal::Decimal;

#[derive(Debug, Clone, PartialEq)]
pub enum Value {
    Null,
    /// Already reported; later checks must skip it instead of reporting it twice.
    Invalid,
    Text(String),
    Number(Decimal),
    Date(Date),
}

impl Value {
    pub fn number(&self) -> Option<Decimal> {
        if let Value::Number(n) = self { Some(*n) } else { None }
    }

    pub fn date(&self) -> Option<Date> {
        if let Value::Date(d) = self { Some(*d) } else { None }
    }

    pub fn text(&self) -> Option<&str> {
        if let Value::Text(t) = self { Some(t) } else { None }
    }
}

/// Returns the value and, if something is wrong or noteworthy, one code with its message.
pub fn normalize(column: &Column, raw: &str) -> (Value, Option<(Code, String)>) {
    let fail = |code, message: &str| (Value::Invalid, Some((code, message.to_owned())));
    let raw = raw.trim();
    if raw.is_empty() {
        return if column.required {
            fail(Code::RequiredEmpty, "required value is empty")
        } else {
            (Value::Null, None)
        };
    }
    let mut note = None;
    let number = match column.kind {
        Kind::Text => {
            if raw.chars().any(char::is_control) {
                return fail(Code::OutOfRange, "text contains control characters");
            }
            if column.max_length.is_some_and(|max| raw.chars().count() > max) {
                return fail(Code::OutOfRange, "text is longer than allowed");
            }
            return (Value::Text(raw.to_owned()), None);
        }
        Kind::Category | Kind::Boolean => {
            return match column.aliases.get(&fold(raw)) {
                Some(code) => (Value::Text(code.clone()), None),
                None => {
                    let message = "value matches no known category, treated as UNKNOWN".to_owned();
                    (Value::Text("UNKNOWN".to_owned()), Some((Code::UnknownCategory, message)))
                }
            };
        }
        Kind::Date => {
            return match parse_date(raw) {
                Some(date) => (Value::Date(date), None),
                None => fail(Code::InvalidDate, "not a valid YYYYMMDD, DD.MM.YYYY or YYYY-MM-DD date"),
            };
        }
        Kind::RatePercent => parse_rate(raw).map(|rate| {
            if rate.assumed_fraction {
                note =
                    Some((Code::RateAssumedFraction, "rate below 1 without a unit was read as a fraction".to_owned()));
            }
            rate.value
        }),
        Kind::Integer => parse_decimal(raw).filter(Decimal::is_integer),
        Kind::Money | Kind::Fraction => parse_decimal(raw),
    };
    let Some(number) = number else {
        return fail(Code::InvalidNumber, "not a valid number for this column");
    };
    if column.min.is_some_and(|min| number < min) || column.max.is_some_and(|max| number > max) {
        return fail(Code::OutOfRange, "value is outside the allowed range");
    }
    (Value::Number(number), note)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn column(definition: &str) -> Column {
        let mut column: Column = toml::from_str(definition).unwrap_or_else(|e| unreachable!("{e}"));
        column.aliases = [("k".to_owned(), "CLOSED".to_owned())].into();
        column
    }

    fn code(definition: &str, raw: &str) -> Option<Code> {
        normalize(&column(definition), raw).1.map(|(code, _)| code)
    }

    #[test]
    fn reports_the_right_code() {
        let int = "name='n'\ntype='integer'\nrequired=true\nmin=1\nmax=12";
        let text = "name='t'\ntype='text'\nrequired=false\nmax_length=3";
        let rate = "name='r'\ntype='rate_percent'\nrequired=true\nmin=0\nmax=1";
        let cat = "name='c'\ntype='category'\nrequired=true";
        for (definition, raw, expected) in [
            (int, "12", None),
            (int, "12.0", None),
            (int, "", Some(Code::RequiredEmpty)),
            (int, "   ", Some(Code::RequiredEmpty)),
            (int, "1.5", Some(Code::InvalidNumber)),
            (int, "0", Some(Code::OutOfRange)),
            (int, "13", Some(Code::OutOfRange)),
            (text, "", None),
            (text, "abcd", Some(Code::OutOfRange)),
            (text, "a\0b", Some(Code::OutOfRange)),
            (rate, "100", None),
            (rate, "100.01", Some(Code::OutOfRange)),
            (rate, "-1", Some(Code::OutOfRange)),
            (rate, "0.5", Some(Code::RateAssumedFraction)),
            (cat, " K ", None),
            (cat, "KPL", Some(Code::UnknownCategory)),
        ] {
            assert_eq!(code(definition, raw), expected, "{raw:?}");
        }
    }

    #[test]
    fn unknown_category_is_marked() {
        let (value, _) = normalize(&column("name='c'\ntype='category'\nrequired=true"), "KPL");
        assert_eq!(value, Value::Text("UNKNOWN".to_owned()));
    }
}
