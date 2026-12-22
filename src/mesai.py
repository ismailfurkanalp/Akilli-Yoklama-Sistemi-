from __future__ import annotations

from datetime import datetime, time


def saat_oku(metin: str) -> time:
    return datetime.strptime(metin.strip(), "%H:%M").time()


def _dk(t: time) -> int:
    return t.hour * 60 + t.minute


def sure_metni(dk: int | None) -> str:
    if dk is None:
        return "—"
    sa, dk = divmod(int(dk), 60)
    if sa and dk:
        return f"{sa} sa {dk} dk"
    return f"{sa} sa" if sa else f"{dk} dk"
