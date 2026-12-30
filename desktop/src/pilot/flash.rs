//! Remembers what lit up and went back: a square in a memory game, a message that shows for a second. The model reads the window about once
//! a second and would never know. This sees every picture and keeps only places and times, no pictures.
use super::eyes::Picture;
use std::time::{Duration, Instant};
use windows::Win32::Foundation::RECT;

/// Pixels between two samples. The squares of a high level are only five pixels apart, and one sample must fall in between.
const GRID: usize = 4;
/// Smaller things are no squares to click.
const SMALL: i32 = 24;
/// What stays different for longer belongs to the window now.
const LONGEST: Duration = Duration::from_millis(4500);
/// Parts that change this close together are one thing.
const TOGETHER: Duration = Duration::from_millis(330);
/// More than this is a video, unless nearly all of it has one size: a high level of a memory game has dozens of squares.
const MANY: usize = 24;
const MOST: usize = 150;

/// Only a window that stands still is compared. In between, squares turn over or fade, and each part of them would tell a story of its own.
const STILL: Duration = Duration::from_millis(75);
/// Something on the page may never stand still.
const RESTLESS: Duration = Duration::from_millis(700);
/// A page answers a click within this time. The first square of a game comes later than that.
const ANSWER: Duration = Duration::from_millis(250);
/// The end of a round takes no longer than that.
const ENDLESS: Duration = Duration::from_millis(1500);
const RUNS: usize = 6;

type Color = [u8; 3];

/// When a color was first seen, and when the place was last seen without it. A busy PC leaves a second between the two.
#[derive(Clone, Copy)]
struct Since {
    /// Milliseconds since the first picture. There are hundreds of thousands of these.
    seen: u32,
    before: u32,
    /// A click did it.
    click: bool,
}

/// The last colors of a place, the newest at `count - 1`, and since when.
#[derive(Clone, Copy)]
struct Cell {
    runs: [(Color, Since); RUNS],
    count: usize,
    /// It lit up before.
    lit: bool,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Flash {
    pub area: (i32, i32, i32, i32),
    pub at: Instant,
    /// It was dark at this time.
    before: Instant,
}

#[derive(Default)]
pub struct Recorder {
    view: RECT,
    begin: Option<Instant>,
    columns: usize,
    cells: Vec<Cell>,
    last: Vec<Color>,
    /// Column, row, when it changed.
    back: Vec<(usize, usize, Since)>,
    moved: Option<Instant>,
    /// When it began to move after it stood still, or when it was last compared while moving.
    began: Option<Instant>,
    /// When it began to move after it stood still.
    motion: Option<Instant>,
    /// When the window was last compared.
    read: Option<Instant>,
    /// The last click.
    click: Option<Instant>,
}

fn far(a: Color, b: Color, limit: u8) -> bool {
    (0..3).any(|i| a[i].abs_diff(b[i]) > limit)
}

impl Recorder {
    /// Only this part of the screen counts. A new part begins from nothing.
    pub fn aim(&mut self, view: RECT) {
        if self.view != view {
            *self = Recorder { view, click: self.click, ..Recorder::default() };
        }
    }

    /// Forgets what was reported.
    pub fn clear(&mut self) {
        self.back.clear();
    }

    pub fn clicked(&mut self, at: Instant) {
        self.click = Some(at);
    }

    /// Since when nothing has moved.
    pub fn quiet(&self) -> Option<Duration> {
        self.moved.map(|at| at.elapsed())
    }

    pub fn see(&mut self, whole: &Picture, now: Instant) {
        let v = self.view;
        let (left, top) = ((v.left - whole.area.left).max(0) as usize, (v.top - whole.area.top).max(0) as usize);
        let (right, bottom) = (((v.right - whole.area.left).max(0) as usize).min(whole.width), ((v.bottom - whole.area.top).max(0) as usize).min(whole.height));
        if right <= left + GRID || bottom <= top + GRID {
            return;
        }
        let columns = (right - left) / GRID;
        let rows = (bottom - top) / GRID;
        let samples: Vec<Color> = (0..rows)
            .flat_map(|row| (0..columns).map(move |column| ((top + row * GRID + GRID / 2) * whole.width + left + column * GRID + GRID / 2) * 4))
            .map(|at| [whole.pixels[at], whole.pixels[at + 1], whole.pixels[at + 2]])
            .collect();
        if self.cells.len() != samples.len() || self.columns != columns {
            (self.columns, self.begin) = (columns, Some(now));
            self.back.clear();
            self.cells = samples.iter().map(|color| Cell { runs: [(*color, Since { seen: 0, before: 0, click: false }); RUNS], count: 1, lit: false }).collect();
            self.last = samples;
            (self.moved, self.read) = (Some(now), None);
            return;
        }
        let moving = samples.iter().zip(&self.last).filter(|(a, b)| far(**a, **b, 10)).count();
        // A blinking cursor is a few samples.
        if moving > 18 {
            // One picture that came twice in a busy moment is no pause. The window was still when it was also compared.
            if self.motion.is_none() || self.moved.is_none_or(|moved| self.read.is_some_and(|read| read >= moved) && now - moved >= STILL) {
                (self.began, self.motion) = (Some(now), Some(now));
            }
            self.moved = Some(now);
        }
        let moved = self.moved.unwrap_or(now);
        let fresh = self.read.is_none_or(|read| read < moved);
        // The time counts from the first movement. Counted from the last comparison, it would be over at once after a pause, in the middle of a turn.
        let restless = self.began.is_some_and(|began| now - began > RESTLESS);
        if fresh && (now - moved >= STILL || restless) {
            if restless {
                self.began = Some(now);
            }
            let before = self.read.unwrap_or(moved);
            // Until it began to move, all was as before. What was compared while it moved proves nothing.
            // On a page that never stands still, that time is of no use.
            let dark = self.motion.unwrap_or(before).max(moved.checked_sub(ENDLESS).unwrap_or(before));
            self.compare(&samples, Since { seen: self.tick(moved.max(before)), before: self.tick(dark), click: self.click.is_some_and(|at| dark < at + ANSWER) });
            self.read = Some(now);
        }
        self.last = samples;
    }

    fn tick(&self, at: Instant) -> u32 {
        self.begin.map_or(0, |begin| at.saturating_duration_since(begin).as_millis() as u32)
    }

    fn time(&self, tick: u32) -> Instant {
        self.begin.unwrap_or_else(Instant::now) + Duration::from_millis(tick.into())
    }

    fn compare(&mut self, samples: &[Color], since: Since) {
        // Whether a click put a new page there. One square that turns white after a click on it is none.
        let new_page = since.click && {
            let (mut l, mut t, mut r, mut b) = (usize::MAX, usize::MAX, 0, 0);
            for (i, color) in samples.iter().enumerate() {
                let cell = &self.cells[i];
                if !cell.lit && far(*color, cell.runs[cell.count - 1].0, 24) {
                    let (x, y) = (i % self.columns, i / self.columns);
                    (l, t, r, b) = (l.min(x), t.min(y), r.max(x), b.max(y));
                }
            }
            l <= r && (r - l + 1) * (b - t + 1) * 20 > self.cells.len()
        };
        let longest = LONGEST.as_millis() as u32;
        for (i, color) in samples.iter().enumerate() {
            let cell = &mut self.cells[i];
            let runs = &cell.runs[..cell.count];
            if !far(*color, runs[runs.len() - 1].0, 24) {
                continue;
            }
            // What was before a new page is no color to go back to: a square that lights up where a white logo or
            // the button was would look like that again. Squares of a game lit up before they were clicked, and do go back.
            if new_page && !cell.lit {
                (cell.runs[0], cell.count) = ((*color, since), 1);
                continue;
            }
            // The place looks again as it did some colors ago.
            if let Some(home) = (0..runs.len() - 1).rev().find(|&n| !far(runs[n].0, *color, 24)) {
                let lit = runs[home + 1].1;
                if since.seen - lit.seen < longest && self.back.len() < 140_000 {
                    self.back.push((i % self.columns, i / self.columns, lit));
                    cell.lit = true;
                }
                // A color that was there for long is what the place looks like at rest, even if it looked like now once before. Not so a
                // square that was clicked: with many of them, the first ones stay white for long until the round is over.
                let rest = cell.runs[cell.count - 1];
                cell.count = 0;
                if since.seen - lit.seen >= longest && since.seen - rest.1.seen >= longest && !rest.1.click {
                    cell.runs[0] = rest;
                    cell.count = 1;
                }
            } else if cell.count == RUNS {
                cell.runs.copy_within(1.., 0);
                cell.count -= 1;
            }
            cell.runs[cell.count] = (*color, since);
            cell.count += 1;
        }
    }

    /// What lit up and went back, in order. None of it when so much moves that it is a video.
    pub fn flashes(&self) -> Vec<Flash> {
        let mut cells = self.back.clone();
        cells.sort_by_key(|(_, _, at)| at.seen);
        let mut found: Vec<Flash> = Vec::new();
        let mut start = 0;
        while start < cells.len() {
            let begin = cells[start].2.seen;
            let end = cells[start..].iter().position(|c| c.2.seen - begin > TOGETHER.as_millis() as u32).map_or(cells.len(), |n| start + n);
            // When the whole page lights up, the scraps between its letters do too.
            if (end - start) * 4 < self.cells.len() {
                found.extend(self.regions(&cells[start..end], begin));
            }
            start = end;
        }
        found.retain(|f| {
            let (l, t, r, b) = f.area;
            // What began to move right after a click is the answer to it: the square that was clicked stays lit until the round is over, and
            // then the whole page may flash. What was lit before the click and went with it, such as a picture on the start page, is no news.
            let answer = self.click.is_some_and(|at| f.before < at + ANSWER);
            r - l > SMALL && b - t > SMALL && !answer
        });
        // The squares of a game have one size. Scraps of a page that was drawn anew do not.
        let alike = |a: &Flash, b: &Flash| {
            let size = |f: &Flash| (f.area.2 - f.area.0, f.area.3 - f.area.1);
            let ((aw, ah), (bw, bh)) = (size(a), size(b));
            (aw - bw).abs() * 4 <= aw.max(bw) && (ah - bh).abs() * 4 <= ah.max(bh)
        };
        let all = found.len();
        if let Some(most) = found.iter().max_by_key(|a| (found.iter().filter(|b| alike(a, b)).count(), a.at)).copied() {
            found.retain(|f| alike(&most, f));
        }
        if found.len() > MOST || found.len() > MANY && found.len() * 5 < all * 4 { Vec::new() } else { found }
    }

    /// Cells that touch belong together.
    fn regions(&self, cells: &[(usize, usize, Since)], at: u32) -> Vec<Flash> {
        let before = cells.iter().map(|c| c.2.before).min().unwrap_or(at);
        let mut open: std::collections::HashSet<(usize, usize)> = cells.iter().map(|c| (c.0, c.1)).collect();
        let mut all = Vec::new();
        for (column, row, _) in cells {
            if !open.remove(&(*column, *row)) {
                continue;
            }
            let (mut todo, mut l, mut t, mut r, mut b, mut size) = (vec![(*column, *row)], *column, *row, *column, *row, 0usize);
            while let Some((x, y)) = todo.pop() {
                (l, t, r, b, size) = (l.min(x), t.min(y), r.max(x), b.max(y), size + 1);
                for (dx, dy) in [(0i32, 1i32), (0, -1), (1, 0), (-1, 0)] {
                    let next = ((x as i32 + dx) as usize, (y as i32 + dy) as usize);
                    if open.remove(&next) {
                        todo.push(next);
                    }
                }
            }
            // A thin outline is no thing of its own.
            if size * 10 >= (r - l + 1) * (b - t + 1) * 7 {
                let grid = GRID as i32;
                all.push(Flash {
                    area: (self.view.left + l as i32 * grid, self.view.top + t as i32 * grid, self.view.left + (r as i32 + 1) * grid, self.view.top + (b as i32 + 1) * grid),
                    at: self.time(at),
                    before: self.time(before),
                });
            }
        }
        all.sort_by_key(|f| (f.area.1 / 40, f.area.0));
        all
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const VIEW: RECT = RECT { left: 100, top: 50, right: 900, bottom: 650 };

    fn page(lit: &[(i32, i32)]) -> Picture {
        let (width, height) = (1000usize, 700usize);
        let mut pixels = vec![60u8; width * height * 4];
        for (x, y) in lit {
            for row in *y..*y + 80 {
                let from = (row as usize * width + *x as usize) * 4;
                pixels[from..from + 80 * 4].fill(250);
            }
        }
        Picture { area: RECT { left: 0, top: 0, right: 1000, bottom: 700 }, width, height, pixels }
    }

    fn played_with(frames: &[(u64, &[(i32, i32)])], clicks: &[u64]) -> (Recorder, Instant) {
        let begin = Instant::now();
        let mut recorder = Recorder::default();
        recorder.aim(VIEW);
        let end = frames.last().unwrap().0 + 100;
        for ms in (0..end).step_by(25) {
            let lit = frames.iter().rev().find(|f| f.0 <= ms).unwrap().1;
            if clicks.iter().any(|c| c / 25 == ms / 25) {
                recorder.clicked(begin + Duration::from_millis(ms));
            }
            recorder.see(&page(lit), begin + Duration::from_millis(ms));
        }
        (recorder, begin)
    }

    fn played(frames: &[(u64, &[(i32, i32)])]) -> (Recorder, Instant) {
        played_with(frames, &[])
    }

    fn middles(recorder: &Recorder) -> Vec<(i32, i32)> {
        recorder.flashes().iter().map(|f| ((f.area.0 + f.area.2 + 10) / 20, (f.area.1 + f.area.3 + 10) / 20)).collect()
    }

    #[test]
    fn squares_that_light_up_one_after_another_are_kept_in_order() {
        let (a, b) = ((200, 100), (500, 300));
        let (recorder, _) = played(&[(0, &[]), (100, &[b]), (400, &[]), (500, &[a]), (800, &[]), (900, &[b]), (1200, &[])]);
        assert_eq!(middles(&recorder), [(54, 34), (24, 14), (54, 34)]);
    }

    #[test]
    fn squares_that_light_up_together_are_all_found() {
        let lit = [(200, 100), (400, 100), (300, 300)];
        let (mut recorder, _) = played(&[(0, &[]), (100, &lit), (1100, &[])]);
        assert_eq!(middles(&recorder), [(24, 14), (44, 14), (34, 34)]);
        recorder.clear();
        assert!(recorder.flashes().is_empty());
    }

    #[test]
    fn a_page_that_changed_its_layout_first_hides_nothing() {
        let grid = [(200, 100), (400, 100), (300, 300)];
        let mut frames: Vec<(u64, &[(i32, i32)])> = vec![(0, &[]), (100, &grid)];
        // The middle one goes dark and comes back.
        frames.extend([(700, &grid[..2]), (1500, &grid[..])] as [(u64, &[(i32, i32)]); 2]);
        assert_eq!(middles(&played(&frames).0), [(34, 34)]);
    }

    #[test]
    fn a_square_that_turns_over_is_one_thing() {
        // 0.3 seconds to turn, and its edges show the page for a while.
        let begin = Instant::now();
        let mut recorder = Recorder::default();
        recorder.aim(VIEW);
        for ms in (0..2600u64).step_by(25) {
            let turn = |from: u64| (ms.saturating_sub(from) as f64 / 300.).min(1.);
            let (part, light) = if ms < 1500 { (turn(400), 250u8) } else { (1. - turn(1500), 250) };
            let mut picture = page(&[]);
            let half = ((1. - 2. * part).abs() * 40.) as usize;
            for (corner, turns) in [((200usize, 100usize), true), ((400, 100), false)] {
                for row in 0..80usize {
                    let inside = !turns || (40 - half..40 + half).contains(&row);
                    let color = if !inside { 130 } else if turns && part > 0.5 { light } else { 20 };
                    let from = ((corner.1 + row) * 1000 + corner.0) * 4;
                    picture.pixels[from..from + 320].fill(color);
                }
            }
            recorder.see(&picture, begin + Duration::from_millis(ms));
        }
        assert_eq!(middles(&recorder), [(24, 14)]);
    }

    #[test]
    fn a_turn_after_a_pause_is_not_read_in_the_middle() {
        // Both squares turn at once, but the second one is slower to change its color. The pause before is longer than RESTLESS.
        let (a, b) = ((200, 100), (500, 300));
        let (recorder, begin) = played(&[(0, &[]), (1000, &[a]), (1050, &[]), (1100, &[a]), (1150, &[]), (1200, &[a]), (1250, &[a, b]), (2300, &[b]), (2350, &[a]), (2400, &[b]), (2450, &[])]);
        assert_eq!(middles(&recorder), [(24, 14), (54, 34)]);
        assert!(recorder.flashes().iter().all(|f| f.at - begin >= Duration::from_millis(1250)));
    }

    #[test]
    fn clicked_squares_that_go_dark_late_are_not_the_next_round() {
        // Something on the page keeps moving after the clicks, so the lit squares are read late. Then the round ends and the next one shows.
        let (a, b, c, spin) = ((200, 100), (500, 300), (300, 300), (650, 100));
        let mut frames: Vec<(u64, Vec<(i32, i32)>)> = vec![(0, vec![]), (100, vec![a, b]), (600, vec![])];
        for n in 0..24u64 {
            let mut lit = if n < 6 { vec![a] } else { vec![a, b] };
            if n % 2 == 0 {
                lit.push(spin);
            }
            frames.push((1000 + n * 50, lit));
        }
        frames.extend([(2200, vec![a, b]), (2500, vec![]), (3300, vec![a, c]), (4300, vec![])]);
        let frames: Vec<(u64, &[(i32, i32)])> = frames.iter().map(|(at, lit)| (*at, lit.as_slice())).collect();
        let (recorder, begin) = played_with(&frames, &[1000, 1300]);
        // What blinks all the time is not asked about here.
        let found: Vec<Flash> = recorder.flashes().into_iter().filter(|f| f.area.0 < 640 && f.at - begin > Duration::from_millis(1000)).collect();
        assert_eq!(found.iter().map(|f| (f.area.0 + 20) / 100).collect::<Vec<_>>(), [2, 3]);
        assert!(found.iter().all(|f| f.at - begin == Duration::from_millis(3300)));
    }

    #[test]
    fn a_square_where_a_white_picture_was_before_counts() {
        let (a, b) = ((200, 100), (500, 300));
        let (recorder, _) = played_with(&[(0, &[a, (650, 450)]), (300, &[]), (6000, &[a, b]), (7000, &[])], &[250]);
        assert_eq!(middles(&recorder), [(24, 14), (54, 34)]);
    }

    #[test]
    fn a_square_where_the_logo_was_a_moment_ago_counts() {
        let (a, b) = ((200, 100), (500, 300));
        // The start page was there for long, and the first square lights up right after the click.
        let (recorder, _) = played_with(&[(0, &[a, (650, 450)]), (3000, &[]), (3500, &[a, b]), (4500, &[])], &[2950]);
        assert_eq!(middles(&recorder), [(24, 14), (54, 34)]);
        // Clicked, dark, and lit up in the next round.
        let (recorder, _) = played_with(&[(0, &[]), (300, &[a]), (1000, &[]), (2050, &[a]), (2900, &[]), (3700, &[a, b]), (4700, &[])], &[2000]);
        assert_eq!(middles(&recorder), [(24, 14), (54, 34)]);
    }

    #[test]
    fn squares_that_stay_white_for_long_until_the_round_is_over_count_again() {
        let (a, b, c) = ((200, 100), (500, 300), (300, 300));
        let frames: [(u64, &[(i32, i32)]); 8] =
            [(0, &[]), (300, &[a, b]), (1300, &[]), (2050, &[a]), (8050, &[a, b]), (8500, &[]), (9300, &[a, c]), (10300, &[])];
        let (recorder, begin) = played_with(&frames, &[2000, 8000]);
        let found: Vec<Flash> = recorder.flashes().into_iter().filter(|f| f.at - begin > Duration::from_millis(1000)).collect();
        assert_eq!(found.iter().map(|f| ((f.area.0 + 20) / 100, (f.at - begin).as_millis())).collect::<Vec<_>>(), [(2, 9300), (3, 9300)]);
    }

    #[test]
    fn squares_with_a_narrow_gap_are_not_one() {
        let begin = Instant::now();
        let mut recorder = Recorder::default();
        recorder.aim(VIEW);
        for ms in (0..2000u64).step_by(25) {
            let mut picture = page(&[]);
            if (300..1300).contains(&ms) {
                for n in 0..18usize {
                    let (x, y) = (203 + n % 9 * 44, 121 + n / 9 * 44);
                    for row in y..y + 39 {
                        let from = (row * 1000 + x) * 4;
                        picture.pixels[from..from + 39 * 4].fill(250);
                    }
                }
            }
            recorder.see(&picture, begin + Duration::from_millis(ms));
        }
        assert_eq!(recorder.flashes().len(), 18);
    }

    #[test]
    #[ignore = "times one picture of a large screen"]
    fn one_picture_takes_little_time() {
        let (width, height) = (2560usize, 1440usize);
        let area = RECT { left: 0, top: 0, right: 2560, bottom: 1440 };
        let mut recorder = Recorder::default();
        recorder.aim(area);
        let begin = Instant::now();
        let mut spent = Duration::ZERO;
        for n in 0..80u64 {
            let picture = Picture { area, width, height, pixels: vec![if n / 8 % 2 == 0 { 60 } else { 200 }; width * height * 4] };
            let started = Instant::now();
            recorder.see(&picture, begin + Duration::from_millis(n * 25));
            spent += started.elapsed();
        }
        println!("{} us for each picture, {} MB", spent.as_micros() / 80, recorder.cells.len() * std::mem::size_of::<Cell>() / 1_000_000);
    }

    #[test]
    fn a_high_level_has_dozens_of_squares() {
        let begin = Instant::now();
        let mut recorder = Recorder::default();
        recorder.aim(VIEW);
        for ms in (0..2000u64).step_by(25) {
            let mut picture = page(&[]);
            if (300..1300).contains(&ms) {
                for n in 0..40usize {
                    let (x, y) = (130 + n % 10 * 70, 80 + n / 10 * 120);
                    for row in y..y + 48 {
                        let from = (row * 1000 + x) * 4;
                        picture.pixels[from..from + 48 * 4].fill(250);
                    }
                }
            }
            recorder.see(&picture, begin + Duration::from_millis(ms));
        }
        assert_eq!(recorder.flashes().len(), 40);
    }

    #[test]
    fn other_squares_that_flash_when_a_round_ends_are_not_the_next_round() {
        let (a, b, c) = ((200, 100), (500, 300), (300, 300));
        let (recorder, _) = played_with(&[(0, &[]), (1050, &[a]), (1200, &[a, b, c]), (1500, &[]), (2300, &[c]), (3300, &[])], &[1000]);
        assert_eq!(middles(&recorder), [(34, 34)]);
    }

    #[test]
    fn a_square_where_the_start_button_was_counts() {
        let (a, b) = ((200, 100), (500, 300));
        let (recorder, _) = played_with(&[(0, &[]), (500, &[a, b]), (1500, &[])], &[75]);
        assert_eq!(middles(&recorder), [(24, 14), (54, 34)]);
    }

    #[test]
    fn a_picture_that_a_click_took_away_did_not_light_up() {
        let (logo, square) = ((200, 100), (500, 300));
        let (recorder, _) = played_with(&[(0, &[]), (100, &[logo]), (1500, &[]), (2200, &[square]), (3200, &[])], &[1450]);
        assert_eq!(middles(&recorder), [(54, 34)]);
    }

    #[test]
    fn what_stays_is_no_flash_and_neither_is_the_answer_to_a_click() {
        let (recorder, _) = played(&[(0, &[]), (100, &[(200, 100)]), (5000, &[])]);
        assert!(recorder.flashes().is_empty());
        // Clicked, goes out with the next round, and then lights up itself.
        let square: &[(i32, i32)] = &[(200, 100)];
        let frames: [(u64, &[(i32, i32)]); 5] = [(0, &[]), (100, square), (900, &[]), (1500, square), (2300, &[])];
        assert_eq!(played(&frames).0.flashes().len(), 2);
        let (recorder, begin) = played_with(&frames, &[50]);
        assert_eq!(recorder.flashes().iter().map(|f| f.at - begin).collect::<Vec<_>>(), [Duration::from_millis(1500)]);
    }
}
