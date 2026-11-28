"""Clips Kitty Fire Kitty (CLIPS_KITTY_HOSTED=1): the web demo runs no local AI model.

Every loader of a local model calls refuse_in_hosted() first. On the desktop it
does nothing. In hosted mode it records the refusal (tests read REFUSED,
because the pipeline catches broad exceptions in several places) and raises."""
import os

REFUSED: list[str] = []


class LocalModelRefused(RuntimeError):
    pass


def is_hosted() -> bool:
    return os.environ.get("CLIPS_KITTY_HOSTED") == "1"


def refuse_in_hosted(what: str) -> None:
    if is_hosted():
        REFUSED.append(what)
        print(f"      Refused: {what} is a local AI model; the web demo runs none")
        raise LocalModelRefused(f"{what} is a local AI model. The web demo runs every AI step "
                                "with Gemini through Firebase AI Logic.")
