//! The line above the message box on a new chat. A different one each time.

/// Fits any hour and any person. Also used with a neutral greeting.
const PLAIN: &[&str] = &[
    "How can I help?", "What’s on your mind?", "Where should we start?", "What are we figuring out?", "What would you like to know?",
    "Ask me anything", "What’s the question?", "What are you curious about?", "Let’s get into it", "Ready when you are",
    "What’s next?", "What are you working on?", "Got something to untangle?", "Let’s think it through", "Start anywhere",
    "What needs an answer?", "Tell me what you’re after", "What should we look at?", "Let’s make sense of it", "Where do you want to go with this?",
    "What are we solving?", "Bring me a puzzle", "Something to look up?", "Let’s work it out", "What’s the plan?",
    "What would help right now?", "Drop a thought here", "A blank page, full of options", "What’s worth knowing?", "One question at a time",
    "What are we learning?", "Let’s dig in", "What do you want to understand?", "Pick a thread and pull", "What should we settle?",
    "Got a rough idea? Good enough", "What’s the first step?", "Say it messy, we’ll tidy it", "What’s been bugging you?", "Let’s take a look",
];

const LOOSE: &[&str] = &[
    "Back at it", "Okay, hit me", "What’s cooking?", "Big plans or small ones?", "What’s the move?",
    "Alright, what have we got?", "Good to see you", "Go on, surprise me", "Let’s cook", "The floor is yours",
    "Fresh chat, who’s this?", "Spill it", "What’s the vibe?", "Make it weird, I dare you", "Tiny question? Huge question?",
    "Thinking cap on", "What rabbit hole today?", "We could solve something", "Any wild theories?", "Your move",
    "Let’s start some trouble", "All ears, no ears", "Your PC is listening. Only yours", "No cloud in sight", "Running on your own power",
    "Locally sourced thoughts", "Fans spinning, ideas too", "What did you break?", "Let’s get nerdy", "What are we pretending to understand?",
    "Hot takes welcome", "Warmed up and ready", "Pull up a chair", "Let’s hear it", "What’s the story?",
    "Plot twist incoming?", "Same time, new question", "A wild idea appears", "What’s the side quest?", "Main quest or side quest?",
];

const NAMED: &[&str] = &[
    "Hey {name}", "Welcome back, {name}", "What’s up, {name}?", "Good to see you, {name}", "{name} returns",
    "What’s on your mind, {name}?", "Where to, {name}?", "Ready when you are, {name}", "What’s next, {name}?", "How’s it going, {name}?",
    "Your move, {name}", "Alright {name}, hit me", "Back at it, {name}", "What are we doing, {name}?", "Talk to me, {name}",
    "The floor is yours, {name}", "What’s the plan, {name}?", "Let’s go, {name}", "Hi {name}, where were we?", "{name}, you had an idea?",
    "Okay {name}, big or small?", "What did you find, {name}?", "Hey {name}, got a minute?", "There you are, {name}", "Something brewing, {name}?",
];

const MORNING: &[&str] = &[
    "Good morning", "Morning. Coffee first?", "Fresh day, fresh chat", "Early start?", "What’s on for today?",
    "Morning brain, go easy", "First thought of the day?", "Let’s set up the day", "Sun’s up, what’s up?", "Up before the bugs",
    "Slow start or full speed?", "One coffee, one question",
];
const MORNING_NAMED: &[&str] = &[
    "Good morning, {name}", "Morning, {name}", "Rise and shine, {name}", "Coffee and questions, {name}?", "You’re up early, {name}",
    "New day, {name}", "Morning, {name}. What’s first?", "Hey {name}, sleep well?",
];
const DAY: &[&str] = &[
    "Good afternoon", "Afternoon. What’s left?", "Lunch break thoughts?", "Halfway through the day", "Afternoon slump? Ask me something",
    "Still plenty of day left", "Second wind?", "What are we getting done?", "Midday check-in", "Snack and a question?",
];
const DAY_NAMED: &[&str] = &[
    "Good afternoon, {name}", "Afternoon, {name}", "How’s the day, {name}?", "Keeping busy, {name}?", "Making progress, {name}?",
    "Hey {name}, what’s left today?",
];
const EVENING: &[&str] = &[
    "Good evening", "Evening. What’s up?", "Winding down or gearing up?", "One more thing before dinner?", "Evening thoughts",
    "The good hours", "Off the clock, on a roll", "What’s for tonight?", "Golden hour for ideas", "Evening shift, reporting in",
    "Couch research?",
];
const EVENING_NAMED: &[&str] = &[
    "Good evening, {name}", "Evening, {name}", "How was the day, {name}?", "Tonight’s project, {name}?", "Still going, {name}?",
    "Evening, {name}. What’s the plan?", "Settle in, {name}",
];
const NIGHT: &[&str] = &[
    "Late night jam", "Can’t sleep?", "Night owl hours", "The quiet hours", "Just one more question",
    "Midnight thoughts?", "It’s late. Let’s go", "Everyone else is asleep", "Moonlight research", "Bedtime is a suggestion",
    "Night shift", "The best ideas come too late", "Dark mode, obviously", "3 a.m. energy", "Tomorrow can wait",
];
const NIGHT_NAMED: &[&str] = &[
    "Up late, {name}?", "Late night jam, {name}?", "Night owl {name}", "Still up, {name}?", "One more, {name}?",
    "Burning the midnight oil, {name}?", "Sleep is overrated, {name}", "Hey {name}, it’s late",
];

const WORK: &[&str] = &[
    "What should Core do?", "What are we building?", "What needs fixing?", "Hand it over", "What’s the task?",
    "Point me at it", "What’s broken?", "Let’s ship something", "What should change?", "Name the job",
    "Where does it hurt?", "What’s next on the list?", "Describe it, I’ll do it", "Which file is haunting you?", "Let’s build",
    "What’s the ticket?", "Ready to work", "Give me something to do", "Tools are out", "Let’s clear the backlog",
];
const WORK_LOOSE: &[&str] = &[
    "Works on my machine", "Let’s break it properly", "Bugs beware", "Who wrote this? Oh. You did", "It compiled once",
    "Refactor o’clock", "Let’s delete some code", "TODO: everything", "Red tests? Let’s turn them", "The linter sent me",
    "Semicolons at the ready", "Rubber duck, upgraded", "Git happens", "Off by one? Off by none", "It’s always the config",
    "Let’s find that one line", "Undo is standing by", "Hard hat on", "Move fast, keep backups", "Have you tried turning it on?",
    "Less code, more done", "Tabs or spaces, no judgment", "Merge conflicts welcome", "One does not simply fix one bug", "Let’s make it boring and reliable",
];
const WORK_NAMED: &[&str] = &[
    "What are we building, {name}?", "Hand it over, {name}", "What needs fixing, {name}?", "Back to work, {name}", "What’s the job, {name}?",
    "Let’s ship it, {name}", "Tools are out, {name}", "What did you break, {name}?", "Ready to build, {name}", "Where were we, {name}?",
];
const WORK_PLACE: &[&str] = &[
    "What should Core do in {place}?", "What’s next for {place}?", "Back in {place}", "What needs work in {place}?", "Let’s improve {place}",
    "{place} is open", "What are we changing in {place}?", "How’s {place} doing?", "{place}, round two", "Let’s look at {place}",
    "What’s missing in {place}?", "Something off in {place}?",
];
const WORK_NIGHT: &[&str] = &[
    "Late night build", "One last commit?", "Night shift at the code mine", "Deploy at midnight? Bold", "Just one more fix",
    "The bugs come out at night", "Code now, sleep later",
];
const PLACE: &[&str] = &["What’s next for {place}?", "Back to {place}", "{place}: where were we?", "Let’s get on with {place}", "What does {place} need?", "Thinking about {place}"];

pub struct Scene<'a> {
    pub name: &'a str,
    /// The folder in Core, the project in Thread.
    pub place: &'a str,
    pub core: bool,
    pub neutral: bool,
}

/// The same choice for the same number, so the line stays put while it is on screen.
pub fn pick((seed, hour): (u32, Option<u8>), scene: &Scene) -> String {
    let mut mix = u64::from(seed).wrapping_add(0x9e37_79b9_7f4a_7c15);
    mix = (mix ^ (mix >> 30)).wrapping_mul(0xbf58_476d_1ce4_e5b9);
    mix = (mix ^ (mix >> 27)).wrapping_mul(0x94d0_49bb_1331_11eb);
    mix ^= mix >> 31;
    let pools = pools(hour, scene);
    // A pool first, then a line, so the short lists about the hour come up as well.
    let pool = pools[(mix % pools.len() as u64) as usize];
    pool[((mix >> 20) % pool.len() as u64) as usize]
        .replace("{name}", scene.name)
        .replace("{place}", scene.place)
}

fn pools(hour: Option<u8>, scene: &Scene) -> Vec<&'static [&'static str]> {
    let mut pools = if scene.core { vec![WORK] } else { vec![PLAIN] };
    if !scene.place.is_empty() {
        pools.push(if scene.core { WORK_PLACE } else { PLACE });
    }
    if scene.neutral {
        return pools;
    }
    pools.push(if scene.core { WORK_LOOSE } else { LOOSE });
    let (plain, named) = match hour {
        Some(5..=11) => (MORNING, MORNING_NAMED),
        Some(12..=17) => (DAY, DAY_NAMED),
        Some(18..=22) => (EVENING, EVENING_NAMED),
        Some(_) => (NIGHT, NIGHT_NAMED),
        None => (PLAIN, NAMED),
    };
    if !scene.core {
        pools.push(plain);
    } else if matches!(hour, Some(0..=4 | 23)) {
        pools.push(WORK_NIGHT);
    }
    if !scene.name.is_empty() {
        pools.push(if scene.core { WORK_NAMED } else { NAMED });
        if !scene.core {
            pools.push(named);
        }
    }
    pools
}

#[test]
fn greetings_vary_and_keep_their_promises() {
    use std::collections::HashSet;
    let scene = |name, place, core, neutral| Scene { name, place, core, neutral };
    let mut all = HashSet::new();
    for hour in (0..24).map(Some).chain([None]) {
        for seed in 0..3000 {
            for (place, core) in [("", false), ("", true), ("notes", true), ("Study", false)] {
                let line = pick((seed, hour), &scene("Alex", place, core, false));
                assert!(!line.contains('{') && line.chars().count() < 48, "{line}");
                all.insert(line);
                let line = pick((seed, hour), &scene("", place, core, false));
                assert!(!line.contains('{') && !line.contains(" ,") && !line.trim().is_empty(), "{line}");
            }
            // Neutral leaves out the name and the hour.
            let line = pick((seed, hour), &scene("Alex", "", false, true));
            assert!(PLAIN.contains(&line.as_str()));
        }
    }
    assert!(all.len() > 250, "{}", all.len());
    // A line stays put while it is on screen.
    assert_eq!(pick((7, Some(9)), &scene("Alex", "", false, false)), pick((7, Some(9)), &scene("Alex", "", false, false)));
    let lists = [PLAIN, LOOSE, NAMED, MORNING, MORNING_NAMED, DAY, DAY_NAMED, EVENING, EVENING_NAMED, NIGHT, NIGHT_NAMED, WORK, WORK_LOOSE, WORK_NAMED, WORK_PLACE, WORK_NIGHT, PLACE];
    for (named, list) in lists.iter().map(|list| (list.iter().any(|l| l.contains("{name}")), list)) {
        assert!(list.iter().all(|l| l.contains("{name}") == named));
    }
}
