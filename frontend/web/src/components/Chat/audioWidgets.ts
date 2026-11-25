/**
 * Audio synthesis helper for interactive chat widgets (Feature 12).
 * Uses Tone.js PolySynth to audition chords, arpeggios, and progressions
 * on-demand without interrupting background song playback.
 */

const NOTE_BASE_MIDI: Record<string, number> = {
  C: 60,
  "C#": 61,
  Db: 61,
  D: 62,
  "D#": 63,
  Eb: 63,
  E: 64,
  F: 65,
  "F#": 66,
  Gb: 66,
  G: 67,
  "G#": 68,
  Ab: 68,
  A: 69,
  "A#": 70,
  Bb: 70,
  B: 71,
};

const PITCH_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"];

export function midiToNote(m: number): string {
  const oct = Math.floor(m / 12) - 1;
  const name = PITCH_NAMES[((m % 12) + 12) % 12];
  return `${name}${oct}`;
}

export function parseChordName(chord: string): { root: string; quality: string; bass?: string } {
  const clean = chord.trim();
  const slashIdx = clean.indexOf("/");
  let main = clean;
  let bass: string | undefined = undefined;
  if (slashIdx !== -1) {
    main = clean.slice(0, slashIdx);
    bass = clean.slice(slashIdx + 1);
  }
  const match = main.match(/^([A-G][b#]?)(.*)$/);
  if (!match) return { root: "C", quality: "", bass };
  return { root: match[1], quality: match[2], bass };
}

export function chordIntervals(quality: string): number[] {
  const q = quality.toLowerCase();
  if (/m7b5|ø|min7b5/.test(q)) return [0, 3, 6, 10];
  if (/dim7|°7|o7/.test(q)) return [0, 3, 6, 9];
  if (/dim|°|o(?![a-z])/.test(q)) return [0, 3, 6];
  if (/aug|\+/.test(q)) return [0, 4, 8];
  if (/sus2/.test(q)) return [0, 2, 7];
  if (/sus4|sus/.test(q)) return [0, 5, 7];
  if (/maj9|m9|9/.test(q)) {
    const isMinor = /m(?!aj)/.test(q);
    const isMaj = /maj/.test(q);
    return isMinor ? [0, 3, 7, 10, 14] : isMaj ? [0, 4, 7, 11, 14] : [0, 4, 7, 10, 14];
  }
  if (/maj7|m7|7/.test(q)) {
    if (/maj7|m7\+|Δ/.test(q)) return [0, 4, 7, 11];
    if (/m7|min7|-7/.test(q)) return [0, 3, 7, 10];
    return [0, 4, 7, 10]; // dominant 7
  }
  if (/m(?!aj)|min|-/.test(q)) return [0, 3, 7]; // minor triad
  return [0, 4, 7]; // major triad
}

export function chordToNotes(chordName: string): string[] {
  const { root, quality, bass } = parseChordName(chordName);
  const base = NOTE_BASE_MIDI[root];
  if (base == null) return [];
  const intervals = chordIntervals(quality);
  const notes = intervals.map((intv) => midiToNote(base + intv));

  // If there's an explicit slash bass note, prepend bass note in octave 3
  if (bass && NOTE_BASE_MIDI[bass] != null) {
    const bassMidi = NOTE_BASE_MIDI[bass] - 12; // Octave 3 bass
    const bassNote = midiToNote(bassMidi);
    if (!notes.includes(bassNote)) {
      notes.unshift(bassNote);
    }
  }
  return notes;
}

// Client-side Tone.js references
let toneModule: typeof import("tone") | null = null;
let sharedSynth: import("tone").PolySynth | null = null;

async function getTone(): Promise<typeof import("tone") | null> {
  if (typeof window === "undefined") return null;
  if (!toneModule) {
    toneModule = await import("tone");
  }
  return toneModule;
}

export async function getSharedSynth(): Promise<{
  tone: typeof import("tone");
  synth: import("tone").PolySynth;
} | null> {
  const tone = await getTone();
  if (!tone) return null;
  // Guard against environments without WebAudio AudioParam support (e.g. jsdom unit tests)
  if (typeof window !== "undefined" && typeof window.AudioParam === "undefined") {
    return null;
  }
  if (!sharedSynth) {
    try {
      sharedSynth = new tone.PolySynth(tone.Synth, {
        oscillator: { type: "triangle" },
        envelope: { attack: 0.02, decay: 0.25, sustain: 0.35, release: 0.8 },
      }).toDestination();
      sharedSynth.volume.value = -6; // safe headroom
    } catch {
      return null;
    }
  }
  return { tone, synth: sharedSynth };
}

/**
 * Audition a chord simultaneously using Tone.js PolySynth.
 */
export async function auditionChord(chordName: string, duration = "2n"): Promise<void> {
  try {
    const res = await getSharedSynth();
    if (!res) return;
    const { tone, synth } = res;
    await tone.start();
    const notes = chordToNotes(chordName);
    if (!notes.length) return;
    synth.triggerAttackRelease(notes, duration);
  } catch (err) {
    console.warn("Failed to audition chord:", err);
  }
}

/**
 * Audition a chord as an upward arpeggio for richer instrument feel.
 */
export async function auditionArpeggio(
  chordName: string,
  noteDuration = "8n",
  stepSec = 0.09
): Promise<void> {
  try {
    const res = await getSharedSynth();
    if (!res) return;
    const { tone, synth } = res;
    await tone.start();
    const notes = chordToNotes(chordName);
    if (!notes.length) return;
    const now = tone.now();
    notes.forEach((note, i) => {
      synth.triggerAttackRelease(note, noteDuration, now + i * stepSec);
    });
  } catch (err) {
    console.warn("Failed to audition arpeggio:", err);
  }
}

/**
 * Audition a chord progression sequentially.
 */
export async function auditionProgression(
  chords: string[],
  chordDurationSec = 0.7,
  onStep?: (chordIndex: number) => void
): Promise<void> {
  try {
    const res = await getSharedSynth();
    if (!res) return;
    const { tone, synth } = res;
    await tone.start();
    const now = tone.now();
    chords.forEach((chord, i) => {
      const notes = chordToNotes(chord);
      if (notes.length) {
        synth.triggerAttackRelease(notes, `${chordDurationSec * 0.85}`, now + i * chordDurationSec);
      }
      if (onStep) {
        setTimeout(() => onStep(i), i * chordDurationSec * 1000);
      }
    });
    if (onStep) {
      setTimeout(() => onStep(-1), chords.length * chordDurationSec * 1000);
    }
  } catch (err) {
    console.warn("Failed to audition progression:", err);
  }
}
