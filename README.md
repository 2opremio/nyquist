# Nyquist

Rescale the musical tempo of scores by adjusting note durations and merging/splitting measures.

Named after the [Nyquist theorem](https://en.wikipedia.org/wiki/Nyquist%E2%80%93Shannon_sampling_theorem) — because halving the tempo is like halving the sampling rate.

## What it does

Some score transcriptions are notated at double the "real" tempo (e.g. 160 BPM instead of 80 BPM), making the notation harder to read. Nyquist fixes this by:

1. **Halving all note durations** — quarter notes become eighths, eighth-note triplets become sixteenth-note triplets, etc.
2. **Merging every two measures into one** — so the content that was spread across two fast bars now fits in one bar at the correct tempo.
3. **Halving the tempo marking** — 160 BPM → 80 BPM.

The inverse (`--double`) is also supported: note durations are lengthened (eighth → quarter), each measure is split into two, and the tempo is doubled.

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

# Double tempo
python -m nyquist --double song.gp output/
```

Input files are never modified. Output files are written to the specified output directory, preserving the original filename.
