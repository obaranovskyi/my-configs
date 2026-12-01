**2nd Brain: Notion → Anki**

- `notion_token` — Internal Integration Secret з notion.so/my-integrations (зберігається лише в Anki, не в репозиторії).
- `database_id` — база «Нотатки» з 2nd Brain. Підключи до неї інтеграцію: ··· → Connections.
- `anki_block_marker` — текст у заголовку блоку з картками (за замовчуванням `Anki`, тобто «🃏 Anki»).
- `sync_every_minutes` — автосинхронізація; `0` = тільки кнопкою «⟳ Notion».
- `sync_on_startup` — синхронізувати через 5 с після відкриття профілю.
- `create_decks_for_all_pages` — створювати колоди навіть для сторінок без карток (повне дерево).
- `deck_per_page` — остання гілка дерева = сторінка.
- `remove_deleted_cards` — видаляти картки, яких уже немає в Notion.
- `sections` — Тема → секція з головної сторінки 2nd Brain.
