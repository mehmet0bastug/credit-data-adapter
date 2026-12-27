//! Category folding: comparison must not depend on case, Turkish letters or Unicode form.

use std::collections::HashMap;
use unicode_normalization::UnicodeNormalization;

pub fn fold(value: &str) -> String {
    let composed: String = value.nfkc().collect();
    let mut folded = String::with_capacity(composed.len());
    for c in composed.trim().chars() {
        match c {
            // Plain to_lowercase() turns 'İ' into two characters and keeps 'ı' apart from 'i'.
            'İ' | 'I' | 'ı' | 'i' => folded.push('i'),
            'ş' | 'Ş' => folded.push('s'),
            'ç' | 'Ç' => folded.push('c'),
            'ğ' | 'Ğ' => folded.push('g'),
            'ö' | 'Ö' => folded.push('o'),
            'ü' | 'Ü' => folded.push('u'),
            '\u{307}' => {} // combining dot left over from an earlier lowercasing of 'İ'
            other => folded.extend(other.to_lowercase()),
        }
    }
    folded
}

/// Folded alias -> standard code, for one column.
pub type Aliases = HashMap<String, String>;

pub fn build_aliases(codes: &HashMap<String, Vec<String>>) -> Aliases {
    let pairs = codes.iter();
    pairs.flat_map(|(code, aliases)| aliases.iter().map(move |alias| (fold(alias), code.clone()))).collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn folds_turkish_letters() {
        for (input, expected) in [
            ("KAPALI", "kapali"),
            ("Kapalı", "kapali"),
            (" kapali ", "kapali"),
            ("AKTİF", "aktif"),
            ("aktif", "aktif"),
            ("AKTI\u{307}F", "aktif"),
            ("akti\u{307}f", "aktif"),
            ("Ödendi", "odendi"),
            ("O\u{308}dendi", "odendi"),
            ("ＰＡＩＤ", "paid"),
            ("AÇIK", "acik"),
        ] {
            assert_eq!(fold(input), expected, "{input}");
        }
    }
}
