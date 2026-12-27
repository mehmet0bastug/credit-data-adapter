//! One raw cell -> one typed value, according to its column contract.

use crate::category::fold;
use crate::contract::{Column, Kind};
use crate::date::{Date, parse_date};
use crate::issues::Code;
use crate::number::{NumberError, parse_amount, parse_decimal};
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
        return if column.required { fail(Code::RequiredEmpty, "zorunlu değer boş") } else { (Value::Null, None) };
    }
    let mut note = None;
    let number = match column.kind {
        Kind::Text => {
            if raw.chars().any(char::is_control) {
                return fail(Code::OutOfRange, "metinde kontrol karakteri var");
            }
            if column.max_length.is_some_and(|max| raw.chars().count() > max) {
                return fail(Code::OutOfRange, "metin izin verilenden uzun");
            }
            return (Value::Text(raw.to_owned()), None);
        }
        Kind::Category | Kind::Boolean => {
            return match column.aliases.get(&fold(raw)) {
                Some(code) => (Value::Text(code.clone()), None),
                None => {
                    let message = "değer bilinen hiçbir kategoriyle eşleşmiyor, UNKNOWN sayıldı".to_owned();
                    (Value::Text("UNKNOWN".to_owned()), Some((Code::UnknownCategory, message)))
                }
            };
        }
        Kind::Date => {
            return match parse_date(raw) {
                Some(date) => (Value::Date(date), None),
                None => {
                    fail(Code::InvalidDate, "YYYYAAGG, GG.AA.YYYY veya YYYY-AA-GG biçiminde geçerli bir tarih değil")
                }
            };
        }
        Kind::RatePercent => parse_rate(raw).map(|rate| {
            if rate.assumed_fraction {
                note = Some((Code::RateAssumedFraction, "1'den küçük birimsiz oran kesir olarak okundu".to_owned()));
            }
            rate.value
        }),
        Kind::Integer => parse_amount(raw).and_then(|n| if n.is_integer() { Ok(n) } else { Err(NumberError::Invalid) }),
        Kind::Money => parse_amount(raw),
        Kind::Fraction => parse_decimal(raw).ok_or(NumberError::Invalid),
    };
    let number = match number {
        Ok(number) => number,
        Err(NumberError::Invalid) => return fail(Code::InvalidNumber, "bu kolon için geçerli bir sayı değil"),
        Err(NumberError::Ambiguous) => {
            return fail(Code::AmbiguousNumber, "ayraç binlik mi ondalık mı belli değil (28370 veya 28.37 gibi yazın)");
        }
    };
    if column.min.is_some_and(|min| number < min) || column.max.is_some_and(|max| number > max) {
        return fail(Code::OutOfRange, "değer izin verilen aralığın dışında");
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
        let money = "name='m'\ntype='money'\nrequired=true\nmin=0";
        let fraction = "name='f'\ntype='fraction'\nrequired=true\nmin=0\nmax=1";
        for (definition, raw, expected) in [
            (int, "12", None),
            (int, "12.0", None),
            (int, "", Some(Code::RequiredEmpty)),
            (int, "   ", Some(Code::RequiredEmpty)),
            (int, "1.5", Some(Code::InvalidNumber)),
            (int, "1.000", Some(Code::AmbiguousNumber)),
            (money, "28.370", Some(Code::AmbiguousNumber)),
            (money, "28,37", None),
            (fraction, "1.000", None),
            (rate, "1.850 bps", Some(Code::AmbiguousNumber)),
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
