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
into one 4/4 bar: 2 * 6/8 = 3/2 whole notes into 1, so scale = 2/3.

Tempo scales by the same number, because the notation shrank while the music
did not: a quarter-note BPM marking of 140 at scale 2/3 becomes 93.

How each duration is then written is decided per note by notate(), not once for
the whole score, because the same scale needs a tuplet for some values and not
for others.
"""

from fractions import Fraction

# Largest tuplet numerator or denominator we are willing to emit. Beyond this
# the notation stops being readable, which defeats the point of regrouping.
MAX_TUPLET = 13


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


def notate(duration, max_value_index=7, max_dots=3):
    """Find the simplest notation for a duration, as (value_index, dots, tuplet).

    value_index is 0 for a whole note, 1 for a half, and so on, so the base
    duration is 1/2**value_index. tuplet is None when none is needed.

    A tuplet is only used when no plain dotted value hits the duration exactly.
    This matters because a scale that looks like it demands triplets often does
    not for every value: reading 6/8 as 4/4 scales by 2/3, so a plain eighth
    becomes a triplet eighth, but a dotted quarter is three eighths and lands
    exactly on a plain quarter. Tupleting both would leave a good part of the
    score notated as triplets that cancel their own dots.
    """
    duration = Fraction(duration)
    if duration <= 0:
        raise ValueError(f"duration must be positive, got {duration}")

    dot_factors = [
        (dots, Fraction(2 ** (dots + 1) - 1, 2 ** dots)) for dots in range(max_dots + 1)
    ]

    # Exact plain notation, preferring the longest value and fewest dots.
    for dots, dot_factor in dot_factors:
        for index in range(max_value_index + 1):
            if Fraction(1, 2 ** index) * dot_factor == duration:
                return index, dots, None

    best = None
    for dots, dot_factor in dot_factors:
        for index in range(max_value_index + 1):
            base = Fraction(1, 2 ** index) * dot_factor
            ratio = duration / base          # tuplet must supply den/num = ratio
            num, den = ratio.denominator, ratio.numerator
            if num > MAX_TUPLET or den > MAX_TUPLET or num == 1:
                continue
            # Conventionally a tuplet fits num notes into the space of the
            # nearest smaller power of two: 3:2, 5:4, 7:4. Prefer that shape,
            # then the denominator closest below the numerator.
            conventional = den < num and (den & (den - 1)) == 0
            cost = (num, 0 if conventional else 1, num - den, dots, index)
            if best is None or cost < best[0]:
                best = (cost, index, dots, (num, den))

    if best is None:
        raise ValueError(
            f"cannot notate a duration of {duration} with tuplets up to "
            f"{MAX_TUPLET}:{MAX_TUPLET} and {max_dots} dots"
        )
    _, index, dots, tuplet = best
    return index, dots, tuplet


def plan(source_meter_text, target_meter_text, merge):
    """Work out the regrouping from the two meters and the merge count.

    Returns the scale and the target meter, so callers can report the plan
    before touching a file. How individual durations get written is notate()'s
    job, since it varies per note.
    """
    source = parse_meter(source_meter_text)
    target = parse_meter(target_meter_text)
    target_unit = int(target_meter_text.split("/")[1])
    return {
        "source_meter": source,
        "target_meter": target,
        "target_meter_text": format_meter(target, target_unit),
        "target_unit": target_unit,
        "merge": merge,
        "scale": scale_for(source, target, merge),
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
