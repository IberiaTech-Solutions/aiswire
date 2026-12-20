# SPDX-License-Identifier: AGPL-3.0-or-later
"""An AIS encoder for building test sentences: bit packing per ITU-R M.1371-5, written independently of the
decoder's reads."""
from __future__ import annotations


def _u(value: int, length: int) -> str:
    return format(value & ((1 << length) - 1), f"0{length}b")


def _t(text: str, length_chars: int) -> str:
    text = text.upper().ljust(length_chars, "@")[:length_chars]
    return "".join(_u(ord(c) - 64 if ord(c) >= 64 else ord(c), 6) for c in text)


def _t_raw(text: str) -> str:
    """6-bit text with no '@' padding added (a transmitter that pads with spaces)."""
    return "".join(_u(ord(c) - 64 if ord(c) >= 64 else ord(c), 6) for c in text.upper())


def _armor(bits: str) -> tuple[str, int]:
    fill = (-len(bits)) % 6
    bits += "0" * fill
    chars = []
    for i in range(0, len(bits), 6):
        v = int(bits[i:i + 6], 2)
        chars.append(chr(v + 48 if v < 40 else v + 56))
    return "".join(chars), fill


def _sentence(payload: str, fill: int, count=1, number=1, seq="", channel="A") -> str:
    body = f"AIVDM,{count},{number},{seq},{channel},{payload},{fill}"
    cs = 0
    for ch in body:
        cs ^= ord(ch)
    return f"!{body}*{cs:02X}"


def sentences(bits: str, seq="3", channel="B", per=60) -> list[str]:
    payload, fill = _armor(bits)
    if len(payload) <= per:
        return [_sentence(payload, fill, channel=channel)]
    chunks = [payload[i:i + per] for i in range(0, len(payload), per)]
    return [_sentence(c, fill if n == len(chunks) else 0, len(chunks), n, seq, channel)
            for n, c in enumerate(chunks, 1)]


def class_a(mmsi, lat, lon, sog10, cog10, heading, status, mtype=1, repeat=0, rot=0, accuracy=0, second=0,
            manoeuvre=0, raim=0, radio=0) -> str:
    return (_u(mtype, 6) + _u(repeat, 2) + _u(mmsi, 30) + _u(status, 4) + _u(rot, 8) + _u(sog10, 10)
            + _u(accuracy, 1) + _u(round(lon * 600000), 28) + _u(round(lat * 600000), 27) + _u(cog10, 12)
            + _u(heading, 9) + _u(second, 6) + _u(manoeuvre, 2) + _u(0, 3) + _u(raim, 1) + _u(radio, 19))


def class_b(mmsi, lat, lon, sog10, cog10, heading) -> str:
    return (_u(18, 6) + _u(0, 2) + _u(mmsi, 30) + _u(0, 8) + _u(sog10, 10) + _u(0, 1)
            + _u(round(lon * 600000), 28) + _u(round(lat * 600000), 27) + _u(cog10, 12) + _u(heading, 9)
            + _u(0, 6) + _u(0, 2) + _u(0, 8) + _u(0, 20))


def class_b_ext(mmsi, lat, lon, name, ship_type, a, b, c, d) -> str:
    return (_u(19, 6) + _u(0, 2) + _u(mmsi, 30) + _u(0, 8) + _u(52, 10) + _u(0, 1)
            + _u(round(lon * 600000), 28) + _u(round(lat * 600000), 27) + _u(900, 12) + _u(90, 9)
            + _u(0, 6) + _u(0, 4) + _t(name, 20) + _u(ship_type, 8)
            + _u(a, 9) + _u(b, 9) + _u(c, 6) + _u(d, 6) + _u(0, 4) + _u(0, 1) + _u(0, 1) + _u(0, 1) + _u(0, 4))


def static_5(mmsi, imo, callsign, name, ship_type, a, b, c, d, dest) -> str:
    return (_u(5, 6) + _u(0, 2) + _u(mmsi, 30) + _u(0, 2) + _u(imo, 30) + _t(callsign, 7) + _t(name, 20)
            + _u(ship_type, 8) + _u(a, 9) + _u(b, 9) + _u(c, 6) + _u(d, 6) + _u(1, 4)
            + _u(12, 4) + _u(5, 5) + _u(14, 5) + _u(6, 6) + _u(0, 8) + _t(dest, 20) + _u(0, 1) + _u(0, 1))


def static_24a(mmsi, name) -> str:
    return _u(24, 6) + _u(0, 2) + _u(mmsi, 30) + _u(0, 2) + _t(name, 20)


def static_24b(mmsi, ship_type, callsign, a, b, c, d) -> str:
    return (_u(24, 6) + _u(0, 2) + _u(mmsi, 30) + _u(1, 2) + _u(ship_type, 8) + _t("", 7)
            + _t(callsign, 7) + _u(a, 9) + _u(b, 9) + _u(c, 6) + _u(d, 6) + _u(0, 6))
