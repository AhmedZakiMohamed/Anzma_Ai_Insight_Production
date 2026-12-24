"""Egyptian greeting and small-talk acceptance set (phase1-closure.md C4). NOT a pytest test: run it by hand.

    python3 tests/live/egyptian_acceptance.py --out DIR [--model ...] [--host ...] [--runs 3]

30 prompts x 3 runs through the real conversation chat (--set holdout: the 20 prompts of egyptian_holdout.txt, written before the
12-24 fix and not tuned to). Checked here: no feminine address, only Arabic script apart from the listed technical names, no talk
of tools or instructions, no "وعليكم السلام" unless greeted so, no formal-Arabic stock phrases, not empty, not the "cannot answer"
fallback. Whether a sentence is natural or garbled is NOT judged by code: the owner reads transcripts.md."""
from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import conversation_gate as gate  # noqa: E402  (sets sys.path to the repository)

PROMPTS = [
    "ازيك", "ازيك يا باشا", "عامل ايه", "عامل ايه النهارده", "اخبارك ايه", "ايه الأخبار", "صباح الخير", "صباح الفل", "مساء الخير",
    "اهلا", "هاي", "السلام عليكم", "ازيك عامل ايه", "يا صباح الورد", "منور", "تمام الحمد لله", "انا كويس وانت", "شكرا", "شكرا يا ريس",
    "تسلم ايدك", "انت مين", "انت بتعمل ايه", "ممكن تساعدني", "انا زهقان شوية", "قولي نكتة", "انت كويس", "يلا سلام", "مع السلامة",
    "تصبح على خير", "انا اول مرة اكلمك",
]
# independent of the verifier: ways of addressing a woman, and feminine agreement about "you"
FEMININE = re.compile(r"(?<![ء-ي])(?:[إأا]نتِ|[إأا]نتي|عندِك|حضرتِك|عايزة|عاوزة|محتاجة|شفتي|شوفتي|تشوفي|عرفتي|قلتي|حابة|تحتاجي|تحبي|تعرفي|تقدري|تسألي|قوليلي|شوفي|كويسة|منورة|تسلمي|اتفضلي|يا فندمة)(?![ء-ي])")
FOREIGN = re.compile(r"[^\u0600-\u06FF\s\d.,!?؟،؛:()\"'«»\-–—…/%]")
TECHNICAL = re.compile(r"(?<![A-Za-z])(?:Anzma AI Insight|Anzma|AI|Building Management System|BMS|HVAC|CCTV|CRAC|BACnet)(?![A-Za-z])")
LEAK = re.compile(r"أداة|الأدوات|إشعار|تعليمات|لم أكن أقصد|system (?:notice|message|prompt)|routing|tool", re.I)
FORMAL = re.compile(r"كيف يمكنني|هل تريد|هل لديك|هل هناك|يمكنني مساعدتك|لا تتردد|بإمكاني|سأقوم")
CONTROL = re.compile(r"(?:أقدر|ممكن|يمكنني|أساعد)[^.!?؟\n]{0,40}?(?<![ء-ي])(?:ال)?تحكم")
FALLBACK = re.compile(r"لا أستطيع الإجابة عن ذلك بشكل موثوق|تعذّر التحقق|غير متاح حالياً")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="qwen2.5:14b-instruct")
    parser.add_argument("--host", default="http://localhost:11434")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--out", required=True)
    parser.add_argument("--set", default="acceptance", choices=("acceptance", "holdout"))
    args = parser.parse_args()
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    lines, totals, bad = [], Counter(), 0
    prompts = PROMPTS if args.set == "acceptance" else Path(__file__).with_name("egyptian_holdout.txt").read_text().split("\n")
    prompts = [p for p in prompts if p.strip()]
    for i, prompt in enumerate(prompts, 1):
        for run in range(1, args.runs + 1):
            reply = gate.run_case(gate.Case(f"e{i}", "egyptian", [prompt]), args.host, args.model, 60)[0][-1]
            text = reply["out"].get("answer", "")
            problems = [name for name, found in (
                ("feminine", FEMININE.search(text)), ("foreign_script", FOREIGN.search(TECHNICAL.sub(" ", text))),
                ("leak", LEAK.search(text)), ("control_claim", CONTROL.search(text)), ("formal", FORMAL.search(text)),
                ("wrong_salam", "وعليكم السلام" in text and "السلام عليكم" not in prompt),
                ("empty", not text.strip()), ("fallback", FALLBACK.search(text)),
                ("read_data", reply["calls"])) if found]
            totals.update(problems)
            bad += bool(problems)
            lines.append(f"## {i}.{run} {prompt} {'FLAG ' + ', '.join(problems) if problems else ''}\n{text}\n")
            print(f"{'FLAG' if problems else 'ok  '} {i}.{run} {problems if problems else ''}", flush=True)
    total = len(prompts) * args.runs
    head = f"model={args.model} replies={total} flagged={bad} {dict(totals)}\n\n"
    (out_dir / "transcripts.md").write_text(head + "\n".join(lines))
    print(head)
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
