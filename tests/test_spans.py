"""Steps between dates in an explanation must be right, not only the date they lead to."""
from datetime import date, timedelta

import pytest

from backend.spans import right_steps, stated_day

TODAY = date(2026, 12, 29)
MIXED = ("Use Python to compute the sum of the squares of the even integers from 1 through 100. Then, assuming today is December 29, 2026, "
         "tell me the date and weekday 45 days from today. Do not use the web. Say which tool you used for each calculation.")
SEEN = """Both done with the **Python tool**:

- **Sum of squares of even integers 1–100: 171,700**
- **45 days from today: Friday, February 12, 2027**

```text
Dec 29 ──3 days──▶ Dec 31 ──31──▶ Jan 31 ──11──▶ Feb 12
```"""


def fixed(answer, request="How long is that?", today=TODAY):
    once, changes = right_steps(answer, request, today)
    assert right_steps(once, request, today) == (once, []), "a second look must find nothing"
    return once, changes


def test_the_drawing_from_the_independent_test():
    answer, changes = fixed(SEEN, MIXED)
    assert "Dec 29 ──2 days──▶ Dec 31 ──31──▶ Jan 31 ──12──▶ Feb 12" in answer and len(changes) == 2
    assert answer.replace("2 days──", "3 days──").replace("──12", "──11") == SEEN, "nothing else moves"


@pytest.mark.parametrize("wrong,right", [
    # Ends of months and years, with every way to draw a step.
    ("Jan 30 --2 days--> Jan 31 --28--> Feb 28", "Jan 30 --1 day--> Jan 31 --28--> Feb 28"),
    ("Apr 28, 2026 → 3 days → Apr 30, 2026", "Apr 28, 2026 → 2 days → Apr 30, 2026"),
    ("December 30, 2026 -> January 2, 2027 (4 days)", "December 30, 2026 -> January 2, 2027 (3 days)"),
    ("2026-12-29 → 2027-01-05: 8 days", "2026-12-29 → 2027-01-05: 7 days"),
    ("- From December 29 to January 31 is 32 days.", "- From December 29 to January 31 is 33 days."),
    ("There are 30 days from March 1 to April 1.", "There are 31 days from March 1 to April 1."),
    ("29 December 2026 + 5 days = 2 January 2027", "29 December 2026 + 4 days = 2 January 2027"),
    ("```text\nDec 29\n  │ 3 days\n  ▼\nDec 31\n  │ 31 days\n  ▼\nJan 31\n```", "```text\nDec 29\n  │ 2 days\n  ▼\nDec 31\n  │ 31 days\n  ▼\nJan 31\n```"),
    # Leap years.
    ("Feb 27, 2028 → 2 days → Mar 1, 2028", "Feb 27, 2028 → 3 days → Mar 1, 2028"),
    ("Feb 27, 2027 → 3 days → Mar 1, 2027", "Feb 27, 2027 → 2 days → Mar 1, 2027"),
    ("Feb 28, 2100 → 2 days → Mar 1, 2100", "Feb 28, 2100 → 1 day → Mar 1, 2100"),
    ("Feb 28, 2000 → 1 day → Mar 1, 2000", "Feb 28, 2000 → 2 days → Mar 1, 2000"),
    # Told in words.
    ("From Dec 29, 3 days get you to December 31, 31 more to January 31, and the remaining 11 land on February 12.",
     "From Dec 29, 2 days get you to December 31, 31 more to January 31, and the remaining 12 land on February 12."),
])
def test_wrong_steps_are_put_right(wrong, right):
    assert fixed(wrong)[0] == right
    assert right_steps(right, "How long is that?", TODAY) == (right, [])


def test_the_day_is_wrong_when_the_number_was_asked_for():
    asked = "What is 45 days after December 29, 2026?"
    assert fixed("45 days after December 29, 2026 is Friday, February 13, 2027.", asked)[0] == "45 days after December 29, 2026 is Friday, February 12, 2027."
    chain = "Dec 29 ──2 days──▶ Dec 31 ──31──▶ Jan 30 ──12──▶ Feb 11"
    assert fixed(chain, asked)[0] == "Dec 29 ──2 days──▶ Dec 31 ──31──▶ Jan 31 ──12──▶ Feb 12"
    assert fixed("60 days before March 1, 2028 is December 31, 2027.", "What is 60 days before March 1, 2028?")[0] == "60 days before March 1, 2028 is January 1, 2028."


@pytest.mark.parametrize("request_,answer,right", [
    ("In a story, today is January 1, 2020. What is 45 days from today in the story?", "Jan 1 ──29 days──▶ Jan 31 ──15──▶ Feb 15", "Jan 1 ──30 days──▶ Jan 31 ──15──▶ Feb 15"),
    ("Assume today is February 20, 2024. What is 15 days from today?", "Feb 20 ──8 days──▶ Feb 29 ──6──▶ Mar 6", "Feb 20 ──9 days──▶ Feb 29 ──6──▶ Mar 6"),
    ("Pretend today is February 20, 2023. What is 15 days from today?", "Feb 20 → 9 days → Feb 28 → 7 days → Mar 7", "Feb 20 → 8 days → Feb 28 → 7 days → Mar 7"),
])
def test_invented_days_use_their_own_year(request_, answer, right):
    assert fixed(answer, request_)[0] == right


@pytest.mark.parametrize("answer,asked", [
    ("Dec 29 ──2 days──▶ Dec 31 ──31──▶ Jan 31 ──12──▶ Feb 12", MIXED),
    ("(Dec 29 → 2 days to year-end, then 43 more days lands on Feb 12; Tuesday + 45 days = Friday.)", MIXED),
    ("The math: 2 days get you to December 31, 31 more to January 31, and the remaining 12 land on February 12.", MIXED),
    ("From Dec 29, 2 days get you to Dec 31, and 33 days in total then lead to January 31.", ""),
    ("Feb 27 → 2 days → Mar 1", ""), ("Feb 27 → 3 days → Mar 1", ""),                      # the year decides, and nobody named one
    ("Dec 29 → 3 working days → Jan 1", ""), ("Dec 29 to Dec 31 is 3 days, inclusive.", ""),
    ("Dec 29 → 3 days → Dec 31", "How many days is that, counting both ends inclusive?"),
    ("Dec 29 → 3 weeks → Jan 19", ""), ("Dec 29 → Jan 5 → Jan 12", "every 7 days"),
    ("It is not true that Dec 29 → 3 days → Dec 31.", ""), ("You wrote \"Dec 29 → 3 days → Dec 31\".", ""),
    ("> Dec 29 → 3 days → Dec 31", ""), ("Dec 29 → 3 days → Dec 31", "Is this right: Dec 29 → 3 days → Dec 31"),
    ("```python\n# Dec 29 -> 3 days -> Dec 31\n```", ""), ("`Dec 29 -> 3 days -> Dec 31`", "What does `Dec 29 -> 3 days -> Dec 31` print?"),
    ("Two days to go: 2 meetings on December 30, then 3 more on December 31.", ""),
    ("The hotel is free from Dec 29 to Dec 31 and costs 90 per night for 5 days.", ""),
    ("Between December 29 and December 31 there are 1 days in between.", ""),
    ("Day 1 has 40 → Dec 31", "In my own calendar every month has 40 days. What is 45 days after Dec 29?"),
    ("Version 3 -> Dec 31, 2026", ""), ("Dec 29 → 12:30 → Dec 31", ""), ("Dec 29 → $3 → Dec 31", ""),
])
def test_right_unclear_or_quoted_steps_stay(answer, asked):
    assert right_steps(answer, asked, TODAY) == (answer, [])


def test_recorded_output_is_never_changed():
    line = "Dec 29 -> 3 days -> Dec 31"
    assert right_steps(f"Output:\n\n```text\n{line}\n```", "Run it.", TODAY, [["start", line]]) == (f"Output:\n\n```text\n{line}\n```", [])


def test_steps_that_fit_neither_way_are_marked():
    answer, changes = fixed("Dec 29 ──5 days──▶ Dec 31 ──31──▶ Jan 31", "What is 45 days after December 29, 2026?")
    assert answer.endswith("> **Dates checked:** December 29 to December 31 is 2 days, not 5.") and changes


def test_every_start_through_four_years():
    """Right drawings stay and wrong ones are put right, for every day around every end of a month."""
    day, asked = date(2023, 1, 1), 0
    while day < date(2027, 3, 1):
        end = day.replace(day=1) + timedelta(days=31)
        end = end.replace(day=1) - timedelta(days=1)
        goal = day + timedelta(days=45)
        a, b = (end - day).days, (goal - end).days
        request = f"Assume today is {day:%B} {day.day}, {day.year}. What is 45 days from today?"

        def draw(a, b):
            return f"{day:%b} {day.day} --{a} days--> {end:%b} {end.day} --{b} days--> {goal:%b} {goal.day}"
        if a > 1:
            assert right_steps(draw(a, b), request, TODAY) == (draw(a, b), []), day
            assert right_steps(draw(a + 1, b - 1), request, TODAY)[0].replace("---", "--") == draw(a, b), day
            asked += 1
        day += timedelta(days=1)
    assert asked > 1300


def test_which_day_a_message_sets():
    assert stated_day("Assuming today is December 29, 2026, what is next?", TODAY) == date(2026, 12, 29)
    assert stated_day("In a story, today is January 1, 2020.", TODAY) == date(2020, 1, 1)
    assert stated_day("My flight is on January 1, 2020.", TODAY) is None


LEAP = "In a story, today is January 20, 2028. What date is 60 days from today in the story? Show the steps."


@pytest.mark.parametrize("wrong,right", [
    # From a reply of Qwen: the days are right, a weekday on the way is not. January 31, 2028 is a Monday.
    ("```text\nThu Jan 20 --11 days--> Sun Jan 31\nSun Jan 31 --29 days--> Tue Feb 29   (2028 is a leap year)\nTue Feb 29 --20 days--> Mon Mar 20\n```",
     "```text\nThu Jan 20 --11 days--> Mon Jan 31\nMon Jan 31 --29 days--> Tue Feb 29   (2028 is a leap year)\nTue Feb 29 --20 days--> Mon Mar 20\n```"),
    ("Thu Jan 20 --11 days--> Sun Jan 31 --29 days--> Tue Feb 29", "Thu Jan 20 --11 days--> Mon Jan 31 --29 days--> Tue Feb 29"),
    ("60 mod 7 = 4, so Thursday + 4 days lands on Sunday.", "60 mod 7 = 4, so Thursday + 4 days lands on Monday."),
    ("Thu + 60 days = Sun", "Thu + 60 days = Mon"),
])
def test_weekdays_on_the_way_are_right_too(wrong, right):
    assert fixed(wrong, LEAP)[0] == right
    assert right_steps(right, LEAP, TODAY) == (right, [])


@pytest.mark.parametrize("answer,asked", [
    ("Sun Mar 5 → 2 days → Tue Mar 7", "Which weekdays are they?"),              # no year is known
    ("Thursday + 4 days is not Sunday.", LEAP), ("Tuesday + 45 days = Friday", MIXED),
    ("Thursday + 4 business days = Wednesday", "Count business days."),
])
def test_weekdays_that_are_right_or_open_stay(answer, asked):
    assert right_steps(answer, asked, TODAY) == (answer, [])
