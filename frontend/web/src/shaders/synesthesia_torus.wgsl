// Synesthesia 3D Raymarched Torus Shader (WGSL)
// Real-time Signed Distance Field (SDF) torus deformed by 12-bin semitone chroma energies.
// Features: Look-at orbital camera, Circle-of-Fifths harmonic mapping, Scriabin synesthetic coloration.

struct Uniforms {
  resolution: vec2<f32>,
  time: f32,
  pad0: f32,
  camera_pos: vec3<f32>,
  pad1: f32,
  camera_target: vec3<f32>,
  pad2: f32,
  chroma: array<vec4<f32>, 3>, // 12 semitones: C, C#, D, D#, E, F, F#, G, G#, A, A#, B
};

@group(0) @binding(0) var<uniform> u: Uniforms;

struct VertexOutput {
  @builtin(position) position: vec4<f32>,
  @location(0) uv: vec2<f32>,
};

// Full-screen triangle vertex shader
@vertex
fn vs_main(@builtin(vertex_index) vertex_index: u32) -> VertexOutput {
  var out: VertexOutput;
  var pos = array<vec2<f32>, 3>(
    vec2<f32>(-1.0, -1.0),
    vec2<f32>( 3.0, -1.0),
    vec2<f32>(-1.0,  3.0)
  );
  let p = pos[vertex_index];
  out.position = vec4<f32>(p, 0.0, 1.0);
  out.uv = p;
  return out;
}

const PI: f32 = 3.14159265358979323846;
const TWO_PI: f32 = 6.28318530717958647692;

// Semitone chroma energy reader
fn get_chroma_energy(semitone: i32) -> f32 {
  let s = (semitone % 12 + 12) % 12;
  let vec_idx = s / 4;
  let comp_idx = s % 4;
  let chunk = u.chroma[vec_idx];
  if (comp_idx == 0) { return chunk.x; }
  if (comp_idx == 1) { return chunk.y; }
  if (comp_idx == 2) { return chunk.z; }
  return chunk.w;
}

// Alexander Scriabin Synesthetic Color Table (Normalized RGB)
fn scriabin_color(semitone: i32) -> vec3<f32> {
  let s = (semitone % 12 + 12) % 12;
  switch (s) {
    case 0:  { return vec3<f32>(1.000, 0.000, 0.000); } // C:  Red (#FF0000)
    case 1:  { return vec3<f32>(0.545, 0.000, 1.000); } // C#: Purple/Violet (#8B00FF)
    case 2:  { return vec3<f32>(1.000, 1.000, 0.000); } // D:  Yellow (#FFFF00)
    case 3:  { return vec3<f32>(1.000, 0.753, 0.796); } // D#: Steel blush (#FFC0CB)
    case 4:  { return vec3<f32>(0.000, 0.749, 1.000); } // E:  Sky Blue (#00BFFF)
    case 5:  { return vec3<f32>(0.545, 0.000, 0.000); } // F:  Dark Red (#8B0000)
    case 6:  { return vec3<f32>(0.294, 0.000, 0.510); } // F#: Indigo (#4B0082)
    case 7:  { return vec3<f32>(1.000, 0.498, 0.000); } // G:  Orange (#FF7F00)
    case 8:  { return vec3<f32>(0.847, 0.749, 0.847); } // G#: Lilac (#D8BFD8)
    case 9:  { return vec3<f32>(0.000, 1.000, 0.000); } // A:  Green (#00FF00)
    case 10: { return vec3<f32>(0.439, 0.502, 0.565); } // A#: Slate (#708090)
    case 11: { return vec3<f32>(0.000, 0.000, 1.000); } // B:  Blue (#0000FF)
    default: { return vec3<f32>(0.500, 0.500, 0.500); }
  }
}

// Computes the dynamic deformation and color at 3D point p
fn sample_torus_chroma(p: vec3<f32>) -> vec4<f32> {
  // Major angle theta along the circular axis of the torus
  let theta = atan2(p.z, p.x); // [-PI, PI]
  var norm_theta = (theta + PI) / TWO_PI; // [0.0, 1.0]

  // Map around circle of fifths or 12 semitones
  let bin_f = norm_theta * 12.0;
  let idx0 = i32(floor(bin_f)) % 12;
  let idx1 = (idx0 + 1) % 12;
  let frac = fract(bin_f);

  let e0 = get_chroma_energy(idx0);
  let e1 = get_chroma_energy(idx1);
  let smooth_e = mix(e0, e1, smoothstep(0.0, 1.0, frac));

  // Minor angle phi around the tube cross-section
  let r_major = length(p.xz) - 1.2;
  let phi = atan2(p.y, r_major);

  // Dynamic displacement with audio wave ripple
  let ripple = sin(6.0 * theta + u.time * 2.5) * cos(4.0 * phi - u.time * 1.5);
  let raw_disp = smooth_e * 0.28 * ripple;
  let clamped_disp = clamp(raw_disp, -0.5, 0.5);

  // Blend Scriabin colors based on active chroma semitones
  let col0 = scriabin_color(idx0);
  let col1 = scriabin_color(idx1);
  let base_col = mix(col0, col1, frac);

  return vec4<f32>(base_col, clamped_disp);
}

// Torus Signed Distance Function: radii R = 1.2 (major), r = 0.35 (minor)
fn map_sdf(p: vec3<f32>) -> f32 {
  let base_R: f32 = 1.2;
  let base_r: f32 = 0.35;

  let chroma_data = sample_torus_chroma(p);
  let displacement = chroma_data.w;

  let q = vec2<f32>(length(p.xz) - base_R, p.y);
  let dist = length(q) - (base_r + displacement);
  return dist;
}

// Surface normal estimation via central differences
fn calc_normal(p: vec3<f32>) -> vec3<f32> {
  let eps = 0.001;
  let dx = vec3<f32>(eps, 0.0, 0.0);
  let dy = vec3<f32>(0.0, eps, 0.0);
  let dz = vec3<f32>(0.0, 0.0, eps);

  let nx = map_sdf(p + dx) - map_sdf(p - dx);
  let ny = map_sdf(p + dy) - map_sdf(p - dy);
  let nz = map_sdf(p + dz) - map_sdf(p - dz);

  return normalize(vec3<f32>(nx, ny, nz));
}

@fragment
fn fs_main(in: VertexOutput) -> @location(0) vec4<f32> {
  let aspect = u.resolution.x / max(u.resolution.y, 1.0);
  let uv = vec2<f32>(in.uv.x * aspect, in.uv.y);

  // Camera setup
  var ro = u.camera_pos;
  if (length(ro) < 0.1) {
    let cam_dist: f32 = 3.5;
    ro = vec3<f32>(0.0, 1.8, -cam_dist);
  }
  let ta = u.camera_target;

  // Look-at camera matrix
  let ww = normalize(ta - ro);
  let uu = normalize(cross(ww, vec3<f32>(0.0, 1.0, 0.0)));
  let vv = cross(uu, ww);

  // Primary ray direction
  let rd = normalize(uv.x * uu + uv.y * vv + 1.8 * ww);

  // Raymarching loop
  var t: f32 = 0.0;
  let t_max: f32 = 20.0;
  var hit: bool = false;
  var hit_p = vec3<f32>(0.0);

  for (var i: i32 = 0; i < 72; i++) {
    let p = ro + rd * t;
    let d = map_sdf(p);
    if (d < 0.001) {
      hit = true;
      hit_p = p;
      break;
    }
    t += d * 0.85;
    if (t > t_max) {
      break;
    }
  }

  // Background dark atmosphere matching theme (#0f131e)
  let bg_top = vec3<f32>(0.059, 0.075, 0.118); // #0f131e
  let bg_bottom = vec3<f32>(0.035, 0.043, 0.071);
  let bg_color = mix(bg_bottom, bg_top, uv.y * 0.5 + 0.5);

  if (!hit) {
    // Subtle ambient vignette
    let vignette = 1.0 - length(in.uv) * 0.35;
    return vec4<f32>(bg_color * vignette, 1.0);
  }

  // Shading on hit
  let n = calc_normal(hit_p);
  let chroma_info = sample_torus_chroma(hit_p);
  let surface_color = chroma_info.xyz;

  // Key light and fill light
  let light_dir = normalize(vec3<f32>(0.6, 1.0, -0.8));
  let fill_dir = normalize(vec3<f32>(-0.5, -0.3, 0.7));

  let diff = max(dot(n, light_dir), 0.0);
  let fill = max(dot(n, fill_dir), 0.0) * 0.25;
  let amb = 0.18;

  // Blinn-Phong specular highlight
  let half_vec = normalize(light_dir - rd);
  let spec = pow(max(dot(n, half_vec), 0.0), 32.0) * 0.45;

  // Fresnel edge glow
  let fresnel = pow(1.0 - max(dot(-rd, n), 0.0), 3.0) * 0.5;

  let lit_color = surface_color * (diff + fill + amb) + vec3<f32>(1.0) * spec + surface_color * fresnel;

  // Depth fog
  let fog_factor = clamp(t / t_max, 0.0, 1.0);
  let final_color = mix(lit_color, bg_color, fog_factor * fog_factor);

  return vec4<f32>(final_color, 1.0);
}
