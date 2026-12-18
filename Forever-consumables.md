# WoW Forever consumables and enchants

Forever is **not** TBC. Do not reuse battle/guardian elixir slots, drums or TBC enchant ids.

## Category model (verified against Wowhead Forever, patch 1.60.1)

| Category | Limit | Notes |
|---|---|---|
| Flask | 1 total | Stacks with everything, persists through death |
| Elixirs and Juju | 1 per stat | Different stats stack; same stat keeps the highest |
| Well Fed food | 1 total | Each food also grants the 5% `Well Fed XP Boost` (1243969), which is a rider, not a category |
| Dragonbreath Chili | separate | Stacks with Well Fed |
| Alcohol | 1 total | Rumsey Rum / Gordok Green Grog / Kreeg's Stout |
| Blasted Lands | 1 total | Ungraded; does not replace the Elixir category |
| Potions | Reusable subject to item cooldown | Verify the use spell's actual cooldown per potion; do not import a TBC-wide 2-minute rule |

Consequence: "Elixir or Flask" and "Battle/Guardian Elixir" columns are meaningless here. Score a
player on Flask + any Elixir + Well Fed; report Juju, Alcohol, Chili, Blasted Lands buffs and item uses without scoring them.

## Catalog provenance

[`exporter/data/forever_catalog.json`](exporter/data/forever_catalog.json) holds category -> {spell id: name}. It was built from real
Forever raid logs and cross-checked against the Wowhead Forever consumables guide:

- World-first guild log: `forever.warcraftlogs.com/reports/GxCpwQB94D8jnatZ` (Vexillum, Hyjal Summit)
- A local guild log, plus the Wowhead guide `consumables-elixirs-stacking-overview-guide`

To extend it, mine more logs rather than guessing ids (see below), then add the id under its category.
`exporter/forever_data.py` loads the JSON and exposes `PREP`, `POTION`, `HEALTHSTONE`, `RUNE`, `RECOVERY`, `ANTI_VENOM`, `CORE_COLUMNS`, and `enchant_slots()`. Healthstones, runes, other recovery items and anti-venoms are **not** potion casts; the first version of the catalog erroneously placed Major Healthstone (11732) among potions. Boss-pull preparation is duration-weighted; a missing pull aura and no observed buff events produce a blank rather than an observed zero. The RPB General sheet mirrors the CLA preparation numbers. This is a verified-use catalog, not an inventory of every obtainable item.

## Mining a Forever log for consumable ids

The v1 key is rejected on `forever.warcraftlogs.com` (HTTP 401). Fetch through `fresh.warcraftlogs.com`
and ask only for combatantinfo, which carries aura ids *and* names:

```
GET https://fresh.warcraftlogs.com/v1/report/events/<CODE>
    ?api_key=...&start=0&end=<end_ms>&limit=10000&filter=type = "combatantinfo"
```

`end_ms` must span the report or the endpoint returns zero events. Aggregate `auras[].ability` per
player to get pre-pull consumables. For **on-use** items, additionally page casts and resource events in per-fight windows; check `type == cast` rather than counting `begincast`, and deduplicate by source/spell/timestamp when a resource event echoes a cast. Compare at least the requested raid and one independent public raid before treating a zero as absence. Beware: most unnamed auras in the 1223xxx/1240xxx/400xxx/415xxx ranges are **class talents**, not consumables. Confirm doubtful ids against the Forever item-use tooltip, not a crafting spell with a similar name.

Example identity trap: the [Major Mana Potion item](https://forever.warcraftdb.com/data/item/13444) uses [spell 17531 `Restore Mana`](https://forever.warcraftdb.com/data/spell/17531), while 17580 creates the item. The *use spell is shared* with another potion item, so a 17531 event alone supports `Restore Mana potion use`, not proof of which item was consumed. The item-use spell page lists a **1-minute** cooldown; do not repeat a blanket 2-minute potion cooldown from another branch. Likewise, `Major Healing Potion` 1244436 is a creation spell, not evidence of consuming one. Add an ID to the use catalog only after its event shape and item-use relationship are checked in actual Forever logs.

## Verified use events and coloring

Live WCL v1 event checks on three Hyjal Summit reports (gameVersion 7):

| Public report | 17531 casts / gains | 17530 casts | 11903 casts | 17534 casts | 17540 casts | Oil application casts |
|---|---:|---:|---:|---:|---:|---:|
| [nbWtLVMfZ9FNyxDm](https://forever.warcraftlogs.com/reports/nbWtLVMfZ9FNyxDm) | 106 / 106 | 17 | 21 | 12 | 11 | 0 |
| [GxCpwQB94D8jnatZ](https://forever.warcraftlogs.com/reports/GxCpwQB94D8jnatZ) | 541 / 541 | 0 | 0 | 4 | 43 | 3 |
| [Jj43FCn9rhZcDpyd](https://forever.warcraftlogs.com/reports/Jj43FCn9rhZcDpyd) | 268 / 268 | 15 | 0 | 48 | 6 | 4 |

`17534` is the major healing effect, not the First Aid craft. `17540` Greater Stoneshield is a **potion** (not core Elixir uptime). Item names for shared effect IDs are alternatives, not unique identifications. Oil application casts `25120` / `25121` / `3594` are detected, but do not interpret missing casts as an unprepared weapon; CLA displays positive `temporaryEnchant` snapshot evidence separately. Do not infer Sage’s Tea or other uncatalogued IDs from a name alone.

`forever_uses.py` feeds both workbooks: completed casts, exact timestamp deduplication per player/effect, and allowlisted immediate self-effects as fallback (±1 second match). Boss-pull counts are distinct from whole-report RPB counts. CLA per-pull count averages use equal weight per participated pull, while aura prep stays duration-weighted. Use pale blue for recovery/utility potions, purple for offensive potions, green for separate rune/healthstone uses, teal for weapon effects; these are identity colors. Apply compliance thresholds only to measured core uptime.

[Mighty Rage Potion (item 13442)](https://bindonforever.com/item/13442) uses [Mighty Rage (17528)](https://forever.warcraftdb.com/data/spell/17528) in Forever, as it does in [TBC](https://tbc.warcraftdb.com/data/item/13442). [17529](https://forever.warcraftdb.com/data/spell/17529) creates Vitreous Focuser; [17552](https://forever.warcraftdb.com/data/spell/17552) crafts the potion. Neither is a potion use.

In WCL v1 (`fresh` host, gameVersion 7), `nbWtLVMfZ9FNyxDm` and `GxCpwQB94D8jnatZ` recorded 31 and 35 Mighty Rage casts, respectively, each paired with an initial self-buff and a rage gain. In [Vexillum's Time-Lost Battalion pull](https://forever.warcraftlogs.com/reports/GxCpwQB94D8jnatZ#fight=10&type=casts&ability=17528), actor 13's buff and rage gain appear at +218.348 s, and its cast at +218.349 s. Count these as one potion, using the instant self-buff as fallback when the cast is missing. Rage gains and buff removals do not add uses.

### Follow-up audit: survivability, throughput, and recovery

Audited the unfiltered events from 12 boss pulls in the three Hyjal reports above. Also fetched **completed casts** of candidate spell IDs over all three reports, including trash and pre-pull time. These counts are observed casts from those logs, not rates, recommendations, or population estimates.

| Item (Forever item tooltip) | Logged use spell | Casts across the three reports |
|---|---:|---:|
| [Thistle Tea](https://bindonforever.com/item/7676) | 9512 | 107 |
| [Mana Ruby](https://bindonforever.com/item/8008) | 10058 | 86 |
| [Whipper Root Tuber](https://bindonforever.com/item/11951) | 15700 | 83 |
| [Major Discolored Healing Potion](https://bindonforever.com/item/241650) | 1231578 | 48 |
| [Mana Citrine](https://bindonforever.com/item/8007) | 10057 | 38 |
| [Greater Shadow Protection Potion](https://bindonforever.com/item/13459) | 17548 | 31 |
| [Limited Invulnerability Potion](https://bindonforever.com/item/3387) | 3169 | 30 |
| [Potion of Elemental Purging](https://bindonforever.com/item/250954) | 1252558 | 24 |
| [Major Rejuvenation Potion](https://bindonforever.com/item/18253) | 22729 | 19 |
| [Greater Fire Protection Potion](https://bindonforever.com/item/13457) | 17543 | 9 |
| [Greater Nature Protection Potion](https://bindonforever.com/item/13458) | 17546 | 7 |
| [Greater Frost Protection Potion](https://bindonforever.com/item/13456) | 17544 | 6 |
| [Greater Arcane Protection Potion](https://bindonforever.com/item/13461) | 17549 | 5 |
| [Powerful Anti-Venom](https://bindonforever.com/spell/23786) | 23786 | 5 |
| [Potent Anti-Venom](https://bindonforever.com/spell/1259326) | 1259326 | 4 |
| [Night Dragon's Breath](https://bindonforever.com/item/11952) | 15701 | 2 |
| [Swiftness Potion (shared use spell)](https://bindonforever.com/spell/2379) | 2379 | 2 |

For [Time-Lost Battalion](https://forever.warcraftlogs.com/reports/GxCpwQB94D8jnatZ#fight=10), one Major Rejuvenation use logs a cast, a heal and a mana gain at +53.674 s; it counts once. One Major Discolored use logs its cast and instant heal at +145.236 s; its later damage does not count as a use. Elemental Purging is an **offensive** potion against Elementals, not a dispel: the use at +11.263 s on [Old Gloomlurker](https://forever.warcraftlogs.com/reports/GxCpwQB94D8jnatZ#fight=19) logs a cast and a self-buff. On [Priestess of the Eclipse](https://forever.warcraftlogs.com/reports/Jj43FCn9rhZcDpyd#fight=24), later absorbs demonstrate shield activity but do not establish how many potions were used. Only completed casts or initial self-applications count. The RPB **Damage absorbed** block remains separate.

Tea, gems, and the two plant items are **Other recovery** in RPB and CLA. Thistle Tea's instant gain is energy (`resourceChangeType=3`); gems and Night Dragon's Breath replenish mana (`0`). Neither these items nor hybrid Major Rejuvenation are included in the dedicated mana-potion tier subtotal. The similarly named `Replenish Mana` (`18385`) comes from reusable [Robe of the Archmage](https://bindonforever.com/spell/18385), not a gem. Track **Anti-venom** by completed item casts only, not by dispel messages: on [The Wild King](https://forever.warcraftlogs.com/reports/GxCpwQB94D8jnatZ#fight=72), two Potent casts and one Powerful cast are visible. Crafting/conjuring spells, periodic ticks, incoming damage, buff removals and pull snapshots never count as uses.

Snapshot review found all five [Blasted Lands buff types](https://www.wowhead.com/forever/guide/consumables-elixirs-stacking-overview-guide#blasted-lands-buffs-and-scrolls-in-wow-forever), now shown separately. **Rage of Ages** (`10667`, R.O.I.D.S.) no longer fills the Elixir grade. [Elixir of Lesser Fortitude](https://bindonforever.com/spell/3593) does: its buff is named `Health II`. Other candidate item tooltips do not prove use; the logs above did not confirm casts for **Free Action**, **Living Action**, **Major Mender's**, or the **Natural flasks**, so no use or coverage rule was added for them from this audit.

[Sage's Tea already grants the tracked Well Fed aura `1249927`](https://forever.warcraftdb.com/data/spell/1249925); its drink spell is not a second food buff. [Superior Healing Potion](https://bindonforever.com/item/3928) and [Combat Healing Potion](https://bindonforever.com/item/18839) share `4042`, so the existing generic Healing Potion label is intentional. Alternate Healthstone ranks and improved variants were not observed in a targeted cast check of these reports; the base Major Healthstone was already tracked.

## Mana-potion tier evidence

The **Mana potions** tab recognizes these instant effects. The numbers below are the base tooltip ranges, not a classifier. Waste and effects such as alchemy bonuses can make logged restores differ from the tooltip; even a restore in range does not prove a tier or item.

| Branch | Use effect | Tier | Base mana |
|---|---|---|---:|
| Forever / TBC | [11903](https://forever.warcraftdb.com/data/spell/11903) | Greater | 700–900 |
| Forever / TBC | [17530](https://forever.warcraftdb.com/data/spell/17530) | Superior (includes Combat) | 900–1,500 |
| Forever / TBC | [17531](https://forever.warcraftdb.com/data/spell/17531) | Major (shared; [TBC variants](https://tbc.warcraftdb.com/data/spell/17531)) | 1,350–2,250 |
| TBC | [28499](https://tbc.warcraftdb.com/data/spell/28499) | Super (shared with injector and other items) | 1,800–3,000 |

Unlisted effects and periodic restores are not inferred to be potion uses. In Forever report `nbWtLVMfZ9FNyxDm`, fight 7, actor 14's Major-tier use appears once at +63.446 s: 1,823 logged change, 0 waste, and an observed pool of 2,739/5,665. The 1,277/5,665 sample from an earlier cast is not the immediate pre-potion pool. In TBC report `RLtWn1aHKkTw4Jyp`, fight 71, a `28499` cast and gain appear at +14.901 s with 2,693 logged change and 432 waste. The full-report v1 importer retains the same cast snapshots and summary gain fields without requesting the unusable v1 `events/resources` endpoint.

## Enchants

Flag *missing* enchants on supported slots; a recorded effect is not automatically best for the player's spec. TBC enchant IDs and “correct enchant” verdicts do not carry over, nor do TBC gem, engineering-gear, legacy-item or Mother-resistance verdicts.

**Correction:** Neck enchants really exist in Forever. The report has 552/560 enchanted neck snapshots; [Healing Power](https://forever.warcraftdb.com/data/enchantment/8219) and [Agility +5](https://forever.warcraftdb.com/data/enchantment/904) explicitly list necklace spells. Audited slots: head 0, **neck 1**, chest 4, legs 6, feet 7, bracers 8, hands 9, cloak 14, weapon 15, and **occupied off-hand 16** (shield, held off-hand, and weapon can all be enchanted; 248/277 observed off-hands have one). Shoulders, waist, rings, trinkets, and ranged are not universal requirements; ranged includes wands/idols that cannot take scopes.

`exporter/data/forever_enchants.json` maps all 63 permanent enchant IDs observed in report `nbWtLVMfZ9FNyxDm` to [Forever Warcraft DB](https://forever.warcraftdb.com/list/enchantments) effect labels. CLA `enchant effects` shows slot, item, enchant ID, effect, and per-ID source URL at the selected gear fight; it does **not** claim which effect is best. ID 904 applies to neck, boots and bracers, so ID alone cannot identify the recipe. ID 2543's DB label is `Attack Speed +1%`, while the [Forever Arcanum tooltip](https://www.wowhead.com/forever/spell=22840/arcanum-of-rapidity) says `1% haste` — do not silently equate stats.

## Raid context

Hyjal Summit is a 20-player, 13-boss raid (patch 1.60.1, opened 9 Dec 2026). Boss encounter ids seen
in logs: 3339 Time-Lost Battalion, 3344 Ancient of Decay, 3345 Gharalis the Abyssal,
3346 Kathris the Haunted, 251084 Onyxia. TBC Hyjal encounter ids (618-622) and zone 534 do not apply;
Forever logs report zone id 3002 with fight `gameZone` 2981.
