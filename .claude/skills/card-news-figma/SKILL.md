---
name: card-news-figma
description: Send a STAR WARS post's card news to Figma as editable frames (card_01, card_02, ...) through the Figma MCP server, edit them on request, and bring the edited cards back to the dashboard. Use when the admin asks to edit, redesign or fix card news in Figma, or runs /card-news-figma <paper|tech> <id>.
---

# Card news in Figma

The dashboard renders each post's card news (1080x1350 slides) and also stores a static,
self-contained HTML copy of the laid-out cards. This skill turns that copy into Figma
frames the admin can edit, and sends the edited frames back so the site shows them.

## Before you start

- The Figma MCP server must be connected (`.mcp.json` in this repository adds the remote
  server `https://mcp.figma.com/mcp`; run `/mcp` and sign in to Figma the first time).
  Writing outside your drafts needs a Figma Full seat.
- The dashboard address and token. Talk to the dashboard only through
  `python scripts/starwars_cards.py` - it reads `STARWARS_URL` and `STARWARS_ADMIN_TOKEN`
  from the environment, `.claude/settings.local.json` or the repository's `.env` (all
  untracked), every time, so nothing needs exporting and no restart is needed.
  Start with `python scripts/starwars_cards.py check`. If it reports them missing, tell the
  admin to add two lines to `.env` (see docs/DEPLOY.md, step 5) and run `check` again in
  this same session. Never ask for the token in chat, never print it, never `cat .env`.
- Arguments: `paper <id>` or `tech <id>` (the number in the page address, e.g. `/paper/12`).

## 1. Get the cards

```bash
python scripts/starwars_cards.py info <kind> <id>
python scripts/starwars_cards.py html <kind> <id> /tmp/cards-<kind>-<id>.html
```

The first call returns the title, the number of cards and `edits.figma_url` if this post
already has a Figma file. If `figma_html` is null, the cards were made before the Figma copy
existed: ask the admin to press **카드 다시 만들기** on the post page, then retry.

## 2. Create the frames in Figma

- Reuse `edits.figma_url` when it exists (ask before overwriting frames there). Otherwise
  create a new Design file named `STAR WARS · <title>` (`create_new_file`).
- Convert the HTML with `html_to_figma`. The file is self-contained (fonts and pictures are
  inlined). Each `section.slide` is one card; there are at most 10, under the tool's
  20-element limit.
- Check the result with `get_metadata`: one top-level frame per card, 1080x1350, named
  `card_01`, `card_02`, ... in order. Rename or resize with `use_figma` if they differ - the
  dashboard finds the cards by these names.
- Compare one or two frames with the dashboard's PNGs (`get_screenshot` against
  `<dashboard>/files/card/<id>/<n>` for papers or `/files/tech/<id>/card/<n>` for tech; the
  dashboard address is printed by `check`) and
  fix obvious conversion problems (missing font, shifted text) with `use_figma`.
- Give the admin the Figma file link.

## 3. Edit (only what the admin asks)

Use `use_figma` for requested changes: wording, emphasis, colours, swapping a picture
(`upload_assets`), adding or removing an element. Keep every frame 1080x1350 and keep the
frame names. Do not change facts or numbers in the copy unless the admin asks; if they ask
for a new number, check it against the post page first.

## 4. Bring the edited cards back

Preferred: tell the admin to paste the Figma file link into **카드 직접 편집 → Figma에서
가져오기** on the post page (the server exports the `card_NN` frames with its `FIGMA_TOKEN`).

Without `FIGMA_TOKEN` on the server: export each edited frame as a 1080x1350 PNG (from Figma,
or with a local `FIGMA_TOKEN` through `GET https://api.figma.com/v1/images/<file_key>?ids=<node ids>&format=png&scale=1`)
and send it:

```bash
python scripts/starwars_cards.py put <kind> <id> 3 card_03.png --figma-url "<Figma link>"
```

Send only the cards that changed. The dashboard keeps the originals; **원래 카드로 되돌리기**
restores them, and **카드 다시 만들기** replaces hand edits with freshly rendered cards.

## Report

Say which cards were created or changed, the Figma link, and whether they are back on the
dashboard yet.
