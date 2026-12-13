"""Game profiles: decide which rule set a report may be audited against.

The workbook builders carry TBC Classic assumptions (zone rules, drums, TBC
consumables, Black Temple mechanics). Those are only valid when the report
actually comes from TBC. Everywhere else the audit must degrade to log-derived
facts instead of borrowing TBC verdicts.

Observed game versions (Warcraft Logs `masterData.gameVersion`):
    3  TBC Classic   (e.g. Black Temple report 7apGdFvkT6j1WPyX)
    7  WoW Forever   (e.g. Hyjal Summit report nbWtLVMfZ9FNyxDm)
"""

TBC = "tbc"
FOREVER = "forever"
OTHER = "other"

# Subdomains that serve reports we have no TBC rule set for.
FOREVER_HOSTS = ("forever.warcraftlogs.com",)

# gameVersion values that mean TBC Classic. Reports without the field predate it
# and are TBC caches, so they keep the legacy behaviour.
TBC_GAME_VERSIONS = {3}


def resolve_profile(host, game_version):
    """Pick the audit profile for a report from its host and game version."""
    if game_version == 7:
        return FOREVER
    if game_version is None:
        if host in FOREVER_HOSTS:
            return FOREVER
        return TBC if host in {"classic.warcraftlogs.com", "fresh.warcraftlogs.com",
                               "tbc.warcraftlogs.com"} else OTHER
    return TBC if game_version in TBC_GAME_VERSIONS else OTHER


def is_forever(profile):
    return profile == FOREVER


def is_tbc(profile):
    return profile == TBC


# RPB rows that only describe TBC. They are omitted for non-TBC reports so the
# sheet never implies "nobody used drums" in a game that has no drums.
# Rows are matched on the exact layout label; section headers are never listed.
FOREVER_HIDDEN_ROWS = {
    "General": frozenset({
        "Drums of Battle",                     # TBC Leatherworking drums
        "Drums of Panic", "Drums of Restoration", "Drums of Speed", "Drums of War",
        "Flame Cap",                           # TBC herbalism consumable
        "Destruction Potion", "Haste Potion",  # TBC alchemy
        "Ironshield Potion",
        "Super Mana Potion equivalents",       # TBC potion tier
        "Charged Crystal Focus", "Mana Emerald",
        "Heavy Netherweave Bandage",           # TBC first aid tier
        "Fire Ward NOT MAX RANK (rank 1-5)",   # TBC rank audit
        "Greater Shadow Protection Potion", "Shadow Ward (rank 4)",
        "Greater Rune of Warding",
        "Arcane Bomb", "Fel Iron Bomb", "Adamantite Grenade", "Super Sapper Charge",
    }),
    "role": frozenset({
        # TBC trinkets and racials
        "Direbrew Hops", "Essence of the Martyr", "Pendant of the Violet Eye",
        "Dark Iron Smoking Pipe", "Band of the Eternal Restorer (ring)",
        "Gift of the Naaru",
        # mechanics named after TBC bosses/instances
        "Whirlwind (Bonechewer B. F./Whirling B./...)",
        "Cleave (Illidari C./Ashtongue B./Coilskar W./...)",
        "Death & Decay (Rage Winterchill)",
        "Rain of Fire (Azgalor/Ashtongue Elementalist)",
        "Rain of Chaos (Illidari Fearbringer/Illidari Defiler)",
        "Flamestrike (High Nethermancer Zerevor)",
        "Consecration (Gathios the Shatterer)",
        "Blizzard (High Nethermancer Zerevor)",
        "Volcanic Eruption (Supremus Volcano)",
        "Unquenchable Flames (Environment)",
        "L4 Arcane Charge (Arcane Charge)",
    }),
}


def drops_row(profile, group, label):
    """True when a layout row must be omitted for this profile."""
    if is_tbc(profile):
        return False
    return label in FOREVER_HIDDEN_ROWS.get(group, frozenset())
