"""Core sync logic: Notion 2nd Brain database -> Anki decks and notes.

Kept free of `aqt` so it can be tested with the plain `anki` package.

Phase 1 (`fetch_plan`, background thread, network only):
    read the database, and for every changed page read its "🃏 Anki" block.
Phase 2 (`apply_plan`, main thread, collection only):
    create decks, add/update/move/delete notes, save state.
"""
from __future__ import annotations

import html
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

STATE_KEY = "notion_2nd_brain_state"
NOTE_TYPE = "2nd Brain (Notion)"
FIELDS = ["Front", "Back", "Source", "NotionId"]

CSS = """
/* Layout: centered question, answer in a readable left-aligned panel. */
.card {
  font-family: -apple-system, "Segoe UI", Roboto, sans-serif;
  font-size: 20px; line-height: 1.5;
  color: #1f2328; background: #f6f7f9;
  padding: 32px 16px; text-align: left;
}
.front, .back {
  max-width: 680px; margin: 0 auto;
  background: #fff; border-radius: 14px;
  padding: 22px 28px; box-shadow: 0 2px 12px rgba(0,0,0,.06);
}
.front { text-align: center; font-weight: 600; font-size: 1.15em; }
.back { margin-top: 16px; }
hr#answer { border: none; height: 0; margin: 0; }
.source { max-width: 680px; margin: 14px auto 0; text-align: center; font-size: 13px; opacity: .6; }
.source a { color: inherit; }

/* Content coming from Notion blocks. */
.back > div + div { margin-top: 6px; }
.back ul, .back ol { margin: 6px 0; padding-left: 1.3em; }
.back li { margin: 4px 0; }
.back b, .back strong { color: #0b63c5; }
code { background: rgba(127,127,127,.15); padding: 1px 5px; border-radius: 5px; font-size: .9em; }
pre { background: rgba(127,127,127,.12); padding: 10px 12px; border-radius: 8px; overflow-x: auto; }
pre code { background: none; padding: 0; }
blockquote { border-left: 3px solid rgba(127,127,127,.5); margin: 8px 0; padding-left: 12px; opacity: .9; }
.callout { background: rgba(127,127,127,.1); border-radius: 8px; padding: 10px 12px; margin: 8px 0; }
.toggle-body { margin-left: 14px; }
.tbl { border-collapse: collapse; margin: 8px 0; }
.tbl td { border: 1px solid rgba(127,127,127,.35); padding: 4px 8px; }
img { max-width: 100%; border-radius: 8px; }
hr:not(#answer) { border: none; border-top: 1px solid rgba(127,127,127,.3); margin: 12px 0; }

/* Dark mode. */
.nightMode.card, .nightMode .card, .night_mode .card { color: #e6e6e6; background: #17191c; }
.nightMode .front, .nightMode .back, .night_mode .front, .night_mode .back { background: #22262b; box-shadow: none; }
.nightMode .back b, .nightMode .back strong, .night_mode .back b, .night_mode .back strong { color: #6cb6ff; }

/* Phones. */
@media (max-width: 500px) {
  .card { font-size: 18px; padding: 12px 8px; }
  .front, .back { padding: 16px 18px; }
}
"""
FRONT_TMPL = '<div class="front">{{Front}}</div>'
BACK_TMPL = (
    '<div class="front">{{Front}}</div><hr id="answer">'
    '<div class="back">{{Back}}</div>'
    '{{#Source}}<div class="source">{{Source}}</div>{{/Source}}'
)


# --------------------------------------------------------------------------
# Config helpers
# --------------------------------------------------------------------------
def prop_text(page: dict, name: str) -> str:
    prop = (page.get("properties") or {}).get(name) or {}
    ptype = prop.get("type")
    if ptype == "title":
        return "".join(t.get("plain_text", "") for t in prop.get("title", [])).strip()
    if ptype == "select":
        return ((prop.get("select") or {}).get("name") or "").strip()
    if ptype == "rich_text":
        return "".join(t.get("plain_text", "") for t in prop.get("rich_text", [])).strip()
    return ""


def prop_relation(page: dict, name: str) -> List[str]:
    """Page ids of a relation property, without dashes."""
    prop = (page.get("properties") or {}).get(name) or {}
    if prop.get("type") == "relation":
        return [r.get("id", "").replace("-", "") for r in prop.get("relation", []) if r.get("id")]
    return []


def _pid(page_id: str) -> str:
    return (page_id or "").replace("-", "")


def num_parts(num: str) -> List[int]:
    """'10.2' -> [10, 2]; '' -> []."""
    return [int(x) for x in re.findall(r"\d+", num or "")]


ROADMAP_HEADING = re.compile(r"^(?P<pre>.*?)(?P<n>\d+)\.\s+(?P<title>.+)$")


def roadmap_sections(api, roadmap_id: str) -> Dict[int, str]:
    """Read '## 🧱 1. AI Fundamentals' headings of a roadmap page -> {1: '🧱 AI Fundamentals'}."""
    out: Dict[int, str] = {}
    for b in api.block_children(roadmap_id):
        if b.get("type") not in ("heading_1", "heading_2", "heading_3"):
            continue
        m = ROADMAP_HEADING.match(plain_text(b).strip())
        if m:
            out.setdefault(int(m.group("n")), re.sub(r"\s+", " ", f"{m.group('pre')}{m.group('title')}").strip())
    return out


def roadmap_deck(cfg: dict, roadmap_deck_path: str, sections: Dict[int, str], num: str, title: str) -> str:
    """Roadmap page deck: <roadmap deck>::01 🧱 AI Fundamentals::01.05 Tokens.

    Numbers are zero-padded so Anki lists decks in roadmap order (1.2 before 1.10).
    """
    parts = num_parts(num)
    major = parts[0] if parts else 0
    sec = sections.get(major) or (f"Розділ {major}" if parts else "Без номера")
    sec_deck = f"{major:02d} {sec}" if parts else sec
    page = title or "Без назви"
    if parts and cfg.get("roadmap_number_in_deck", True):
        page = ".".join(f"{x:02d}" for x in parts) + " " + page
    return "::".join([roadmap_deck_path, _deck_part(sec_deck), _deck_part(page)])


def prop_multi(page: dict, name: str) -> List[str]:
    prop = (page.get("properties") or {}).get(name) or {}
    if prop.get("type") == "multi_select":
        return [o.get("name", "") for o in prop.get("multi_select", [])]
    return []


def _deck_part(name: str) -> str:
    # "::" is Anki's deck separator, so it must not appear inside a name.
    return re.sub(r"\s+", " ", name.replace("::", ":")).strip() or "—"


def _is_emoji_token(token: str) -> bool:
    return bool(token) and not any(ch.isalnum() for ch in token)


def subtopic_parts(subtopic: str) -> List[str]:
    """'💰 Фінграмотність › Особисті фінанси' -> ['Фінграмотність', '💰 Особисті фінанси'].

    The emoji belongs to the leaf, so siblings ('👴 … › Пенсія і FIRE') share
    one parent deck instead of splitting it by emoji.
    """
    parts = [p.strip() for p in subtopic.split("›") if p.strip()]
    if len(parts) > 1:
        head, _, rest = parts[0].partition(" ")
        if rest and _is_emoji_token(head):
            parts[0] = rest.strip()
            parts[-1] = f"{head} {parts[-1]}"
    return parts


def deck_path(cfg: dict, topic: str, subtopic: str, title: str) -> str:
    root = cfg.get("root_deck", "2nd Brain")
    sections: Dict[str, str] = cfg.get("sections", {})
    parts = [root]
    section = sections.get(topic)
    if section:
        parts.append(section)
    elif topic:
        parts.append(cfg.get("unmapped_section", "📦 Інше"))
    if topic and topic != section:
        parts.append(topic)
    if not topic:
        parts.append(cfg.get("no_topic_deck", "Без теми"))
    parts.extend(subtopic_parts(subtopic) if subtopic else [])
    if cfg.get("deck_per_page", True):
        parts.append(title or "Без назви")
    return "::".join(_deck_part(p) for p in parts)


def _norm(s: str) -> str:
    return unicodedata.normalize("NFC", s).casefold()


# --------------------------------------------------------------------------
# Notion blocks -> HTML
# --------------------------------------------------------------------------
def rich_text_html(rich: List[dict]) -> str:
    out = []
    for t in rich or []:
        if t.get("type") == "equation":
            out.append(f"\\({html.escape(t.get('equation', {}).get('expression', ''))}\\)")
            continue
        text = html.escape(t.get("plain_text", "")).replace("\n", "<br>")
        ann = t.get("annotations") or {}
        if ann.get("code"):
            text = f"<code>{text}</code>"
        if ann.get("bold"):
            text = f"<b>{text}</b>"
        if ann.get("italic"):
            text = f"<i>{text}</i>"
        if ann.get("strikethrough"):
            text = f"<s>{text}</s>"
        if ann.get("underline"):
            text = f"<u>{text}</u>"
        href = t.get("href")
        if href:
            text = f'<a href="{html.escape(href, quote=True)}">{text}</a>'
        out.append(text)
    return "".join(out)


def plain_text(block: dict) -> str:
    body = block.get(block.get("type", ""), {}) or {}
    return "".join(t.get("plain_text", "") for t in body.get("rich_text", []))


def render_blocks(blocks: List[dict]) -> str:
    """Render a list of already-expanded blocks (each may carry `_children`)."""
    out: List[str] = []
    i = 0
    while i < len(blocks):
        b = blocks[i]
        btype = b.get("type")
        if btype in ("bulleted_list_item", "numbered_list_item"):
            tag = "ul" if btype == "bulleted_list_item" else "ol"
            items = []
            while i < len(blocks) and blocks[i].get("type") == btype:
                items.append(f"<li>{_render_one(blocks[i])}</li>")
                i += 1
            out.append(f"<{tag}>{''.join(items)}</{tag}>")
            continue
        out.append(_render_one(b, wrap=True))
        i += 1
    return "".join(x for x in out if x)


def _render_one(b: dict, wrap: bool = False) -> str:
    btype = b.get("type", "")
    body = b.get(btype, {}) or {}
    text = rich_text_html(body.get("rich_text", []))
    kids = render_blocks(b.get("_children", []))
    if btype in ("bulleted_list_item", "numbered_list_item"):
        return text + kids
    if btype == "paragraph":
        return (f"<div>{text}</div>" if text else "") + kids
    if btype in ("heading_1", "heading_2", "heading_3"):
        return f"<div><b>{text}</b></div>{kids}"
    if btype == "to_do":
        mark = "☑" if body.get("checked") else "☐"
        return f"<div>{mark} {text}</div>{kids}"
    if btype == "quote":
        return f"<blockquote>{text}{kids}</blockquote>"
    if btype == "callout":
        icon = (body.get("icon") or {}).get("emoji", "")
        return f'<div class="callout">{html.escape(icon)} {text}{kids}</div>'
    if btype == "toggle":
        return f"<div><b>{text}</b></div><div class='toggle-body'>{kids}</div>"
    if btype == "code":
        code = html.escape("".join(t.get("plain_text", "") for t in body.get("rich_text", [])))
        return f"<pre><code>{code}</code></pre>"
    if btype == "divider":
        return "<hr>"
    if btype == "equation":
        return f"\\[{html.escape(body.get('expression', ''))}\\]"
    if btype == "image":
        src = (body.get("external") or {}).get("url") or (body.get("file") or {}).get("url")
        # Notion-hosted file URLs expire after an hour, so only external images are embedded.
        if body.get("type") == "external" and src:
            return f'<img src="{html.escape(src, quote=True)}">'
        return ""
    if btype == "table":
        rows = []
        for r in b.get("_children", []):
            cells = (r.get("table_row") or {}).get("cells", [])
            rows.append("<tr>" + "".join(f"<td>{rich_text_html(c)}</td>" for c in cells) + "</tr>")
        return "<table class='tbl'>" + "".join(rows) + "</table>"
    return text + kids


def expand(api, block_id: str, depth: int = 0, max_depth: int = 4) -> List[dict]:
    """Fetch children recursively, attaching them as `_children`."""
    blocks = api.block_children(block_id)
    if depth < max_depth:
        for b in blocks:
            if b.get("has_children") and b.get("type") != "child_page":
                b["_children"] = expand(api, b["id"], depth + 1, max_depth)
    return blocks


# --------------------------------------------------------------------------
# Plan
# --------------------------------------------------------------------------
@dataclass
class Card:
    block_id: str
    front: str
    back: str


@dataclass
class PageInfo:
    page_id: str
    title: str
    url: str
    topic: str
    subtopic: str
    edited: str
    deck: str
    cards: Optional[List[Card]] = None  # None = unchanged, not fetched


@dataclass
class SyncPlan:
    pages: List[PageInfo] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)


def find_anki_block(top: List[dict], marker: str) -> Optional[dict]:
    m = _norm(marker)
    for b in top:
        if b.get("type") in ("callout", "toggle", "heading_1", "heading_2", "heading_3"):
            if m in _norm(plain_text(b)):
                return b
    return None


def extract_cards(api, page_id: str, marker: str) -> List[Card]:
    top = api.block_children(page_id)
    anki = find_anki_block(top, marker)
    if not anki or not anki.get("has_children"):
        return []
    cards: List[Card] = []
    for child in api.block_children(anki["id"]):
        if child.get("type") != "toggle":
            continue
        front = rich_text_html(child["toggle"].get("rich_text", [])).strip()
        if not front or plain_text(child).lstrip().startswith("❕"):
            continue
        kids = expand(api, child["id"]) if child.get("has_children") else []
        cards.append(Card(block_id=child["id"], front=front, back=render_blocks(kids)))
    return cards


def fetch_plan(api, cfg: dict, state: dict, full: bool = False, progress=None) -> SyncPlan:
    """`progress(done, total, title)` is called after each page (optional)."""
    plan = SyncPlan()
    known: Dict[str, Any] = state.get("pages", {})
    skip_types = set(cfg.get("skip_types", ["Archived"]))
    marker = cfg.get("anki_block_marker", "Anki")
    if progress:
        progress(0, 0, "")
    pages = list(api.query_database(cfg["database_id"]))
    total = len(pages)
    # Roadmaps: a page that other pages point to via the «Roadmap» relation.
    # Its pages are filed under its deck, by roadmap section and number, not by Підтема.
    rm_prop, num_prop = cfg.get("roadmap_property", "Roadmap"), cfg.get("number_property", "Номер")
    title_prop, topic_prop = cfg.get("title_property", "Назва"), cfg.get("topic_property", "Тема")
    by_id = {_pid(pg["id"]): pg for pg in pages}
    rm_of = {_pid(pg["id"]): (prop_relation(pg, rm_prop) or [None])[0] for pg in pages}
    rm_ids = {r for r in rm_of.values() if r and r in by_id}
    rm_info: Dict[str, Any] = {}
    for rid in rm_ids:
        rpage = by_id[rid]
        try:
            secs = roadmap_sections(api, rpage["id"])
        except Exception as exc:  # names fall back to «Розділ N»
            plan.errors.append(f"{prop_text(rpage, title_prop)} (розділи): {exc}")
            secs = {}
        rtitle = prop_text(rpage, title_prop) or "Roadmap"
        if not _is_emoji_token(rtitle.split(" ", 1)[0]):
            rtitle = "🗺️ " + rtitle            # same as the «🗺️ Roadmap» subtopic in Notion
        rm_info[rid] = (deck_path(cfg, prop_text(rpage, topic_prop), "", rtitle), secs)
    for done, page in enumerate(pages, 1):
        if progress:
            progress(done, total, prop_text(page, cfg.get("title_property", "Назва")))
        if page.get("archived") or page.get("in_trash"):
            continue
        if skip_types & set(prop_multi(page, cfg.get("type_property", "Type"))):
            continue
        title = prop_text(page, cfg.get("title_property", "Назва"))
        topic = prop_text(page, cfg.get("topic_property", "Тема"))
        sub = prop_text(page, cfg.get("subtopic_property", "Підтема"))
        rid = rm_of.get(_pid(page["id"]))
        if _pid(page["id"]) in rm_info:            # the roadmap page itself: its own deck is the roadmap deck
            deck = rm_info[_pid(page["id"])][0]
        elif rid in rm_info and rid != _pid(page["id"]):
            deck = roadmap_deck(cfg, rm_info[rid][0], rm_info[rid][1], prop_text(page, num_prop), title)
        else:
            deck = deck_path(cfg, topic, sub, title)
        info = PageInfo(
            page_id=page["id"], title=title, url=page.get("url", ""), topic=topic,
            subtopic=sub, edited=page.get("last_edited_time", ""), deck=deck,
        )
        prev = known.get(info.page_id) or {}
        if full or prev.get("edited") != info.edited or prev.get("deck") != info.deck:
            try:
                info.cards = extract_cards(api, info.page_id, marker)
            except Exception as exc:  # keep syncing other pages
                plan.errors.append(f"{title}: {exc}")
                info.cards = None
                info.edited = prev.get("edited", "")
        plan.pages.append(info)
    return plan


# --------------------------------------------------------------------------
# Apply to the collection
# --------------------------------------------------------------------------
def ensure_note_type(col):
    """Create the note type, or bring its CSS/templates up to date with this file.

    Updating in place restyles every existing card of this type, old ones included.
    """
    mm = col.models
    model = mm.by_name(NOTE_TYPE)
    if model is None:
        model = mm.new(NOTE_TYPE)
        for name in FIELDS:
            mm.add_field(model, mm.new_field(name))
        tmpl = mm.new_template("Card 1")
        tmpl["qfmt"] = FRONT_TMPL
        tmpl["afmt"] = BACK_TMPL
        mm.add_template(model, tmpl)
        model["css"] = CSS
        mm.add(model)
        return mm.by_name(NOTE_TYPE)
    tmpl = model["tmpls"][0]
    if (model.get("css"), tmpl.get("qfmt"), tmpl.get("afmt")) != (CSS, FRONT_TMPL, BACK_TMPL):
        model["css"] = CSS
        tmpl["qfmt"] = FRONT_TMPL
        tmpl["afmt"] = BACK_TMPL
        mm.update_dict(model)
        model = mm.by_name(NOTE_TYPE)
    return model


def _tag(s: str) -> str:
    s = "".join(ch for ch in s if ch.isalnum() or ch in " _-").strip()
    return re.sub(r"\s+", "_", s) or "no_topic"


@dataclass
class Result:
    added: int = 0
    updated: int = 0
    moved: int = 0
    removed: int = 0
    decks: int = 0
    decks_removed: int = 0
    errors: List[str] = field(default_factory=list)

    def summary(self) -> str:
        parts = [f"+{self.added} нових", f"{self.updated} оновлено", f"{self.removed} видалено"]
        if self.moved:
            parts.append(f"{self.moved} переміщено")
        if self.decks_removed:
            parts.append(f"{self.decks_removed} порожніх колод прибрано")
        text = "Notion → Anki: " + ", ".join(parts)
        if self.errors:
            text += f"; помилок: {len(self.errors)}"
        return text

    @property
    def changed(self) -> bool:
        return bool(self.added or self.updated or self.moved or self.removed or self.decks or self.decks_removed)


UNDO_LABEL = "Notion → Anki"


def apply_with_undo(col, plan: SyncPlan, cfg: dict, state: dict):
    """Apply the plan and save state as one undo step ("Undo Notion → Anki").

    Returns (Result, OpChanges). Anki keeps only a limited number of undo steps,
    and a note-type change can clear the undo history, so the custom undo entry
    may be gone by the time we merge ("target undo op not found"). The changes
    are already saved at that point, so we just skip the merged undo step.
    """
    from anki.collection import OpChanges

    pos = col.add_custom_undo_entry(UNDO_LABEL)
    res = apply_plan(col, plan, cfg, state)
    save_state(col, state)
    try:
        changes = col.merge_undo_entries(pos)
    except Exception as exc:  # noqa: BLE001 - backend raises a generic error here
        if "undo" not in str(exc).lower():
            raise
        changes = OpChanges(
            card=True, note=True, deck=True, tag=True, notetype=True,
            config=True, browser_table=True, study_queues=True, note_text=True,
        )
    return res, changes


def apply_plan(col, plan: SyncPlan, cfg: dict, state: dict) -> Result:
    """Apply a SyncPlan. Note changes are batched so the whole sync is a handful
    of backend operations instead of one per card."""
    from anki.collection import AddNoteRequest

    res = Result(errors=list(plan.errors))
    model = ensure_note_type(col)
    pages_state: Dict[str, Any] = state.setdefault("pages", {})
    seen_pages = set()
    base_tag = cfg.get("tag", "2nd_brain")

    to_update = []                      # notes with changed fields/tags
    to_add = []                         # AddNoteRequest
    moves: Dict[int, List[int]] = {}    # deck_id -> card ids
    to_remove: set = set()              # Notion block ids whose notes go away
    kept: set = set()                   # block ids still present on some page

    for p in plan.pages:
        seen_pages.add(p.page_id)
        if cfg.get("create_decks_for_all_pages", True) or p.cards:
            if col.decks.id_for_name(p.deck) is None:
                res.decks += 1
            deck_id = col.decks.id(p.deck, create=True)
        else:
            deck_id = None
        if p.cards is None:
            continue  # unchanged page
        prev_ids = set((pages_state.get(p.page_id) or {}).get("blocks", []))
        current_ids = set()
        tags = [base_tag, _tag(p.topic)] + ([_tag(p.subtopic)] if p.subtopic else [])
        source = f'<a href="{html.escape(p.url, quote=True)}">{html.escape(p.title)}</a>'
        for c in p.cards:
            current_ids.add(c.block_id)
            nids = col.find_notes(f'"note:{NOTE_TYPE}" "NotionId:{c.block_id}"')
            if nids:
                note = col.get_note(nids[0])
                changed = False
                for k, v in (("Front", c.front), ("Back", c.back), ("Source", source)):
                    if note[k] != v:
                        note[k] = v
                        changed = True
                if sorted(note.tags) != sorted(set(note.tags) | set(tags)):
                    note.tags = sorted(set(note.tags) | set(tags))
                    changed = True
                if changed:
                    to_update.append(note)
                    res.updated += 1
                cids = [cid for cid in note.card_ids() if col.get_card(cid).did != deck_id]
                if cids and deck_id:
                    moves.setdefault(deck_id, []).extend(cids)
                    res.moved += 1
            else:
                note = col.new_note(model)
                note["Front"], note["Back"] = c.front, c.back
                note["Source"], note["NotionId"] = source, c.block_id
                note.tags = tags
                did = deck_id or col.decks.id(p.deck, create=True)
                to_add.append(AddNoteRequest(note=note, deck_id=did))
                res.added += 1
        if cfg.get("remove_deleted_cards", True):
            to_remove |= prev_ids - current_ids
        kept |= current_ids
        pages_state[p.page_id] = {"edited": p.edited, "deck": p.deck, "blocks": sorted(current_ids)}

    for gone in set(pages_state) - seen_pages:  # page deleted or archived in Notion
        if cfg.get("remove_deleted_cards", True):
            to_remove |= set(pages_state[gone].get("blocks", []))
        del pages_state[gone]

    if to_update:
        col.update_notes(to_update)
    for did, cids in moves.items():
        col.set_deck(cids, did)
    if to_add:
        col.add_notes(to_add)
    res.removed += _remove(col, to_remove - kept, cfg)  # a block moved to another page stays
    if cfg.get("remove_empty_stale_decks", True):
        res.decks_removed = _remove_stale_decks(col, cfg, {p.deck for p in plan.pages})
    return res


def _remove_stale_decks(col, cfg: dict, wanted: set) -> int:
    """Delete decks under the root that no page maps to any more (e.g. after a page moved
    into a roadmap) — only when they hold no cards at all, so nothing is ever lost."""
    root = _deck_part(cfg.get("root_deck", "2nd Brain"))
    keep = {root}
    for d in wanted:
        parts = d.split("::")
        keep.update("::".join(parts[:i]) for i in range(1, len(parts) + 1))
    stale = []
    for d in col.decks.all_names_and_ids():
        name = d.name
        if not name.startswith(root + "::") or name in keep:
            continue
        if col.decks.card_count(d.id, include_subdecks=True) == 0:
            stale.append(d.id)
    if stale:
        col.decks.remove(stale)
    return len(stale)


def _remove(col, block_ids, cfg) -> int:
    if not block_ids or not cfg.get("remove_deleted_cards", True):
        return 0
    nids = []
    for bid in block_ids:
        nids.extend(col.find_notes(f'"note:{NOTE_TYPE}" "NotionId:{bid}"'))
    if nids:
        col.remove_notes(nids)
    return len(nids)


def load_state(col) -> dict:
    return col.get_config(STATE_KEY, {"pages": {}}) or {"pages": {}}


def save_state(col, state: dict) -> None:
    col.set_config(STATE_KEY, state)
