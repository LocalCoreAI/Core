//! What a click brought up at its own place, such as the picture on a card that was turned over, and where the same was seen before.
//! The model gets one picture every few seconds, and by then the card may be closed again. Comparing them here takes no model at all.
use super::eyes::Picture;
use windows::Win32::Foundation::RECT;

const GRID: i32 = 4;
/// Changes further from the click than this belong to something else.
const NEAR: i32 = 36;
const MOST: usize = 80;

pub struct Card {
    pub at: (i32, i32),
    pub area: RECT,
    /// One plain color, such as the back of a card.
    pub blank: bool,
    pub like: Vec<(i32, i32)>,
    /// Where the clicked thing is now, when it jumped and left nothing behind.
    pub jumped: Option<(i32, i32)>,
}

#[derive(Default)]
pub struct Cards {
    before: Option<(Picture, (i32, i32))>,
    seen: Vec<((i32, i32), Picture)>,
}

fn color(p: &Picture, x: i32, y: i32) -> [i32; 3] {
    let at = (y as usize * p.width + x as usize) * 4;
    [p.pixels[at].into(), p.pixels[at + 1].into(), p.pixels[at + 2].into()]
}

fn far(a: [i32; 3], b: [i32; 3], limit: i32) -> bool {
    (0..3).any(|i| (a[i] - b[i]).abs() > limit)
}

/// The color that most of it has.
pub fn ground(p: &Picture) -> [i32; 3] {
    let mut often = std::collections::HashMap::new();
    for y in (0..p.height as i32).step_by(3) {
        for x in (0..p.width as i32).step_by(3) {
            let c = color(p, x, y);
            let entry = often.entry(c.map(|v| v / 16)).or_insert((0, c));
            entry.0 += 1;
        }
    }
    often.into_values().max_by_key(|e| e.0).map_or([0; 3], |e| e.1)
}

/// The points that are drawn on the ground.
fn drawn(p: &Picture) -> usize {
    let plain = ground(p);
    (0..p.height as i32).flat_map(|y| (0..p.width as i32).map(move |x| (x, y))).filter(|(x, y)| far(color(p, *x, *y), plain, 60)).count()
}

/// Whether two pictures show the same thing. One may lie a pixel or two beside the other.
fn same(a: &Picture, b: &Picture) -> bool {
    let (w, h) = (a.width as i32, a.height as i32);
    if (w - b.width as i32).abs() > 6 || (h - b.height as i32).abs() > 6 || far(ground(a), ground(b), 40) {
        return false;
    }
    let most = drawn(a).max(drawn(b)).max(1);
    let differ = |dx: i32, dy: i32| {
        let mut n = 0;
        for y in 2..h - 2 {
            for x in 2..w - 2 {
                let (u, v) = (x + dx, y + dy);
                if u >= 0 && v >= 0 && u < b.width as i32 && v < b.height as i32 && far(color(a, x, y), color(b, u, v), 70) {
                    n += 1;
                }
            }
        }
        n
    };
    (-2..=2).any(|dy| (-2..=2).any(|dx| differ(dx, dy) * 100 <= most * 7))
}

impl Cards {
    pub fn before(&mut self, view: Picture, at: (i32, i32)) {
        self.before = Some((view, at));
    }

    /// What is new around the last click, or nothing when it looks as before.
    pub fn after(&mut self, now: &Picture) -> Option<Card> {
        let (was, at) = self.before.take()?;
        let area = changed(&was, now, at)?;
        let picture = now.cut(area);
        let blank = drawn(&picture) < 24;
        self.seen.retain(|(place, _)| (place.0 - at.0).abs() > 12 || (place.1 - at.1).abs() > 12);
        let like = if blank { Vec::new() } else { self.seen.iter().filter(|(_, p)| same(&picture, p)).map(|(place, _)| *place).collect() };
        if !blank {
            if self.seen.len() == MOST {
                self.seen.remove(0);
            }
            self.seen.push((at, picture));
        }
        let jumped = blank.then(|| super::reflex::moved_to(&was, now, at)).flatten();
        Some(Card { at, area, blank, like, jumped })
    }
}

/// The part around a place that changed. Not when most of the window did: that is a new page.
fn changed(was: &Picture, now: &Picture, at: (i32, i32)) -> Option<RECT> {
    if was.width != now.width || was.height != now.height {
        return None;
    }
    let (columns, rows) = (now.width as i32 / GRID, now.height as i32 / GRID);
    let (cx, cy) = ((at.0 - now.area.left) / GRID, (at.1 - now.area.top) / GRID);
    let differs = |x: i32, y: i32| {
        (0..columns).contains(&x) && (0..rows).contains(&y) && far(color(was, x * GRID + 2, y * GRID + 2), color(now, x * GRID + 2, y * GRID + 2), 24)
    };
    let near = NEAR / GRID;
    let mut todo: Vec<(i32, i32)> = (cy - near..=cy + near).flat_map(|y| (cx - near..=cx + near).map(move |x| (x, y))).filter(|(x, y)| differs(*x, *y)).collect();
    if todo.len() < 3 {
        return None;
    }
    let mut known: std::collections::HashSet<(i32, i32)> = todo.iter().copied().collect();
    let (mut l, mut t, mut r, mut b) = (cx, cy, cx, cy);
    while let Some((x, y)) = todo.pop() {
        (l, t, r, b) = (l.min(x), t.min(y), r.max(x), b.max(y));
        for (dx, dy) in [(0, 1), (0, -1), (1, 0), (-1, 0)] {
            let next = (x + dx, y + dy);
            if !known.contains(&next) && differs(next.0, next.1) {
                known.insert(next);
                todo.push(next);
            }
        }
    }
    if i64::from(r - l) * i64::from(b - t) * 3 > i64::from(columns) * i64::from(rows) {
        return None;
    }
    // The exact edges. Two cards that lie differently in the grid would not fit on each other.
    let (from, to) = (((l - 1) * GRID, (t - 1) * GRID), ((r + 2) * GRID, (b + 2) * GRID));
    let (mut l, mut t, mut r, mut b) = (i32::MAX, i32::MAX, 0, 0);
    for y in from.1.max(0)..to.1.min(now.height as i32) {
        for x in from.0.max(0)..to.0.min(now.width as i32) {
            if far(color(was, x, y), color(now, x, y), 24) {
                (l, t, r, b) = (l.min(x), t.min(y), r.max(x + 1), b.max(y + 1));
            }
        }
    }
    let (left, top) = (now.area.left, now.area.top);
    Some(RECT { left: left + l, top: top + t, right: left + r, bottom: top + b })
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A table with cards. The ones in `open` show a sign made of blocks.
    fn table(open: &[(usize, u16)]) -> Picture {
        let mut p = Picture { area: RECT { left: -100, top: 50, right: 700, bottom: 450 }, width: 800, height: 400, pixels: vec![40; 800 * 400 * 4] };
        let mut fill = |x: usize, y: usize, w: usize, h: usize, c: u8| {
            for row in y..y + h {
                p.pixels[(row * 800 + x) * 4..(row * 800 + x + w) * 4].fill(c);
            }
        };
        for card in 0..8 {
            let (x, y) = (20 + card % 4 * 110, 20 + card / 4 * 110);
            let sign = open.iter().find(|o| o.0 == card).map(|o| o.1);
            fill(x, y, 100, 100, if sign.is_some() { 240 } else { 120 });
            for bit in (0..16).filter(|b| sign.is_some_and(|s| s >> b & 1 == 1)) {
                // A pixel beside the place on the first card.
                fill(x + 30 + bit % 4 * 10 + card % 2, y + 30 + bit / 4 * 10, 10, 10, 20);
            }
        }
        p
    }

    fn middle(card: i32) -> (i32, i32) {
        (-100 + 70 + card % 4 * 110, 50 + 70 + card / 4 * 110)
    }

    #[test]
    fn a_card_is_known_again_and_others_are_not() {
        let mut cards = Cards::default();
        let mut turn = |card: i32, sign: u16| {
            cards.before(table(&[]), middle(card));
            cards.after(&table(&[(card as usize, sign)])).map(|c| c.like)
        };
        assert_eq!(turn(0, 0b0110_1001_1001_0110), Some(vec![]));
        assert_eq!(turn(3, 0b0110_1001_1001_1110), Some(vec![]), "one block more");
        assert_eq!(turn(5, 0b0110_1001_1001_0110), Some(vec![middle(0)]));
        assert_eq!(turn(0, 0b0110_1001_1001_0110), Some(vec![middle(5)]), "not like itself");
    }

    #[test]
    fn a_click_that_did_nothing_or_brought_a_new_page_shows_no_card() {
        let mut cards = Cards::default();
        cards.before(table(&[]), middle(2));
        assert!(cards.after(&table(&[(6, 9)])).is_none(), "another place");
        cards.before(table(&[]), middle(2));
        let mut page = table(&[]);
        page.pixels.fill(230);
        assert!(cards.after(&page).is_none());
        assert!(cards.after(&page).is_none(), "told once");
        cards.before(table(&[]), middle(2));
        assert!(cards.after(&table(&[(2, 0)])).unwrap().blank);
    }
}
