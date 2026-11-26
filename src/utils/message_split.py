"""A long text over several Telegram messages, split between lines"""

# Telegram allows 4096 characters per message; leave room for the "TEST - " prefix
MESSAGE_LIMIT = 4000


def split_messages(blocks: list[str], limit: int = MESSAGE_LIMIT) -> list[str]:
    """The blocks (a title, groups) joined by a blank line, in messages that fit, split between lines"""
    messages: list[str] = []
    current = ""
    for line in "\n\n".join(blocks).split("\n"):
        if current and len(current) + 1 + len(line) > limit:
            messages.append(current.rstrip("\n"))
            current = line
        else:
            current = f"{current}\n{line}" if current else line
    if current:
        messages.append(current)
    return messages
