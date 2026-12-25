"""The user guide is also a page in the app, so its links and its menu have to fit its text."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GUIDE = (ROOT / "docs" / "USER-GUIDE.md").read_text("utf-8")


def slug(title: str) -> str:
    return re.sub(r"\s+", "-", re.sub(r"[^\w\s-]", "", title.lower()).strip())


def test_every_link_in_the_guide_leads_somewhere():
    there = {slug(t) for t in re.findall(r"^#{2,4} (.+)$", GUIDE, re.M)}
    links = re.findall(r"\]\(#([^)]+)\)", GUIDE)
    assert links and [x for x in links if x not in there] == []


def test_every_picture_in_the_guide_exists_in_both_sizes_and_is_used():
    used = re.findall(r"^!\[.+\]\(guide/([\w-]+)\.webp\)$", GUIDE, re.M)
    assert used and GUIDE.count("![") == len(used)
    files = {p.name for p in (ROOT / "docs" / "guide").iterdir()}
    assert files == {f"{n}{size}.webp" for n in used for size in ("", "-phone")}


def test_the_guide_page_lists_every_topic():
    page = (ROOT / "frontend" / "src" / "pages" / "Guide.tsx").read_text("utf-8")
    menu = re.findall(r'\{ id: "([^"]+)", icon:', page)
    topics = [slug(re.sub(r"^\d+\.\s*", "", t)) for t in re.findall(r"^## (.+)$", GUIDE, re.M)]
    assert sorted(menu) == sorted(topics)


def test_the_app_only_links_to_topics_that_exist():
    there = {slug(re.sub(r"^\d+\.\s*", "", t)) for t in re.findall(r"^#{2,4} (.+)$", GUIDE, re.M)}
    for f in (ROOT / "frontend" / "src").rglob("*.tsx"):
        for topic, at in re.findall(r'"/guide/([\w-]+)(?:\?at=([\w-]+))?"', f.read_text("utf-8")):
            assert topic in there and (not at or at in there), f"{f.name}: {topic} {at}"
