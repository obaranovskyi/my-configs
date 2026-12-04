"""Tests against a real Anki collection with a fake Notion API.

Run:  python3 -m pytest tests -q   (needs `pip install anki pytest`)
"""
import copy
import os
import sys
import tempfile

import pytest
from anki.collection import Collection

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "notion_2nd_brain"))
import json  # noqa: E402

import sync_core as sc  # noqa: E402

CFG = json.load(open(os.path.join(os.path.dirname(__file__), "..", "notion_2nd_brain", "config.json")))
CFG["sections"] = {
    "🤖 AI": "🤖 AI",
    "🧩 Problem Solving and Adaptation": "🧠 Мислення і логіка",
    "💭 Мислення": "🧠 Мислення і логіка",
    "💵 Фінанси": "💵 Фінанси",
}


def rt(text, **ann):
    return [{"type": "text", "plain_text": text, "annotations": ann, "href": None}]


def page(pid, title, topic, sub=None, edited="2026-12-01T10:00:00.000Z", types=()):
    props = {
        "Назва": {"type": "title", "title": rt(title)},
        "Тема": {"type": "select", "select": {"name": topic} if topic else None},
        "Підтема": {"type": "select", "select": {"name": sub} if sub else None},
        "Type": {"type": "multi_select", "multi_select": [{"name": t} for t in types]},
    }
    return {"id": pid, "url": f"https://notion.so/{pid}", "last_edited_time": edited, "properties": props}


def blk(bid, btype, text="", children=None, **extra):
    b = {"id": bid, "type": btype, "has_children": bool(children), btype: {"rich_text": rt(text), **extra}}
    return b, children or []


class FakeNotion:
    def __init__(self):
        self.pages = []
        self.children = {}
        self.calls = 0

    def add_tree(self, parent, items):
        self.children[parent] = []
        for b, kids in items:
            self.children[parent].append(b)
            if kids:
                self.add_tree(b["id"], kids)

    def query_database(self, _db):
        yield from copy.deepcopy(self.pages)

    def block_children(self, bid):
        self.calls += 1
        return copy.deepcopy(self.children.get(bid, []))


@pytest.fixture
def col():
    d = tempfile.mkdtemp()
    c = Collection(os.path.join(d, "test.anki2"))
    yield c
    c.close()


def systems_page(api, edited="2026-12-01T10:00:00.000Z", second_answer="Латки, що не працюють"):
    api.pages = [
        page("p-sys", "Системне мислення", "🧩 Problem Solving and Adaptation", edited=edited),
        page("p-ai", "Claude", "🤖 AI"),
        page("p-fin", "Пенсія", "💵 Фінанси", "👴 Фінграмотність › Пенсія і FIRE"),
    ]
    api.add_tree("p-sys", [
        blk("q", "callout", "Питання", [  # orange self-check block: must be ignored
            blk("q1", "toggle", "З чого складається система?", [blk("q1a", "paragraph", "Елементи")]),
        ]),
        blk("anki", "toggle", "🃏 Anki", [
            blk("c1", "toggle", "З чого складається система?", [
                blk("c1a", "paragraph", "Елементи, звʼязки, мета"),
            ]),
            blk("c2", "toggle", "Архетип: швидке рішення із затримкою погіршує проблему?", [
                blk("c2a", "paragraph", second_answer, None),
            ]),
            blk("c3", "toggle", "Рівні моделі айсберга?", [
                blk("c3a", "numbered_list_item", "Події"),
                blk("c3b", "numbered_list_item", "Патерни"),
            ]),
            blk("x", "paragraph", "просто текст, не картка"),
        ]),
    ])


def run(col, api, full=False):
    state = sc.load_state(col)
    plan = sc.fetch_plan(api, CFG, state, full=full)
    res = sc.apply_plan(col, plan, CFG, state)
    sc.save_state(col, state)
    return res


def deck_of(col, block_id):
    nid = col.find_notes(f'"NotionId:{block_id}"')[0]
    return col.decks.name(col.get_note(nid).cards()[0].did)


def test_deck_paths():
    assert sc.deck_path(CFG, "🧩 Problem Solving and Adaptation", "", "Системне мислення") == \
        "2nd Brain::🧠 Мислення і логіка::🧩 Problem Solving and Adaptation::Системне мислення"
    assert sc.deck_path(CFG, "🤖 AI", "", "Claude") == "2nd Brain::🤖 AI::Claude"
    assert sc.deck_path(CFG, "💵 Фінанси", "👴 Фінграмотність › Пенсія і FIRE", "Пенсія") == \
        "2nd Brain::💵 Фінанси::Фінграмотність::👴 Пенсія і FIRE::Пенсія"
    assert sc.deck_path(CFG, "💵 Фінанси", "🏦 Банк", "Іпотека") == "2nd Brain::💵 Фінанси::🏦 Банк::Іпотека"
    assert sc.deck_path(CFG, "Нова тема", "", "X") == "2nd Brain::📦 Інше::Нова тема::X"
    assert sc.deck_path(CFG, "", "", "a::b") == "2nd Brain::Без теми::a:b"


def test_first_sync_creates_tree_and_cards(col):
    api = FakeNotion()
    systems_page(api)
    res = run(col, api)
    assert res.added == 3
    names = set(col.decks.all_names())
    assert "2nd Brain::🤖 AI::Claude" in names                       # empty page deck still created
    assert "2nd Brain::💵 Фінанси::Фінграмотність::👴 Пенсія і FIRE::Пенсія" in names
    assert deck_of(col, "c1").endswith("Problem Solving and Adaptation::Системне мислення")
    assert not col.find_notes('"NotionId:q1"')                       # self-check toggles ignored
    note = col.get_note(col.find_notes('"NotionId:c3"')[0])
    assert note["Back"] == "<ol><li>Події</li><li>Патерни</li></ol>"
    assert "2nd_brain" in note.tags


def test_unchanged_page_is_not_refetched(col):
    api = FakeNotion()
    systems_page(api)
    run(col, api)
    api.calls = 0
    res = run(col, api)
    assert api.calls == 0 and not res.changed


def test_edit_updates_instead_of_duplicating(col):
    api = FakeNotion()
    systems_page(api)
    run(col, api)
    systems_page(api, edited="2026-12-02T10:00:00.000Z", second_answer="Fixes that Fail")
    res = run(col, api)
    assert (res.added, res.updated) == (0, 1)
    assert len(col.find_notes('"note:2nd Brain (Notion)"')) == 3
    note = col.get_note(col.find_notes('"NotionId:c2"')[0])
    assert "Fixes that Fail" in note["Back"]


def test_deleted_toggle_and_moved_page(col):
    api = FakeNotion()
    systems_page(api)
    run(col, api)
    # remove card c3, and move the page to another Тема
    api.children["anki"] = [b for b in api.children["anki"] if b["id"] != "c3"]
    api.pages[0] = page("p-sys", "Системне мислення", "💭 Мислення", edited="2026-12-03T10:00:00.000Z")
    res = run(col, api)
    assert res.removed == 1 and res.moved == 2
    assert deck_of(col, "c1") == "2nd Brain::🧠 Мислення і логіка::💭 Мислення::Системне мислення"


def test_archived_page_removes_its_cards(col):
    api = FakeNotion()
    systems_page(api)
    run(col, api)
    api.pages[0]["properties"]["Type"]["multi_select"] = [{"name": "Archived"}]
    res = run(col, api)
    assert res.removed == 3
    assert not col.find_notes('"note:2nd Brain (Notion)"')


def test_progress_reports_every_page(col):
    api = FakeNotion()
    systems_page(api)
    calls = []
    sc.fetch_plan(api, CFG, sc.load_state(col), progress=lambda d, t, title: calls.append((d, t, title)))
    assert calls[0] == (0, 0, "")
    assert calls[1:] == [(1, 3, "Системне мислення"), (2, 3, "Claude"), (3, 3, "Пенсія")]


def _many_pages(api, n_pages=12, per_page=5, edited="2026-12-01T10:00:00.000Z"):
    api.pages = [page(f"p{i}", f"Сторінка {i}", "🤖 AI", edited=edited) for i in range(n_pages)]
    for i in range(n_pages):
        api.add_tree(f"p{i}", [blk(f"a{i}", "toggle", "🃏 Anki", [
            blk(f"c{i}-{j}", "toggle", f"Питання {i}.{j} ({edited[:10]})?",
                [blk(f"c{i}-{j}a", "paragraph", "Відповідь")])
            for j in range(per_page)
        ])])


def test_big_sync_is_one_undo_step(col):
    """Regression: >30 changes used to push the custom undo entry out of Anki's
    undo queue -> 'target undo op not found'."""
    api = FakeNotion()
    _many_pages(api)
    state = sc.load_state(col)
    res, _ = sc.apply_with_undo(col, sc.fetch_plan(api, CFG, state), CFG, state)
    assert res.added == 60
    assert col.undo_status().undo == sc.UNDO_LABEL
    # second big sync with every card edited
    _many_pages(api, edited="2026-12-02T10:00:00.000Z")
    state = sc.load_state(col)
    res, _ = sc.apply_with_undo(col, sc.fetch_plan(api, CFG, state), CFG, state)
    assert res.updated == 60


def test_merge_failure_is_not_fatal(col, monkeypatch):
    api = FakeNotion()
    systems_page(api)
    state = sc.load_state(col)

    def boom(_pos):
        raise Exception("target undo op not found")

    monkeypatch.setattr(col, "merge_undo_entries", boom)
    res, changes = sc.apply_with_undo(col, sc.fetch_plan(api, CFG, state), CFG, state)
    assert res.added == 3 and changes.note
    assert sc.load_state(col)["pages"]


# ---------------------------------------------------------------- roadmaps
def rm_page(pid, title, topic, roadmap=None, num="", sub=None, edited="2026-12-01T10:00:00.000Z"):
    p = page(pid, title, topic, sub, edited)
    p["properties"]["Roadmap"] = {"type": "relation", "relation": [{"id": roadmap}] if roadmap else []}
    p["properties"]["Номер"] = {"type": "rich_text", "rich_text": rt(num) if num else []}
    return p


def roadmap_api():
    api = FakeNotion()
    api.pages = [
        rm_page("rm-fin", "Roadmap", "💵 Фінанси"),
        rm_page("p-inf", "Інфляція", "💵 Фінанси", "rm-fin", "1.2", "💰 Фінграмотність › Особисті фінанси"),
        rm_page("p-esv", "ЄСВ", "💵 Фінанси", "rm-fin", "8.10", "🧾 Податки › Види податків"),
        rm_page("p-nb", "Нумізматика", "💵 Фінанси", sub="🪙 Нумізматика"),
    ]
    api.add_tree("rm-fin", [blk("h0", "heading_2", "🧭 Як рухатися"), blk("h1", "heading_2", "🧠 1. Гроші й мислення")])
    api.add_tree("p-inf", [blk("anki", "toggle", "🃏 Anki", [blk("ci", "toggle", "Що таке ІСЦ?", [blk("cia", "paragraph", "Індекс")])])])
    return api


def test_roadmap_pages_go_under_roadmap_deck(col):
    api = roadmap_api()
    run(col, api)
    assert deck_of(col, "ci") == "2nd Brain::💵 Фінанси::🗺️ Roadmap::01 🧠 Гроші й мислення::01.02 Інфляція"
    names = set(col.decks.all_names())
    assert "2nd Brain::💵 Фінанси::🗺️ Roadmap::08 Розділ 8::08.10 ЄСВ" in names       # no heading → «Розділ N»
    assert "2nd Brain::💵 Фінанси::🪙 Нумізматика::Нумізматика" in names            # non-roadmap page unchanged


def test_page_moved_into_roadmap_keeps_card_and_cleans_old_deck(col):
    api = roadmap_api()
    api.pages[1]["properties"]["Roadmap"]["relation"] = []           # before: a normal page under its subtopic
    run(col, api)
    old = "2nd Brain::💵 Фінанси::Фінграмотність::💰 Особисті фінанси::Інфляція"
    assert deck_of(col, "ci") == old
    nid = col.find_notes('"NotionId:ci"')[0]
    api.pages[1]["properties"]["Roadmap"]["relation"] = [{"id": "rm-fin"}]
    res = run(col, api)
    assert res.moved == 1 and res.added == 0
    assert col.find_notes('"NotionId:ci"')[0] == nid                  # same note: review history kept
    assert deck_of(col, "ci").endswith("::01.02 Інфляція")
    names = set(col.decks.all_names())
    assert old not in names and "2nd Brain::💵 Фінанси::Фінграмотність" not in names
    assert res.decks_removed >= 1


def test_ai_subtopics_roadmap_and_general(col):
    api = FakeNotion()
    api.pages = [
        rm_page("rm-ai", "Roadmap", "🤖 AI", sub="🗺️ Roadmap"),
        rm_page("p-tok", "Tokens", "🤖 AI", "rm-ai", "1.5", "🗺️ Roadmap"),
        rm_page("p-cl", "Claude", "🤖 AI", sub="🧰 General"),
    ]
    run(col, api)
    names = set(col.decks.all_names())
    assert "2nd Brain::🤖 AI::🗺️ Roadmap::01 Розділ 1::01.05 Tokens" in names
    assert "2nd Brain::🤖 AI::🧰 General::Claude" in names
    assert not any(n.endswith("::🗺️ Roadmap::Roadmap") for n in names)   # the roadmap page is the roadmap deck
