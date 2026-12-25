import { describe, it, expect } from "vitest";
import {
  NOTES,
  transposeChord,
  SCRIABIN_COLORS,
  OKABE_ITO_COLORS,
  OKABE_ITO_PALETTE,
  VIRIDIS_COLORS,
  CLAMPED_VIRIDIS_PALETTE,
  DARK_SURFACE_HEX,
  MIN_BORDER_LUMINANCE,
  CONTRAST_FALLBACK_HEX,
  hexToRgb,
  rgbToHex,
  getRelativeLuminance,
  getCielabLightness,
  computeContrastRatio,
  getAccessibleBorderColor,
  ensureBorderContrast,
  getChordColor,
  getHarmonicGlyph,
  getChordGlyph,
} from "../lib/music";

describe("Music Library — WCAG 2.2 Non-Text Contrast & Color Science", () => {
  describe("Color Conversion & Luminance Primitives", () => {
    it("converts hex to RGB channels correctly", () => {
      expect(hexToRgb("#000000")).toEqual([0, 0, 0]);
      expect(hexToRgb("#FFFFFF")).toEqual([255, 255, 255]);
      expect(hexToRgb("#0f131e")).toEqual([15, 19, 30]);
      expect(hexToRgb("#FF0000")).toEqual([255, 0, 0]);
    });

    it("converts RGB channels back to hex", () => {
      expect(rgbToHex(0, 0, 0)).toBe("#000000");
      expect(rgbToHex(255, 255, 255)).toBe("#ffffff");
      expect(rgbToHex(15, 19, 30)).toBe("#0f131e");
      expect(rgbToHex(255, 0, 0)).toBe("#ff0000");
    });

    it("calculates accurate sRGB linear transfer and relative luminance", () => {
      expect(getRelativeLuminance(0, 0, 0)).toBe(0.0);
      expect(getRelativeLuminance(255, 255, 255)).toBeCloseTo(1.0, 5);

      const darkSurfaceLum = getRelativeLuminance(...hexToRgb(DARK_SURFACE_HEX));
      expect(darkSurfaceLum).toBeGreaterThan(0.005);
      expect(darkSurfaceLum).toBeLessThan(0.010);
    });

    it("computes WCAG contrast ratio between standard extremes", () => {
      const crBW = computeContrastRatio("#ffffff", "#000000");
      expect(crBW).toBeCloseTo(21.0, 1);

      const crSelf = computeContrastRatio("#0f131e", "#0f131e");
      expect(crSelf).toBeCloseTo(1.0, 2);
    });
  });

  describe("WCAG 2.2 SC 1.4.11 Non-Text Contrast Floor (CR >= 3.0:1)", () => {
    it("identifies dark Scriabin hues (F#, B, F) that fail the 0.120 luminance threshold", () => {
      const darkHues = ["#4B0082", "#0000FF", "#8B0000"];
      for (const hex of darkHues) {
        const [r, g, b] = hexToRgb(hex);
        const lum = getRelativeLuminance(r, g, b);
        expect(lum).toBeLessThan(MIN_BORDER_LUMINANCE);
      }
    });

    it("guarantees getAccessibleBorderColor returns high-contrast fallback for dark hues", () => {
      const darkHues = ["#4B0082", "#0000FF", "#8B0000"];
      for (const hex of darkHues) {
        const border = getAccessibleBorderColor(hex);
        expect(border).toBe(CONTRAST_FALLBACK_HEX);
        const cr = computeContrastRatio(border, DARK_SURFACE_HEX);
        expect(cr).toBeGreaterThanOrEqual(3.0);
      }
    });

    it("preserves high-luminance chord hues without falling back", () => {
      const brightHues = ["#FFFF00", "#00FF00", "#FF7F00", "#00BFFF"];
      for (const hex of brightHues) {
        const border = getAccessibleBorderColor(hex);
        expect(border).toBe(hex);
        const cr = computeContrastRatio(border, DARK_SURFACE_HEX);
        expect(cr).toBeGreaterThanOrEqual(3.0);
      }
    });

    it("ensureBorderContrast ensures all 12 Scriabin roots achieve CR >= 3.0:1 against #0f131e", () => {
      for (const root of NOTES) {
        const rawColor = SCRIABIN_COLORS[root];
        const accessibleBorder = ensureBorderContrast(rawColor);
        const cr = computeContrastRatio(accessibleBorder, DARK_SURFACE_HEX);
        expect(cr).toBeGreaterThanOrEqual(3.0);
      }
    });
  });

  describe("Dark-Mode Clamped Viridis & Okabe-Ito Palettes (L* >= 40, CR >= 3.09:1)", () => {
    it("contains 12 Viridis tokens all meeting WCAG 2.2 CR >= 3.09:1 and L* >= 40 against dark surface", () => {
      expect(CLAMPED_VIRIDIS_PALETTE).toHaveLength(12);
      for (const color of CLAMPED_VIRIDIS_PALETTE) {
        const cr = computeContrastRatio(color, DARK_SURFACE_HEX);
        expect(cr).toBeGreaterThanOrEqual(3.09);
        expect(getCielabLightness(color)).toBeGreaterThanOrEqual(40.0);
      }
    });

    it("maps all 12 chromatic pitch classes in VIRIDIS_COLORS with CR >= 3.09:1 and L* >= 40", () => {
      for (const note of NOTES) {
        const color = VIRIDIS_COLORS[note];
        expect(color).toBeDefined();
        const cr = computeContrastRatio(color, DARK_SURFACE_HEX);
        expect(cr).toBeGreaterThanOrEqual(3.09);
        expect(getCielabLightness(color)).toBeGreaterThanOrEqual(40.0);
      }
    });

    it("maps all 12 chromatic pitch classes in OKABE_ITO_COLORS with CR >= 3.09:1 and L* >= 40", () => {
      expect(OKABE_ITO_PALETTE).toHaveLength(12);
      for (const note of NOTES) {
        const color = OKABE_ITO_COLORS[note];
        expect(color).toBeDefined();
        const cr = computeContrastRatio(color, DARK_SURFACE_HEX);
        expect(cr).toBeGreaterThanOrEqual(3.09);
        expect(getCielabLightness(color)).toBeGreaterThanOrEqual(40.0);
      }
    });

    it("allows getChordColor to select viridis and okabe_ito palettes", () => {
      const scriabinC = getChordColor("C", "scriabin");
      const viridisC = getChordColor("C", "viridis");
      const okabeC = getChordColor("C", "okabe_ito");
      expect(scriabinC).toBe("#FF0000");
      expect(viridisC).toBe("#31688e");
      expect(okabeC).toBe("#E69F00");
    });
  });

  describe("Dual-Encoding Geometric Shape Glyphs", () => {
    it("maps harmonic functions to geometric shapes", () => {
      expect(getHarmonicGlyph("tonic")).toBe("●");
      expect(getHarmonicGlyph("dominant")).toBe("▲");
      expect(getHarmonicGlyph("subdominant")).toBe("■");
      expect(getHarmonicGlyph("mediant")).toBe("◆");
      expect(getHarmonicGlyph("secondary_dominant")).toBe("★");
      expect(getHarmonicGlyph("chromatic")).toBe("✦");
    });

    it("maps chord qualities to geometric shapes", () => {
      expect(getChordGlyph("Cmaj7")).toBe("✦");
      expect(getChordGlyph("G7")).toBe("■");
      expect(getChordGlyph("Am")).toBe("▲");
      expect(getChordGlyph("Bdim")).toBe("◆");
      expect(getChordGlyph("Caug")).toBe("★");
      expect(getChordGlyph("C")).toBe("●");
    });
  });

  describe("Transposition Engine", () => {
    it("transposes chords with sharps, flats, and slash chords", () => {
      expect(transposeChord("C", 2)).toBe("D");
      expect(transposeChord("Db", 2)).toBe("D#");
      expect(transposeChord("G/B", 2)).toBe("A/C#");
      expect(transposeChord("N.C.", 5)).toBe("N.C.");
    });
  });
});
