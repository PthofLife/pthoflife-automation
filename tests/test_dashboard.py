"""Dashboard template integrity.

The dashboard template was once overwritten by a stray file write and, before
that, carried unbalanced Jinja blocks and buttons wired to undefined functions.
These tests parse and render the real template and statically check its script,
because the test environment has no JavaScript engine.
"""
import asyncio
import re
import uuid

import pytest
from starlette.requests import Request

from app import database, jobs as jobs_module
from app.database import initialize_database
from app.documentary import repository
from app.documentary.ideas import generate_ideas
from app.documentary.research import ResearchArtifact
from app.documentary.scene_planning import LocalSceneProvider, SceneGenerationRequest
from app.documentary.scriptwriting import ManualScriptProvider, ScriptGenerationRequest

TEMPLATE = "dashboard.html"

# Identifiers the script may call without defining them: JavaScript language
# keywords and standard globals. No application helper belongs in this set.
JS_KEYWORDS = {
    "if", "for", "while", "switch", "catch", "function", "return", "typeof", "await",
    "new", "delete", "void", "instanceof", "in", "of", "do", "else", "yield", "throw",
    "async", "let", "const", "var", "case",
}
JS_GLOBALS = {
    "fetch", "JSON", "Object", "Array", "Number", "String", "Boolean", "Date", "Math",
    "URL", "Error", "Promise", "Set", "Map", "FormData", "Blob", "File", "FileReader",
    "confirm", "prompt", "alert", "parseInt", "parseFloat", "isNaN", "setTimeout",
    "clearTimeout", "setInterval", "clearInterval", "encodeURIComponent",
    "decodeURIComponent", "requestAnimationFrame", "structuredClone",
}
KEYWORDS_BEFORE_REGEX = {
    "return", "typeof", "instanceof", "in", "of", "new", "delete", "void", "case", "do",
    "else", "yield", "await",
}
HTML_SINKS = ("innerHTML", "insertAdjacentHTML", "outerHTML", "document.write")


def mask_javascript(source: str) -> tuple[str, list[str]]:
    """Blank out comments, strings, template text, and regex literals.

    The result keeps every newline and code character so bracket balance and
    identifier use can be checked on it. Problems are reported with their line.
    """
    problems = []
    out = list(source)
    brackets = [[]]          # one bracket stack per code frame
    modes = ["code"]         # "code" or "template"
    lasts = [""]             # last significant token of each code frame
    length = len(source)
    i, line = 0, 1

    def mask(start: int, end: int) -> None:
        for index in range(start, min(end, length)):
            if out[index] != "\n":
                out[index] = " "

    while i < length:
        char = source[i]
        if modes[-1] == "template":
            if char == "\n":
                line += 1
            elif char == "\\":
                line += source.count("\n", i, i + 2)
                mask(i, i + 2)
                i += 2
                continue
            elif char == "`":
                out[i] = " "
                modes.pop()
                lasts[-1] = "str"
            elif source.startswith("${", i):
                mask(i, i + 2)
                modes.append("code")
                brackets.append([])
                lasts.append("")
                i += 2
                continue
            else:
                out[i] = " "
            i += 1
            continue

        if char == "\n":
            line += 1
            i += 1
            continue
        if char in " \t\r":
            i += 1
            continue
        if source.startswith("//", i):
            end = source.find("\n", i)
            end = length if end < 0 else end
            mask(i, end)
            i = end
            continue
        if source.startswith("/*", i):
            end = source.find("*/", i + 2)
            if end < 0:
                problems.append(f"line {line}: unterminated block comment")
                break
            line += source.count("\n", i, end)
            mask(i, end + 2)
            i = end + 2
            continue
        if char in "'\"":
            end = i + 1
            while end < length and source[end] not in (char, "\n"):
                end += 2 if source[end] == "\\" else 1
            if end >= length or source[end] != char:
                problems.append(f"line {line}: unterminated string")
                break
            mask(i, end + 1)
            i = end + 1
            lasts[-1] = "str"
            continue
        if char == "`":
            out[i] = " "
            modes.append("template")
            i += 1
            continue
        if char == "/":
            previous = lasts[-1]
            starts_regex = (
                previous == "" or previous in KEYWORDS_BEFORE_REGEX
                or not (previous[0].isalnum() or previous[0] in "_$)]")
            )
            if not starts_regex:
                lasts[-1] = "/"
                i += 1
                continue
            end, in_class = i + 1, False
            while end < length:
                current = source[end]
                if current == "\\":
                    end += 2
                    continue
                if current == "[":
                    in_class = True
                elif current == "]":
                    in_class = False
                elif current in "/\n" and not in_class:
                    break
                end += 1
            if end >= length or source[end] != "/":
                problems.append(f"line {line}: unterminated regular expression")
                break
            end += 1
            while end < length and source[end].isalnum():
                end += 1
            mask(i, end)
            i = end
            lasts[-1] = "regex"
            continue
        if char in "([{":
            brackets[-1].append((char, line))
            lasts[-1] = char
            i += 1
            continue
        if char in ")]}":
            if char == "}" and not brackets[-1] and len(modes) > 1:
                brackets.pop()
                modes.pop()
                lasts.pop()
                lasts[-1] = "expr"
            elif not brackets[-1]:
                problems.append(f"line {line}: unexpected '{char}'")
            else:
                opening, opened_line = brackets[-1].pop()
                if "([{"[")]}".index(char)] != opening:
                    problems.append(f"line {line}: '{char}' closes '{opening}' opened on line {opened_line}")
            lasts[-1] = char
            i += 1
            continue
        token = re.match(r"[A-Za-z_$][\w$]*|\d[\w.]*", source[i:])
        if token:
            lasts[-1] = token.group(0)
            i += len(token.group(0))
            continue
        lasts[-1] = char
        i += 1

    for frame in brackets:
        for opening, opened_line in frame:
            problems.append(f"unclosed '{opening}' opened on line {opened_line}")
    if len(modes) > 1:
        problems.append("unterminated template literal")
    return "".join(out), problems


def dashboard_problems(page: str) -> list[str]:
    """Static problems of a dashboard page: broken script, undefined handlers, missing ids."""
    match = re.search(r"<script>(.*)</script>", page, re.S)
    if not match:
        return ["dashboard must contain one inline script"]
    code, problems = mask_javascript(match.group(1))
    for sink in HTML_SINKS:
        if sink in code:
            problems.append(f"script injects HTML through {sink}")
    defined = set(re.findall(r"\bfunction\s+([A-Za-z_$][\w$]*)", code))
    defined |= set(re.findall(r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)", code))
    called = set(re.findall(r"(?<![\w$.])([A-Za-z_$][\w$]*)\s*\(", code))
    for name in sorted(called - defined - JS_KEYWORDS - JS_GLOBALS):
        problems.append(f"script calls undefined function {name}")
    for handler in re.findall(r'\bon\w+="([^"]*)', page):
        for name in sorted(set(re.findall(r"(?<![\w$.])([A-Za-z_$][\w$]*)\s*\(", handler)) - defined):
            problems.append(f"inline handler {handler.strip()!r} calls undefined function {name}")
    # Jinja expressions make an id per idea; only literal ids can be compared.
    # Read ids from the raw script: masking blanks string contents.
    literal_html = re.sub(r"\{\{.*?\}\}", "", page)
    declared = set(re.findall(r'\bid="([^"]*)"', literal_html))
    for _, element_id in re.findall(r"""getElementById\((['"])([^'"]+)\1""", match.group(1)):
        if element_id not in declared:
            problems.append(f"script looks up missing element id {element_id!r}")
    return problems


def load_template_source() -> str:
    from app.main import templates

    environment = templates.env
    return environment.loader.get_source(environment, TEMPLATE)[0]


def render_dashboard() -> str:
    from app.main import dashboard

    request = Request({
        "type": "http", "http_version": "1.1", "method": "GET", "path": "/",
        "query_string": b"", "headers": [], "scheme": "http",
        "client": ("testclient", 50000), "server": ("testserver", 80),
    })
    return asyncio.run(dashboard(request)).body.decode()


@pytest.fixture
def temporary_database(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATA_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "studio.sqlite3")
    initialize_database()
    return database.DATABASE_PATH


def test_dashboard_has_no_static_problems():
    assert dashboard_problems(load_template_source()) == []


def test_dashboard_jinja_blocks_are_balanced():
    source = load_template_source()
    for opening, closing in (("if", "endif"), ("for", "endfor")):
        starts = re.findall(r"{%-?\s*" + opening + r"\b", source)
        ends = re.findall(r"{%-?\s*" + closing + r"\b", source)
        assert len(starts) == len(ends) > 0, f"{len(starts)} {opening} blocks but {len(ends)} {closing}"


def test_dashboard_defines_per_idea_controls_for_approved_ideas():
    html = load_template_source()
    for prefix in ("research-status-", "research-sources-", "script-status-", "script-content-",
                   "scene-planning-", "scene-status-", "generate-scenes-btn-", "scenes-content-"):
        assert f'id="{prefix}{{{{ idea.id }}}}"' in html, f"missing per-idea element {prefix}"
    approved_block = html[html.index("Documentary project"):html.index("</article>")]
    for handler in (
        "startDocumentaryProject('{{ idea.id }}'", "generateResearchForIdea('{{ idea.id }}')",
        "addManualResearch('{{ idea.id }}')", "generateScriptForIdea('{{ idea.id }}')",
        "loadScriptsForIdea('{{ idea.id }}')", "generateScenesForScript('{{ idea.id }}')",
        "loadScenesForIdea('{{ idea.id }}')",
    ):
        assert handler in approved_block, f"approved ideas must offer {handler}"


@pytest.mark.parametrize("snippet", [
    "const a = `x ${ {b: [1, 2]}.b } y`;",
    '''const esc = (s) => s.replace(/[&<>"']/g, c => ({'&': '&amp;'}[c]));''',
    "let n = (4 / 2) / 1; const r = /a[/]b/.test('x'); if (n) { r(); }",
    "async function f(){ try { const r = await fetch('/x'); return r.json(); }"
    " catch (e) { throw new Error(`bad ${e.message}`); } }",
    "// comment with ' unbalanced ( { \n /* block ] } */ const s = \"ok\"; ",
    "for (const [k, v] of Object.entries({a:1})) console.log(`${k}=${v}`);",
    "return /ab+c/.exec(s);",
])
def test_script_analyzer_accepts_valid_javascript(snippet):
    assert mask_javascript(snippet)[1] == []


@pytest.mark.parametrize("snippet, problem", [
    ("function f(){ if (x) { return 1; }", "unclosed '{' opened on line 1"),
    ("function f(){ if (x) { return 1; } } }", "line 1: unexpected '}'"),
    ("const a = [1, 2);", "line 1: ')' closes '[' opened on line 1"),
    ("const s = 'abc;\nconst t = 2;", "line 1: unterminated string"),
    ("const s = `abc${x};", "unterminated template literal"),
    ("const s = `abc${ {a:1} };\n\nfunction g() {", "unterminated template literal"),
])
def test_script_analyzer_reports_broken_javascript(snippet, problem):
    assert problem in mask_javascript(snippet)[1]


@pytest.mark.parametrize("page, problem", [
    ('<button onclick="missing()">Go</button><script>function present() {}</script>',
     "inline handler 'missing()' calls undefined function missing"),
    ('<button onclick="present(); absent(1)">Go</button><script>function present() {}</script>',
     "inline handler 'present(); absent(1)' calls undefined function absent"),
    ("<script>document.getElementById(\"nowhere\").focus()</script>", "missing element id 'nowhere'"),
    ("<script>const s = 'x'; unknown(s);</script>", "script calls undefined function unknown"),
    ("<script>el.innerHTML = storedClaim;</script>", "script injects HTML through innerHTML"),
    ("<script>function broken() { if (x) { return; }</script>", "unclosed '{'"),
])
def test_dashboard_checks_report_defects(page, problem):
    assert any(problem in found for found in dashboard_problems(page)), dashboard_problems(page)


def test_dashboard_checks_find_literal_element_ids():
    page = '<p id="present"></p><script>document.getElementById(\'present\').focus();</script>'
    assert dashboard_problems(page) == []
    page = '<p id="other"></p><script>document.getElementById(\'absent\').focus();</script>'
    assert dashboard_problems(page) == ["script looks up missing element id 'absent'"]
    found = re.findall(r"""getElementById\((['"])([^'"]+)\1""", load_template_source())
    assert len(found) >= 20, "the real dashboard is expected to look up many literal ids"


def test_dashboard_renders_with_an_empty_database(temporary_database):
    html = render_dashboard()
    assert html.startswith("<!doctype html>")
    assert "No documentary ideas yet" in html
    assert "No videos yet" in html
    assert "Generate 35 ideas" in html


def test_dashboard_renders_the_full_documentary_workflow(temporary_database):
    now = "2026-12-12T00:00:00+00:00"
    job_id = str(uuid.uuid4())
    jobs_module.create_job({
        "id": job_id, "original_filename": "interview <b>.mp4", "stored_filename": f"{job_id}.mp4",
        "file_size": 1073741824, "status": "completed", "progress": 100, "message": "Done",
        "start_seconds": 0, "end_seconds": 10, "subtitle_text": "", "subtitle_font_size": 48,
        "subtitle_font_color": "#FFFFFF", "subtitle_outline_color": "#000000", "output_format": "vertical",
        "speaker_tracking": 1, "export_filename": f"{job_id}.mp4", "source_url": None,
        "source_key": None, "created_at": now, "updated_at": now,
    })
    jobs_module.update_transcript(
        job_id, status="completed", progress=100, language="en", model="base",
        full_text="hello", segments_json="[]", error=None,
    )
    jobs_module.save_clip_suggestions(job_id, [{
        "id": str(uuid.uuid4()), "start_seconds": 1.0, "end_seconds": 9.0, "title": "Clip",
        "transcript_text": "hello", "reason": "opening", "engagement_score": 8,
        "hook_score": 8, "context_score": 7, "completeness_score": 6,
        "engagement_potential_score": 7, "intent_match_score": 0, "intent_prompt": "",
    }])

    project = repository.create_idea_batch(generate_ideas())
    saved, approved, rejected = project["ideas"][:3]
    repository.update_idea_status(rejected["id"], "rejected")
    repository.update_idea_status(approved["id"], "approved")
    repository.add_research_artifact(approved["id"], ResearchArtifact(
        claim="<script>alert(1)</script>", source_url="javascript:alert(1)", publisher="<img src=x>",
        retrieval_date="2026-12-01", verification_status="verified",
    ))
    script = ManualScriptProvider().generate_script(
        approved["title"], approved["description"],
        [{"id": "r1", "claim": "c", "source_url": "https://example.com"}], ScriptGenerationRequest(),
    )
    script.idea_id = approved["id"]
    script.title = "<script>alert(2)</script>"
    script_id = repository.add_script(script).id
    repository.update_script_status(script_id, status="approved", approved_by="editor", notes="<b>notes</b>")
    scenes = LocalSceneProvider().generate_scenes(SceneGenerationRequest(script_id=script_id))
    repository.add_scene(scenes[0].model_dump())
    repository.add_scene(scenes[1].model_dump())
    started = repository.create_project({
        "name": "Why we resist change", "description": "<script>alert(3)</script>",
        "idea_id": approved["id"], "priority": "high", "notes": "<i>notes</i>", "estimated_budget": 500,
    })

    html = render_dashboard()
    assert "interview &lt;b&gt;.mp4" in html
    assert "Psychology idea batch" in html
    assert f'''onclick="generateScriptForIdea('{approved["id"]}')"''' in html
    assert f'''onclick="generateScriptForIdea('{saved["id"]}')"''' not in html  # only approved ideas
    assert f'id="scene-planning-{approved["id"]}"' in html
    assert "Why we resist change" in html and started["idea_title"] == approved["title"]
    assert "started from an approved idea" in html
    # Jinja autoescaping must neutralize stored markup everywhere it is rendered.
    for raw in ("<script>alert(", "<img src=x>", "<i>notes</i>"):
        assert raw not in html
    assert "&lt;script&gt;alert(3)&lt;/script&gt;" in html
