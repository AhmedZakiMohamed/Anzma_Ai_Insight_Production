"""A message that is ONLY everyday small talk (greeting, thanks, goodbye, compliment, "who are you", a joke) gets a fixed Egyptian
reply in the masculine form: the model mixed genders, answered a goodbye with a greeting and garbled jokes. Anything more than
small talk goes to the model as usual."""
from __future__ import annotations

from app.boxes.chat.impl import lexicon

# kind -> (phrases, reply). When a message holds several kinds, the FIRST kind listed here wins ("تمام شكرا" is thanks).
_KINDS: dict[str, tuple[tuple[str, ...], str]] = {
    "night": (("تصبح على خير", "تصبحوا على خير", "ليلة سعيدة"), "وإنت من أهله! لو احتجت أي حاجة عن المبنى أنا موجود."),
    "bye": (("مع السلامة", "يلا سلام", "سلام", "باي", "باي باي"), "مع السلامة! لو احتجت أي حاجة أنا موجود."),
    "thanks": (("شكرا", "شكرا جزيلا", "الف شكر", "متشكر", "متشكرين", "ميرسي", "تسلم", "تسلم ايدك", "تسلم ايديك", "جزاك الله خيرا"),
               "العفو، تحت أمرك. لو محتاج أي حاجة تانية عن المبنى قولي."),
    "joke": (("قولي نكتة", "قول نكتة", "احكيلي نكتة", "عايز نكتة", "عاوز نكتة", "نكتة"),
             "مرة تكييف اشتكى لزميله وقاله: أنا طول اليوم شغال ومحدش حاسس بيا. رد عليه: بالعكس، أول ما تفصل كلهم هيحسوا."),
    "who": (("انت مين", "مين انت", "انت بتعمل ايه", "بتعمل ايه", "بتعرف تعمل ايه", "تقدر تعمل ايه"),
            "أنا المساعد الذكي في Anzma AI Insight، بساعدك تتابع بيانات المبنى المتاحة لحسابك. أنا للاطلاع بس، ومش بتحكم في أي جهاز."),
    "help": (("ممكن تساعدني", "تقدر تساعدني", "محتاج مساعدة", "عايز مساعدة"), "أكيد! قولي عايز تعرف إيه عن المبنى."),
    "how": (("ازيك", "ازي حضرتك", "عامل ايه", "اخبارك ايه", "ايه اخبارك", "ايه الاخبار", "انت كويس", "عامل ايه النهارده"),
            "أنا تمام، الحمد لله، وإنت أخبارك إيه؟ تحب تعرف إيه عن المبنى؟"),
    "salam": (("السلام عليكم", "سلام عليكم", "السلام عليكم ورحمة الله", "السلام عليكم ورحمة الله وبركاته"),
              "وعليكم السلام، أهلاً بيك! تحب تعرف إيه عن المبنى؟"),
    "morning": (("صباح الخير", "صباح النور", "صباح الفل", "صباح الورد", "صباحو"), "صباح النور! تحب تعرف إيه عن المبنى النهارده؟"),
    "evening": (("مساء الخير", "مساء النور", "مساء الفل", "مساء الورد"), "مساء النور! تحب تعرف إيه عن المبنى؟"),
    "praise": (("منور", "منورنا", "الله ينور عليك", "برافو", "برافو عليك", "عاش", "احسنت"), "الله يخليك، ده نورك! تحب تعرف إيه عن المبنى؟"),
    "hello": (("اهلا", "اهلا وسهلا", "هاي", "هلا", "مرحبا"), "أهلاً بيك! تحب تعرف إيه عن المبنى؟"),
    "fine": (("تمام", "كويس", "انا تمام", "انا كويس", "الحمد لله", "وانت", "وانت عامل ايه"),
             "الحمد لله، دايماً يا رب! تحب تعرف إيه عن المبنى؟"),
}
_FILLER = ("يا باشا", "يا ريس", "يا معلم", "يا صاحبي", "يا فندم", "يا كبير", "النهارده", "يا")
_MARKS = str.maketrans({mark: " " for mark in "؟?!.،,؛"})


def _without(words: str, phrase: str) -> str:
    return " ".join(f" {words} ".replace(f" {phrase} ", " ").split())


def egyptian(text: str) -> str | None:
    """The reply for a message that is only small talk, else None."""
    words = " ".join(lexicon.norm(text).translate(_MARKS).split())
    found: set[str] = set()
    phrases = sorted(((lexicon.norm(p), kind) for kind, (all_, _) in _KINDS.items() for p in all_), key=lambda x: -len(x[0]))
    for phrase, kind in phrases:                        # longest first, so "وانت عامل ايه" is not read as two things
        if f" {phrase} " in f" {words} ":
            words = _without(words, phrase)
            found.add(kind)
    for filler in _FILLER:
        words = _without(words, lexicon.norm(filler))
    if words or not found:
        return None
    return next(reply for kind, (_, reply) in _KINDS.items() if kind in found)
