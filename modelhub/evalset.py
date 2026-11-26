"""Arka eval: a small self-graded test for models Artificial Analysis does not score.

Every item has one checkable answer (numbers, exact words, strict formats), so grading needs no
judge model. `example` is a reference reply that must pass; the tests enforce it.
"""
from __future__ import annotations

import json
import re

ANSWER_RULE = "\n\nThink as needed, then end with one final line exactly like: ANSWER: <answer>"


def _num(text: str) -> str:
    text = re.sub(r"(?<=\d)\.(?=\d{3}(?!\d))", "", text)  # 47.000 (Indonesian thousands) -> 47000
    return re.sub(r"[^\d/.-]", "", text.replace(",", "").replace("rp", "")).rstrip(".")


def _word(text: str) -> str:
    return re.sub(r"[^a-z0-9/]", "", text.lower())


def _three_words(reply: str) -> bool:
    words = reply.split()
    colors = {"red", "yellow", "blue", "green", "cyan", "magenta"}
    return re.fullmatch(r"[a-z]+ [a-z]+ [a-z]+", reply) is not None and len(set(words) & colors) == 3


def _json(reply: str) -> bool:
    try:
        return json.loads(reply) == {"city": "Bandung", "year": 1810}
    except ValueError:
        return False


def _translation(reply: str) -> bool:
    low = reply.lower().replace("’", "'")
    return bool(re.search(r"have(n't| not) eaten", low)) and "morning" in low and len(low) < 120


# kind "answer": compare the ANSWER line with `answer` using `norm`; kind "whole": `check` sees the full reply
ITEMS = [
    {"id": "pens", "kind": "answer", "norm": _num, "answer": "47000",
     "prompt": "A shop sells pens at 3 for 7,000 rupiah; single pens outside a set of 3 cost 2,500 each. "
               "What is the cheapest price in rupiah for exactly 20 pens?",
     "example": "6 sets = 18 pens = 42,000, plus 2 singles = 5,000.\nANSWER: 47000"},
    {"id": "sum35", "kind": "answer", "norm": _num, "answer": "9368",
     "prompt": "What is the sum of all integers from 1 to 200 inclusive that are divisible by 3 or by 5?",
     "example": "ANSWER: 9368"},
    {"id": "cubes", "kind": "answer", "norm": _num, "answer": "2716",
     "prompt": "Compute 17^3 - 13^3.", "example": "ANSWER: 2716"},
    {"id": "divisors", "kind": "answer", "norm": _num, "answer": "54",
     "prompt": "How many positive divisors does 7200 have?", "example": "ANSWER: 54"},
    {"id": "dice", "kind": "answer", "norm": _num, "answer": "5/36",
     "prompt": "Two fair six-sided dice are rolled. What is the probability that the sum is 8? Give a reduced fraction.",
     "example": "ANSWER: 5/36"},
    {"id": "letters", "kind": "answer", "norm": _num, "answer": "6",
     "prompt": "How many times does the letter r appear in the phrase \"strawberry raspberry\"?",
     "example": "ANSWER: 6"},
    {"id": "reverse", "kind": "answer", "norm": _word, "answer": "nasadrecek",
     "prompt": "Write the word \"kecerdasan\" reversed, letter by letter, in lowercase.",
     "example": "ANSWER: nasadrecek"},
    {"id": "weekday", "kind": "answer", "norm": _word, "answer": "saturday",
     "prompt": "1 March 2024 was a Friday. What day of the week was 1 March 2025? Answer with the English day name.",
     "example": "ANSWER: Saturday"},
    {"id": "height", "kind": "answer", "norm": _word, "answer": "budi",
     "prompt": "Ani is taller than Budi. Citra is shorter than Budi. Dodi is taller than Ani. "
               "Who is the second shortest of the four?",
     "example": "ANSWER: Budi"},
    {"id": "mutable", "kind": "answer", "norm": _num, "answer": "6",
     "prompt": "What does this Python 3 program print?\n\ndef f(x, acc=[]):\n    acc.append(x)\n    return len(acc)\n\n"
               "print(f(1) + f(2) + f(3))",
     "example": "ANSWER: 6"},
    {"id": "sortkey", "kind": "answer", "norm": _word, "answer": "b9",
     "prompt": "What does this Python 3 program print?\n\n"
               "print(sorted([\"b10\", \"a2\", \"b9\", \"a10\"], key=lambda s: (s[0], int(s[1:])))[2])",
     "example": "ANSWER: b9"},
    {"id": "residues", "kind": "answer", "norm": _num, "answer": "7",
     "prompt": "What does this Python 3 program print?\n\nprint(len({i % 7 for i in range(0, 100, 3)}))",
     "example": "ANSWER: 7"},
    {"id": "trains", "kind": "answer", "norm": _num, "answer": "1317",
     "prompt": "Train A leaves Jakarta at 12:00 at 80 km/h toward Bandung, 180 km away. Train B leaves Bandung at "
               "12:30 at 100 km/h toward Jakarta on a parallel track. At what time do they meet? Answer as HHMM "
               "in 24-hour time, rounded to the nearest minute.",
     "example": "A covers 40 km by 12:30, 140 km left at 180 km/h = 46.67 min.\nANSWER: 1317"},
    {"id": "three_words", "kind": "whole", "check": _three_words,
     "prompt": "Name the three primary colors of paint (red, yellow, blue). Reply with exactly three words, "
               "all lowercase, separated by single spaces, with no punctuation and nothing else.",
     "example": "red yellow blue"},
    {"id": "json", "kind": "whole", "check": _json,
     "prompt": "Reply with only a JSON object with the key \"city\" set to the string \"Bandung\" and the key "
               "\"year\" set to the integer 1810. No code fences, no other text.",
     "example": "{\"city\": \"Bandung\", \"year\": 1810}"},
    {"id": "translate", "kind": "whole", "check": _translation,
     "prompt": "Terjemahkan kalimat ini ke bahasa Inggris dan balas hanya dengan terjemahannya: "
               "\"Saya belum makan sejak pagi.\"",
     "example": "I haven't eaten since this morning."},
]

def strip_thinking(reply: str) -> str:
    return re.sub(r"<think>.*?</think>", "", reply or "", flags=re.S).strip()


def final_answer(reply: str) -> str | None:
    found = re.findall(r"^[\s*_#>-]*answer[\s*_]*:[\s*_]*(.+?)[\s*_]*$", reply, flags=re.I | re.M)
    return found[-1] if found else None


def prompt_for(item: dict) -> str:
    return item["prompt"] + (ANSWER_RULE if item["kind"] == "answer" else "")


def grade(item: dict, reply: str) -> bool:
    reply = strip_thinking(reply)
    if item["kind"] == "whole":
        return item["check"](reply)
    answer = final_answer(reply)
    return answer is not None and item["norm"](answer.lower()) == item["answer"]
