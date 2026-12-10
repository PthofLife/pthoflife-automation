import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import database
from app.jobs import create_job, list_clip_suggestions, save_clip_suggestions
from app.pipeline.clip_detection import detect_clips


def transcript_from_phrases(phrases):
    return {
        "status": "completed",
        "segments": [
            {"start": index * 5.0, "end": (index + 1) * 5.0, "text": phrase}
            for index, phrase in enumerate(phrases)
        ],
    }


class IntelligentClipSelectionTests(unittest.TestCase):
    def setUp(self):
        self.transcript = transcript_from_phrases([
            "The key lesson is to measure every step carefully.",
            "For example, check the result before changing the process.",
            "The reason is that small errors compound over time.",
            "So this simple method makes the whole system more reliable.",
            "In short, careful measurement prevents expensive mistakes.",
            "That is why the process works for a team.",
            "One day our coach lost the keys before the final match.",
            "We searched the entire bus while everyone was laughing.",
            "Then the team captain found them in the coach's lunch bag.",
            "The funny part is that he had held the bag the whole time.",
            "Finally we made it to the stadium and won the game.",
            "I still tell that story whenever we travel.",
        ])

    def test_duration_and_natural_segment_boundaries_are_respected(self):
        clips = asyncio.run(detect_clips(
            self.transcript, 60, prompt="a useful complete story", min_duration=20, max_duration=25,
        ))
        self.assertTrue(clips)
        for clip in clips:
            self.assertGreaterEqual(clip["end_seconds"] - clip["start_seconds"], 20)
            self.assertLessEqual(clip["end_seconds"] - clip["start_seconds"], 25)
            self.assertIn(clip["start_seconds"], {s["start"] for s in self.transcript["segments"]})
            self.assertIn(clip["end_seconds"], {s["end"] for s in self.transcript["segments"]})
            self.assertTrue(clip["transcript_text"].rstrip().endswith("."))
            self.assertTrue(1 <= clip["engagement_score"] <= 10)
            for key in ("hook_score", "context_score", "completeness_score", "engagement_potential_score"):
                self.assertTrue(1 <= clip[key] <= 10)
            self.assertIn("Hook", clip["reason"])

    def test_natural_language_request_ranks_matching_story_clip(self):
        clips = asyncio.run(detect_clips(
            self.transcript, 60,
            prompt="Find a funny personal story about our coach and the team",
            min_duration=20, max_duration=25,
        ))
        best = max(clips, key=lambda clip: clip["engagement_score"])
        self.assertIn("coach", best["transcript_text"].lower())
        self.assertGreater(best["intent_match_score"], 0)
        self.assertIn("request match", best["reason"].lower())
        self.assertEqual(best["intent_prompt"], "Find a funny personal story about our coach and the team")

    def test_no_transcript_returns_no_mock_suggestions(self):
        clips = asyncio.run(detect_clips({"segments": []}, 60, min_duration=20, max_duration=25))
        self.assertEqual(clips, [])

    def test_short_source_returns_full_transcript_with_duration_reason(self):
        clips = asyncio.run(detect_clips(self.transcript, 12, min_duration=20, max_duration=30))
        self.assertEqual(len(clips), 1)
        self.assertEqual(clips[0]["start_seconds"], 0)
        self.assertEqual(clips[0]["end_seconds"], 12)
        self.assertIn("shorter than the requested minimum", clips[0]["reason"])

    def test_five_fifteen_and_thirty_second_sources_skip_shorts_minimum(self):
        for duration in (5.055, 15.0, 30.0):
            with self.subTest(duration=duration):
                transcript = {"segments": [{
                    "start": 0.2, "end": duration - 0.1,
                    "text": "A complete short explanation with a useful point.",
                }]}
                clips = asyncio.run(detect_clips(transcript, duration, min_duration=30, max_duration=60))
                self.assertEqual(len(clips), 1)
                self.assertEqual(clips[0]["start_seconds"], 0)
                self.assertEqual(clips[0]["end_seconds"], duration)
                self.assertLessEqual(clips[0]["end_seconds"], duration)

    def test_normal_source_still_obeys_requested_highlight_range(self):
        clips = asyncio.run(detect_clips(
            self.transcript, 60, min_duration=30, max_duration=60,
        ))
        self.assertTrue(clips)
        for clip in clips:
            length = clip["end_seconds"] - clip["start_seconds"]
            self.assertGreaterEqual(length, 30)
            self.assertLessEqual(length, 60)

    def test_scored_suggestions_persist_component_scores_and_prompt(self):
        with tempfile.TemporaryDirectory(prefix="clip-suggestion-db-") as directory:
            with patch.object(database, "DATABASE_PATH", Path(directory) / "studio.sqlite3"):
                database.initialize_database()
                create_job({
                    "id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                    "original_filename": "sample.mp4", "stored_filename": "sample.mp4",
                    "file_size": 1, "status": "completed", "progress": 100,
                    "message": "done", "created_at": "2026-01-01T00:00:00Z",
                    "updated_at": "2026-01-01T00:00:00Z", "start_seconds": 0,
                    "end_seconds": 60, "subtitle_text": "", "subtitle_font_size": 48,
                    "subtitle_font_color": "#FFFFFF", "subtitle_outline_color": "#000000",
                    "export_filename": None, "source_url": None, "source_key": None,
                })
                clips = asyncio.run(detect_clips(
                    self.transcript, 60, prompt="useful team story", min_duration=20, max_duration=25,
                ))
                saved = save_clip_suggestions("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", clips)
                stored = list_clip_suggestions("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
        self.assertEqual(len(stored), len(saved))
        self.assertTrue(all(row["hook_score"] > 0 and row["completeness_score"] > 0 for row in stored))
        self.assertTrue(all(row["intent_prompt"] == "useful team story" for row in stored))


if __name__ == "__main__":
    unittest.main()
