**2nd Brain: Notion → Anki**

- `notion_token` — Internal Integration Secret з notion.so/my-integrations (зберігається лише в Anki, не в репозиторії).
- `database_id` — база «Нотатки» з 2nd Brain. Підключи до неї інтеграцію: ··· → Connections.
- `anki_block_marker` — текст у заголовку блоку з картками (за замовчуванням `Anki`, тобто «🃏 Anki»).
- `create_decks_for_all_pages` — створювати колоди навіть для сторінок без карток (повне дерево).
- `deck_per_page` — остання гілка дерева = сторінка.
- `remove_deleted_cards` — видаляти картки, яких уже немає в Notion.
- `sections` — Тема → секція з головної сторінки 2nd Brain.
- `roadmap_property` / `number_property` — поля «Roadmap» і «Номер». Сторінки роадмапу йдуть у колоду роадмапу: `Roadmap::01 🧱 Розділ::01.05 Сторінка` (назви розділів — із заголовків ## на сторінці роадмапу), а не в колоду підтеми.
- `roadmap_number_in_deck` — номер перед назвою колоди сторінки, з нулями (01.05), щоб Anki показував у порядку роадмапу.
- `remove_empty_stale_decks` — прибирати колоди під коренем, на які вже не вказує жодна сторінка, і лише якщо в них немає жодної картки.
