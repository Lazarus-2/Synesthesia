#version 300 es
// Synesthesia 3D Raymarched Torus Fallback Shader (GLSL ES 3.00)
// High-performance fallback for WebGL 2 contexts with identical SDF geometry,
// look-at camera formulation, and Scriabin synesthetic chroma mapping.

precision highp float;

out vec4 fragColor;

uniform vec2 u_resolution;
uniform float u_time;
uniform vec3 u_camera_pos;
uniform vec3 u_camera_target;
uniform float u_chroma[12]; // 12 semitones: C, C#, D, D#, E, F, F#, G, G#, A, A#, B

const float PI = 3.14159265358979323846;
const float TWO_PI = 6.28318530717958647692;

// Alexander Scriabin Synesthetic Color Mapping (Normalized RGB)
vec3 getScriabinColor(int semitone) {
  int s = (semitone % 12 + 12) % 12;
  if (s == 0) return vec3(1.000, 0.000, 0.000); // C:  Red (#FF0000)
  if (s == 1) return vec3(0.545, 0.000, 1.000); // C#: Violet (#8B00FF)
  if (s == 2) return vec3(1.000, 1.000, 0.000); // D:  Yellow (#FFFF00)
  if (s == 3) return vec3(1.000, 0.753, 0.796); // D#: Pink (#FFC0CB)
  if (s == 4) return vec3(0.000, 0.749, 1.000); // E:  Sky Blue (#00BFFF)
  if (s == 5) return vec3(0.545, 0.000, 0.000); // F:  Dark Red (#8B0000)
  if (s == 6) return vec3(0.294, 0.000, 0.510); // F#: Indigo (#4B0082)
  if (s == 7) return vec3(1.000, 0.498, 0.000); // G:  Orange (#FF7F00)
  if (s == 8) return vec3(0.847, 0.749, 0.847); // G#: Lilac (#D8BFD8)
  if (s == 9) return vec3(0.000, 1.000, 0.000); // A:  Green (#00FF00)
  if (s == 10) return vec3(0.439, 0.502, 0.565); // A#: Slate (#708090)
  return vec3(0.000, 0.000, 1.000);             // B:  Blue (#0000FF)
}

// Sample chroma energy with periodic boundary
float getChroma(int idx) {
  int i = (idx % 12 + 12) % 12;
  for (int k = 0; k < 12; k++) {
    if (k == i) return u_chroma[k];
  }
  return 0.0;
}

// Dynamic deformation and color modulation
vec4 sampleTorusChroma(vec3 p) {
  float theta = atan(p.z, p.x); // [-PI, PI]
  float normTheta = (theta + PI) / TWO_PI; // [0.0, 1.0]

  float binF = normTheta * 12.0;
  int idx0 = int(floor(binF)) % 12;
  int idx1 = (idx0 + 1) % 12;
  float frac = fract(binF);

  float e0 = getChroma(idx0);
  float e1 = getChroma(idx1);
  float smoothE = mix(e0, e1, smoothstep(0.0, 1.0, frac));

  float rMajor = length(p.xz) - 1.2;
  float phi = atan(p.y, rMajor);

  float ripple = sin(6.0 * theta + u_time * 2.5) * cos(4.0 * phi - u_time * 1.5);
  float rawDisp = smoothE * 0.28 * ripple;
  float clampedDisp = clamp(rawDisp, -0.5, 0.5);

  vec3 col0 = getScriabinColor(idx0);
  vec3 col1 = getScriabinColor(idx1);
  vec3 baseCol = mix(col0, col1, frac);

  return vec4(baseCol, clampedDisp);
}

// Signed Distance Function for Torus: R = 1.2, r = 0.35
float mapSdf(vec3 p) {
  const float baseR = 1.2;
  const float baser = 0.35;

  vec4 chromaData = sampleTorusChroma(p);
  float displacement = chromaData.w;

  vec2 q = vec2(length(p.xz) - baseR, p.y);
  return length(q) - (baser + displacement);
}

// Surface normal computation
vec3 calcNormal(vec3 p) {
  const float eps = 0.001;
  vec2 h = vec2(eps, 0.0);
  return normalize(vec3(
    mapSdf(p + h.xyy) - mapSdf(p - h.xyy),
    mapSdf(p + h.yxy) - mapSdf(p - h.yxy),
    mapSdf(p + h.yyx) - mapSdf(p - h.yyx)
  ));
}

void main() {
  vec2 uv = (gl_FragCoord.xy - 0.5 * u_resolution) / min(u_resolution.y, u_resolution.x);

  // Camera coordinates
  vec3 ro = u_camera_pos;
  if (length(ro) < 0.1) {
    float camDist = 3.5;
    ro = vec3(0.0, 1.8, -camDist);
  }
  vec3 ta = u_camera_target;

  // Look-at camera matrix
  vec3 ww = normalize(ta - ro);
  vec3 uu = normalize(cross(ww, vec3(0.0, 1.0, 0.0)));
  vec3 vv = cross(uu, ww);

  // Primary ray
  vec3 rd = normalize(uv.x * uu + uv.y * vv + 1.8 * ww);

  // Raymarch
  float t = 0.0;
  float tMax = 20.0;
  bool hit = false;
  vec3 hitP = vec3(0.0);

  for (int i = 0; i < 72; i++) {
    vec3 p = ro + rd * t;
    float d = mapSdf(p);
    if (d < 0.001) {
      hit = true;
      hitP = p;
      break;
    }
    t += d * 0.85;
    if (t > tMax) break;
  }

  // Background gradient (#0f131e)
  vec3 bgTop = vec3(0.059, 0.075, 0.118);
  vec3 bgBottom = vec3(0.035, 0.043, 0.071);
  vec3 bgColor = mix(bgBottom, bgTop, uv.y * 0.5 + 0.5);

  if (!hit) {
    float vignette = 1.0 - length(uv) * 0.35;
    fragColor = vec4(bgColor * vignette, 1.0);
    return;
  }

  // Shading
  vec3 n = calcNormal(hitP);
  vec4 chromaInfo = sampleTorusChroma(hitP);
  vec3 surfaceColor = chromaInfo.xyz;

  vec3 lightDir = normalize(vec3(0.6, 1.0, -0.8));
  vec3 fillDir = normalize(vec3(-0.5, -0.3, 0.7));

  float diff = max(dot(n, lightDir), 0.0);
  float fill = max(dot(n, fillDir), 0.0) * 0.25;
  float amb = 0.18;

  vec3 halfVec = normalize(lightDir - rd);
  float spec = pow(max(dot(n, halfVec), 0.0), 32.0) * 0.45;
  float fresnel = pow(1.0 - max(dot(-rd, n), 0.0), 3.0) * 0.5;

  vec3 litColor = surfaceColor * (diff + fill + amb) + vec3(1.0) * spec + surfaceColor * fresnel;

  float fogFactor = clamp(t / tMax, 0.0, 1.0);
  vec3 finalColor = mix(litColor, bgColor, fogFactor * fogFactor);

  fragColor = vec4(finalColor, 1.0);
}
