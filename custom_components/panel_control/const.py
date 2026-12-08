DOMAIN = "panel_control"


def hello_signal(entry_id: str) -> str:
    """Sent after a hello was applied: platforms add entities, entities refresh. The availability tick reuses the state signal."""
    return f"{DOMAIN}_hello_{entry_id}"


def state_signal(entry_id: str) -> str:
    return f"{DOMAIN}_state_{entry_id}"
