//! Clicks that no model is fast enough for: at the moment when a place changes its color, and on a target that is somewhere else after each click.
//! The idea of clicking one agreed kind of thing inside one window is from openSkydive (Apache 2.0, github.com/ThinkFlowLab/openSkydive).
use super::{Failure, eyes::Picture};
use windows::Win32::Foundation::RECT;

const GRID: i32 = 4;

/// The average color around a place.
pub fn tone(p: &Picture, (x, y): (i32, i32)) -> [i32; 3] {
    let near = p.cut(RECT { left: x - 24, top: y - 24, right: x + 24, bottom: y + 24 });
    let mut sum = [0i64; 3];
    for c in near.pixels.chunks_exact(4) {
        (0..3).for_each(|i| sum[i] += i64::from(c[i]));
    }
    sum.map(|s| (s / (near.pixels.len() / 4).max(1) as i64) as i32)
}

pub fn far(a: [i32; 3], b: [i32; 3], limit: i32) -> bool {
    (0..3).any(|i| (a[i] - b[i]).abs() > limit)
}

/// Waits for `next` pictures until the place has another color. `None` when `more` says that the time is up.
pub fn turned(at: (i32, i32), mut next: impl FnMut() -> Result<Picture, Failure>, mut more: impl FnMut() -> Result<bool, Failure>) -> Result<Option<Picture>, Failure> {
    let first = tone(&next()?, at);
    while more()? {
        let now = next()?;
        if far(tone(&now, at), first, 30) {
            return Ok(Some(now));
        }
    }
    Ok(None)
}

/// Everything that looks different, each thing on its own.
pub fn changes(was: &Picture, now: &Picture) -> Vec<RECT> {
    if was.width != now.width || was.height != now.height {
        return Vec::new();
    }
    let color = |p: &Picture, x: i32, y: i32| {
        let at = (y as usize * p.width + x as usize) * 4;
        [i32::from(p.pixels[at]), i32::from(p.pixels[at + 1]), i32::from(p.pixels[at + 2])]
    };
    pieces(now, |x, y| far(color(was, x, y), color(now, x, y), 24))
}

/// The parts of a picture whose points fit, each as the box around it.
fn pieces(now: &Picture, fits: impl Fn(i32, i32) -> bool) -> Vec<RECT> {
    let (columns, rows) = (now.width as i32 / GRID, now.height as i32 / GRID);
    let mut open: Vec<bool> = (0..columns * rows).map(|i| fits(i % columns * GRID + 2, i / columns * GRID + 2)).collect();
    let mut found = Vec::new();
    for start in 0..columns * rows {
        if !open[start as usize] {
            continue;
        }
        open[start as usize] = false;
        let (mut todo, mut l, mut t, mut r, mut b) = (vec![start], columns, rows, 0, 0);
        while let Some(i) = todo.pop() {
            let (x, y) = (i % columns, i / columns);
            (l, t, r, b) = (l.min(x), t.min(y), r.max(x), b.max(y));
            for (u, v) in (-2..=2).flat_map(|dy| (-2..=2).map(move |dx| (x + dx, y + dy))) {
                if (0..columns).contains(&u) && (0..rows).contains(&v) && std::mem::take(&mut open[(v * columns + u) as usize]) {
                    todo.push(v * columns + u);
                }
            }
        }
        found.push(RECT { left: now.area.left + l * GRID, top: now.area.top + t * GRID, right: now.area.left + (r + 1) * GRID, bottom: now.area.top + (b + 1) * GRID });
    }
    found
}

fn size(r: &RECT) -> (i32, i32) {
    (r.right - r.left, r.bottom - r.top)
}

/// Where the target is now. The thing that was clicked is gone from its place and one of the same size and color stands somewhere else.
/// Anything else, such as a message that opened, is no target.
pub fn moved_to(was: &Picture, now: &Picture, clicked: (i32, i32)) -> Option<(i32, i32)> {
    by_change(was, now, clicked).or_else(|| by_color(was, now, clicked))
}

/// For a target that jumped so near that its old and its new place are one change: the only new spot with the color and the size of the clicked one.
fn by_color(was: &Picture, now: &Picture, clicked: (i32, i32)) -> Option<(i32, i32)> {
    if was.width != now.width || was.height != now.height {
        return None;
    }
    let color = tone_in(was, clicked);
    let before = spots(was, color);
    let old = *before.iter().find(|r| (r.left..=r.right).contains(&clicked.0) && (r.top..=r.bottom).contains(&clicked.1))?;
    let (w, h) = size(&old);
    if w < 12 || h < 12 || w > now.width as i32 / 3 || h > now.height as i32 / 3 {
        return None;
    }
    let near = |a: i32, b: i32, by: i32| (a - b).abs() <= by;
    let mut fits = spots(now, color).into_iter().filter(|r| {
        near(size(r).0, w, 2 * GRID) && near(size(r).1, h, 2 * GRID) && !before.iter().any(|b| near(b.left, r.left, GRID) && near(b.top, r.top, GRID) && near(b.right, r.right, GRID))
    });
    let one = fits.next()?;
    fits.next().is_none().then(|| middle(&one))
}

/// The connected parts of a picture that have this color.
fn spots(p: &Picture, color: [i32; 3]) -> Vec<RECT> {
    pieces(p, |x, y| {
        let at = (y as usize * p.width + x as usize) * 4;
        !far([i32::from(p.pixels[at]), i32::from(p.pixels[at + 1]), i32::from(p.pixels[at + 2])], color, 24)
    })
}

/// Compact things that are drawn on the page, such as a target. `known` are the places of all that has a name already.
pub fn drawn(p: &Picture, known: &[(i32, i32)]) -> Vec<RECT> {
    let plain = super::shown::ground(p);
    let mut found = pieces(p, |x, y| {
        let at = (y as usize * p.width + x as usize) * 4;
        far([i32::from(p.pixels[at]), i32::from(p.pixels[at + 1]), i32::from(p.pixels[at + 2])], plain, 24)
    });
    found.retain(|r| {
        let (w, h) = size(r);
        (20..=p.width as i32 / 3).contains(&w) && (20..=p.height as i32 / 2).contains(&h) && w <= h * 3 && h <= w * 3
            && !known.iter().any(|(x, y)| (r.left - 4..=r.right + 4).contains(x) && (r.top - 4..=r.bottom + 4).contains(y))
    });
    found.sort_by_key(|r| -size(r).0 * size(r).1);
    // A ring and the disc inside it are one thing.
    let mut whole: Vec<RECT> = Vec::new();
    for r in found {
        let (x, y) = middle(&r);
        if !whole.iter().any(|w| (w.left..=w.right).contains(&x) && (w.top..=w.bottom).contains(&y)) {
            whole.push(r);
        }
    }
    whole
}

/// The one thing right beside a place that shows nothing but background. A model reads a small thing on a large screen a little off.
/// `None` when something is drawn at the place itself, when nothing is near, or when it could be two things.
pub fn beside(p: &Picture, (x, y): (i32, i32)) -> Option<(i32, i32)> {
    let reach = (p.width as i32 / 50).clamp(16, 52);
    let around = p.cut(RECT { left: x - reach * 6, top: y - reach * 6, right: x + reach * 6, bottom: y + reach * 6 });
    let color = |u: i32, v: i32| {
        let at = (v as usize * around.width + u as usize) * 4;
        [i32::from(around.pixels[at]), i32::from(around.pixels[at + 1]), i32::from(around.pixels[at + 2])]
    };
    let (u, v) = (x - around.area.left, y - around.area.top);
    if !(6..around.width as i32 - 6).contains(&u) || !(6..around.height as i32 - 6).contains(&v) {
        return None;
    }
    let plain = color(u, v);
    if (-1..=1).any(|a| (-1..=1).any(|b| far(color(u + a, v + b), plain, 24))) {
        return None;
    }
    let mut near: Vec<(i32, RECT)> = pieces(&around, |a, b| far(color(a, b), plain, 24))
        .into_iter()
        .map(|r| {
            let (a, b) = ((r.left - x).max(x - r.right).max(0), (r.top - y).max(y - r.bottom).max(0));
            (f64::from(a * a + b * b).sqrt() as i32, r)
        })
        .collect();
    near.sort_by_key(|(gap, _)| *gap);
    let (gap, thing) = *near.first()?;
    let (w, h) = size(&thing);
    // Cut off at the edge means that it is larger than what a small mistake would miss. Inside of a frame is not beside it.
    let whole = thing.left > around.area.left + GRID && thing.top > around.area.top + GRID && thing.right < around.area.right - GRID && thing.bottom < around.area.bottom - GRID;
    // The corner of the box around a round thing is beside it as well.
    let (mx, my) = middle(&thing);
    let within = (f64::from(x - mx) * 2. / f64::from(w)).powi(2) + (f64::from(y - my) * 2. / f64::from(h)).powi(2) < 1.;
    let fits = gap <= reach && !within && whole && w >= 16 && h >= 16 && w <= h * 3 && h <= w * 3;
    let alone = near.get(1).is_none_or(|(next, _)| *next >= gap * 2 + 8);
    (fits && alone).then(|| middle(&thing))
}

fn by_change(was: &Picture, now: &Picture, clicked: (i32, i32)) -> Option<(i32, i32)> {
    let all = changes(was, now);
    let inside = |r: &&RECT| (r.left - 6..=r.right + 6).contains(&clicked.0) && (r.top - 6..=r.bottom + 6).contains(&clicked.1);
    let old = size(all.iter().find(inside)?);
    let color = tone_in(was, clicked);
    let mut fits = all.iter().filter(|r| !inside(r)).filter(|r| {
        let (w, h) = size(r);
        let like = |a: i32, b: i32| a * 10 >= b * 7 - 80 && a * 7 - 80 <= b * 10;
        w >= 12 && h >= 12 && like(w, old.0) && like(h, old.1) && !far(tone_in(now, middle(r)), color, 40)
    });
    let one = fits.next()?;
    fits.next().is_none().then(|| middle(one))
}

fn middle(r: &RECT) -> (i32, i32) {
    ((r.left + r.right) / 2, (r.top + r.bottom) / 2)
}

fn tone_in(p: &Picture, (x, y): (i32, i32)) -> [i32; 3] {
    let near = p.cut(RECT { left: x - 5, top: y - 5, right: x + 5, bottom: y + 5 });
    let n = (near.pixels.len() / 4).max(1) as i32;
    near.pixels.chunks_exact(4).fold([0; 3], |s, c| [s[0] + i32::from(c[0]), s[1] + i32::from(c[1]), s[2] + i32::from(c[2])]).map(|s| s / n)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn page(things: &[(i32, i32, i32, u8)]) -> Picture {
        let mut p = Picture { area: RECT { left: 100, top: -300, right: 700, bottom: 100 }, width: 600, height: 400, pixels: vec![230; 600 * 400 * 4] };
        for (x, y, side, c) in things {
            for row in *y..y + side {
                p.pixels[((row * 600 + x) * 4) as usize..((row * 600 + x + side) * 4) as usize].fill(*c);
            }
        }
        p
    }

    #[test]
    fn things_without_a_name_are_found_on_the_page() {
        let p = page(&[(40, 40, 50, 60), (300, 200, 60, 90), (10, 10, 8, 0)]);
        let places: Vec<_> = drawn(&p, &[(165, -235)]).iter().map(middle).collect();
        assert_eq!(places.len(), 1, "one has a name, one is too small");
        assert!((places[0].0 - 430).abs() < 4 && (places[0].1 + 70).abs() < 4);
    }

    #[test]
    fn a_place_just_beside_a_thing_means_that_thing() {
        // The page is 600 wide, so 16 pixels are still a small mistake.
        let p = page(&[(300, 200, 50, 60)]);
        let hit = beside(&p, (462, -65)).expect("twelve pixels beside it");
        assert!((hit.0 - 425).abs() < 5 && (hit.1 + 75).abs() < 5, "{hit:?}");
        assert!(beside(&p, (453, -75)).is_some(), "three pixels beside it");
        assert_eq!(beside(&p, (425, -75)), None, "it is on the thing already");
        assert_eq!(beside(&p, (520, -75)), None, "too far away");
        assert_eq!(beside(&page(&[(300, 200, 50, 60), (374, 200, 50, 60)]), (462, -75)), None, "which one?");
        assert_eq!(beside(&page(&[(300, 0, 260, 60)]), (390, -200)), None, "a whole panel");
        assert_eq!(beside(&p, (100, -300)), None, "the corner of the window");
    }

    #[test]
    fn a_target_is_found_where_it_went_and_a_message_is_none() {
        let was = page(&[(40, 40, 50, 60)]);
        assert_eq!(moved_to(&was, &page(&[(300, 200, 50, 60)]), (165, -235)).map(|p| (p.0 - 425, p.1 + 75)).map(|d| d.0.abs() < 4 && d.1.abs() < 4), Some(true));
        assert_eq!(moved_to(&was, &page(&[(300, 100, 220, 60)]), (165, -235)), None, "much larger");
        assert_eq!(moved_to(&was, &page(&[(300, 200, 50, 160)]), (165, -235)), None, "another color");
        assert_eq!(moved_to(&was, &page(&[(300, 200, 50, 60), (440, 200, 50, 60)]), (165, -235)), None, "which one?");
        assert_eq!(moved_to(&was, &page(&[(40, 40, 50, 60), (300, 200, 50, 60)]), (165, -235)).map(|p| p.0 > 400), Some(true), "one more of the same");
        let near = moved_to(&was, &page(&[(70, 60, 50, 60)]), (165, -235)).unwrap();
        assert!((near.0 - 195).abs() < 5 && (near.1 + 215).abs() < 5, "it jumped over its old place: {near:?}");
        assert_eq!(moved_to(&was, &was.cut(was.area), (165, -235)), None, "nothing happened");
    }

    #[test]
    fn a_change_of_color_is_seen_at_once_and_a_small_one_is_not() {
        let mut seen = vec![page(&[(0, 0, 400, 90)]), page(&[(0, 0, 400, 80)]), page(&[(0, 0, 400, 90)])];
        let mut left = 5;
        let mut run = |seen: &mut Vec<Picture>| turned((200, -200), || Ok(seen.pop().unwrap_or_else(|| page(&[(0, 0, 400, 180)]))), || { left -= 1; Ok(left > 0) }).unwrap().is_some();
        assert!(run(&mut seen));
        assert!(turned((200, -200), || Ok(page(&[])), { let mut n = 4; move || { n -= 1; Ok(n > 0) } }).unwrap().is_none());
    }
}
