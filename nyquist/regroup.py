"""Meter regrouping maths, independent of any file format.

Regrouping reinterprets a score at a different beat unit: N source measures
become one target measure, and note durations are scaled so the same music
occupies the new bar. The audible result is unchanged; only the notation moves.

The whole transformation follows from one number. N source bars hold
N * source_meter whole notes of notation, and they must fit into
target_meter whole notes, so every duration scales by

    scale = target_meter / (N * source_meter)

Halving a score (nyquist's original operation) is the case where the meter is
unchanged and N is 2, giving scale = 1/2. Reading 6/8 as 4/4 is 2 bars of 6/8
into one 4/4 bar: 2 * 6/8 = 3/2 whole notes into 1, so scale = 2/3, which is
exactly a 3:2 triplet.

Tempo scales by the same number, because the notation shrank while the music
did not: a quarter-note BPM marking of 140 at scale 2/3 becomes 93.
"""

from fractions import Fraction

# Largest tuplet numerator or denominator we are willing to emit. Beyond this
# the notation stops being readable, which defeats the point of regrouping.
MAX_TUPLET = 13

# How far we will shift note values when looking for a representation. Four
# steps covers Whole through 128th, which is the full range GP supports.
_MAX_SHIFT = 4


def parse_meter(text):
    """Parse a time signature such as "6/8" into a Fraction of a whole note."""
    parts = text.strip().split("/")
    if len(parts) != 2:
        raise ValueError(f"malformed time signature: {text!r}")
    try:
        beats, unit = int(parts[0]), int(parts[1])
    except ValueError:
        raise ValueError(f"time signature must be two integers: {text!r}") from None
    if beats <= 0 or unit <= 0:
        raise ValueError(f"time signature must be positive: {text!r}")
    return Fraction(beats, unit)


def format_meter(fraction, prefer_unit=None):
    """Render a Fraction of a whole note as a time signature string.

    prefer_unit keeps the denominator of a related signature where possible, so
    a leftover half-bar of 4/4 prints as 2/4 rather than 1/2.
    """
    if prefer_unit:
        beats = fraction * prefer_unit
        if beats.denominator == 1:
            return f"{beats.numerator}/{prefer_unit}"
    return f"{fraction.numerator}/{fraction.denominator}"


def scale_for(source_meter, target_meter, merge):
    """Duration scale factor for merging `merge` source bars into one target bar."""
    if merge < 1:
        raise ValueError(f"merge must be at least 1, got {merge}")
    return target_meter / (merge * source_meter)


def decompose_scale(scale):
    """Express a duration scale as (note-value shift, tuplet numerator, denominator).

    A note of value V shifted by `steps` and placed under an n:m tuplet lasts
    V * 2**-steps * m/n. Positive steps mean shorter values (Quarter to Eighth).
    A tuplet of 1:1 means none is needed.

    Among the valid representations we prefer, in order: no tuplet at all; a
    tuplet whose denominator is a power of two, since 3:2 is standard notation
    and 3:1 is not; the smallest shift; and the smallest numerator. That makes
    scale=1/2 come out as plain shorter values and scale=2/3 as a 3:2 triplet.
    """
    scale = Fraction(scale)
    if scale <= 0:
        raise ValueError(f"scale must be positive, got {scale}")

    best = None
    for steps in range(-_MAX_SHIFT, _MAX_SHIFT + 1):
        # The tuplet has to supply whatever the shift did not.
        remainder = scale * Fraction(2) ** steps
        num, den = remainder.denominator, remainder.numerator
        if num > MAX_TUPLET or den > MAX_TUPLET:
            continue
        plain = num == 1 and den == 1
        conventional = den >= 2 and (den & (den - 1)) == 0
        cost = (0 if plain else 1, 0 if plain or conventional else 1, abs(steps), num)
        if best is None or cost < best[0]:
            best = (cost, steps, num, den)

    if best is None:
        raise ValueError(
            f"cannot express a duration scale of {scale} with tuplets up to "
            f"{MAX_TUPLET}:{MAX_TUPLET}"
        )
    _, steps, num, den = best
    return steps, num, den


def compose_tuplet(existing_num, existing_den, add_num, add_den):
    """Combine an existing n:m tuplet with another, reduced to lowest terms.

    Durations multiply, so m/n * m2/n2 is the combined factor. Raises when the
    result needs numbers too large to notate, which is a genuine limit rather
    than something to silently approximate.
    """
    combined = Fraction(existing_den * add_den, existing_num * add_num)
    num, den = combined.denominator, combined.numerator
    if num == 1 and den == 1:
        return None
    if num > MAX_TUPLET or den > MAX_TUPLET:
        raise ValueError(
            f"combining tuplets {existing_num}:{existing_den} and "
            f"{add_num}:{add_den} needs {num}:{den}, beyond {MAX_TUPLET}"
        )
    return num, den


def plan(source_meter_text, target_meter_text, merge):
    """Work out the full regrouping plan from the meters and merge count.

    Returns a dict describing the scale, how to notate it, and the meter for a
    trailing partial group, so callers can report the plan before touching a file.
    """
    source = parse_meter(source_meter_text)
    target = parse_meter(target_meter_text)
    scale = scale_for(source, target, merge)
    steps, tuplet_num, tuplet_den = decompose_scale(scale)
    target_unit = int(target_meter_text.split("/")[1])
    return {
        "source_meter": source,
        "target_meter": target,
        "target_meter_text": format_meter(target, target_unit),
        "target_unit": target_unit,
        "merge": merge,
        "scale": scale,
        "shift_steps": steps,
        "tuplet": None if (tuplet_num, tuplet_den) == (1, 1) else (tuplet_num, tuplet_den),
    }


def tail_meter_text(plan_, leftover_bars):
    """Meter for a trailing group of fewer than `merge` source bars.

    A 149-bar 6/8 score merged in pairs leaves one bar over. That bar still
    holds real music, so it becomes a short measure rather than an error: one
    6/8 bar at scale 2/3 is half a whole note, printed as 2/4.
    """
    if leftover_bars <= 0:
        return None
    whole = leftover_bars * plan_["source_meter"] * plan_["scale"]
    return format_meter(whole, plan_["target_unit"])
