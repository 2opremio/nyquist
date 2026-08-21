# Nyquist

Rescale the musical tempo of scores by adjusting note durations and merging/splitting measures.

Named after the [Nyquist theorem](https://en.wikipedia.org/wiki/Nyquist%E2%80%93Shannon_sampling_theorem) — because halving the tempo is like halving the sampling rate.

## What it does

Some score transcriptions are notated at double the "real" tempo (e.g. 160 BPM instead of 80 BPM), making the notation harder to read. Nyquist fixes this by:

1. **Halving all note durations** — quarter notes become eighths, eighth-note triplets become sixteenth-note triplets, etc.
2. **Merging every two measures into one** — so the content that was spread across two fast bars now fits in one bar at the correct tempo.
3. **Halving the tempo marking** — 160 BPM → 80 BPM.

The reverse (doubling) is planned but not yet implemented.

## Regrouping into a different meter

Halving is one case of reading N measures as one measure of a different time
signature. A 6/8 score that is really in 4/4 is two 6/8 bars per 4/4 bar, with
each original eighth becoming a triplet.

Everything follows from `scale = target_meter / (N * source_meter)`:

1. **Scaling note durations** — a power-of-two scale shifts note values; anything else adds a tuplet (2 × 6/8 into 4/4 is 2/3, so a 3:2 triplet). Existing tuplets are composed, not replaced.
2. **Merging every N measures into one** — a trailing group shorter than N gets a shorter signature, so a leftover 6/8 bar becomes 2/4.
3. **Scaling the tempo marking** — 140 BPM at 2/3 → 93 BPM.

Halving is this with the meter unchanged and N=2, giving `scale = 1/2`.

Scores mixing time signatures are refused. Guitar Pro stores tempo as an
integer, so scales that don't divide evenly drift slightly (93, not 93.33).

## Supported formats

| Format | Extension | Status |
|---|---|---|
| Guitar Pro 7/8 | `.gp` | ✅ Supported |
| MusicXML | `.musicxml` | 🔜 Planned |
| MuseScore | `.mscz` | 🔜 Planned |

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Usage

```bash
# Halve tempo: process a single file
python -m nyquist --halve song.gp output/

# Halve tempo: process all .gp files in a directory
python -m nyquist --halve ./input_dir/ ./output_dir/

# Double tempo (not yet implemented)
python -m nyquist --double song.gp output/

# Regroup: read a 6/8 score as 4/4, two bars at a time (durations become triplets)
python -m nyquist --time 4/4 song.gp output/

# Regroup: four bars of 3/4 into one 4/4 bar
python -m nyquist --time 4/4 --merge 4 song.gp output/

# Regroup: 6/8 as 3/4, one bar at a time (no duration change)
python -m nyquist --time 3/4 --merge 1 song.gp output/
```

`--merge` defaults to 2. The source meter is read from the file.

Input files are never modified. Output files are written to the specified output directory, preserving the original filename.
