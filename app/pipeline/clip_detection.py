"""Local transcript-driven highlight selection using saved Whisper segments."""
import re


HOOKS = {
    "actually", "believe", "biggest", "best", "finally", "imagine", "important",
    "impossible", "never", "secret", "surprising", "truth", "unexpected", "unbelievable",
    "wow", "worst", "hvad", "hvordan", "derfor", "hemmelighed", "faktisk", "pludselig",
}
STORY = {"after", "before", "finally", "first", "later", "moment", "once", "story", "then", "when", "day", "da", "pludselig", "tilsidst", "historie", "fortælling"}
EXPLAIN = {"because", "example", "explain", "first", "how", "means", "reason", "step", "therefore", "why", "fordi", "eksempel", "sådan", "hvorfor", "betyder"}
EMOTION = {"amazing", "angry", "best", "crazy", "fantastic", "funny", "love", "terrible", "wonderful", "frygtelig", "fantastisk", "sjovt", "elsker"}
CONTRAST = {"although", "actually", "but", "however", "instead", "though", "yet", "men", "alligevel", "dog"}
DIRECT = {"you", "your", "we", "yourself", "du", "dig", "jer", "vi"}
ABRUPT_OPENERS = {"and", "but", "because", "so", "then", "which", "he", "she", "it", "they", "men", "og", "fordi", "så", "den", "det", "de"}
STOPWORDS = set((
    "a an and are as at be been but by can could did do does for from had has have he her hers him his i if in into is it its me my of on or our ours she so than that the their them then there these they this those through to too us was we were what when where which who why will with would you your "
    "about clip clips make find want looking moments interesting useful compelling story stories explanation explanations funny humor humorous inspirational advice best part parts "
    "og det er en et den de der som på i til af for med om hvordan hvad hvorfor noget meget også ikke så at jeg du vi han hun hunnes deres dette denne men fordi "
    "finde klip klippene øjeblikke interessant nyttige sjove sjovt inspirerende historie historier forklaring forklaringer bedste del dele gerne helst sekunder seconds"
).split())
WORD_RE = re.compile(r"[\w']+", re.UNICODE)


def _words(text: str) -> list[str]:
    return [word.lower() for word in WORD_RE.findall(text)]


def _intent(prompt: str) -> tuple[set[str], set[str]]:
    raw_tokens = set(_words(prompt))
    tokens = raw_tokens - STOPWORDS
    categories = set()
    if raw_tokens & (STORY | {"story", "stories", "personal", "journey", "fortælling"}):
        categories.add("story")
    if raw_tokens & (EXPLAIN | {"educational", "tutorial", "lesson", "teach", "guide", "forklar"}):
        categories.add("explanation")
    if raw_tokens & (EMOTION | {"humor", "comedy", "joke", "laugh", "funny", "sjov"}):
        categories.add("humor")
    if raw_tokens & (HOOKS | {"hook", "bold", "surprising", "shocking", "attention"}):
        categories.add("hook")
    return tokens, categories


def _natural_start(segment: dict, previous: dict | None) -> bool:
    text = str(segment.get("text", "")).strip()
    if not text:
        return False
    if previous is None:
        return True
    previous_text = str(previous.get("text", "")).rstrip()
    gap = float(segment.get("start", 0)) - float(previous.get("end", 0))
    return bool(re.search(r"[.!?…][\"')\]]*$", previous_text) or gap >= 0.65)


def _score_candidate(segments: list[dict], start_index: int, end_index: int,
                     intent_tokens: set[str], categories: set[str]) -> dict:
    text = " ".join(str(segment.get("text", "")).strip() for segment in segments).strip()
    words = _words(text)
    word_set = set(words)
    first_text = str(segments[0].get("text", "")).strip()
    last_text = str(segments[-1].get("text", "")).strip()
    first_words = _words(first_text)
    hook_hits = word_set & HOOKS
    story_hits = word_set & STORY
    explain_hits = word_set & EXPLAIN
    emotion_hits = word_set & EMOTION
    contrast_hits = word_set & CONTRAST
    questions = text.count("?")
    exclamations = text.count("!")
    sentence_complete = bool(re.search(r"[.!?…][\"')\]]*$", last_text))
    natural_begin = start_index == 0 or first_words[0] not in ABRUPT_OPENERS
    sentence_count = max(1, len(re.findall(r"[.!?…]+", text)))

    hook = 3.2 + min(2.2, len(hook_hits) * .7) + min(1.3, questions * .65)
    if first_words[:2] and (first_words[0] in HOOKS or first_words[0] in {"why", "what", "how", "hvad", "hvorfor", "forestil"}):
        hook += 1.2
    if len(first_words) <= 10 and sentence_complete:
        hook += .45
    if not natural_begin:
        hook -= .8

    context = 4.0 + min(1.8, max(0, sentence_count - 1) * .35)
    context += min(1.5, len(story_hits) * .28 + len(explain_hits) * .24 + len(contrast_hits) * .25)
    if len(words) >= 35:
        context += .8
    if len(words) < 12:
        context -= 1.5
    if not natural_begin:
        context -= .8

    completeness = 4.0 + (1.6 if natural_begin else -.6) + (2.0 if sentence_complete else -1.3)
    if _words(last_text) and _words(last_text)[-1] in {"because", "but", "and", "which", "fordi", "men", "og"}:
        completeness -= 1.2
    if sentence_count >= 2:
        completeness += .5
    if re.search(r"\b(finally|in short|so that|therefore|til sidst|derfor)\b", text.lower()):
        completeness += .45

    engagement = 3.0 + min(1.6, len(emotion_hits) * .55) + min(1.2, questions * .55 + exclamations * .4)
    engagement += min(1.4, len(hook_hits) * .32 + len(contrast_hits) * .3)
    if re.search(r"\b\d+\b", text):
        engagement += .35
    if word_set & DIRECT:
        engagement += .4
    if story_hits or explain_hits:
        engagement += .55

    components = {
        "hook_score": round(max(1, min(10, hook))),
        "context_score": round(max(1, min(10, context))),
        "completeness_score": round(max(1, min(10, completeness))),
        "engagement_potential_score": round(max(1, min(10, engagement))),
    }
    if intent_tokens:
        overlap = len(intent_tokens & word_set)
        lexical_fit = min(10, 3 + 7 * overlap / max(1, min(len(intent_tokens), 6)))
        category_hits = sum(("story" in categories and bool(story_hits),
                             "explanation" in categories and bool(explain_hits),
                             "humor" in categories and bool(emotion_hits),
                             "hook" in categories and bool(hook_hits)))
        intent_score = min(10, round(lexical_fit + min(2, category_hits * 1.1)))
    else:
        intent_score = 0
    base = (.28 * components["hook_score"] + .22 * components["context_score"]
            + .25 * components["completeness_score"] + .25 * components["engagement_potential_score"])
    overall = round(base if not intent_tokens else .82 * base + .18 * intent_score)

    signals = []
    if hook_hits or questions:
        signals.append("strong opening hook or direct question")
    if story_hits:
        signals.append("storytelling cues")
    if explain_hits:
        signals.append("useful explanation cues")
    if sentence_complete:
        signals.append("ends at a complete sentence")
    if natural_begin:
        signals.append("starts at a natural phrase boundary")
    if intent_tokens:
        signals.append(f"request match {intent_score}/10")
    if not signals:
        signals.append("contextual transcript passage with the strongest available completeness")
    component_reason = (
        f"Hook {components['hook_score']}/10, context {components['context_score']}/10, "
        f"completeness {components['completeness_score']}/10, engagement {components['engagement_potential_score']}/10"
    )
    return {**components, "intent_match_score": intent_score, "engagement_score": max(1, min(10, overall)),
            "reason": "; ".join(signals).capitalize() + ". " + component_reason,
            "transcript_text": text, "title": _title(segments, hook_hits)}


def _title(segments: list[dict], hook_hits: set[str]) -> str:
    sentences = re.split(r"(?<=[.!?])\s+", " ".join(str(s.get("text", "")) for s in segments).strip())
    candidates = [sentence.strip(" .!?-\n") for sentence in sentences if sentence.strip()]
    selected = candidates[0] if candidates else ""
    if hook_hits:
        selected = next((sentence for sentence in candidates if set(_words(sentence)) & hook_hits), selected)
    title_words = selected.split()
    if len(title_words) > 10:
        selected = " ".join(title_words[:10]) + "…"
    return selected[:90] or "Untitled highlight"


def _short_video_fallback(segments: list[dict], duration: float, prompt: str,
                          intent_tokens: set[str], categories: set[str]) -> list[dict]:
    scored = _score_candidate(segments, 0, len(segments) - 1, intent_tokens, categories)
    scored.update({"start_seconds": 0.0,
                   "end_seconds": duration,
                   "intent_prompt": prompt,
                   "reason": scored["reason"] + f" Full source is shorter than the requested minimum duration."})
    return [scored]


async def detect_clips(
    transcript: dict,
    duration_seconds: float | None = None,
    *,
    prompt: str = "",
    min_duration: float = 30,
    max_duration: float = 60,
) -> list[dict]:
    """Find natural, complete windows and rank them for the requested Shorts style.

    Scoring uses only the real timestamped Whisper segments; no external model or
    service is called. Word matching and discourse cues provide a local reranker.
    """
    segments = sorted(
        [s for s in transcript.get("segments", []) if str(s.get("text", "")).strip()],
        key=lambda segment: float(segment.get("start", 0)),
    )
    if not segments:
        return []
    duration = float(duration_seconds or max(float(s.get("end", 0)) for s in segments))
    if duration <= 0:
        return []
    prompt = re.sub(r"\s+", " ", prompt.strip())[:500]
    intent_tokens, categories = _intent(prompt)
    if duration <= min_duration:
        return _short_video_fallback(segments, duration, prompt, intent_tokens, categories)

    # Candidate anchors are spaced in time, but always include sentence starts
    # and pauses so excerpts have a good chance of opening cleanly.
    anchors = []
    next_anchor_time = -1.0
    last_anchor_time = -1.0
    for index, segment in enumerate(segments):
        start = float(segment.get("start", 0))
        previous = segments[index - 1] if index else None
        sentence_boundary = _natural_start(segment, previous)
        spacing = max(5.0, min_duration / 5)
        if index == 0 or start >= next_anchor_time or (sentence_boundary and start - last_anchor_time >= spacing):
            anchors.append(index)
            last_anchor_time = start
            next_anchor_time = start + spacing

    candidates = []
    for start_index in anchors:
        start = float(segments[start_index].get("start", 0))
        for end_index in range(start_index, len(segments)):
            end = float(segments[end_index].get("end", start))
            clip_length = end - start
            if clip_length > max_duration:
                break
            if clip_length < min_duration:
                continue
            selected = segments[start_index:end_index + 1]
            scored = _score_candidate(selected, start_index, end_index, intent_tokens, categories)
            scored.update({"start_seconds": round(start, 3), "end_seconds": round(min(duration, end), 3),
                           "intent_prompt": prompt})
            candidates.append(scored)

    if not candidates:
        return _short_video_fallback(segments, duration, prompt, intent_tokens, categories)

    chosen = []
    for candidate in sorted(candidates, key=lambda clip: (-clip["engagement_score"], clip["start_seconds"])):
        overlap = any(min(candidate["end_seconds"], item["end_seconds"])
                      - max(candidate["start_seconds"], item["start_seconds"]) > min_duration * .25
                      for item in chosen)
        if not overlap:
            chosen.append(candidate)
        if len(chosen) >= 5:
            break
    return sorted(chosen, key=lambda clip: clip["start_seconds"])
