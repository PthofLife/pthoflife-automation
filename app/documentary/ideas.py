"""Low-cost psychology documentary idea generation.

The default implementation is deterministic and local. ``IdeaProvider`` is a
small seam for future external providers; no API is called by this module.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import urllib.error
import urllib.request
from typing import Protocol


CATEGORIES = (
    "Human Psychology", "Human Behaviour", "Social Psychology",
    "Personality Psychology", "Emotional Intelligence", "Cognitive Biases",
    "Relationship Psychology",
)
TARGET_MARKETS = ("USA", "UK", "Canada", "Australia")


class IdeaProvider(Protocol):
    name: str

    def generate(self, count: int) -> list[dict]: ...


@dataclass(frozen=True)
class TopicSeed:
    title: str
    description: str
    hook: str
    appeal: str
    keywords: tuple[str, ...]


# Five researched-style editorial angles per requested channel category. These
# are idea prompts, not factual claims; validation/research remains a later step.
SEEDS: dict[str, tuple[TopicSeed, ...]] = {
    "Human Psychology": (
        TopicSeed("Why the mind resists changing its mind", "Explore how people protect familiar beliefs, what makes a belief feel tied to identity, and how curiosity can make reconsideration safer.", "What if being certain is sometimes your brain's way of avoiding a harder question?", "A relatable look at belief, identity and the moments that change how we see ourselves.", ("beliefs", "identity", "persuasion")),
        TopicSeed("The hidden psychology of starting over", "Follow the emotional and cognitive hurdles involved in rebuilding routines, relationships or a sense of self after a major life change.", "Why can a fresh start feel exciting and frightening at exactly the same time?", "Connects with viewers navigating career changes, moves and personal reinvention.", ("fresh start", "change", "motivation")),
        TopicSeed("Why uncertainty feels so uncomfortable", "Examine how people respond to ambiguity and why the search for certainty can shape everyday decisions.", "Would you rather hear a difficult answer or wait in uncertainty?", "Turns an everyday feeling into a clear, story-led psychology question.", ("uncertainty", "decision making", "anxiety")),
        TopicSeed("How expectations shape what we experience", "Investigate how anticipation and interpretation influence ordinary experiences, while separating perception from objective reality.", "Can expecting a bad day change the way a normal day feels?", "Invites viewers to reconsider familiar moments without requiring specialist knowledge.", ("expectations", "perception", "psychology")),
        TopicSeed("The psychology of feeling like an outsider", "Explore belonging, self-consciousness and the situations that make people feel included or out of place.", "Why can a room full of friendly people still make someone feel alone?", "Broad appeal through a common social experience and an empathetic framing.", ("belonging", "identity", "social connection")),
    ),
    "Human Behaviour": (
        TopicSeed("Why we put off things that matter to us", "Trace how avoidance, task design and short-term emotion can shape procrastination, then examine practical ways people get unstuck.", "If you care about the goal, why is it so easy to avoid the first step?", "Useful and highly recognizable across work, study and personal goals.", ("procrastination", "habits", "motivation")),
        TopicSeed("How small habits become part of who we are", "Follow the feedback loop between repeated actions, environment and self-image, with examples viewers can recognize.", "Does a habit change your identity, or does your identity change your habits?", "Combines a practical everyday topic with a deeper identity question.", ("habits", "behaviour change", "identity")),
        TopicSeed("Why people follow routines they no longer enjoy", "Explore how cues, convenience and social expectations keep routines in place even when they stop feeling rewarding.", "When does a comforting routine quietly become a trap?", "Encourages reflection on routines without blaming the viewer.", ("routines", "behaviour", "daily life")),
        TopicSeed("What makes a promise hard to keep", "Examine intention, changing circumstances and accountability through the psychology of promises to ourselves and others.", "Why do sincere promises sometimes disappear by next Monday?", "A practical, story-friendly subject with personal and social relevance.", ("promises", "self control", "accountability")),
        TopicSeed("Why we copy the people around us", "Investigate imitation, social learning and the subtle ways groups influence choices, language and taste.", "How much of your daily behaviour did you choose for yourself?", "Broad cultural relevance and an accessible route into social influence.", ("imitation", "social learning", "influence")),
    ),
    "Social Psychology": (
        TopicSeed("How a crowd changes individual choices", "Explore group norms, shared attention and responsibility in crowds using carefully sourced historical and everyday examples.", "Why can a group make an ordinary person act in an unexpected way?", "A dramatic social question that supports a documentary arc and real-world examples.", ("crowds", "group behaviour", "social influence")),
        TopicSeed("The quiet power of social norms", "Show how unwritten rules shape behaviour across workplaces, communities and online spaces, and how those rules shift.", "Who decided that this is just how things are done?", "Helps viewers notice invisible rules in familiar settings.", ("social norms", "culture", "conformity")),
        TopicSeed("Why online arguments escalate so quickly", "Examine identity, audience effects and communication cues that can intensify disagreement in digital spaces.", "Why does a small disagreement online turn personal so fast?", "Relevant across platforms and designed for balanced, non-partisan discussion.", ("online behaviour", "conflict", "communication")),
        TopicSeed("What makes people step in to help", "Investigate empathy, perceived responsibility and context in helping behaviour, with care around classic-study limitations.", "When someone needs help, what tips us from noticing to acting?", "A hopeful human story with strong relevance to everyday life.", ("helping behaviour", "empathy", "community")),
        TopicSeed("How first impressions spread through a group", "Track how early judgements can influence group conversations, opportunities and later interpretations.", "Can one person's first impression become everybody's story?", "Connects work, friendship and community settings in one accessible topic.", ("first impressions", "groups", "judgement")),
    ),
    "Personality Psychology": (
        TopicSeed("Are you actually an introvert, or just exhausted?", "Separate popular personality labels from context, energy and individual variation, using accessible research and interviews.", "Can the same person be outgoing in one room and quiet in another?", "Challenges rigid labels while speaking to a widely shared self-understanding question.", ("introversion", "personality", "identity")),
        TopicSeed("Why personality tests feel so accurate", "Explore self-description, broad statements and the appeal of personality frameworks without overstating what tests can predict.", "Why can a short quiz feel like it knows your whole life?", "A familiar internet phenomenon with a useful media-literacy angle.", ("personality tests", "self knowledge", "psychometrics")),
        TopicSeed("Can people really change their personality?", "Review how personality traits are studied over time and what kinds of change people can reasonably expect.", "Are you becoming a different person, or a more practiced version of yourself?", "Balances hope and nuance around personal development.", ("personality change", "traits", "development")),
        TopicSeed("The difference between confidence and certainty", "Explore how confidence is expressed, how it is interpreted by others and why it does not always track expertise.", "Why do the most certain people sometimes seem the most convincing?", "Useful for understanding leadership, communication and self-presentation.", ("confidence", "personality", "communication")),
        TopicSeed("What your conflict style may be hiding", "Look at common ways people respond to disagreement and how context can matter more than a fixed personality label.", "When conflict starts, do you push, pause, smooth things over or leave?", "Invites self-reflection while avoiding simplistic personality typing.", ("conflict style", "personality", "relationships")),
    ),
    "Emotional Intelligence": (
        TopicSeed("How to recognize an emotion before it takes over", "Explore emotional awareness, naming feelings and the difference between noticing an emotion and acting on it.", "What changes when you can name what you are feeling?", "Practical emotional skills with a clear narrative and everyday examples.", ("emotional awareness", "emotional intelligence", "self regulation")),
        TopicSeed("Listening when you want to defend yourself", "Examine attention, defensiveness and reflective listening in conversations where people feel misunderstood.", "Can you listen fully while preparing your reply?", "Strong relevance to family, friendship and workplace conversations.", ("listening", "empathy", "communication")),
        TopicSeed("Why empathy can feel emotionally exhausting", "Distinguish empathy, compassion and emotional boundaries, grounding the story in careful evidence and lived experience.", "Can caring deeply for others leave you with less energy to care?", "Offers a nuanced angle on a familiar virtue and its limits.", ("empathy", "boundaries", "compassion")),
        TopicSeed("How people repair a conversation after a mistake", "Explore acknowledgement, apology and repair as interpersonal skills, including why timing and follow-through matter.", "What makes an apology feel like the beginning of repair?", "Practical, hopeful and relatable across close relationships.", ("apology", "repair", "emotional intelligence")),
        TopicSeed("The skill of pausing before reacting", "Follow how people create a moment between emotion and response, and what realistic regulation strategies can and cannot do.", "What if the most important part of an argument happens in the pause?", "Provides an actionable theme while avoiding miracle-solution promises.", ("self regulation", "emotions", "stress")),
    ),
    "Cognitive Biases": (
        TopicSeed("Why we notice evidence that agrees with us", "Explain confirmation bias through everyday searches, news choices and decisions, including ways to test an initial belief.", "When did you last search for proof that you might be wrong?", "Clear examples make a complex concept easy to follow and discuss.", ("confirmation bias", "critical thinking", "beliefs")),
        TopicSeed("The sunk cost trap: why we keep going", "Explore how past investment can influence future choices, from subscriptions to projects, without reducing every persistence decision to bias.", "Would you keep watching a film just because you paid for the ticket?", "Memorable everyday hook with practical decision-making relevance.", ("sunk cost", "decision making", "cognitive bias")),
        TopicSeed("Why the first number changes what seems reasonable", "Investigate anchoring in negotiations, shopping and estimation, with examples that make the effect visible.", "Can a random first number change what you think something is worth?", "Highly relatable and naturally suited to demonstrations.", ("anchoring", "judgement", "decision making")),
        TopicSeed("How vivid stories distort our sense of risk", "Compare memorable anecdotes with base rates and explore why dramatic examples can dominate risk perception.", "Why does one frightening story sometimes outweigh a mountain of statistics?", "Balances engaging storytelling with a valuable evidence-checking lesson.", ("availability heuristic", "risk", "statistics")),
        TopicSeed("Why hindsight makes the past look obvious", "Explore hindsight bias in personal memories and public events, distinguishing what was knowable then from what is known now.", "After the outcome is clear, why does it feel like we always knew?", "Works for personal stories and historical cases with broad audience appeal.", ("hindsight bias", "memory", "judgement")),
    ),
    "Relationship Psychology": (
        TopicSeed("Why people repeat the same argument", "Trace recurring conflict patterns, unmet needs and communication habits while avoiding diagnosis of people in the story.", "Why do two people keep having the same fight with different details?", "Relatable and useful for friendships, families and romantic relationships.", ("relationship conflict", "communication", "patterns")),
        TopicSeed("What makes trust rebuild after it breaks", "Explore trust as a gradual process shaped by consistency, accountability and context, rather than a single dramatic gesture.", "Can trust return through one apology, or only through many small actions?", "Emotionally compelling topic that supports nuance and multiple perspectives.", ("trust", "relationships", "repair")),
        TopicSeed("Why some friendships fade without a fight", "Examine life transitions, proximity, effort and changing needs in friendships that drift rather than end dramatically.", "Can a friendship end even when nobody did anything wrong?", "A tender, widely shared experience with potential for empathetic storytelling.", ("friendship", "relationships", "life transitions")),
        TopicSeed("How boundaries change a relationship", "Explain boundaries as communication and mutual expectations, with examples that distinguish a boundary from controlling another person.", "Why can setting a healthy limit feel like risking the relationship?", "Addresses a popular topic with clear, practical distinctions.", ("boundaries", "relationships", "communication")),
        TopicSeed("Why silence means different things to different people", "Explore how people interpret pauses, delayed replies and quiet moments through expectations and communication history.", "When someone goes quiet, what story do you tell yourself?", "A current, everyday topic spanning text messages and face-to-face relationships.", ("silence", "relationships", "communication")),
    ),
}


class LocalIdeaProvider:
    name = "local"

    def generate(self, count: int) -> list[dict]:
        seeds = [(category, seed) for category in CATEGORIES for seed in SEEDS[category]]
        results = []
        for index in range(count):
            category, seed = seeds[index % len(seeds)]
            repeat = index // len(seeds)
            title = seed.title if repeat == 0 else f"A closer look at {seed.title[0].lower() + seed.title[1:]}"
            results.append({
                "title": title,
                "description": seed.description,
                "category": category,
                "audience_appeal": seed.appeal + " Designed for viewers in the USA, UK, Canada and Australia.",
                "suggested_hook": seed.hook,
                "keywords": list(seed.keywords),
            })
        return results


class OpenAICompatibleIdeaProvider:
    """Optional chat-completions adapter; only used when explicitly configured."""
    name = "openai_compatible"

    def __init__(self, api_key: str, base_url: str, model: str):
        if not api_key:
            raise ValueError("An API key must be configured for the selected idea provider.")
        self.api_key, self.base_url, self.model = api_key, base_url.rstrip("/"), model

    def generate(self, count: int) -> list[dict]:
        categories = ", ".join(CATEGORIES)
        prompt = (
            f"Create exactly {count} distinct YouTube psychology documentary ideas for PthofLife. "
            "Audience: USA, UK, Canada, Australia. Target 8–15 minute documentaries. "
            f"Balance ideas across these categories: {categories}. Return a JSON object with an 'ideas' array; every object "
            "must contain title, description, category, audience_appeal, suggested_hook, keywords (array). "
            "Avoid unsupported factual claims and sensational mental-health diagnosis."
        )
        request_data = json.dumps({
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "response_format": {"type": "json_object"},
        }).encode()
        request = urllib.request.Request(
            f"{self.base_url}/chat/completions", data=request_data, method="POST",
            headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                payload = json.loads(response.read())
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            # Do not include request headers, credentials, or raw provider response.
            raise RuntimeError("The configured idea provider request failed.") from exc
        try:
            content = json.loads(payload["choices"][0]["message"]["content"])
            ideas = content.get("ideas") if isinstance(content, dict) else content
        except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
            raise RuntimeError("The configured idea provider returned invalid JSON.") from exc
        if not isinstance(ideas, list) or len(ideas) != count:
            raise RuntimeError(f"The configured idea provider must return exactly {count} ideas.")
        normalized = []
        for item in ideas:
            if not isinstance(item, dict) or item.get("category") not in CATEGORIES:
                raise RuntimeError("The configured idea provider returned an invalid idea category.")
            required = ("title", "description", "audience_appeal", "suggested_hook")
            if any(not isinstance(item.get(field), str) or not item[field].strip() for field in required):
                raise RuntimeError("The configured idea provider returned incomplete idea fields.")
            keywords = item.get("keywords")
            if not isinstance(keywords, list) or not all(isinstance(word, str) for word in keywords):
                raise RuntimeError("The configured idea provider returned invalid keywords.")
            normalized.append({**item, "keywords": keywords})
        return normalized


def generate_ideas(count: int = 35, provider: IdeaProvider | None = None) -> list[dict]:
    if isinstance(count, bool) or not 30 <= count <= 70:
        raise ValueError("Idea count must be between 30 and 70.")
    return (provider or LocalIdeaProvider()).generate(count)
