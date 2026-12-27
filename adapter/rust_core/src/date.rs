//! Dates: `YYYYMMDD`, `DD.MM.YYYY` and `YYYY-MM-DD`. Anything else is an error, never a guess.

use std::fmt;

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub struct Date {
    pub year: u16,
    pub month: u8,
    pub day: u8,
}

impl fmt::Display for Date {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{:04}-{:02}-{:02}", self.year, self.month, self.day)
    }
}

pub fn parse_date(value: &str) -> Option<Date> {
    if !value.is_ascii() {
        return None;
    }
    let bytes = value.as_bytes();
    let (year, month, day) = match (bytes.len(), bytes.get(2), bytes.get(4)) {
        (8, _, _) => (value.get(0..4)?, value.get(4..6)?, value.get(6..8)?),
        (10, Some(b'.'), _) if bytes.get(5) == Some(&b'.') => (value.get(6..10)?, value.get(3..5)?, value.get(0..2)?),
        (10, _, Some(b'-')) if bytes.get(7) == Some(&b'-') => (value.get(0..4)?, value.get(5..7)?, value.get(8..10)?),
        _ => return None,
    };
    let date = Date { year: digits(year)?, month: digits(month)? as u8, day: digits(day)? as u8 };
    // The year window catches placeholders such as 0001-01-01 and 9999-12-31.
    let valid = (1900..=2100).contains(&date.year) && date.day >= 1 && date.day <= days_in_month(date.year, date.month);
    valid.then_some(date)
}

fn digits(part: &str) -> Option<u16> {
    // `parse` alone would accept a leading '+'.
    part.bytes().all(|b| b.is_ascii_digit()).then(|| part.parse().ok())?
}

fn days_in_month(year: u16, month: u8) -> u8 {
    match month {
        1 | 3 | 5 | 7 | 8 | 10 | 12 => 31,
        4 | 6 | 9 | 11 => 30,
        2 if year.is_multiple_of(4) && (!year.is_multiple_of(100) || year.is_multiple_of(400)) => 29,
        2 => 28,
        _ => 0,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn accepts_the_three_formats() {
        for input in ["20240115", "15.01.2024", "2024-01-15"] {
            assert_eq!(parse_date(input).map(|d| d.to_string()).as_deref(), Some("2024-01-15"), "{input}");
        }
        assert!(parse_date("20240229").is_some());
    }

    #[test]
    fn rejects_impossible_or_ambiguous_dates() {
        for input in [
            "",
            "20250230",
            "20230229",
            "19000229",
            "20251301",
            "20250100",
            "03/04/2025",
            "2025/04/03",
            "3.4.2025",
            "2025-4-3",
            "00010101",
            "99991231",
            "2025-01-15T00:00",
            "+2250101",
            "2025.01.15",
            "1५.01.2024",
            "abcdefgh",
        ] {
            assert_eq!(parse_date(input), None, "{input}");
        }
    }
}
