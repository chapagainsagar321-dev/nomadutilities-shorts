"""Nomad Utilities: hook lines, thumbnail text, topic hashtags and b-roll
searches per page type. Used by make_short.py and make_long.py.

Each rule: path (regex on the URL path), title (regex with named groups on
the cleaned title), hook (spoken + shown on the first frame of Shorts),
thumb / sub (long-video thumbnail), tags (groups turned into hashtags).
{n} is the number of points in the Short.
"""

RULES = [
    {"path": r"^/compare/", "title": r"^(?P<a>.+?) vs\.? (?P<b>.+?)$",
     "hook": "{a} or {b}? Here's what actually differs.",
     "thumb": "{a} vs {b}", "sub": "What actually differs", "tags": ["a", "b"]},
    {"path": r"^/portable-power/products/", "title": r"^(?P<p>.+?) specifications",
     "hook": "{p}: {n} things to check before you buy.",
     "thumb": "{p}", "sub": "Specs and real limits", "tags": ["p"]},
    {"path": r"^/portable-power/for-", "title": r"^Portable power for (?P<x>.+)$",
     "hook": "Powering {x_l} off-grid? {n} things to know first.",
     "thumb": "Power for {x}", "sub": "What size you need", "tags": ["x"]},
    {"path": r"^/portable-power/brands/", "title": r"^(?P<p>.+?) portable power",
     "hook": "Looking at {p} power stations? Check this first.",
     "thumb": "{p} power stations", "sub": "Which one fits", "tags": ["p"]},
    {"path": r"^/tools/international-power/", "title": r"^(?P<c>.+?) plugs",
     "hook": "Travelling to {c}? Check your plug and voltage first.",
     "thumb": "{c} plugs", "sub": "Voltage and adapters", "tags": ["c"]},
    {"path": r"^/tools/device-compatibility/", "title": r"^(?P<d>.+?) eSIM",
     "hook": "Will your {d} work abroad? Check this first.",
     "thumb": "{d} abroad", "sub": "eSIM, SIM and charging", "tags": ["d"]},
    {"path": r"^/remote-business/virtual-mailboxes/locations/", "title": r"^Virtual mailboxes in (?P<c>.+)$",
     "hook": "Need a {c} mailing address? Read this first.",
     "thumb": "{c} mailbox", "sub": "Costs and rules", "tags": ["c"]},
    {"path": r"^/remote-business/virtual-mailboxes/for-", "title": r"^Virtual mailboxes for (?P<x>.+)$",
     "hook": "Virtual mailbox for {x_l}? {n} things to check.",
     "thumb": "Mailboxes for {x_l}", "sub": "What to check", "tags": []},
    {"path": r"^/guides/", "title": r"^(?P<q>.+\?)$",
     "hook": "{q}", "thumb": "{q}", "sub": "Explained simply", "tags": []},
    {"path": r"^/guides/", "title": r"^(?P<a>.+?) vers(us|\.) (?P<b>.+)$",
     "hook": "{a} or {b_l}? Here's the difference.",
     "thumb": "{a} vs {b_l}", "sub": "The real difference", "tags": []},
    {"path": r"^/tools/", "title": r"^(?P<t>.+)$",
     "hook": "{t}: {n} things to know before you travel.",
     "thumb": "{t}", "sub": "Quick check", "tags": []},
]
DEFAULT = {"hook": "{t}: {n} things to know.", "thumb": "{t}", "sub": "Quick guide"}

# Pixabay searches: first matching keyword set wins; DEFAULT_QUERIES always follow.
BROLL_QUERIES = [
    (("power station", "portable power", "explorer", "delta", "river", "solix", "yeti", "bluetti",
      "campervan", "cpap", "runtime", "growatt"), ["camping power", "solar panel camping", "campervan"]),
    (("starlink",), ["satellite dish", "remote work camping"]),
    (("esim", "sim", "ipad", "device"), ["smartphone travel", "phone airport"]),
    (("plug", "voltage", "adapter", "usb-c", "charger"), ["power socket", "charging phone", "travel adapter"]),
    (("mailbox", "mail", "registered agent", "postal"), ["mailbox", "post office", "envelope letter"]),
    (("insurance",), ["airport travel", "travel suitcase"]),
    (("vpn", "business services"), ["laptop security", "laptop working cafe"]),
]
DEFAULT_QUERIES = ["digital nomad laptop", "remote work travel"]
