# Device-test checklist

CI tests these functions, but **not on a real screen or with real hardware**. Each item tells you
what to do and what a failure looks like. The highest-risk items are first. The full list takes
about 15 minutes.

## Phone (about 390px wide), through Home Assistant Ingress

1. **Items grid with a long name** — find or make an item with a very long name. Its card
   shows two lines and has the same size as the other cards. *Failure: one card is larger.*
2. **Any table (Items table view, Checked out, Restock, Maintenance)** — the
   table scrolls sideways *inside its card*. The page does not move sideways.
   *Failure: the full page moves.*
3. **Bin → create item with photo** — select 📷 Photo, take a photo, enter a name,
   select Create. The item shows with its thumbnail. Start a second item in the
   bin and take a photo. Before you select Create, check that the photo chip and the
   Create button fit the width.
4. **Duplicates page** — make two "Test dupe" items, open ⧉ Duplicates and merge
   them. Check the dialog text. Check that the item that stays has both placements.
   Check the Undo button in the message.
5. **Dashboard "Needs attention" strip** — it shows an overdue checkout clearly. If nothing
   is due, it does not show.
6. **Vault** — Items → 🔒 Unlock vault → enter a wrong phrase (the error message stays), then the
   right phrase (*failure: the error shows again*). A hidden item's photo shows. Select Lock now
   in the banner to lock. For a *second Home Assistant user*, the vault stays locked. A second device of the
   same user shares the unlock.

## Desktop

7. **QR tab + hardware scanner (if you have one)** — open any item's QR tab:
   the code field has focus. One scan enters the code and links it. *Failure: nothing
   happens after the scan.*
8. **Sticker sheet print preview** — Tools → QR stickers → select a few →
   Print. Do this for each layout (3, 4 and 2 across) at 100% scale. In the preview, check:
   - the labels have the size that the page states;
   - the first label is at the top-left corner of the page;
   - no code is cut off, also at page breaks;
   - no chat button or message covers the labels.

   Measure one printed label with a ruler. *Nobody has tested real label paper yet, only PDFs
   from Chromium and Firefox.*
9. **`/` opens search; search "battery"** — it finds "batteries" items.

## Home Assistant

10. **Restock block** — `/api/v1/ha/summary` shows `restock`. The to-do list shows the same
    items.
11. **Notification digest** — call `POST /notifiers/dispatch` or wait for your automation. The
    message has links only if `public_url` is set. It never names a hidden item.
12. **Digest blueprint** — import it by URL and create an automation. With an item low, select
    **Run actions**. The phone shows the buttons. **Bought** adds the amount on the button,
    **Returned** checks the item in, and **Done** completes the maintenance. With 3 buttons on
    Android, check that you can read each title. After a day, the notification is gone from an
    Android phone. *The tests cannot check a real tap, only the event after it.*

If an item fails, write down its number and what you saw.
