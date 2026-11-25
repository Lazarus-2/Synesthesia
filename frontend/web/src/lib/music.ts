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

// Scriabin Color Mapping
export const SCRIABIN_COLORS: Record<string, string> = {
  "C": "#FF0000", "G": "#FF7F00", "D": "#FFFF00", "A": "#00FF00",
  "E": "#00BFFF", "B": "#0000FF", "F#": "#4B0082", "C#": "#8B00FF",
  "G#": "#D8BFD8", "D#": "#FFC0CB", "A#": "#708090", "F": "#8B0000"
};

// Dark-Mode Clamped Viridis Palette (L* >= 40.0) ensuring all 12 pitch classes achieve CR >= 3.0:1 against #0f131e
export const CLAMPED_VIRIDIS_PALETTE: string[] = [
  "#8b5cf6", "#3b82f6", "#10b981", "#eab308",
  "#f97316", "#ef4444", "#06b6d4", "#84cc16",
  "#ec4899", "#14b8a6", "#6366f1", "#a855f7"
];

export const VIRIDIS_COLORS: Record<string, string> = {
  "C": "#8b5cf6",
  "C#": "#3b82f6",
  "D": "#10b981",
  "D#": "#eab308",
  "E": "#f97316",
  "F": "#ef4444",
  "F#": "#06b6d4",
  "G": "#84cc16",
  "G#": "#ec4899",
  "A": "#14b8a6",
  "A#": "#6366f1",
  "B": "#a855f7"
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
  if (chord.includes("dim")) return "◆";
  if (chord.includes("aug")) return "★";
  if (chord.includes("maj7")) return "✦";
  if (chord.includes("7")) return "■";
  if (chord.includes("m") || chord.includes("min")) return "▲";
  return "●";
}

export function getChordColor(chord: string, palette: "scriabin" | "viridis" = "scriabin"): string {
  if (!chord || chord === "N.C." || chord === "N") return "#1A1A1A";
  const match = chord.match(/^([A-G][b#]?)/);
  if (!match) return palette === "viridis" ? "#8b5cf6" : "#8B5CF6";
  let root = match[1];
  if (root.endsWith("b") && FLAT_TO_SHARP[root]) root = FLAT_TO_SHARP[root];
  const colors = palette === "viridis" ? VIRIDIS_COLORS : SCRIABIN_COLORS;
  return colors[root] || (palette === "viridis" ? "#8b5cf6" : "#8B5CF6");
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
  if (!voicesA || !voicesB || voicesA.length === 0 || voicesB.length === 0) {
    return { score: 0, displacements: [], commonTones: [] };
  }

  const n = Math.max(voicesA.length, voicesB.length);
  const commonTones = voicesA.filter((v) => voicesB.includes(v));

  const aSorted = [...voicesA].sort((x, y) => x - y);
  const bSorted = [...voicesB].sort((x, y) => x - y);

  // If cardinalities differ, pad by root doubling
  while (aSorted.length < n) aSorted.push(aSorted[0]);
  while (bSorted.length < n) bSorted.push(bSorted[0]);

  // Hungarian minimum weight matching in bipartite graph
  // For 1D monotonic pitches, sorting both arrays gives the globally optimal minimal sum of absolute differences!
  const displacements: number[] = [];
  let sumDisp = 0;

  for (let i = 0; i < n; i++) {
    const d = bSorted[i] - aSorted[i];
    displacements.push(d);
    sumDisp += Math.abs(d);
  }

  const rawScore = 100 * (1 - sumDisp / (12 * n));
  const score = Math.max(0, Math.round(rawScore * 10) / 10);
  return { score, displacements, commonTones };
}

