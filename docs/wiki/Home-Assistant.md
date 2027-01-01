# Home Assistant

HomeHoard has two parts for Home Assistant. Install both for the best result:

- the **add-on** is the HomeHoard app itself;
- the **integration** brings your inventory into Home Assistant.

To install them, see [Installation](Installation.md#home-assistant-add-on). To talk to your inventory, see
[Voice and Assist](Voice-and-Assist.md).

## What the integration adds

The integration (`custom_components/homehoard`) polls `/api/v1/ha/summary` and makes
one **HomeHoard** device with:

- **Sensors** — total items, total value, insured value, locations, bins, labels,
  checked out, warranties expiring (30d), maintenance overdue and restock needed.
  Attributes hold the lists: the items out, the 90-day warranty list, the
  maintenance entries and the low items.
- **Binary sensor** — `Online` (the connection to HomeHoard).
- **Calendar** — *Warranties & maintenance*: each warranty expiry and scheduled
  maintenance date, for use in your automations.
- **To-do list** — *Restock list*: the items that are running low.
- **Icon** — the integration includes its own icon (Home Assistant 2026.3 or newer).

To change how often Home Assistant gets new data, open the integration and select **Configure**.

## Daily digest with one-tap buttons

A blueprint sends your phone one notification a day. It sends nothing if no item is
running low, no checkout is overdue and no maintenance is overdue. **Bought** adds
the amount on the button, **Returned** checks the item in, and **Done** completes the
maintenance and schedules the next occurrence. You need this integration and the
Companion app.

[![Import the HomeHoard daily digest blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fraw.githubusercontent.com%2FAmantux%2Fhomehoard%2Fmain%2Fblueprints%2Fautomation%2Fhomehoard%2Fhomehoard_daily_digest.yaml)

1. Select the button above. Or go to **Settings → Automations & scenes → Blueprints →
   Import blueprint** and paste
   `https://raw.githubusercontent.com/Amantux/homehoard/main/blueprints/automation/homehoard/homehoard_daily_digest.yaml`.
2. Create an automation from the blueprint.
3. Select a time and the notify action of your phone.

[The add-on documentation](../../homehoard/DOCS.md#actionable-notifications) tells you what each button does and how to build
your own notifications.

## Dashboard card

The integration installs and registers a Lovelace card. Add **HomeHoard Card** from
the card picker. The card shows inventory totals, checked-out items, recently added
items and locations. Its buttons find an item, show what is inside a bin, check items
out or in, scan a code, and open the app.

```yaml
type: custom:homehoard-card
# all optional:
title: HomeHoard
app_path: /hassio/ingress/b3264f33_homehoard   # Open / Scan button target
prefix: sensor.homehoard_                        # entity-id prefix
```

The card reads the `recent`, `locations` and `items` attributes of the `total_items`,
`locations` and `checked_out` sensors. To use built-in cards instead, see
[overview_dashboard_core.yaml](../ha/overview_dashboard_core.yaml). It needs the helpers in
[overview_package.yaml](../ha/overview_package.yaml).

## Use HomeHoard in automations

`homehoard.locate` and
`homehoard.contents` take a `query`. `homehoard.check_out` and `homehoard.check_in`
take the item `name`. Each one returns `speech`, a sentence that you can send:

```yaml
# Reply to a Telegram message like "where is my passport"
- alias: HomeHoard locate over Telegram
  trigger:
    - platform: event
      event_type: telegram_text
  action:
    - service: homehoard.locate
      data:
        query: "{{ trigger.event.data.text }}"
      response_variable: found
    - service: telegram_bot.send_message
      data:
        message: "{{ found.speech }}"
```

`homehoard.locate` returns `{ speech, results[] }`. Each result has `type`
(item/bin/location), `name` and `where`. Bins and locations also have `count`.

This automation warns you about warranties that end soon:

```yaml
automation:
  - alias: HomeHoard warranty warning
    trigger:
      - platform: numeric_state
        entity_id: sensor.homehoard_warranties_expiring_30d
        above: 0
    action:
      - service: notify.notify
        data:
          title: HomeHoard
          message: >-
            {{ states('sensor.homehoard_warranties_expiring_30d') }} warranty(s)
            expiring within 30 days.
```

## Related

- [Troubleshooting: Home Assistant](Troubleshooting.md#home-assistant)
- [All add-on options](../../homehoard/DOCS.md#options)
