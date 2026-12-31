"""Shared routing for the studio and digital-independence editorial focus."""
# Retain original archive section keys; do not migrate historical data.
FOCUS_SECTIONS = frozenset({
    "music", "audio", "tech", "proaudio", "reaper", "rights", "privacy",
    "security", "opensource", "infrastructure", "development", "computing",
})
PROMOTED_SECTIONS = FOCUS_SECTIONS - {"music", "audio", "tech"}
FAST_SECTIONS = frozenset({"tech", "music", "security", "computing"})

def is_core(feed):
    """Fast-moving specialist feeds hourly; other sources every six hours."""
    default = (feed["section"] in FAST_SECTIONS
               or feed["id"] == "reaper-stable")
    # Explicit opt-out for slow/high-volume sources; full collects always include them.
    return feed.get("core", default)
