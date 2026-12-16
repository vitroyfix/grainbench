"""Builders for hand-made CMAF boxes used by the cmafcheck tests."""

import struct


def box(btype, payload):
    return struct.pack(">I4s", 8 + len(payload), btype) + payload


def init_segment(tracks=((1, 1000, b"vide"),), trex_duration=0, trex_flags=0):
    """ftyp + moov with one trak per (track_id, timescale, handler)."""
    traks = b""
    trexes = b""
    for track_id, timescale, handler in tracks:
        tkhd = box(b"tkhd", struct.pack(">I", 0) + b"\0" * 8
                   + struct.pack(">I", track_id) + b"\0" * 68)
        mdhd = box(b"mdhd", struct.pack(">IIII", 0, 0, 0, timescale) + b"\0" * 8)
        hdlr = box(b"hdlr", struct.pack(">II4s", 0, 0, handler) + b"\0" * 13)
        traks += box(b"trak", tkhd + box(b"mdia", mdhd + hdlr))
        trexes += box(b"trex", struct.pack(">IIIII", 0, track_id, 1,
                                            trex_duration, 0)
                      + struct.pack(">I", trex_flags))
    return (box(b"ftyp", b"iso6\0\0\0\0iso6")
            + box(b"moov", traks + box(b"mvex", trexes)))


def trun(count, durations=None, first_flags=None, sample_flags=None):
    """trun with optional per-sample durations / flags and first_sample_flags."""
    flags = 0x1  # data offset
    if first_flags is not None:
        flags |= 0x4
    if durations is not None:
        flags |= 0x100
    if sample_flags is not None:
        flags |= 0x400
    payload = struct.pack(">II", flags, count) + struct.pack(">i", 0)
    if first_flags is not None:
        payload += struct.pack(">I", first_flags)
    for i in range(count if (durations or sample_flags) else 0):
        if durations is not None:
            payload += struct.pack(">I", durations[i])
        if sample_flags is not None:
            payload += struct.pack(">I", sample_flags[i])
    return box(b"trun", payload)


def traf(track_id, tfdt, truns, tfhd_duration=None, tfdt_version=1):
    flags = 0x020000
    extra = b""
    if tfhd_duration is not None:
        flags |= 0x8
        extra = struct.pack(">I", tfhd_duration)
    tfhd = box(b"tfhd", struct.pack(">II", flags, track_id) + extra)
    if tfdt_version == 1:
        tfdt_box = box(b"tfdt", struct.pack(">IQ", 0x01000000, tfdt))
    else:
        tfdt_box = box(b"tfdt", struct.pack(">II", 0, tfdt))
    return box(b"traf", tfhd + tfdt_box + b"".join(truns))


def moof(*trafs):
    return box(b"moof", b"".join(trafs))


def mdat():
    return box(b"mdat", b"\0" * 16)


KEY = 0x02000000
NON_KEY = 0x01010000


def sidx(timescale, earliest, version=1):
    if version == 1:
        body = struct.pack(">IIIQQHH", 0x01000000, 1, timescale, earliest, 0, 0, 0)
    else:
        body = struct.pack(">IIIIIHH", 0, 1, timescale, earliest, 0, 0, 0)
    return box(b"sidx", body)


def simple_segment(tfdt, durations, first_key=True, track_id=1):
    return moof(traf(track_id, tfdt,
                     [trun(len(durations), durations,
                           first_flags=KEY if first_key else NON_KEY)])) + mdat()
