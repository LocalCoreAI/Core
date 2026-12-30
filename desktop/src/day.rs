//! Local calendar days for chat groups. The backend stores UTC timestamps.

type Stamp = (i64, u32, u32, u32, u32);

fn parse(utc: &str) -> Option<Stamp> {
    let part = |range: std::ops::Range<usize>| utc.get(range)?.parse().ok();
    let stamp = (
        utc.get(..4)?.parse().ok()?,
        part(5..7)?,
        part(8..10)?,
        part(11..13)?,
        part(14..16)?,
    );
    ((1..=12).contains(&stamp.1) && (1..=31).contains(&stamp.2)).then_some(stamp)
}

/// Days since 1970-01-01 in the proleptic Gregorian calendar.
fn number(year: i64, month: u32, day: u32) -> i64 {
    let year = year - i64::from(month <= 2);
    let era = year.div_euclid(400);
    let within = year.rem_euclid(400);
    let shifted = i64::from((month + 9) % 12);
    let of_year = (153 * shifted + 2) / 5 + i64::from(day) - 1;
    era * 146_097 + within * 365 + within / 4 - within / 100 + of_year - 719_468
}

/// Uses the Windows rules for that date, so chats from the other side of a
/// daylight saving change keep their own offset.
#[cfg(windows)]
fn clock((year, month, day, hour, minute): Stamp) -> Option<Stamp> {
    #[repr(C)]
    #[derive(Default)]
    struct SystemTime([u16; 8]);
    #[link(name = "kernel32")]
    unsafe extern "system" {
        fn SystemTimeToTzSpecificLocalTimeEx(
            zone: *const std::ffi::c_void,
            utc: *const SystemTime,
            local: *mut SystemTime,
        ) -> i32;
    }
    let utc = SystemTime([
        year.try_into().ok()?,
        month as u16,
        0,
        day as u16,
        hour as u16,
        minute as u16,
        0,
        0,
    ]);
    let mut out = SystemTime::default();
    // SAFETY: both pointers refer to live SYSTEMTIME-sized values. A null zone means the current one.
    let ok = unsafe { SystemTimeToTzSpecificLocalTimeEx(std::ptr::null(), &utc, &mut out) };
    (ok != 0).then(|| (out.0[0].into(), out.0[1].into(), out.0[3].into(), out.0[4].into(), out.0[5].into()))
}

#[cfg(not(windows))]
fn clock(stamp: Stamp) -> Option<Stamp> {
    Some(stamp)
}

fn local(stamp: Stamp) -> Option<(i64, u32, u32)> {
    clock(stamp).map(|(year, month, day, _, _)| (year, month, day))
}

fn name((year, month, day): (i64, u32, u32), today: i64, this_year: i64) -> String {
    const MONTHS: [&str; 12] = [
        "January",
        "February",
        "March",
        "April",
        "May",
        "June",
        "July",
        "August",
        "September",
        "October",
        "November",
        "December",
    ];
    match today - number(year, month, day) {
        ..=0 => "Today".into(),
        1 => "Yesterday".into(),
        2..=7 => "Previous 7 days".into(),
        _ => {
            let month = MONTHS[month as usize - 1];
            if year == this_year {
                month.into()
            } else {
                format!("{month} {year}")
            }
        }
    }
}

/// Civil date for a day number. Inverse of `number`.
fn civil(days: i64) -> (i64, u32, u32) {
    let shifted = days + 719_468;
    let era = shifted.div_euclid(146_097);
    let of_era = shifted.rem_euclid(146_097);
    let year = (of_era - of_era / 1460 + of_era / 36_524 - of_era / 146_096) / 365;
    let of_year = of_era - (365 * year + year / 4 - year / 100);
    let month = (5 * of_year + 2) / 153;
    let day = (of_year - (153 * month + 2) / 5 + 1) as u32;
    let month = if month < 10 { month + 3 } else { month - 9 } as u32;
    (year + era * 400 + i64::from(month <= 2), month, day)
}

/// Today as a local date.
pub fn today() -> (i64, u32, u32) {
    let seconds = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs();
    let (year, month, day) = civil((seconds / 86_400) as i64);
    let (hour, minute) = ((seconds / 3600 % 24) as u32, (seconds / 60 % 60) as u32);
    local((year, month, day, hour, minute)).unwrap_or((year, month, day))
}

/// The last days up to today, oldest first, as "2026-12-29".
pub fn last_days(count: i64) -> Vec<String> {
    let (year, month, day) = self::today();
    let today = number(year, month, day);
    (0..count)
        .rev()
        .map(|back| {
            let (year, month, day) = civil(today - back);
            format!("{year:04}-{month:02}-{day:02}")
        })
        .collect()
}

/// The hour on this PC's clock, from 0 to 23.
pub fn hour() -> Option<u8> {
    let seconds = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .ok()?
        .as_secs();
    let (year, month, day) = civil((seconds / 86_400) as i64);
    let utc = (year, month, day, (seconds / 3600 % 24) as u32, (seconds / 60 % 60) as u32);
    clock(utc).map(|(_, _, _, hour, _)| hour as u8)
}

/// A moment in local time, such as "2026-12-29 17:05".
pub fn stamp(seconds: u64) -> String {
    let (year, month, day) = civil((seconds / 86_400) as i64);
    let utc = (year, month, day, (seconds / 3600 % 24) as u32, (seconds / 60 % 60) as u32);
    let (year, month, day, hour, minute) = clock(utc).unwrap_or(utc);
    format!("{year}-{month:02}-{day:02} {hour:02}:{minute:02}")
}

/// Heading for a chat last changed at an ISO 8601 UTC time.
pub fn heading(utc: &str, today: (i64, u32, u32)) -> Option<String> {
    let date = local(parse(utc)?)?;
    Some(name(date, number(today.0, today.1, today.2), today.0))
}

#[test]
fn chat_day_headings() {
    for days in [-1, 0, 59, 60, 11_016, 20_818, 47_540] {
        let (y, m, d) = civil(days);
        assert_eq!(number(y, m, d), days);
    }
    assert_eq!(number(2026, 12, 27), 20_814);
    let today = number(2027, 1, 3);
    for (date, label) in [
        ((2027, 1, 4), "Today"),
        ((2027, 1, 3), "Today"),
        ((2027, 1, 2), "Yesterday"),
        ((2026, 12, 27), "Previous 7 days"),
        ((2026, 12, 26), "December 2026"),
    ] {
        assert_eq!(name(date, today, 2027), label);
    }
    assert_eq!(name((2027, 3, 1), number(2027, 6, 1), 2027), "March");
    for bad in ["", "Recents", "2026-13-01T00:00", "2026-12-27"] {
        assert!(heading(bad, (2026, 12, 27)).is_none());
    }
}

#[cfg(windows)]
#[test]
fn utc_becomes_local() {
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap()
        .as_secs();
    let (y, m, d) = civil((now / 86_400) as i64);
    let stamp = format!(
        "{y}-{m:02}-{d:02}T{:02}:{:02}:00.000+00:00",
        now / 3600 % 24,
        now / 60 % 60
    );
    assert_eq!(heading(&stamp, today()).as_deref(), Some("Today"));
}
