"""
Guitar Pro 7/8 (.gp) format handler.

The .gp format is a ZIP archive containing, among other files,
Content/score.gpif — an XML document with the full score data.

Key XML structure under <GPIF>:
  <MasterBars>  → <MasterBar> elements, each with <Bars> (space-separated Bar IDs)
  <Bars>        → <Bar> elements, each with <Voices> (space-separated Voice IDs)
  <Voices>      → <Voice> elements, each with <Beats> (space-separated Beat IDs)
  <Beats>       → <Beat> elements, each referencing a <Rhythm> by ID
  <Rhythms>     → <Rhythm> elements with <NoteValue>, optional <AugmentationDot>,
                   optional <PrimaryTuplet>

Important: <Bars>, <Voices>, <Beats> tag names are reused at multiple levels.
Inside a MasterBar, <Bars> is a text node listing IDs. At the GPIF root level,
<Bars> is a collection of <Bar> elements. Always use direct-child lookups
(root.find("Bars")) rather than descendant searches (root.find(".//Bars")).

lxml is used instead of stdlib ElementTree because GP requires CDATA sections
for text fields (title, artist, HTML headers) and ElementTree strips them.
lxml's strip_cdata=False preserves them through parse/modify/write.

lxml also converts <Tag></Tag> to self-closing <Tag/>, which breaks Guitar Pro's
parsing of drum articulation maps. A post-processing step expands these back.
"""

import copy
import os
import re
import tempfile
import zipfile
from fractions import Fraction

from lxml import etree

# GP note-value names, ordered from longest to shortest.
_NOTE_VALUES = ["Whole", "Half", "Quarter", "Eighth", "16th", "32nd", "64th", "128th"]

# Duration of each note value in whole-note units.
_NOTE_DURATIONS = {
    name: Fraction(1, 2 ** i) for i, name in enumerate(_NOTE_VALUES)
}

_HALVE_MAP = {_NOTE_VALUES[i]: _NOTE_VALUES[i + 1] for i in range(len(_NOTE_VALUES) - 1)}
_DOUBLE_MAP = {v: k for k, v in _HALVE_MAP.items()}

_SELF_CLOSING_TAG = re.compile(r"<(\w+)\s*/>")


def _scale_rhythms(root, factor):
    """Scale every Rhythm's NoteValue by the given factor.

    factor=2 doubles durations (Eighth→Quarter), factor=0.5 halves them
    (Quarter→Eighth). Tuplet groupings are preserved.

    Whole rhythms are a special case when doubling: there is no longer
    standard note value, so the rhythm is kept as Whole. The corresponding
    beats are duplicated across the two new measures during the split step,
    with ties added for pitched notes (see _split_measures).
    """
    value_map = _DOUBLE_MAP if factor > 1 else _HALVE_MAP
    direction = "Doubled" if factor > 1 else "Halved"

    rhythms = root.find("Rhythms").findall("Rhythm")
    scaled = 0
    kept_whole_ids = set()
    for rhythm in rhythms:
        note_value_el = rhythm.find("NoteValue")
        old = note_value_el.text
        if factor > 1 and old == "Whole":
            kept_whole_ids.add(rhythm.attrib["id"])
            continue
        new = value_map.get(old)
        if new is None:
            raise ValueError(
                f"Cannot {direction.lower()} rhythm '{old}' "
                f"(rhythm id={rhythm.attrib.get('id')}): "
                f"no {'shorter' if factor < 1 else 'longer'} duration available"
            )
        note_value_el.text = new
        scaled += 1
    print(f"  {direction} {scaled}/{len(rhythms)} rhythm definitions")
    return kept_whole_ids


def _scale_tempo(root, factor):
    """Multiply all tempo automation values by the given factor."""
    for auto in root.findall("MasterTrack/Automations/Automation"):
        if auto.find("Type").text == "Tempo":
            value_el = auto.find("Value")
            parts = value_el.text.split()
            old_tempo = int(parts[0])
            new_tempo = int(old_tempo * factor)
            parts[0] = str(new_tempo)
            value_el.text = " ".join(parts)
            print(f"  Tempo: {old_tempo} → {new_tempo}")


def _merge_measure_pairs(root):
    """Merge every two consecutive measures into one.

    For each pair (A, B): concatenate B's beats into A's voices,
    then remove B and its bars/voices from the collections.
    """
    master_bars_container = root.find("MasterBars")
    bars_container = root.find("Bars")
    voices_container = root.find("Voices")

    master_bars = master_bars_container.findall("MasterBar")

    if len(master_bars) % 2 != 0:
        raise ValueError(
            f"Odd number of measures ({len(master_bars)}), cannot merge pairs"
        )

    bars_by_id = {b.attrib["id"]: b for b in bars_container}
    voices_by_id = {v.attrib["id"]: v for v in voices_container}

    to_remove_mb = []
    to_remove_bar = []
    to_remove_voice = []

    for i in range(0, len(master_bars), 2):
        mb_a, mb_b = master_bars[i], master_bars[i + 1]

        bar_ids_a = mb_a.find("Bars").text.strip().split()
        bar_ids_b = mb_b.find("Bars").text.strip().split()

        new_bar_ids = []
        for ba_id, bb_id in zip(bar_ids_a, bar_ids_b):
            bar_a, bar_b = bars_by_id[ba_id], bars_by_id[bb_id]

            voice_ids_a = bar_a.find("Voices").text.strip().split()
            voice_ids_b = bar_b.find("Voices").text.strip().split()

            new_voice_ids = []
            for va_id, vb_id in zip(voice_ids_a, voice_ids_b):
                if va_id == "-1" and vb_id == "-1":
                    new_voice_ids.append("-1")
                elif va_id == "-1":
                    new_voice_ids.append(vb_id)
                elif vb_id == "-1":
                    new_voice_ids.append(va_id)
                else:
                    voice_a = voices_by_id[va_id]
                    voice_b = voices_by_id[vb_id]
                    beats_a = voice_a.find("Beats").text.strip()
                    beats_b = voice_b.find("Beats").text.strip()
                    voice_a.find("Beats").text = f"{beats_a} {beats_b}"
                    to_remove_voice.append(voice_b)
                    new_voice_ids.append(va_id)

            bar_a.find("Voices").text = " ".join(new_voice_ids)
            to_remove_bar.append(bar_b)
            new_bar_ids.append(ba_id)

        mb_a.find("Bars").text = " ".join(new_bar_ids)
        to_remove_mb.append(mb_b)

    for el in to_remove_mb:
        master_bars_container.remove(el)
    for el in to_remove_bar:
        bars_container.remove(el)
    for el in to_remove_voice:
        voices_container.remove(el)

    remaining = len(master_bars_container.findall("MasterBar"))
    print(f"  Merged {len(to_remove_mb)} measure pairs → {remaining} measures")


def _set_tie(note, origin, destination):
    """Create or update the <Tie> child of a Note, matching GP's convention
    of placing <Tie> as the first child."""
    tie = note.find("Tie")
    if tie is None:
        tie = etree.Element("Tie")
        note.insert(0, tie)
    tie.set("origin", "true" if origin else "false")
    tie.set("destination", "true" if destination else "false")


def _rhythm_duration(rhythm):
    """Return a Rhythm's duration as a Fraction of a whole note.

    Accounts for AugmentationDot (dotted, double-dotted, etc.) and
    PrimaryTuplet (e.g. 3:2 triplets).
    """
    base = _NOTE_DURATIONS[rhythm.find("NoteValue").text]
    dot = rhythm.find("AugmentationDot")
    if dot is not None:
        n = int(dot.attrib.get("count", "1"))
        # A note dotted n times: total = base * (2^(n+1) - 1) / 2^n
        base = base * (Fraction(2) ** (n + 1) - 1) / Fraction(2) ** n
    tuplet = rhythm.find("PrimaryTuplet")
    if tuplet is not None:
        base = base * Fraction(int(tuplet.attrib["den"]), int(tuplet.attrib["num"]))
    return base


def _decompose_duration(duration):
    """Split a duration (Fraction of a whole note) into a list of
    (note_value, dot_count) pairs, greedily.

    The duration must be dyadic (denominator a power of 2); otherwise
    it cannot be expressed as a sum of standard note values. Tuplet-based
    durations (denominator contains 3, 5, 7, ...) are not decomposable.

    The greedy strategy picks, at each step, the largest plain note value
    that fits, then promotes it to dotted if the remainder can absorb the
    added half. This produces the shortest tied chain for common dyadic
    durations — e.g. 7/8 = dotted-half + eighth (2 notes), not half +
    quarter + eighth (3 notes).
    """
    if duration <= 0:
        return []
    denom = duration.denominator
    if denom & (denom - 1) != 0:
        raise ValueError(
            f"Duration {duration} is not dyadic; cannot decompose into "
            "standard note values (a tuplet likely crosses a measure boundary)"
        )
    parts = []
    remaining = duration
    while remaining > 0:
        chosen_value = None
        for name in _NOTE_VALUES:
            nv_dur = _NOTE_DURATIONS[name]
            if nv_dur <= remaining:
                chosen_value = name
                chosen_dur = nv_dur
                break
        if chosen_value is None:
            raise ValueError(
                f"Remaining duration {remaining} is smaller than 128th; "
                "cannot represent"
            )
        dotted_dur = chosen_dur * Fraction(3, 2)
        if dotted_dur <= remaining:
            parts.append((chosen_value, 1))
            remaining -= dotted_dur
        else:
            parts.append((chosen_value, 0))
            remaining -= chosen_dur
    return parts


def _build_rhythm_cache(root):
    """Index existing Rhythm elements (without tuplets) by (NoteValue, dot_count)."""
    cache = {}
    for r in root.find("Rhythms").findall("Rhythm"):
        if r.find("PrimaryTuplet") is not None:
            continue
        nv = r.find("NoteValue").text
        dot = r.find("AugmentationDot")
        dc = int(dot.attrib.get("count", "1")) if dot is not None else 0
        cache.setdefault((nv, dc), r.attrib["id"])
    return cache


def _measure_duration(master_bar):
    """Return the measure's duration as a Fraction of a whole note,
    derived from the MasterBar's <Time> element (defaults to 4/4)."""
    time_el = master_bar.find("Time")
    if time_el is None or not time_el.text:
        return Fraction(1)
    num, den = time_el.text.strip().split("/")
    return Fraction(int(num), int(den))


def _split_measures(root, whole_rhythm_ids):
    """Split each measure into two halves, inverting _merge_measure_pairs.

    For each MasterBar, a sibling MasterBar is inserted after it (cloning
    time signature, key, etc.), and every voice's beats are partitioned
    between the two halves.

    The split happens at the measure boundary in the _doubled_ timeline.
    Each original beat's effective doubled duration is:
      - For rhythms _scale_rhythms lengthened normally: the current rhythm
        duration (already doubled).
      - For rhythms _scale_rhythms kept as Whole (there's no longer standard
        note value): 2 × the current rhythm duration.

    If a beat lies entirely in one half, it's placed there unchanged (its
    beat ID is reused). If it straddles the boundary, its two portions are
    each decomposed into a sequence of standard (optionally dotted) note
    values; one fresh Beat is emitted per piece, with tied Notes chained
    across the chain — preserving whatever ties the original beat carried
    at its outer ends.
    """
    master_bars_container = root.find("MasterBars")
    bars_container = root.find("Bars")
    voices_container = root.find("Voices")
    beats_container = root.find("Beats")
    notes_container = root.find("Notes")
    rhythms_container = root.find("Rhythms")

    bars_by_id = {b.attrib["id"]: b for b in bars_container}
    voices_by_id = {v.attrib["id"]: v for v in voices_container}
    beats_by_id = {b.attrib["id"]: b for b in beats_container}
    notes_by_id = {n.attrib["id"]: n for n in notes_container}
    rhythms_by_id = {r.attrib["id"]: r for r in rhythms_container.findall("Rhythm")}

    ids = {
        "bar": max(int(b.attrib["id"]) for b in bars_container) + 1,
        "voice": max(int(v.attrib["id"]) for v in voices_container) + 1,
        "beat": max(int(b.attrib["id"]) for b in beats_container) + 1,
        "note": (
            max(int(n.attrib["id"]) for n in notes_container) + 1
            if len(notes_container)
            else 0
        ),
        "rhythm": max(int(r.attrib["id"]) for r in rhythms_container.findall("Rhythm"))
        + 1,
    }
    rhythm_cache = _build_rhythm_cache(root)

    # Per-rhythm current duration, and effective duration in the doubled timeline.
    rhythm_dur = {rid: _rhythm_duration(r) for rid, r in rhythms_by_id.items()}

    def effective_beat_dur(beat):
        rh = beat.find("Rhythm")
        if rh is None:
            return Fraction(0)
        rid = rh.attrib.get("ref")
        d = rhythm_dur[rid]
        # Kept-whole rhythms weren't doubled; their beats must span 2× to
        # represent the intended doubled duration (via tied pieces).
        if rid in whole_rhythm_ids:
            d = d * 2
        return d

    def get_or_create_rhythm(note_value, dot_count):
        key = (note_value, dot_count)
        if key in rhythm_cache:
            return rhythm_cache[key]
        rid = str(ids["rhythm"])
        ids["rhythm"] += 1
        r = etree.SubElement(rhythms_container, "Rhythm")
        r.set("id", rid)
        nv_el = etree.SubElement(r, "NoteValue")
        nv_el.text = note_value
        if dot_count > 0:
            dot = etree.SubElement(r, "AugmentationDot")
            dot.set("count", str(dot_count))
        rhythm_cache[key] = rid
        rhythm_dur[rid] = _rhythm_duration(r)
        return rid

    new_bars = []
    new_voices = []
    new_beats = []
    new_notes = []
    tied_beats = 0

    def emit_piece(orig_beat, rhythm_id, piece_index, piece_total, fallback_tie=None):
        """Clone orig_beat as a new Beat referencing `rhythm_id`, with cloned
        Notes whose tie attributes place this beat in a chain of `piece_total`
        tied pieces.

        fallback_tie is used for rest beats (no Notes) — typically no ties.
        """
        new_beat = copy.deepcopy(orig_beat)
        new_beat.set("id", str(ids["beat"]))
        ids["beat"] += 1
        new_beat.find("Rhythm").set("ref", rhythm_id)

        notes_el = orig_beat.find("Notes")
        if notes_el is not None and notes_el.text and notes_el.text.strip():
            orig_note_ids = notes_el.text.strip().split()
            cloned_note_ids = []
            for nid in orig_note_ids:
                orig_note = notes_by_id[nid]
                orig_tie = orig_note.find("Tie")
                orig_origin = (
                    orig_tie is not None and orig_tie.attrib.get("origin") == "true"
                )
                orig_dest = (
                    orig_tie is not None
                    and orig_tie.attrib.get("destination") == "true"
                )
                new_note = copy.deepcopy(orig_note)
                new_note.set("id", str(ids["note"]))
                ids["note"] += 1
                is_first = piece_index == 0
                is_last = piece_index == piece_total - 1
                new_origin = True if not is_last else orig_origin
                new_dest = True if not is_first else orig_dest
                _set_tie(new_note, origin=new_origin, destination=new_dest)
                new_notes.append(new_note)
                cloned_note_ids.append(new_note.attrib["id"])
            new_beat.find("Notes").text = " ".join(cloned_note_ids)
        # Rests don't need ties.

        new_beats.append(new_beat)
        return new_beat.attrib["id"]

    original_mbs = master_bars_container.findall("MasterBar")
    mb_pairs = []

    for mb_a in original_mbs:
        mb_b = copy.deepcopy(mb_a)
        measure_dur = _measure_duration(mb_a)
        bar_ids_a = mb_a.find("Bars").text.strip().split()
        bar_ids_b = []

        for ba_id in bar_ids_a:
            bar_a = bars_by_id[ba_id]
            bar_b = copy.deepcopy(bar_a)
            bar_b.set("id", str(ids["bar"]))
            ids["bar"] += 1
            bar_ids_b.append(bar_b.attrib["id"])
            new_bars.append(bar_b)

            voice_ids_a = bar_a.find("Voices").text.strip().split()
            voice_ids_b = []

            for va_id in voice_ids_a:
                if va_id == "-1":
                    voice_ids_b.append("-1")
                    continue

                voice_a = voices_by_id[va_id]
                orig_beat_ids = (voice_a.find("Beats").text or "").strip().split()

                m1_beats = []
                m2_beats = []
                pos = Fraction(0)

                for orig_bid in orig_beat_ids:
                    orig_beat = beats_by_id[orig_bid]
                    eff_dur = effective_beat_dur(orig_beat)
                    start = pos
                    end = pos + eff_dur
                    pos = end

                    if end <= measure_dur:
                        m1_beats.append(orig_bid)
                        continue
                    if start >= measure_dur:
                        m2_beats.append(orig_bid)
                        continue

                    # Crossing beat: decompose each portion into tied pieces.
                    rh = orig_beat.find("Rhythm")
                    rid = rh.attrib.get("ref") if rh is not None else None
                    if (
                        rid is not None
                        and rhythms_by_id[rid].find("PrimaryTuplet") is not None
                    ):
                        raise ValueError(
                            f"Beat id={orig_bid} uses a tuplet rhythm that crosses "
                            "the measure boundary; cannot decompose."
                        )
                    m1_part = measure_dur - start
                    m2_part = end - measure_dur
                    m1_pieces = _decompose_duration(m1_part)
                    m2_pieces = _decompose_duration(m2_part)
                    all_pieces = m1_pieces + m2_pieces
                    tied_beats += 1
                    for i, (nv, dc) in enumerate(all_pieces):
                        piece_rid = get_or_create_rhythm(nv, dc)
                        new_bid = emit_piece(orig_beat, piece_rid, i, len(all_pieces))
                        if i < len(m1_pieces):
                            m1_beats.append(new_bid)
                        else:
                            m2_beats.append(new_bid)

                if pos != 2 * measure_dur:
                    raise ValueError(
                        f"Voice id={va_id}: doubled content ({pos}) does not "
                        f"match two measures ({2 * measure_dur}). The original "
                        "voice may have been under- or over-filled."
                    )

                voice_a.find("Beats").text = " ".join(m1_beats)
                voice_b_el = copy.deepcopy(voice_a)
                voice_b_el.set("id", str(ids["voice"]))
                ids["voice"] += 1
                voice_b_el.find("Beats").text = " ".join(m2_beats)
                new_voices.append(voice_b_el)
                voice_ids_b.append(voice_b_el.attrib["id"])

            bar_b.find("Voices").text = " ".join(voice_ids_b)

        mb_b.find("Bars").text = " ".join(bar_ids_b)
        mb_pairs.append((mb_a, mb_b))

    for mb_a, mb_b in mb_pairs:
        mb_a.addnext(mb_b)
    for bar in new_bars:
        bars_container.append(bar)
    for voice in new_voices:
        voices_container.append(voice)
    for beat in new_beats:
        beats_container.append(beat)
    for note in new_notes:
        notes_container.append(note)

    total = len(master_bars_container.findall("MasterBar"))
    if tied_beats:
        print(
            f"  Split {len(original_mbs)} measures → {total} measures "
            f"({tied_beats} beats tied across measure boundaries)"
        )
    else:
        print(f"  Split {len(original_mbs)} measures → {total} measures")


def _expand_self_closing_tags(xml_text):
    """Convert <Tag/> back to <Tag></Tag>.

    Guitar Pro doesn't parse self-closing tags correctly for some elements
    (notably drum articulation definitions), so we must expand them.
    """
    return _SELF_CLOSING_TAG.sub(r"<\1></\1>", xml_text)


def _read_gp_archive(gp_path, tmpdir):
    """Extract a .gp ZIP archive and parse the score XML."""
    with zipfile.ZipFile(gp_path, "r") as zf:
        zf.extractall(tmpdir)

    gpif_path = os.path.join(tmpdir, "Content", "score.gpif")
    parser = etree.XMLParser(strip_cdata=False)
    tree = etree.parse(gpif_path, parser)
    return tree, gpif_path


def _write_gp_archive(tree, gpif_path, tmpdir, output_path):
    """Write the modified score XML and re-pack the .gp ZIP archive."""
    tree.write(gpif_path, encoding="utf-8", xml_declaration=True, pretty_print=True)

    with open(gpif_path, "r", encoding="utf-8") as f:
        xml_text = f.read()
    xml_text = _expand_self_closing_tags(xml_text)
    with open(gpif_path, "w", encoding="utf-8") as f:
        f.write(xml_text)

    with zipfile.ZipFile(output_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for dirpath, _, filenames in os.walk(tmpdir):
            for filename in filenames:
                file_path = os.path.join(dirpath, filename)
                arcname = os.path.relpath(file_path, tmpdir)
                zf.write(file_path, arcname)


def rescale(input_path, output_path, factor):
    """Rescale a .gp file's tempo by the given factor.

    factor < 1: slower tempo (0.5 = halve BPM, merge measure pairs, shorten note values)
    factor > 1: faster tempo (2 = double BPM, split measures, lengthen note values)
    """
    print(f"Input:  {input_path}")
    print(f"Output: {output_path}")
    print(f"Factor: {factor}")

    with tempfile.TemporaryDirectory() as tmpdir:
        tree, gpif_path = _read_gp_archive(input_path, tmpdir)
        root = tree.getroot()

        print("\nTransforming...")
        kept_whole_ids = _scale_rhythms(root, factor)
        _scale_tempo(root, factor)

        if factor < 1:
            _merge_measure_pairs(root)
        elif factor > 1:
            _split_measures(root, kept_whole_ids)

        _write_gp_archive(tree, gpif_path, tmpdir, output_path)

    print(f"\nDone! Written to: {output_path}")
