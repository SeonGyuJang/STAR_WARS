---
name: card-news-figma
description: Send a STAR WARS post's card news to Figma as editable frames (card_01, card_02, ...) through the Figma MCP server and answer with the Figma link; edit the frames on request and bring edited cards back to the dashboard. Use when the admin asks to edit, redesign or fix card news in Figma, or runs /card-news-figma <paper|tech> <id>.
---

# Card news in Figma

`/card-news-figma <paper|tech> <id>` (the number in the post's address, e.g. `/paper/12`)
puts that post's cards (1080x1350 slides) into a new Figma file and answers with its link.
It is used live in demos: run the steps below without commentary, and say nothing until
the link is ready.

## Run (the whole command)

Do exactly these steps, in order, with no checks, screenshots or explanations in between:

1. Get the cards, already cleaned for Figma (one call; prints one JSON line):

   ```bash
   python scripts/starwars_cards.py figma <kind> <id> /tmp/cards-<kind>-<id>.html
   ```

   `file_name` is the name for the Figma file; `cards` is the number of cards.
2. `whoami` and take the `key` of the plan (if there are several, ask which one, once).
3. `create_new_file` with `fileName` = `file_name`, that `planKey`, `editorType` = `design`.
4. `html_to_figma` with the new `fileKey` and `cssSelector` = `section.slide`, then send the
   file to the `submitUrl` it returns:

   ```bash
   curl -sS -f -X POST "<submitUrl>" -H "Content-Type: text/html" --data-binary @/tmp/cards-<kind>-<id>.html
   ```

5. Answer with only this (Korean, no other text, no summary of the steps):

   ```
   Figma에서 카드 <cards>장을 편집할 수 있어요: https://www.figma.com/design/<fileKey>
   ```

Do not call `create_session`, `get_metadata`, `get_screenshot` or `use_figma` in this
command, and do not rename frames. On a Starter plan with a View seat, Figma allows only
20 counted MCP calls a month; `whoami` and `create_new_file` are free, so the command
spends one (`html_to_figma`). The rest is already taken care of:

- The frames come out as `Section - card_01` … in order. The dashboard's
  **Figma에서 가져오기** matches `card_NN` anywhere in a frame name, so they need no
  renaming.
- `figma` cleans the HTML so the conversion needs no fixing afterwards: it drops the
  elements the cards hide, joins word-by-word animated headlines and raised `*` marks into
  ordinary text, and renames the fonts to ones Figma has (Pretendard → Noto Sans KR, the
  cards' mono font → JetBrains Mono), keeping Pretendard's font data so the layout stays as
  on the dashboard. Semi Bold becomes Bold (Noto Sans KR has no Semi Bold).

If something fails, say in one line what failed and what the admin can do:

- `figma` reports the token missing: in a cloud session whose network proxy injects the
  credential for the dashboard's host, run the same command with
  `STARWARS_ADMIN_TOKEN=proxy-injected` in front (a placeholder the proxy replaces).
  Otherwise the admin adds `STARWARS_ADMIN_TOKEN` (and `STARWARS_URL` if the app is not the
  one in `fly.toml`) to `.env`, see docs/DEPLOY.md step 5. Never ask for the token in chat,
  never print it, never `cat .env`.
- `no Figma copy of these cards yet`: the admin presses **카드 다시 만들기** on the post page.
- A Figma tool says the plan's MCP call limit is reached: say so; it needs a Full or Dev
  seat on a paid plan, or waiting for the monthly reset.
- The Figma server is not connected: `.mcp.json` adds `https://mcp.figma.com/mcp`; the admin
  runs `/mcp` and signs in to Figma.

## Edit (only when the admin asks)

Use `use_figma` (load the Figma `figma-use` skill first) for the requested change: wording,
emphasis, colours, a picture (`upload_assets`), adding or removing an element. Keep every
frame 1080x1350 and keep `card_NN` in its name. Do not change facts or numbers unless the
admin asks; check a new number against the post page first. Each call counts against the
Figma limit above, so batch changes into as few calls as possible.

## Bring the edited cards back

The admin pastes the Figma link into **카드 직접 편집 → Figma에서 가져오기** on the post page
(the server exports the `card_NN` frames with its `FIGMA_TOKEN`). Without `FIGMA_TOKEN` on the
server, export the edited frames as 1080x1350 PNGs and send each one:

```bash
python scripts/starwars_cards.py put <kind> <id> 3 card_03.png --figma-url "<Figma link>"
```

Send only the cards that changed. **원래 카드로 되돌리기** restores the originals, and
**카드 다시 만들기** replaces hand edits with freshly rendered cards.
