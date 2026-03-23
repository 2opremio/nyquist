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

from lxml import etree

# GP note-value names, ordered from longest to shortest.
_NOTE_VALUES = ["Whole", "Half", "Quarter", "Eighth", "16th", "32nd", "64th", "128th"]

_HALVE_MAP = {_NOTE_VALUES[i]: _NOTE_VALUES[i + 1] for i in range(len(_NOTE_VALUES) - 1)}
_DOUBLE_MAP = {v: k for k, v in _HALVE_MAP.items()}

_SELF_CLOSING_TAG = re.compile(r"<(\w+)\s*/>")


def _scale_rhythms(root, factor):
    """Scale every Rhythm's NoteValue by the given factor.

    factor=2 doubles durations (Eighth→Quarter), factor=0.5 halves them
    (Quarter→Eighth). Tuplet groupings are preserved.
    """
    value_map = _DOUBLE_MAP if factor > 1 else _HALVE_MAP
    direction = "Doubled" if factor > 1 else "Halved"

    rhythms = root.find("Rhythms").findall("Rhythm")
    for rhythm in rhythms:
        note_value_el = rhythm.find("NoteValue")
        old = note_value_el.text
        new = value_map.get(old)
        if new is None:
            raise ValueError(
                f"Cannot {direction.lower()} rhythm '{old}' "
                f"(rhythm id={rhythm.attrib.get('id')}): "
                f"no {'shorter' if factor < 1 else 'longer'} duration available"
            )
        note_value_el.text = new
    print(f"  {direction} {len(rhythms)} rhythm definitions")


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


def _split_measures(root):
    """Split each measure into two equal halves.

    This is the inverse of _merge_measure_pairs. Each voice's beat list is
    divided in half; new Bar, Voice, and MasterBar elements are created for
    the second half.
    """
    raise NotImplementedError(
        "Splitting measures (doubling tempo) for GP7 is not yet implemented"
    )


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
        _scale_rhythms(root, factor)
        _scale_tempo(root, factor)

        if factor < 1:
            _merge_measure_pairs(root)
        elif factor > 1:
            _split_measures(root)

        _write_gp_archive(tree, gpif_path, tmpdir, output_path)

    print(f"\nDone! Written to: {output_path}")
