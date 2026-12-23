# Device-test checklist

Everything here shipped verified by tests and CI but **never rendered on a real
screen or touched by real hardware** — the two things automation in this repo
cannot do. Each item says what to try and what "broken" would look like.
Ordered so the highest-risk items are first; the whole pass is ~15 minutes.

## Phone (390px-class), via HA ingress

1. **Items grid with a long name** — find/create an item with a very long name
   (e.g. the full DeWalt kit name). Its card should clamp to two lines and stay
   the same size as its neighbours. *Broken: one stretched card, ragged grid.*
2. **Any table (Items table view, Checked out, Restock, Maintenance)** — the
   table should scroll sideways *inside its card*; the page itself must never
   pan horizontally. *Broken: the whole page shifts and the nav drifts off.*
3. **Bin → create item with photo** — 📷 Photo, shoot, name it, Create. The
   item should appear with its thumbnail. Then the create row again: does the
   staged-photo chip + Create button wrap acceptably at this width?
4. **Duplicates page** — create two "Test dupe" items, open ⧉ Duplicates,
   merge. Confirm the dialog text, then that the survivor holds both
   placements. (After the current fleet lands: check the Undo toast button.)
5. **Dashboard "Needs attention" strip** — with an overdue checkout it should
   read cleanly; with nothing due it should be entirely absent.
6. **Vault** — Items → 🔒 chip → wrong phrase (persistent error toast), right
   phrase (*broken: "That passphrase isn't right"*), a hidden item's photo shows,
   🔓 lock again. As a *second HA user*: still locked. A second device on the same
   HA user shares the unlock.

## Desktop

7. **QR tab + hardware scanner (if you have one)** — open any item's QR tab:
   the code field should already have focus; a trigger pull should type + Enter
   + link in one motion. *Broken: focus elsewhere, scan goes nowhere.*
8. **Label sheet print preview** — Tools → QR label sheet → select a few →
   Print, once per layout (3, 4 and 2 across), at 100% scale. In the preview:
   cells at the size the page states, the first label at the page's top-left
   corner, no clipped codes, sane page breaks, and no chat button or toast over
   the labels. Measure one printed label with a ruler. *Real label stock on a
   real printer is still unverified: only Chromium and Firefox PDFs were checked.*
9. **`/` opens search; search "battery"** — should find "batteries" items.

## HA side

10. **Restock block** — `/api/v1/ha/summary` shows `restock`; after the fleet
    lands, the to-do entity should mirror it.
11. **Notification digest** — trigger `POST /notifiers/dispatch` (or wait for
    your automation): links present only if `public_url` is set, and no
    vault-hidden item ever named.
12. **Digest blueprint** — import it by URL, create an automation, then **Run
    actions** with something low: buttons appear on the phone, **Bought** raises
    the quantity by the amount on the button and **Done** completes the
    maintenance. With 3 buttons on Android, check you can still tell them apart:
    nothing documents how much of a title the phone shows. Leave one on an Android
    phone for a day: it should be gone. *The test suite stops at the bus event;
    only a real phone proves the tap fires it, and how the phone draws it.*

Anything that fails: note which numbered item and what you saw — each maps to
one specific commit.
