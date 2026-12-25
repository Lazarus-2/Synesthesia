export const NOTES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"];
export const FLAT_TO_SHARP: Record<string, string> = {
  "Db": "C#", "Eb": "D#", "Gb": "F#", "Ab": "G#", "Bb": "A#"
};

function shiftRoot(root: string, semitones: number): string | null {
  let r = root;
  if (r.endsWith("b") && FLAT_TO_SHARP[r]) r = FLAT_TO_SHARP[r];
  const idx = NOTES.indexOf(r.toUpperCase());
  if (idx === -1) return null;
  const newIdx = (idx + semitones + 12 * 12) % 12;
  return NOTES[newIdx];
}

export function transposeChord(chord: string, semitones: number): string {
  if (!chord || semitones === 0) return chord;
  if (chord === "N.C." || chord === "N") return chord;

  // Handle slash chords (e.g. "G/B") by transposing both root and bass.
  const slashIdx = chord.indexOf("/");
  if (slashIdx !== -1) {
    const left = transposeChord(chord.slice(0, slashIdx), semitones);
    const right = transposeChord(chord.slice(slashIdx + 1), semitones);
    return `${left}/${right}`;
  }

  const match = chord.match(/^([A-G][b#]?)(.*)$/);
  if (!match) return chord;

  const newRoot = shiftRoot(match[1], semitones);
  if (newRoot === null) return chord;

  return newRoot + match[2];
}

export type PaletteMode = "scriabin" | "okabe_ito" | "viridis";

// Scriabin Color Mapping
export const SCRIABIN_COLORS: Record<string, string> = {
  "C": "#FF0000", "G": "#FF7F00", "D": "#FFFF00", "A": "#00FF00",
  "E": "#00BFFF", "B": "#0000FF", "F#": "#4B0082", "C#": "#8B00FF",
  "G#": "#D8BFD8", "D#": "#FFC0CB", "A#": "#708090", "F": "#8B0000"
};

// Okabe-Ito Color Universal Design (CUD) Palette (all 12 pitch classes CR >= 3.09:1 & L* >= 40 against #0f131e)
export const OKABE_ITO_PALETTE: string[] = [
  "#E69F00", // Orange
  "#56B4E9", // Sky Blue
  "#009E73", // Bluish Green
  "#F0E442", // Yellow
  "#0072B2", // Blue
  "#D55E00", // Vermilion
  "#CC79A7", // Reddish Purple
  "#70B77E", // Sage Teal
  "#38BDF8", // Cyan Blue
  "#F59E0B", // Amber
  "#94A3B8", // Neutral Slate
  "#E082B8", // Rose Magenta
];

export const OKABE_ITO_COLORS: Record<string, string> = {
  "C": "#E69F00",
  "C#": "#56B4E9",
  "D": "#009E73",
  "D#": "#F0E442",
  "E": "#0072B2",
  "F": "#D55E00",
  "F#": "#CC79A7",
  "G": "#70B77E",
  "G#": "#38BDF8",
  "A": "#F59E0B",
  "A#": "#94A3B8",
  "B": "#E082B8",
};

// True Perceptually Uniform Dark-Mode Clamped Viridis Palette (L* >= 40.0, CR >= 3.09:1 against #0f131e)
// Sampled monotonically along matplotlib's Viridis curve from t=0.35 (#31688e) to t=1.00 (#fde725).
export const CLAMPED_VIRIDIS_PALETTE: string[] = [
  "#31688e", "#2c728e", "#26828e", "#21918c",
  "#1fa187", "#2fb47c", "#4ac16d", "#6ece58",
  "#95d840", "#b5de2b", "#dae319", "#fde725",
];

export const VIRIDIS_COLORS: Record<string, string> = {
  "C": "#31688e",
  "C#": "#2c728e",
  "D": "#26828e",
  "D#": "#21918c",
  "E": "#1fa187",
  "F": "#2fb47c",
  "F#": "#4ac16d",
  "G": "#6ece58",
  "G#": "#95d840",
  "A": "#b5de2b",
  "A#": "#dae319",
  "B": "#fde725",
};

// Color science & WCAG 2.2 Relative Luminance and Non-Text Contrast (SC 1.4.11)
export const DARK_SURFACE_HEX = "#0f131e";
export const MIN_BORDER_LUMINANCE = 0.120; // Threshold guaranteeing CR >= 3.0:1 against #0f131e (L_bg = 0.00661)
export const CONTRAST_FALLBACK_HEX = "#64748b"; // Tailwind Slate-500 (L = 0.172, CR = 3.89:1)

export function hexToRgb(hex: string): [number, number, number] {
  const clean = hex.replace("#", "");
  const r = parseInt(clean.substring(0, 2), 16) || 0;
  const g = parseInt(clean.substring(2, 4), 16) || 0;
  const b = parseInt(clean.substring(4, 6), 16) || 0;
  return [r, g, b];
}

export function rgbToHex(r: number, g: number, b: number): string {
  const clamp = (v: number) => Math.min(255, Math.max(0, Math.round(v)));
  const toHex = (v: number) => clamp(v).toString(16).padStart(2, "0");
  return `#${toHex(r)}${toHex(g)}${toHex(b)}`;
}

export function sRgbToLinear(c: number): number {
  const s = c / 255;
  return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
}

export function linearToSRgb(val: number): number {
  const s = val <= 0.0031308 ? val * 12.92 : 1.055 * Math.pow(val, 1.0 / 2.4) - 0.055;
  return Math.min(255, Math.max(0, Math.round(s * 255)));
}

export function getRelativeLuminance(r: number, g: number, b: number): number {
  const [sR, sG, sB] = [sRgbToLinear(r), sRgbToLinear(g), sRgbToLinear(b)];
  return 0.2126 * sR + 0.7152 * sG + 0.0722 * sB;
}

/** Compute CIELAB perceptual lightness L* in [0, 100] from hex color. */
export function getCielabLightness(hex: string): number {
  const [r, g, b] = hexToRgb(hex);
  const y = getRelativeLuminance(r, g, b); // Y in [0, 1] under D65 sRGB
  const fy = y > 0.008856 ? Math.cbrt(y) : 7.787 * y + 16 / 116;
  return 116 * fy - 16;
}

export function computeContrastRatio(hex1: string, hex2: string): number {
  const lum1 = getRelativeLuminance(...hexToRgb(hex1));
  const lum2 = getRelativeLuminance(...hexToRgb(hex2));
  const lighter = Math.max(lum1, lum2);
  const darker = Math.min(lum1, lum2);
  return (lighter + 0.05) / (darker + 0.05);
}

export function getAccessibleBorderColor(chordHex: string, fallback = CONTRAST_FALLBACK_HEX): string {
  const [r, g, b] = hexToRgb(chordHex);
  const lum = getRelativeLuminance(r, g, b);
  return lum >= MIN_BORDER_LUMINANCE ? chordHex : fallback;
}

export function ensureBorderContrast(
  hexColor: string,
  minLuminance = MIN_BORDER_LUMINANCE,
  fallback = CONTRAST_FALLBACK_HEX
): string {
  if (!hexColor.startsWith("#")) return fallback;
  const [r, g, b] = hexToRgb(hexColor);
  const lum = getRelativeLuminance(r, g, b);
  if (lum >= minLuminance) return hexColor;
  return fallback;
}

// Geometric Shape Glyphs for WCAG 2.2 Dual-Encoding (Color + Shape)
export const HARMONIC_GLYPHS: Record<string, string> = {
  tonic: "●",
  supertonic: "■",
  mediant: "◆",
  subdominant: "■",
  dominant: "▲",
  submediant: "◆",
  leading_tone: "▲",
  secondary_dominant: "★",
  chromatic: "✦",
};

export function getHarmonicGlyph(fn: string): string {
  return HARMONIC_GLYPHS[fn] || "•";
}

export function getChordGlyph(chord: string): string {
  if (!chord || chord === "N.C." || chord === "N") return "•";
  const parsed = parseChordSymbol(chord);
  if (parsed.quality === "dim" || parsed.quality === "dim7" || parsed.quality === "m7b5") return "◆";
  if (parsed.quality === "aug") return "★";
  if (parsed.quality === "maj7" || parsed.quality === "minmaj7") return "✦";
  if (parsed.quality === "7" || parsed.quality === "9") return "■";
  if (parsed.quality === "min" || parsed.quality === "min7" || parsed.quality === "min6") return "▲";
  return "●";
}

export function getChordColor(chord: string, palette: PaletteMode = "scriabin"): string {
  if (!chord || chord === "N.C." || chord === "N") return "#1A1A1A";
  const match = chord.match(/^([A-G][b#]?)/);
  if (!match) {
    if (palette === "viridis") return VIRIDIS_COLORS["C"];
    if (palette === "okabe_ito") return OKABE_ITO_COLORS["C"];
    return "#8B5CF6";
  }
  let root = match[1];
  if (root.endsWith("b") && FLAT_TO_SHARP[root]) root = FLAT_TO_SHARP[root];
  const colors =
    palette === "viridis"
      ? VIRIDIS_COLORS
      : palette === "okabe_ito"
      ? OKABE_ITO_COLORS
      : SCRIABIN_COLORS;
  return colors[root] || (palette === "viridis" ? VIRIDIS_COLORS["C"] : palette === "okabe_ito" ? OKABE_ITO_COLORS["C"] : "#8B5CF6");
}

// ============================================================================
// Chord Quality & Slash-Inversion Parsing Helpers
// ============================================================================

export type ChordQuality =
  | "maj"
  | "min"
  | "dim"
  | "dim7"
  | "m7b5"
  | "aug"
  | "sus2"
  | "sus4"
  | "7"
  | "maj7"
  | "min7"
  | "minmaj7"
  | "6"
  | "min6"
  | "9"
  | "add9"
  | "none";

export interface ParsedChord {
  raw: string;
  root: string;
  bass: string | null;
  quality: ChordQuality;
  intervals: number[];
  pitchClasses: string[];
  isSlash: boolean;
}

function normalizeNoteName(rawNote: string): string | null {
  const m = rawNote.trim().match(/^([A-Ga-g])([#b]?)$/);
  if (!m) return null;
  const note = m[1].toUpperCase() + (m[2] || "");
  return FLAT_TO_SHARP[note] ?? note;
}

/**
 * Parse a chord symbol including dim, aug, sus2, sus4, m7b5, 7/maj7/min7, and X/Y slash chords.
 */
export function parseChordSymbol(chord: string): ParsedChord {
  const trimmed = (chord || "").trim();
  if (!trimmed || trimmed === "N.C." || trimmed === "N") {
    return {
      raw: trimmed,
      root: "N",
      bass: null,
      quality: "none",
      intervals: [],
      pitchClasses: [],
      isSlash: false,
    };
  }

  let body = trimmed;
  let bass: string | null = null;
  const slashIdx = trimmed.indexOf("/");
  if (slashIdx !== -1) {
    body = trimmed.slice(0, slashIdx).trim();
    bass = normalizeNoteName(trimmed.slice(slashIdx + 1));
  }

  const match = body.match(/^([A-Ga-g][#b]?)(.*)$/);
  if (!match) {
    return {
      raw: trimmed,
      root: "C",
      bass,
      quality: "maj",
      intervals: [0, 4, 7],
      pitchClasses: ["C", "E", "G"],
      isSlash: bass !== null,
    };
  }

  const root = normalizeNoteName(match[1]) ?? "C";
  const rootIdx = NOTES.indexOf(root);
  const suffix = (match[2] || "").trim().toLowerCase();

  let quality: ChordQuality = "maj";
  let intervals: number[] = [0, 4, 7];

  if (suffix.startsWith("m7b5") || suffix.startsWith("min7b5") || suffix.includes("ø")) {
    quality = "m7b5";
    intervals = [0, 3, 6, 10];
  } else if (suffix.startsWith("dim7") || suffix === "°7" || suffix === "o7") {
    quality = "dim7";
    intervals = [0, 3, 6, 9];
  } else if (suffix.startsWith("dim") || suffix === "°" || suffix === "o") {
    quality = "dim";
    intervals = [0, 3, 6];
  } else if (suffix.startsWith("aug") || suffix.startsWith("+")) {
    quality = "aug";
    intervals = [0, 4, 8];
  } else if (suffix.startsWith("sus2")) {
    quality = "sus2";
    intervals = [0, 2, 7];
  } else if (suffix.startsWith("sus4") || suffix === "sus") {
    quality = "sus4";
    intervals = [0, 5, 7];
  } else if (suffix.startsWith("minmaj7") || suffix.startsWith("mmaj7")) {
    quality = "minmaj7";
    intervals = [0, 3, 7, 11];
  } else if (suffix.startsWith("maj7") || suffix.startsWith("ma7") || suffix.startsWith("Δ7")) {
    quality = "maj7";
    intervals = [0, 4, 7, 11];
  } else if (suffix.startsWith("m7") || suffix.startsWith("min7")) {
    quality = "min7";
    intervals = [0, 3, 7, 10];
  } else if (suffix.startsWith("m6") || suffix.startsWith("min6")) {
    quality = "min6";
    intervals = [0, 3, 7, 9];
  } else if (suffix.startsWith("6")) {
    quality = "6";
    intervals = [0, 4, 7, 9];
  } else if (suffix.startsWith("add9")) {
    quality = "add9";
    intervals = [0, 4, 7, 2];
  } else if (suffix.startsWith("9")) {
    quality = "9";
    intervals = [0, 4, 7, 10, 2];
  } else if (suffix.startsWith("7")) {
    quality = "7";
    intervals = [0, 4, 7, 10];
  } else if (suffix.startsWith("min") || (suffix.startsWith("m") && !suffix.startsWith("maj"))) {
    quality = "min";
    intervals = [0, 3, 7];
  }

  const pitchClasses = intervals.map((iv) => NOTES[(rootIdx + iv) % 12]);
  if (bass && !pitchClasses.includes(bass)) {
    pitchClasses.unshift(bass);
  }

  return {
    raw: trimmed,
    root,
    bass,
    quality,
    intervals,
    pitchClasses,
    isSlash: bass !== null,
  };
}

export function getChordPitchClasses(chord: string): {
  root: string;
  bass: string | null;
  pcs: string[];
} {
  const parsed = parseChordSymbol(chord);
  return { root: parsed.root, bass: parsed.bass, pcs: parsed.pitchClasses };
}

// ============================================================================
// Spatial Instrument Pedagogy & Voice Leading Calculations (Feature 11)
// ============================================================================

export const GUITAR_TUNINGS: Record<string, { name: string; notes: number[] }> = {
  standard: { name: "Standard (EADGBE)", notes: [64, 59, 55, 50, 45, 40] },
  drop_d: { name: "Drop D (DADGBE)", notes: [64, 59, 55, 50, 45, 38] },
  dadgad: { name: "DADGAD", notes: [62, 57, 55, 50, 45, 38] },
  open_d: { name: "Open D (DADF#AD)", notes: [62, 57, 54, 50, 45, 38] },
  open_g: { name: "Open G (DGDGBD)", notes: [62, 59, 55, 50, 43, 38] },
  half_step_down: { name: "Half Step Down (EbAbDbGbBbEb)", notes: [63, 58, 54, 49, 44, 39] },
};

export const CAGED_BOXES: Record<string, { name: string; minFret: number; maxFret: number }> = {
  C: { name: "C Shape", minFret: 0, maxFret: 3 },
  A: { name: "A Shape", minFret: 4, maxFret: 7 },
  G: { name: "G Shape", minFret: 7, maxFret: 10 },
  E: { name: "E Shape", minFret: 9, maxFret: 12 },
  D: { name: "D Shape", minFret: 12, maxFret: 15 },
};

/** Standard guitar fret pitch derivation: Pitch(s, f) = T_s + f */
export function getGuitarPitch(stringIdx: number, fret: number, tuning: number[] = GUITAR_TUNINGS.standard.notes): number {
  return (tuning[stringIdx] ?? 40) + fret;
}

/** Calculate fret distance from nut based on scale length (default 648 mm) */
export function calculateFretWidth(fret: number, scaleLength: number = 648): number {
  return scaleLength * (1 - Math.pow(2, -fret / 12));
}

export interface VoiceLeadingArrow {
  fromMidi: number;
  toMidi: number;
  semitones: number;
  direction: "common" | "step_up" | "step_down" | "leap";
  isStepwise: boolean;
}

/**
 * Solve minimum-weight bipartite matching (Hungarian / Jonker-Volgenant O(N^3))
 * for an N x N cost matrix, returning assignment `colForRow[i]`.
 */
function hungarianMinAssignment(cost: number[][]): number[] {
  const n = cost.length;
  if (n === 0) return [];
  const u = new Array<number>(n + 1).fill(0);
  const v = new Array<number>(n + 1).fill(0);
  const p = new Array<number>(n + 1).fill(0);
  const way = new Array<number>(n + 1).fill(0);

  for (let i = 1; i <= n; i++) {
    p[0] = i;
    let j0 = 0;
    const minv = new Array<number>(n + 1).fill(Infinity);
    const used = new Array<boolean>(n + 1).fill(false);

    do {
      used[j0] = true;
      const i0 = p[j0];
      let delta = Infinity;
      let j1 = 0;
      for (let j = 1; j <= n; j++) {
        if (!used[j]) {
          const cur = cost[i0 - 1][j - 1] - u[i0] - v[j];
          if (cur < minv[j]) {
            minv[j] = cur;
            way[j] = j0;
          }
          if (minv[j] < delta) {
            delta = minv[j];
            j1 = j;
          }
        }
      }
      for (let j = 0; j <= n; j++) {
        if (used[j]) {
          u[p[j]] += delta;
          v[j] -= delta;
        } else {
          minv[j] -= delta;
        }
      }
      j0 = j1;
    } while (p[j0] !== 0);

    do {
      const j1 = way[j0];
      p[j0] = p[j1];
      j0 = j1;
    } while (j0 !== 0);
  }

  const result = new Array<number>(n).fill(0);
  for (let j = 1; j <= n; j++) {
    if (p[j] > 0) {
      result[p[j] - 1] = j - 1;
    }
  }
  return result;
}

/**
 * Compute optimal Hungarian bipartite voice-leading arrows & smoothness score
 * between two MIDI pitch voicings, classifying stepwise (+1/+2, -1/-2) vs leap (>2)
 * transitions and common tones.
 */
export function solveVoiceLeadingArrows(voicesA: number[], voicesB: number[]): {
  score: number;
  arrows: VoiceLeadingArrow[];
  displacements: number[];
  commonTones: number[];
} {
  if (!voicesA || !voicesB || voicesA.length === 0 || voicesB.length === 0) {
    return { score: 0, arrows: [], displacements: [], commonTones: [] };
  }

  const commonTones = voicesA.filter((v) => voicesB.includes(v));
  const aSorted = [...voicesA].sort((x, y) => x - y);
  const bSorted = [...voicesB].sort((x, y) => x - y);
  const n = Math.max(aSorted.length, bSorted.length);

  while (aSorted.length < n) aSorted.push(aSorted[0]);
  while (bSorted.length < n) bSorted.push(bSorted[0]);

  const cost: number[][] = Array.from({ length: n }, (_, i) =>
    Array.from({ length: n }, (_, j) => Math.abs(bSorted[j] - aSorted[i]))
  );
  const assignment = hungarianMinAssignment(cost);

  const arrows: VoiceLeadingArrow[] = [];
  const displacements: number[] = [];
  let sumDisp = 0;

  for (let i = 0; i < n; i++) {
    const fromMidi = aSorted[i];
    const toMidi = bSorted[assignment[i]];
    const semitones = toMidi - fromMidi;
    const absSemitones = Math.abs(semitones);
    displacements.push(semitones);
    sumDisp += absSemitones;

    let direction: VoiceLeadingArrow["direction"] = "leap";
    if (semitones === 0) direction = "common";
    else if (semitones > 0 && absSemitones <= 2) direction = "step_up";
    else if (semitones < 0 && absSemitones <= 2) direction = "step_down";

    arrows.push({
      fromMidi,
      toMidi,
      semitones,
      direction,
      isStepwise: absSemitones >= 1 && absSemitones <= 2,
    });
  }

  const rawScore = 100 * (1 - sumDisp / (12 * n));
  const score = Math.max(0, Math.round(rawScore * 10) / 10);
  return { score, arrows, displacements, commonTones };
}

/**
 * Hungarian Bipartite Matching for Voice Leading & Smoothness Score
 *
 * Evaluates voice-leading displacement between two consecutive voicings V_A and V_B.
 * Solves the optimal 1-to-1 matching minimizing total semitone displacement.
 * Clamps Smoothness Score to [0.0%, 100.0%].
 */
export function computeSmoothnessScore(voicesA: number[], voicesB: number[]): {
  score: number;
  displacements: number[];
  commonTones: number[];
} {
  const { score, displacements, commonTones } = solveVoiceLeadingArrows(voicesA, voicesB);
  return { score, displacements, commonTones };
}

