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

import os
import re
import tempfile
import zipfile
from fractions import Fraction

from lxml import etree

from nyquist import regroup as _regroup

# GP note-value names, ordered from longest to shortest.
_NOTE_VALUES = ["Whole", "Half", "Quarter", "Eighth", "16th", "32nd", "64th", "128th"]

_SELF_CLOSING_TAG = re.compile(r"<(\w+)\s*/>")


def _rhythm_duration(rhythm):
    """Duration of a Rhythm as a Fraction of a whole note, dots and tuplet included."""
    value = rhythm.find("NoteValue").text
    try:
        duration = Fraction(1, 2 ** _NOTE_VALUES.index(value))
    except ValueError:
        raise ValueError(
            f"Unknown note value '{value}' (rhythm id={rhythm.attrib.get('id')})"
        ) from None

    dot = rhythm.find("AugmentationDot")
    if dot is not None:
        count = int(dot.get("count", "1"))
        duration *= Fraction(2 ** (count + 1) - 1, 2 ** count)

    tuplet = rhythm.find("PrimaryTuplet")
    if tuplet is not None:
        duration *= Fraction(int(tuplet.get("den")), int(tuplet.get("num")))

    return duration


def _renotate_rhythms(root, scale):
    """Rewrite every Rhythm at `scale`, choosing the simplest notation for each.

    Decided per rhythm rather than once for the score, because one scale can
    need a tuplet for some values and not others: at 2/3 a plain eighth becomes
    a triplet eighth, while a dotted quarter lands exactly on a plain quarter.
    Existing dots and tuplets are folded into the duration first, so a score
    that already contains tuplets is handled rather than compounded blindly.
    """
    rhythms = root.find("Rhythms").findall("Rhythm")
    plain = tupleted = 0

    for rhythm in rhythms:
        index, dots, tuplet = _regroup.notate(_rhythm_duration(rhythm) * scale)

        # Rebuild the optional children so they stay in GP's expected order.
        for tag in ("AugmentationDot", "PrimaryTuplet"):
            existing = rhythm.find(tag)
            if existing is not None:
                rhythm.remove(existing)

        rhythm.find("NoteValue").text = _NOTE_VALUES[index]
        if dots:
            el = etree.SubElement(rhythm, "AugmentationDot")
            el.set("count", str(dots))
        if tuplet is None:
            plain += 1
        else:
            el = etree.SubElement(rhythm, "PrimaryTuplet")
            el.set("num", str(tuplet[0]))
            el.set("den", str(tuplet[1]))
            tupleted += 1

    print(
        f"  Renotated {len(rhythms)} rhythm definitions "
        f"({plain} plain, {tupleted} needing a tuplet)"
    )


def _scale_tempo(root, scale):
    """Multiply all tempo automation values by the given scale.

    The stored value is "<bpm> <unit>"; the unit is left alone because the
    marking still references the same note value, only fewer of them per minute.
    """
    scale = Fraction(scale)
    for auto in root.findall("MasterTrack/Automations/Automation"):
        if auto.find("Type").text == "Tempo":
            value_el = auto.find("Value")
            parts = value_el.text.split()
            old_tempo = int(parts[0])
            new_tempo = round(old_tempo * scale)
            if new_tempo < 1:
                raise ValueError(
                    f"Tempo {old_tempo} scaled by {scale} rounds to {new_tempo}; "
                    "the result would be unplayable"
                )
            parts[0] = str(new_tempo)
            value_el.text = " ".join(parts)
            exact = float(old_tempo * scale)
            drift = "" if exact == new_tempo else f" (exact {exact:.2f})"
            print(f"  Tempo: {old_tempo} → {new_tempo}{drift}")


def _read_source_meter(root):
    """Return the single time signature shared by every measure.

    Mixed-meter scores are refused rather than guessed at: regrouping them means
    deciding bar by bar how the music should be grouped, which is an editorial
    choice this tool has no basis to make.
    """
    times = []
    for mb in root.find("MasterBars").findall("MasterBar"):
        time_el = mb.find("Time")
        if time_el is not None and time_el.text:
            times.append(time_el.text.strip())
    if not times:
        raise ValueError("Score has no time signature to regroup from")
    distinct = sorted(set(times))
    if len(distinct) > 1:
        raise ValueError(
            f"Score mixes time signatures ({', '.join(distinct)}); "
            "regrouping needs a single meter throughout"
        )
    return distinct[0]


def _set_meters(root, main_text, tail_text, tail_index):
    """Write the target time signature onto every measure.

    tail_index is the index of a trailing short measure, or None.
    """
    master_bars = root.find("MasterBars").findall("MasterBar")
    for i, mb in enumerate(master_bars):
        time_el = mb.find("Time")
        if time_el is None:
            time_el = etree.SubElement(mb, "Time")
        time_el.text = tail_text if (tail_index is not None and i == tail_index) else main_text
    if tail_index is not None:
        print(f"  Time signature: {main_text} (final measure {tail_text})")
    else:
        print(f"  Time signature: {main_text}")


def _merge_measures(root, group_size):
    """Merge every `group_size` consecutive measures into one.

    Each group's beats are concatenated into its first measure, and the rest are
    removed along with their bars and voices. A trailing group with fewer than
    `group_size` measures is still merged; the caller gives it a shorter time
    signature. Returns the size of that trailing group, or 0 when the measure
    count divides evenly.

    Known limitation, inherited from the original pairwise version: when a voice
    is empty in the leading measure but present in a later one, the later voice
    is adopted as-is, so its notes land at the start of the merged measure rather
    than at their proper offset.
    """
    if group_size < 1:
        raise ValueError(f"group_size must be at least 1, got {group_size}")

    master_bars_container = root.find("MasterBars")
    bars_container = root.find("Bars")
    voices_container = root.find("Voices")

    master_bars = master_bars_container.findall("MasterBar")
    if group_size == 1:
        print(f"  No merging needed ({len(master_bars)} measures unchanged)")
        return 0

    bars_by_id = {b.attrib["id"]: b for b in bars_container}
    voices_by_id = {v.attrib["id"]: v for v in voices_container}

    to_remove_mb = []
    to_remove_bar = []
    to_remove_voice = []

    groups = [
        master_bars[i:i + group_size]
        for i in range(0, len(master_bars), group_size)
    ]
    leftover = len(groups[-1]) if len(groups[-1]) != group_size else 0

    for group in groups:
        head = group[0]
        head_bar_ids = head.find("Bars").text.strip().split()

        for tail_mb in group[1:]:
            tail_bar_ids = tail_mb.find("Bars").text.strip().split()

            for hb_id, tb_id in zip(head_bar_ids, tail_bar_ids):
                bar_h, bar_t = bars_by_id[hb_id], bars_by_id[tb_id]

                voice_ids_h = bar_h.find("Voices").text.strip().split()
                voice_ids_t = bar_t.find("Voices").text.strip().split()

                new_voice_ids = []
                for vh_id, vt_id in zip(voice_ids_h, voice_ids_t):
                    if vh_id == "-1" and vt_id == "-1":
                        new_voice_ids.append("-1")
                    elif vh_id == "-1":
                        new_voice_ids.append(vt_id)
                    elif vt_id == "-1":
                        new_voice_ids.append(vh_id)
                    else:
                        voice_h = voices_by_id[vh_id]
                        voice_t = voices_by_id[vt_id]
                        beats_h = voice_h.find("Beats").text.strip()
                        beats_t = voice_t.find("Beats").text.strip()
                        voice_h.find("Beats").text = f"{beats_h} {beats_t}"
                        to_remove_voice.append(voice_t)
                        new_voice_ids.append(vh_id)

                bar_h.find("Voices").text = " ".join(new_voice_ids)
                to_remove_bar.append(bar_t)

            to_remove_mb.append(tail_mb)

    for el in to_remove_mb:
        master_bars_container.remove(el)
    for el in to_remove_bar:
        bars_container.remove(el)
    for el in to_remove_voice:
        voices_container.remove(el)

    remaining = len(master_bars_container.findall("MasterBar"))
    tail_note = f", last group had {leftover}" if leftover else ""
    print(
        f"  Merged {len(master_bars)} measures in groups of {group_size} "
        f"→ {remaining} measures{tail_note}"
    )
    return leftover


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


def regroup(input_path, output_path, target_meter=None, merge=2):
    """Rewrite a .gp score with `merge` measures collapsed into one target measure.

    target_meter defaults to the score's existing signature, which combined with
    merge=2 is the classic halving. Everything else (note values, tuplets, tempo)
    follows from the two meters and the merge count.
    """
    print(f"Input:  {input_path}")
    print(f"Output: {output_path}")

    with tempfile.TemporaryDirectory() as tmpdir:
        tree, gpif_path = _read_gp_archive(input_path, tmpdir)
        root = tree.getroot()

        source_meter = _read_source_meter(root)
        plan = _regroup.plan(source_meter, target_meter or source_meter, merge)

        print(
            f"\nPlan: {merge} x {source_meter} → {plan['target_meter_text']}"
            f"\n  duration scale {plan['scale']}"
        )

        print("\nTransforming...")
        _renotate_rhythms(root, plan["scale"])
        _scale_tempo(root, plan["scale"])

        leftover = _merge_measures(root, merge)
        tail_text = _regroup.tail_meter_text(plan, leftover)
        tail_index = None
        if tail_text is not None:
            tail_index = len(root.find("MasterBars").findall("MasterBar")) - 1
        _set_meters(root, plan["target_meter_text"], tail_text, tail_index)

        _write_gp_archive(tree, gpif_path, tmpdir, output_path)

    print(f"\nDone! Written to: {output_path}")


def rescale(input_path, output_path, factor):
    """Halve a .gp file's tempo, keeping its time signature.

    Kept as the entry point for --halve. In regrouping terms this is two measures
    into one at the same meter, which works out to a scale of 1/2: note values one
    step shorter and no tuplet.
    """
    if factor > 1:
        raise NotImplementedError(
            "Doubling tempo needs measure splitting, which is not implemented"
        )
    if factor != 0.5:
        raise ValueError(
            f"rescale only supports a factor of 0.5; use regroup() for arbitrary "
            f"meters (got {factor})"
        )
    regroup(input_path, output_path, target_meter=None, merge=2)
