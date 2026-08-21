# Nyquist

Rescale the musical tempo of scores by adjusting note durations and merging/splitting measures.

Named after the [Nyquist theorem](https://en.wikipedia.org/wiki/Nyquist%E2%80%93Shannon_sampling_theorem) — because halving the tempo is like halving the sampling rate.

## What it does

Some score transcriptions are notated at double the "real" tempo (e.g. 160 BPM instead of 80 BPM), or in the wrong meter (6/8 for music that is really 4/4), making the notation harder to read. Nyquist fixes this by:

1. **Scaling all note durations** — quarter notes become eighths, or eighths become triplets, as the target meter requires.
2. **Merging every N measures into one** — so the content that was spread across N bars now fits in one bar at the correct tempo.
3. **Scaling the tempo marking** — 160 BPM → 80 BPM.

The reverse (doubling) is planned but not yet implemented.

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
