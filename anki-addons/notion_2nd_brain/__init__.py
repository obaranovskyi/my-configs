"""2nd Brain: Notion -> Anki.

Adds a "⟳ Notion" button to Anki's top toolbar and a Tools menu entry, and
(optionally) syncs automatically every N minutes while Anki is open.
"""
from __future__ import annotations

from aqt import gui_hooks, mw
from aqt.operations import CollectionOp, QueryOp
from aqt.qt import QAction, QKeySequence, QTimer
from aqt.utils import showWarning, tooltip

from . import sync_core
from .notion_api import NotionAPI, NotionError

ADDON = __name__
_running = False
_timer: QTimer | None = None


def cfg() -> dict:
    return mw.addonManager.getConfig(ADDON) or {}


def sync(manual: bool = True, full: bool = False) -> None:
    global _running
    if _running or mw.col is None:
        if manual:
            tooltip("Синхронізація з Notion уже триває…")
        return
    conf = cfg()
    try:
        api = NotionAPI(conf.get("notion_token", ""))
    except NotionError as exc:
        if manual:
            showWarning(f"{exc}.\n\nTools → Add-ons → 2nd Brain → Config")
        return
    _running = True
    state = sync_core.load_state(mw.col)

    def on_fetched(plan: sync_core.SyncPlan) -> None:
        def apply(col):
            pos = col.add_custom_undo_entry("Notion → Anki")
            res = sync_core.apply_plan(col, plan, conf, state)
            sync_core.save_state(col, state)
            apply.result = res
            return col.merge_undo_entries(pos)

        def done(_changes) -> None:
            global _running
            _running = False
            res = apply.result
            if manual or res.changed or res.errors:
                tooltip(res.summary(), period=5000)
            if res.errors and manual:
                showWarning("Не вдалося прочитати сторінки:\n\n" + "\n".join(res.errors[:20]))

        CollectionOp(parent=mw, op=apply).success(done).failure(_failed).run_in_background()

    def report(done: int, total: int, title: str) -> None:
        if not manual:
            return
        if total == 0:
            label = "Notion: читаю список сторінок…"
        else:
            label = f"Notion: {done} / {total}\n{title[:60]}"
        mw.taskman.run_on_main(
            lambda: mw.progress.update(label=label, value=done, max=total or None)
        )

    QueryOp(
        parent=mw,
        op=lambda _col: sync_core.fetch_plan(api, conf, state, full=full, progress=report),
        success=on_fetched,
    ).failure(_failed).with_progress("Notion: підключаюсь…" if manual else None).run_in_background()


def _failed(exc: Exception) -> None:
    global _running
    _running = False
    showWarning(f"Синхронізація з Notion не вдалася:\n{exc}")


def _setup_timer() -> None:
    global _timer
    if _timer:
        _timer.stop()
        _timer = None
    minutes = int(cfg().get("sync_every_minutes", 30) or 0)
    if minutes > 0:
        _timer = QTimer(mw)
        _timer.timeout.connect(lambda: sync(manual=False))
        _timer.start(minutes * 60 * 1000)
    if cfg().get("sync_on_startup", True):
        QTimer.singleShot(5000, lambda: sync(manual=False))


def _toolbar_link(links, toolbar) -> None:
    links.append(
        toolbar.create_link(
            "notion2ndbrain", "⟳ Notion", lambda: sync(manual=True),
            tip="Синхронізувати картки з Notion", id="notion2ndbrain",
        )
    )


def _setup_menu() -> None:
    menu = mw.form.menuTools
    act = QAction("Notion → Anki: синхронізувати", mw)
    act.setShortcut(QKeySequence("Ctrl+Shift+N"))
    act.triggered.connect(lambda: sync(manual=True))
    menu.addAction(act)
    full = QAction("Notion → Anki: повна пересинхронізація", mw)
    full.triggered.connect(lambda: sync(manual=True, full=True))
    menu.addAction(full)


gui_hooks.top_toolbar_did_init_links.append(_toolbar_link)
gui_hooks.profile_did_open.append(_setup_timer)
mw.addonManager.setConfigUpdatedAction(ADDON, lambda _c: _setup_timer())
_setup_menu()
